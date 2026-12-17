import json
from pathlib import Path

import pytest

from maapetit.agent.navigation.broadcast import NavigationBroadcast


@pytest.fixture
def publisher(tmp_path, monkeypatch):
    config = tmp_path / "config/fishing_web_broadcast.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"navigation": True, "launcher": str(config)}))
    pub = NavigationBroadcast(tmp_path, lambda **kw: None)
    monkeypatch.setattr("shutil.which", lambda name: name)
    monkeypatch.setattr(pub, "_launch", lambda *args: True)
    monkeypatch.setattr("maapetit.agent.fishing_web_broadcast.mkdtemp", lambda **kwargs: str(tmp_path))
    return pub


@pytest.mark.parametrize("kind", ["fish", "insect", "shore"])
def test_single(publisher, kind):
    publisher.begin(kind + "+quality+food")
    publisher.caught(kind, "已确认")
    publisher.update_result(dict(net=dict(kind=kind), done=1, skipped=2, ticket=None, pos=[1,2]))
    data = json.loads(publisher._state_path.read_text(encoding="utf8"))
    assert data["endedAt"]
    run = data["navigation"]
    assert run["status"] == "completed"
    assert run["results"] == [dict(kind=kind, done=1, skipped=2)]
    assert run["lastCatch"]["name"] == "已确认"
    assert "pos" not in run and "ticket" not in run


def test_mixed(publisher):
    publisher.begin("shore,fish,pickup,insect+nearby")
    publisher.select("fish")
    publisher.caught("fish", None, "purple", True)
    rows = [dict(kind=k, done=i, skipped=0) for i,k in enumerate(("pickup","fish","insect","shore"))]
    for _ in range(2):
        publisher.update_result(dict(ticket="private", mixed=dict(results=rows)))
    assert publisher.state["active"] == "fish"
    assert len(publisher.state["results"]) == 3
    assert publisher.state["lastCatch"]["radiant"]
    assert sum(r["done"] for r in publisher.state["results"]) == 6
    publisher.finish("interrupted")
    assert json.loads(publisher._state_path.read_text(encoding="utf8"))["navigation"]["status"] == "interrupted"


def test_other_tasks_and_opt_out(publisher):
    publisher.begin("star")
    assert publisher.state is None
    (publisher._root / "config/fishing_web_broadcast.json").write_text("{}")
    publisher.begin("fish")
    assert publisher.state is None
