"""Optional PetitRadar API v1. Only use explicit or app-relative installation roots."""
from __future__ import annotations

from functools import lru_cache
import hashlib
import importlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
from threading import RLock
from types import ModuleType
from typing import Any, NamedTuple

PROTOCOL = 1
SECTIONS = ("codex", "cooking", "market", "shop", "publication")
CAPABILITIES = (*SECTIONS, "navigation", "broadcast")
_LOCK = RLock()
APP_ROOT = Path(__file__).resolve().parents[2]


class Unavailable(RuntimeError):
    """No compatible installation. Use the standard MaaPetit workflow."""


class SDK(NamedTuple):
    client: ModuleType
    navigation: ModuleType
    release: str


def home() -> Path:
    # Match the desktop marker check. Never resolve relative to the launch CWD.
    settings = APP_ROOT / "config/petit-radar.txt"
    override = settings.read_text(encoding="utf-8").strip() if settings.is_file() else ""
    override = override or os.environ.get("PETITRADAR_HOME")
    local = os.environ.get("LOCALAPPDATA")
    if override:
        path = Path(override)
    else:
        candidates = [APP_ROOT / "PetitRadar", APP_ROOT.parent / "PetitRadar.Runtime"]
        if local:
            candidates.append(Path(local) / "PetitRadar")
        path = next((p for p in candidates if p.is_absolute() and (p / "current.json").is_file()), None)
        if path is None:
            raise Unavailable("missing")
    if not path.is_absolute() or str(path).startswith("\\\\"):
        raise Unavailable("invalid")
    return path.resolve()


def _load(path: Path) -> dict[str, Any]:
    if path.stat().st_size > 1024 * 1024:
        raise Unavailable("invalid")
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise Unavailable("invalid")
    return value


def current() -> Path:
    try:
        root = home()
        pointer = _load(root / "current.json")
        release = pointer.get("release")
        if type(pointer.get("protocol")) is not int or pointer["protocol"] != PROTOCOL:
            raise Unavailable("incompatible")
        if not isinstance(release, str) or not re.fullmatch("[a-f0-9]{64}", release):
            raise Unavailable("invalid")
        folder = root / "versions" / release
        if folder.resolve() != folder:
            raise Unavailable("invalid")
        return folder
    except FileNotFoundError as exc:
        raise Unavailable("missing") from exc
    except (OSError, ValueError, RecursionError) as exc:
        raise Unavailable("invalid") from exc


@lru_cache(maxsize=256)
def _digest(path: Path, size: int, modified: int, file_id: int) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _verify(folder: Path) -> None:
    manifest = folder / "manifest.json"
    info = _load(manifest)
    if hashlib.sha256(manifest.read_bytes()).hexdigest() != folder.name:
        raise Unavailable("invalid")
    capabilities = info.get("capabilities")
    if (info.get("name") != "PetitRadar" or type(info.get("protocol")) is not int
            or info["protocol"] != PROTOCOL or not isinstance(capabilities, list)
            or not all(isinstance(name, str) for name in capabilities)
            or not set(CAPABILITIES).issubset(capabilities)):
        raise Unavailable("incompatible")
    files = info.get("files")
    required = {"petitradar/__init__.py", "petitradar/client.py", "petitradar/navigation.py",
                "runtime/python.exe"}
    if not isinstance(files, dict) or not required.issubset(files):
        raise Unavailable("invalid")
    for name, expected in files.items():
        path = folder / name
        if (not name or ":" in name or not path.is_relative_to(folder) or path.relative_to(folder).as_posix() != name
                or ".." in path.parts or path.resolve() != path):
            raise Unavailable("invalid")
        stat = path.stat()
        if _digest(path, stat.st_size, stat.st_mtime_ns, stat.st_ino) != expected:
            raise Unavailable("invalid")
    # No loose Python extension or bytecode may shadow a verified module.
    for name in ("petitradar", "runtime", "bin"):
        for path in (folder / name).rglob("*"):
            if path.is_file() and path.relative_to(folder).as_posix() not in files:
                raise Unavailable("invalid")


def _import_sdk(folder: Path) -> SDK:
    entry = folder / "petitradar/__init__.py"
    previous = sys.modules.get("petitradar")
    if previous is not None and getattr(previous, "__file__", None) != str(entry):
        # Never mix versions inside an active navigation session.
        raise Unavailable("changed")
    if previous is None:
        spec = importlib.util.spec_from_file_location("petitradar", entry)
        if spec is None or spec.loader is None:
            raise Unavailable("invalid")
        package = importlib.util.module_from_spec(spec)
        sys.modules["petitradar"] = package
        spec.loader.exec_module(package)
    client = importlib.import_module("petitradar.client")
    navigation = importlib.import_module("petitradar.navigation")
    if client.PROTOCOL != PROTOCOL or client.ROOT != folder:
        raise Unavailable("incompatible")
    return SDK(client, navigation, folder.name)


def sdk() -> SDK:
    """Validate at session boundaries. Navigation ticks never touch the disk."""
    with _LOCK:
        folder = current()
        try:
            _verify(folder)
            original = sys.dont_write_bytecode
            try:
                sys.dont_write_bytecode = True
                return _import_sdk(folder)
            finally:
                sys.dont_write_bytecode = original
        except Unavailable:
            raise
        except (ImportError, OSError, ValueError, TypeError, KeyError, AttributeError,
                RuntimeError, SyntaxError) as exc:
            raise Unavailable("invalid") from exc


def available() -> bool:
    try:
        sdk()
        return True
    except Unavailable:
        return False
