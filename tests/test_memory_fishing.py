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
    graph = NS(bins={(3,0):[0]},faces=[[(3.5,0,0),(4,0,.2),(4,0,0)]])
    graph.local_routes = lambda pos: lambda p,r:dict(
        route=p[0]>2, distance=fishing.gap(pos,p), jumpCount=0)
    goal = fishing.choose(NS(graph=graph),[0,0,0],[shadow()])
    assert goal and goal["ground"][0]>2
    for h in (-.48,2):
        graph.faces = [[(x,h,z) for x,_,z in graph.faces[0]]]
        assert fishing.choose(NS(graph=graph),[0,0,0],[shadow()]) is None


def test_tidal_walk_face_needs_river_clearance_and_solves_once():
    graph = NS(bins={(0,0):[0]},faces=[[(0,-.55,0),(.2,-.5,.1),(.2,-.5,0)]],
               water={(30,30):[]})
    graph.local_routes = lambda pos: lambda p,r:dict(route=True,distance=1,jumpCount=0)
    reports = []
    nav = NS(graph=graph,report=lambda **kw:reports.append(kw["bank"]))
    rows = [shadow(),shadow(2)]
    assert fishing.choose(nav,[0,0,0],rows)
    assert reports[-1]["evaluated"]==1 and reports[-1]["tidal"]
    graph.water[2,0] = []
    assert fishing.choose(nav,[0,0,0],rows) is None
    assert reports[-1]["no_bank"]==1


def test_narrow_far_bank_and_disconnected_near_bank():
    near = [(0,0,0),(.3,0,.2),(.3,0,0)]
    far = [(5,0,.12),(5.1,0,.18),(5.1,0,.12)]
    graph = NS(bins={(0,0):[0],(5,0):[1]},faces=[near,far])
    graph.local_routes = lambda pos: lambda p,r:dict(
        route=p[0]>4,distance=6,jumpCount=0)
    reports = []
    nav = NS(graph=graph,report=lambda **kw:reports.append(kw["bank"]))
    assert fishing.choose(nav,[0,0,0],[shadow()])["ground"][0]>=5
    graph.bins.pop((5,0))
    assert fishing.choose(nav,[0,0,0],[shadow(),shadow(2,x=20)]) is None
    assert reports[-1]["no_route"]==reports[-1]["no_bank"]==1
    graph.local_routes = lambda pos: lambda p,r:dict(route=[],routeStatus="origin-off-mesh")
    with pytest.raises(ValueError,match="未覆盖角色"):
        fishing.choose(nav,[0,0,0],[shadow()])


@pytest.fixture
def trial(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    from maapetit.radar_client import available
    if not available():
        pytest.skip("需要独立安装 PetitRadar")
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
                idle=lambda nav, **kw:True)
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


def test_tidal_vision_switches_back_to_inland():
    angler = fishing.Angler.__new__(fishing.Angler)
    angler.tracker = object()
    angler.aim = NS(detect_fish_shadows=lambda image,tracker:tracker)
    angler.lake = NS(detect_inland_fish_shadows=lambda image:image)
    angler.tidal = True
    assert angler.detect("frame") is angler.tracker
    angler.tidal = False
    assert angler.detect("frame")=="frame"


@pytest.mark.parametrize("idle_rod",[False,True])
def test_failed_switch_requires_verified_idle_rod(trial,monkeypatch,idle_rod):
    flow,angler,events,_ = trial
    monkeypatch.setattr(fishing.field,"equip",lambda *_:NS(verified=False,reason="switch_failed"))
    angler.vision = NS(is_fishing_rod_equipped=lambda frame:idle_rod)
    flow.nav.runtime = NS(capture=lambda:object())
    s = flow.request("begin","fish")
    result = flow.request("step",s["ticket"])
    assert ("cast" in events)==idle_rod
    if not idle_rod:
        assert result["reason"]=="fish_tool"


def test_switch_failure_without_idle_hud_stops_all_tasks(trial, monkeypatch):
    flow, angler, events, _ = trial
    monkeypatch.setattr(fishing.field, "equip", lambda *_: NS(verified=False, reason="switch_failed"))
    angler.idle = lambda nav: False
    s = flow.request("begin", "fish")
    result = flow.request("step", s["ticket"])
    assert result["reason"] == "fish_idle" and not result["ticket"]
    assert "cast" not in events and events[-1] == "release"


def test_no_walking_after_unconfirmed_recovery(trial):
    flow, angler, events, _ = trial
    angler.idle = lambda nav, **kw:False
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


@pytest.mark.parametrize("status", ["no_shadow","lost","blocked","aim_cancelled","miss"])
def test_mixed_fishing_counts_only_unsuccessful_casts(trial,status):
    flow, _, _, _ = trial
    s = flow.request("begin","fish")
    task = flow.net
    task.mixed = True
    task.attempt = lambda goal:status
    for _ in range(5):
        s = flow.request("step",s["ticket"])
    assert task.skipped == len(task.excluded) == 5
    assert bool(s["ticket"]) == (status != "miss")
    assert s["reason"] == ("fish_failures" if status == "miss" else None)


@pytest.mark.parametrize("ticket,flags", [
    ("fish", (True, False)), ("fish+quality", (False, True)),
    ("fish+both+food", (True, True)), ("fish+nearby", None),
])
def test_desktop_capture_preferences(trial, ticket, flags):
    flow, _, events, _ = trial
    flow.nav.species_data = ({41001:2}, {})
    start = flow.request("begin",ticket)
    assert start["ticket"] and not events
    order = flow.nav.capture_order
    if flags is None:
        assert order is None
    else:
        assert (order.prefer_locked,order.prefer_quality) == flags
    assert flow.nav.allow_food == ticket.endswith("+food")
    flow.request("stop",None)
    assert flow.nav.capture_order is None and not flow.nav.allow_food


def test_survey_counts_only_linked_shadows_and_refreshes_unlocks(trial):
    flow, _, events, _ = trial
    nav = flow.nav
    nav.species_data = ({41001:2}, {})
    unlocked = False
    def sample():
        assert nav.working == "selection"
        now = time.time_ns()//1000000
        fish = dict(key=5, xyz=[2,-.28,0], id=41001, seen=now)
        nav.latest = dict(xyz=[0,0,0], unlocked={"41001": unlocked},
                          wildlife=[shadow(1,now), shadow(2,now,4), fish])
        return nav.latest["xyz"]
    nav.sample = sample
    survey = flow.request("survey","fish")
    assert len(survey["points"]) == 2
    assert survey["captureCounts"] == dict(known=1, identified=1, locked=1, gold=0, purple=1)
    unlocked = True
    assert flow.request("begin","fish+nearby")["captureCounts"]["locked"] == 0
    assert not events and nav.capture_order is None


def test_nearby_other_shadow_cannot_authorize_cast(trial):
    flow, angler, events, _ = trial
    start = flow.request("begin","fish")
    def confirm(nav):
        sample = nav.sample
        def moved():
            pos = sample()
            nav.latest["wildlife"].pop(0)
            return pos
        nav.sample = moved
        return True
    angler.confirm = confirm
    s = flow.request("step",start["ticket"])
    assert s["skipped"] == 1 and s["ticket"] and "cast" not in events


@pytest.mark.parametrize("frames,expected,clicks", [
    ("?"*26+"ii", True, 0), ("a"*9+"ii",True,1), ("ii", True, 0), ("iaaii", True, 0), ("aaaii", True, 0),
    ("a"*20, False, 1), ("?"*20, False, 0), ("d"*20, False, 0),
    ("b"*20, False, 0), ("ia"*40, False, 0),
])
def test_reel_recovery_requires_stable_evidence(monkeypatch,frames,expected,clicks):
    from maapetit.agent import fishing_vision as fv
    events = []
    clock = [0.]
    monkeypatch.setattr(fishing, "time", NS(monotonic=lambda:clock[0]))
    stream = iter(frames)
    adapter = NS(wait=lambda dt:clock.__setitem__(0, clock[0]+dt))
    angler = fishing.Angler.__new__(fishing.Angler)
    angler.rt = NS(capture=lambda:next(stream,frames[-1]), _foreground_input=lambda:adapter, log=lambda *a,**kw:None)
    angler.dialogue = NS(detect=lambda f:True if f=="d" else None)
    angler.vision = NS(tool_tab_ready=True, rod_action_ready=True,
                       is_tool_visible=lambda f:f=="i", is_fishing_rod_equipped=lambda f:False,
                       is_fishing_rod_active=lambda f:f in "adb", detect_bite=lambda f:True if f=="b" else None)
    def retract(rt,adapter,vision,*,retries):
        events.append(retries)
        return rt.capture()=="i"
    monkeypatch.setattr(fv,"retract_cast_and_wait",retract)
    assert angler.idle(NS(controls=lambda:(None,lambda:None)), caught=True) is expected
    assert events == [1]*clicks


@pytest.mark.parametrize("caught,kind,expected", [
    (True,"teardrop",["skip"]), (False,"teardrop",[]),
    (True,"choice",[]), (True,"typing",[]),
])
def test_only_advance_late_confirmed_catch_page(caught,kind,expected):
    frames = iter(["page","page","idle","idle"])
    events = []
    angler = fishing.Angler.__new__(fishing.Angler)
    angler.rt = NS(capture=lambda:next(frames), _foreground_input=lambda:NS(wait=lambda _:None),
                   press_key=lambda key, **kw:events.append(key))
    angler.dialogue = NS(detect=lambda f:NS(kind=kind) if f=="page" else None)
    angler.vision = NS(tool_tab_ready=True, rod_action_ready=False, is_tool_visible=lambda f:f=="idle")
    assert angler.idle(NS(controls=lambda:(None,lambda:None)), caught=caught)
    assert events == expected


def test_fishing_continues_with_refreshed_targets_after_old_caps(trial, monkeypatch):
    flow, _, _, _ = trial
    nav = flow.nav
    seen = 0

    def sample():
        now = time.time_ns() // 1000000
        nav.latest = dict(xyz=[0, 0, 0], wildlife=[shadow(i, now) for i in range(seen + 31)])
        return nav.latest["xyz"]

    def eat(driver):
        assert driver.allow_food
        driver.report(food="shortcut")
        return "ready"

    nav.sample = sample
    monkeypatch.setattr(fishing.field, "energy", eat)
    state = flow.request("begin", "fish+food")
    assert state["total"] == 31
    flow.net.started -= 3600
    for seen in range(1, 33):
        state = flow.request("step", state["ticket"])
    assert state["ticket"] and state["done"] == state["net"]["meals"] == 32
    flow.request("stop", None)
    assert not nav.allow_food
