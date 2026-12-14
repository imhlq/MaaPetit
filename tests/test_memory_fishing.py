import runpy
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from maapetit.agent.navigation import fishing


def shadow(key=1, seen=1000, x=2):
    return dict(key=key, seen=seen, xyz=[x, -.48, 0], model="Cre_3fish_smallshadow(Clone)")


def test_track_scope_and_age():
    tick = dict(xyz=[0,0,0], wildlife=[
        shadow(), shadow(2), shadow(3,100), shadow(4,100,15),
        dict(shadow(5), model="butterfly"), shadow(6,1001)])
    assert [o["key"] for o in fishing.shadows(tick,1000,{2})] == [1,4]
    with pytest.raises(ValueError):
        fishing.shadows({},1000,set())


def test_route_to_dry_reachable_shore():
    graph = NS(_nearest=lambda p,r:[(0,p)])
    graph.local_routes = lambda pos: lambda p,r:dict(
        route=p[0]>2, distance=fishing.gap(pos,p), jumpCount=0)
    goal = fishing.choose(NS(graph=graph),[0,0,0],[shadow()])
    assert goal and goal["ground"][0]>2
    for h in (-.48,2):
        graph._nearest = lambda p,r:[(0,(p[0],h,p[2]))]
        assert fishing.choose(NS(graph=graph),[0,0,0],[shadow()]) is None


@pytest.fixture
def trial(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    if not (root.parent / "tools/island_paths.py").is_file():
        pytest.skip("需要配套雷达工作区")
    m = runpy.run_path(str(root/"scripts/memory-mission.py"))
    events = []
    nav = NS(runtime=None, approach=lambda *a:events.append("walk"))
    def sample():
        now = time.time_ns()//1000000
        nav.latest = dict(xyz=[0,0,0], wildlife=[shadow(i,now) for i in range(8)])
        return nav.latest["xyz"]
    nav.sample = sample
    nav.controls = lambda:(None,lambda:None,lambda:events.append("release"),None)
    angler = NS(confirm=lambda nav:True, cast=lambda *a:events.append("cast") or "caught",
                idle=lambda nav:True)
    monkeypatch.setattr(fishing,"Angler",lambda nav:angler)
    monkeypatch.setattr(fishing,"choose",lambda nav,p,rows:dict(rows[0],ground=p))
    monkeypatch.setattr(fishing.field,"energy",lambda nav:"ready")
    monkeypatch.setattr(fishing.field,"equip",lambda nav,key:NS(verified=key=="rod"))
    monkeypatch.setattr(fishing.field,"align",lambda *a:NS(verified=True))
    return m["DesktopFlow"](nav), angler, events, m


def test_survey_and_one_cast_per_ticket(trial):
    flow, _, events, _ = trial
    assert flow.request("survey","fish")["total"] == 8
    assert not events and not flow.nav.fish
    s = flow.request("begin","fish")
    assert not flow.nav.allow_food
    next_step = flow.request("step",s["ticket"])
    assert next_step["done"] == 1 and next_step["ticket"]
    with pytest.raises(ValueError):
        flow.request("step",s["ticket"])
    assert events == ["walk","cast","release"]
    flow.request("stop",None)
    assert not flow.nav.fish


def test_no_walking_after_unconfirmed_recovery(trial):
    flow, angler, events, _ = trial
    angler.idle = lambda nav:False
    s = flow.request("begin","fish+food")
    assert flow.nav.allow_food
    s = flow.request("step",s["ticket"])
    assert s["done"] == 1 and not s["ticket"] and s["reason"]=="fish_idle"
    assert not flow.nav.allow_food and events[-1]=="release"


@pytest.mark.parametrize("case",["blocked","no_shadow","stopped","priority","no_stamina"])
def test_non_cast_paths(trial,monkeypatch,case):
    flow, angler, events, m = trial
    s = flow.request("begin","fish")
    def interrupt(*args):
        raise m["PriorityTarget" if case=="priority" else "ApproachBlocked"]()
    if case in ("blocked","priority"):
        flow.nav.approach = interrupt
    elif case=="no_shadow":
        angler.confirm = lambda nav:None
    elif case=="no_stamina":
        monkeypatch.setattr(fishing.field,"energy",lambda nav:"no_stamina")
    else:
        def stop(*args):
            raise ValueError("F8")
        flow.nav.approach = stop
        with pytest.raises(ValueError,match="F8"):
            flow.request("step",s["ticket"])
        assert events==["release"]
        return
    for _ in range(5):
        s = flow.request("step",s["ticket"])
        if not s["ticket"]:
            break
    assert "cast" not in events and not s["done"]
    if case=="priority":
        assert s["ticket"] and not s["skipped"]
    else:
        assert s["reason"]==("no_stamina" if case=="no_stamina" else "fish_failures")
