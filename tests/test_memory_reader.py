"""Test the optional public adapter without any game, scanner or SDK installed."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace

import pytest
from maapetit import radar_client as app

ROOT = Path(__file__).resolve().parents[1]
Session = runpy.run_path(str(ROOT / "scripts/memory-client.py"))["Session"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("PETITRADAR_HOME", str(tmp_path))
    return tmp_path


def install_stub(home, protocol=1):
    files = {name: b"" for name in ("petitradar/__init__.py", "petitradar/navigation.py",
                                     "runtime/python.exe", "petitradar/client.py")}
    data = json.dumps(dict(name="PetitRadar", protocol=protocol, capabilities=app.CAPABILITIES,
                           files={name: hashlib.sha256(value).hexdigest() for name, value in files.items()})).encode()
    release = hashlib.sha256(data).hexdigest()
    folder = home / "versions" / release
    for name, value in files.items():
        path = folder / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(value)
    (folder / "manifest.json").write_bytes(data)
    (home / "current.json").write_text(json.dumps(dict(protocol=1, release=release)))
    return folder


def test_portable_discovery_order(tmp_path, monkeypatch):
    root = tmp_path / "桌面" / "MaaPetit"
    monkeypatch.setattr(app, "APP_ROOT", root)
    monkeypatch.delenv("PETITRADAR_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.chdir(tmp_path)
    install_stub(tmp_path / "PetitRadar")  # A caller's working directory is untrusted.
    with pytest.raises(app.Unavailable, match="missing"):
        app.home()
    for path in (tmp_path / "local/PetitRadar", root.parent / "PetitRadar.Runtime", root / "PetitRadar"):
        assert install_stub(path) == app.current()
    env = tmp_path / "environment"
    monkeypatch.setenv("PETITRADAR_HOME", str(env))
    assert install_stub(env) == app.current()
    config = root / "config/petit-radar.txt"
    config.parent.mkdir()
    custom = tmp_path / "指定 位置"
    config.write_text(str(custom), encoding="utf-8")
    assert install_stub(custom) == app.current()
    config.write_text("../relative", encoding="utf-8")
    with pytest.raises(app.Unavailable, match="invalid"):
        app.current()
    config.unlink()
    assert app.home() == env


def test_missing_ignores_nearby_files_and_python_path(home, monkeypatch):
    monkeypatch.syspath_prepend(str(home))
    (home / "petitradar.py").write_text("raise AssertionError()")
    session = Session()
    assert session.request("status")["reason"] == "missing"
    assert session.request("codex")["error"] == "unavailable"
    assert session.request("other") == {"error": "section"}


@pytest.mark.parametrize("marker", ["null", "{}", "{", '[]', '{"protocol":1, "release":".."}',
                                      '{"protocol":2, "release":"abc"}'])
def test_bad_pointer(home, marker):
    (home / "current.json").write_text(marker)
    assert not app.available()


@pytest.mark.parametrize("protocol", [True, 1.0, 2])
def test_invalid_manifest_and_versions(home, protocol):
    install_stub(home, protocol=protocol)
    assert Session().request("status")["reason"] == "incompatible"
    root = install_stub(home)
    app._verify(root)
    (root / "petitradar/unknown.py").write_text("")
    with pytest.raises(app.Unavailable):
        app._verify(root)
    (root / "petitradar/unknown.py").unlink()
    (root / "runtime/python.exe").write_bytes(b"changed")
    assert Session().request("status")["reason"] == "invalid"


def test_marker_requires_integer_protocol(home):
    root = install_stub(home)
    (home / "current.json").write_text(json.dumps(dict(protocol=True, release=root.name)))
    assert Session().request("status")["reason"] == "incompatible"
    (home / "current.json").write_text(json.dumps(dict(protocol=1, release=root.name)))
    (root / "manifest.json").write_text("{}")
    assert Session().request("status")["reason"] == "invalid"


def test_reader_reuses_connection_and_never_replays_after_loss(home, monkeypatch):
    folder = install_stub(home)
    calls = []

    class Fake:
        def connect(self):
            calls.append("connect")
            return self

        def hello(self, stream):
            return dict(version="test", capabilities=app.CAPABILITIES, protocol=app.PROTOCOL)

        def rpc(self, stream, *, op, section):
            calls.append((op, section))
            if section == "publication":
                raise BrokenPipeError
            return {"data": "sample"}

        def close(self):
            calls.append("closed")

    api = SimpleNamespace(client=Fake(), release=folder.name)
    monkeypatch.setattr(app, "sdk", lambda: api)
    session = Session()
    assert session.request("status")["ready"]
    assert session.request("cooking") == {"data": "sample"}
    assert session.request("publication")["reason"] == "disconnected"
    assert calls == ["connect", ("query", "cooking"), ("query", "publication"), "closed"]
    assert session.request("status")["ready"]
    (home / "current.json").unlink()
    assert session.request("market")["reason"] == "missing"
    assert calls[-2:] == ["connect", "closed"]


@pytest.mark.parametrize("recovered", [True, False])
def test_status_reconnects_a_stale_pipe_only_once(monkeypatch, recovered):
    from unittest.mock import Mock

    client = Mock()
    info = dict(version="test", capabilities=app.CAPABILITIES, protocol=app.PROTOCOL)
    client.hello.side_effect = [info, BrokenPipeError(), info if recovered else EOFError()]
    monkeypatch.setattr(app, "sdk", lambda: SimpleNamespace(client=client))
    session = Session()
    assert session.request("status")["ready"]
    assert session.request("status")["ready"] is recovered
    assert client.connect.call_count == 2
    assert client.connect.return_value.close.call_count == (1 if recovered else 2)
    client.rpc.assert_not_called()


def test_public_release_boundary():
    import release
    for name in ("tools/PetitSnapshot.cs", "bin/peTitReadeR.EXE", "exports/PetitRadar-core.zip",
                 r"resource\memory-reader\catalog.json", "data/catalog.json", "some/PETITRADAR/client.py",
                 "scripts/gelian-catalog.json", "src/island-search.dll", "local/state/endpoint.json",
                 "scripts/setup_core.py", "island_radar.html", "private/shop-history.sqlite3",
                 "tools/../data/other.json"):
        with pytest.raises(ValueError):
            release.verify_client_only(name)
    release.verify_client_only("resource/image/game/catalog.json")
    for script in release.RADAR_CLIENT_SCRIPTS:
        source = (ROOT / "scripts" / script).read_text(encoding="utf8")
        assert "from tools." not in source and "ROOT.parent" not in source
        assert "ReadProcessMemory" not in source and "PetitReader" not in source


def test_protocol_cannot_register_an_ambient_package(home, monkeypatch):
    folder = install_stub(home)
    monkeypatch.setitem(sys.modules, "petitradar", SimpleNamespace(__file__=str(home / "invalid.py")))
    with pytest.raises(app.Unavailable, match="changed"):
        app._import_sdk(folder)
