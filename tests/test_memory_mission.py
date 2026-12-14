from pathlib import Path
import runpy
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from maapetit.agent.navigation.mission import Action, Result, prepare, run


class Driver:
    graph = None
    allow_food = False
    camera_yaw = 0
    flowers: list[dict[str, Any]]
    action: Any
    runtime: object

    def __init__(self):
        self.pos = (0, 0, 0)
        self.events = []
        self.radar_objects = []
        self.held = False

    def sample(self):
        return self.pos

    def controls(self):
        return None, lambda: None, self.release, None

    def release(self):
        self.held = False

    def approach(self, stop, log):
        self.held = True
        self.pos = stop["ground"]
        self.events.append(("move", self.pos))


def resolve(scene, spec):
    return [dict(ground=(x, 0, 0), xyz=(x, 0, 1)) for x in spec["points"]]


def ordered(graph, pos, pending, count):
    return pending[:count]


def test_different_actions_share_one_driver():
    nav = Driver()
    logs = []
    starts = []

    def plan(graph, pos, pending, count):
        starts.append(pos)
        return pending[:count]

    def handler(name):
        def perform(driver, stop):
            assert not driver.held
            driver.events.append((name, stop["xyz"]))
            driver.pos = (driver.pos[0] + .25, 0, 0)
            return Result(True, "verified")
        return Action(resolve, perform)

    kinds = ("chop", "water", "fish")
    stages = prepare(nav, [dict(kind=k, points=[i]) for i, k in enumerate(kinds, 1)],
                     {k: handler(k) for k in kinds})
    assert run(stages, nav, plan, logs.append)
    assert not nav.events
    assert logs[-1]["completed"] == 0
    starts.clear()
    assert run(stages, nav, plan, logs.append, live=True)
    assert starts == [(0, 0, 0), (1.25, 0, 0), (2.25, 0, 0)]
    assert [e[0] for e in nav.events] == ["move", "chop", "move", "water", "move", "fish"]
    assert logs[-1]["completed"] == 3


@pytest.mark.parametrize("interrupt", [False, True])
def test_stop_and_release_on_uncertain_action(interrupt):
    nav = Driver()

    def perform(driver, stop):
        driver.held = True
        if interrupt:
            raise InterruptedError()
        return Result(False, "unconfirmed")

    stages = prepare(nav, [dict(kind="test", points=[1, 2])], {"test": Action(resolve, perform)})
    if interrupt:
        with pytest.raises(InterruptedError):
            run(stages, nav, ordered, lambda event: None, live=True)
    else:
        assert not run(stages, nav, ordered, lambda event: None, live=True)
    assert not nav.held
    assert len(nav.events) == 1


@pytest.fixture
def mission():
    root = Path(__file__).resolve().parents[1]
    if not (root.parent / "tools/island_paths.py").is_file():
        pytest.skip("需要配套雷达工作区")
    return runpy.run_path(str(root / "scripts/memory-mission.py"))


class Graph:
    def _nearest(self, p, radius):
        return [(0, p)]

    def set_origin(self, p):
        self.origin = p

    def route(self, p, radius):
        return dict(route=[p], distance=abs(self.origin[0] - p[0]), jumpCount=0)


def test_preview_two_resources_and_consumption(mission):
    nav = Driver()
    nav.graph = Graph()
    nav.radar_objects = [dict(id=i, names=[f"{i}_Cre_test"], xyz=(x, 0, 0))
                         for i, x in [(42017, 4), (42014, 6), (42018, 1)]]
    specs = [dict(kind="pickup", item=30051, limit=1), dict(kind="pickup", item=30050),
             dict(kind="pickup", item=30051), dict(kind="pickup", item=30051, optional=True)]
    logs = []
    assert run(prepare(nav, specs, mission["ACTIONS"]), nav, mission["order"], logs.append)
    assert [e["tour"][0][0] for e in logs if "tour" in e] == [1, 6, 4]
    assert logs[-2]["status"] == "skipped"


def test_reject_invalid_later_stage(mission):
    with pytest.raises(ValueError):
        prepare(Driver(), [dict(kind="face", stand=[1, 0, 0], look_at=[2, 0, 0]),
                           dict(kind="unknown")], mission["ACTIONS"])
    with pytest.raises(ValueError):
        prepare(Driver(), [dict(kind="face", stand=[1, 0, 0], look_at=[2, float("nan"), 0])],
                mission["ACTIONS"])


def test_face_requires_measured_camera(mission):
    nav = SimpleNamespace(controls=lambda: (None, lambda: None, None, None),
                          turn=lambda dx: pytest.fail("already aligned"),
                          sample=lambda: (0, 0, 0), camera_yaw=90, mouse_gain=.0536)
    stop = dict(ground=(0, 0, 0), xyz=(1, 0, 0))
    assert mission["face"](nav, stop).verified
    nav.camera_yaw = None
    assert not mission["face"](nav, stop).verified


def test_limited_tour(mission):
    costs = [[1, 2, 3], [0, 10, 10], [10, 0, 1], [10, 1, 0]]
    assert mission["best_order"](costs, 2) == (3, (1, 2))
    stops = resolve(None, {"points": list(range(12, 0, -1))})
    assert mission["order"](Graph(), (0, 0, 0), stops, 12) == [stops[-1]]



def test_inspect_pickup_and_face_with_feedback(mission, monkeypatch):
    now = iter(i * .12 for i in range(300))
    monkeypatch.setitem(mission["interact"].__globals__, "time", SimpleNamespace(monotonic=lambda: next(now)))

    class Simulated(Driver):
        graph = Graph()
        camera_yaw = 90
        mouse_gain = .0536
        detector = SimpleNamespace(detect=lambda frame: SimpleNamespace(label="拾取"))

        def __init__(self):
            super().__init__()
            self.radar_objects = [dict(id=i, names=[f"{i}_Cre_test"], xyz=(x, 0, 0))
                                  for i, x in [(42017, 2), (42014, 5)]]
            self.beach = list(self.radar_objects)
            self.runtime = SimpleNamespace(capture=lambda: None, press_key=self.press)

        def press(self, key, post_delay):
            assert key == "interact" and not self.held
            target = next(o for o in self.beach if o["xyz"] == self.pos)
            self.events.append(("pickup", target["id"]))
            self.beach.remove(target)
            return True

        def turn(self, dx):
            self.camera_yaw += dx * self.mouse_gain

    nav = Simulated()
    specs = [dict(kind="inspect", item=30051), dict(kind="pickup", item=30051),
             dict(kind="pickup", item=30050), dict(kind="inspect", item=30050, optional=True),
             dict(kind="face", stand=[3, 0, 0], look_at=[3, 0, 4])]
    logs = []
    stages = prepare(nav, specs, mission["ACTIONS"])
    assert run(stages, nav, mission["order"], logs.append, live=True)
    assert [e["status"] for e in logs if "status" in e] == [
        "observed", "removed", "removed", "skipped", "camera_aligned", "complete"]
    assert not nav.beach and abs(nav.camera_yaw) < 2



def test_missing_required_target_prevents_earlier_input():
    nav = Driver()
    specs = [dict(kind="test", points=[1]), dict(kind="test", points=[])]
    stages = prepare(nav, specs, {"test": Action(resolve, lambda *_: Result(True, "ok"))})
    assert not run(stages, nav, ordered, lambda event: None, live=True)
    assert not nav.events



def test_dynamic_stand_reconsiders_side_and_rejects_blocked(mission):
    class Mesh:
        def point_route(self, start, q, radius):
            if q[0] == 0:
                return dict(route=[])
            return dict(route=[q], distance=abs(q[0]-start[0]), jumpCount=0)
    stop = dict(ground=(0, 0, 0), stands=[(x, 0, 0) for x in (-1, 0, 1)])
    for x, expected in [(-.2, -1), (.2, 1)]:
        assert mission["order"](Mesh(), (x, 0, 0), [stop], 1)[0]["ground"][0] == expected


def test_distant_targets_share_search(mission):
    calls = []
    class Mesh(Graph):
        def set_origin(self, p):
            calls.append(p)
            super().set_origin(p)

        def point_route(self, *args):
            pytest.fail("far targets use one full search")

    targets = resolve(None, {"points": [21, 20, 24]})
    assert mission["order"](Mesh(), (0, 0, 0), targets, 1) == [targets[1]]
    assert len(calls) == 1


@pytest.mark.parametrize("kinds,mode",[
    ({"mine","dig","snow"},"resources:sites"),
    ({"pickup"},"resources:beach"),
    ({"chop","mine"},"resources:trees,sites"),
    ({"pickup","dig","chop"},"resources"),
    ({"face"},"motion"),
])
def test_scoped_refresh(mission,kinds,mode):
    seen = []
    nav = SimpleNamespace(radar_objects=[],trees=[],beach=[],sites=[],
                          sample=lambda:seen.append(nav.working) or (0,0,0),working="water")
    mission["FieldNavigator"].refresh(nav,kinds)
    assert seen == [mode] and nav.working == "water"
    nav.sites = None
    with pytest.raises(ValueError,match="地面资源扫描中断"):
        mission["FieldNavigator"].refresh(nav,{"mine"})
    assert nav.working == "water"


def test_refresh_replaces_collected_objects_and_invalidates_tree(mission):
    tree = dict(id=50135, names=["50135_Env_1Tree_x"], xyz=(0, 0, 1), state={"counter52": 3})
    shell = dict(id=42014, names=["42014_Cre_x"], xyz=(1, 0, 0))
    nav = SimpleNamespace(radar_objects=[tree, shell], trees=[], beach=[], sites=[],
                          sample=lambda: (2, 0, 0), working=False, ticket=1)
    mission["FieldNavigator"].refresh(nav)
    assert nav.radar_objects == [dict(tree, state=None)]
    assert not nav.working and nav.ticket is None


def test_resident_reuses_graph_and_shares_limit(mission):
    calls = []

    class Resident(Driver):
        scan_seconds = 0
        origin = (0, 0, 0)
        graph = Graph()

        def load(self, render):
            assert not render
            calls.append("load")

        def refresh(self,kinds=None):
            calls.append("refresh")

    plans = [[dict(kind="face", stand=[x, 0, 0], look_at=[0, 0, 1])] for x in (1, 2, 3)]
    logs = []
    assert mission["serve"](Resident(), plans, logs.append, resident=True, limit=2)
    assert calls == ["load", "refresh", "refresh"]
    assert [log["reused"] for log in logs if "reused" in log] == [False, True]
    assert not any(log.get("completed") for log in logs)



def test_desktop_all_island_mixed_and_stop(mission, monkeypatch):
    class Island(Driver):
        graph = Graph()
        origin = (0, 0, 0)
        trees = [1]

        def refresh(self,kinds=None):
            self.origin = self.sample()

    nav = Island()
    for x in range(1, 88):
        if x % 7 == 0:
            ident = 42014 if x % 2 else 42018
            obj = dict(id=ident, names=[f"{ident}_Cre_test"], xyz=(3*x, 0, 0))
        else:
            obj = dict(id=50135 if x % 2 else 50341, names=["test_1Tree_s"],
                       xyz=(3*x, 0, 0), state=dict(counter52=3, listCount=0))
        nav.radar_objects.append(obj)
    nav.radar_objects.append(nav.radar_objects[0])
    flow = mission["DesktopFlow"](nav)
    handled = []
    def perform(driver, stop):
        handled.append(stop["resource"])
        return Result(True, "verified")
    for kind in ("chop", "pickup"):
        monkeypatch.setitem(mission["ACTIONS"], kind, Action(resolve, perform))
    assert flow.request("survey", None)["total"] == 87
    assert flow.request("begin", "chop")["total"] == 75
    one = flow.request("begin", "pickup")
    assert one["total"] == 12
    flow.request("stop", None)
    with pytest.raises(ValueError):
        flow.request("step", one["ticket"])
    with pytest.raises(ValueError):
        flow.request("begin", "fish,pickup")
    s = flow.request("begin", "pickup,chop")
    def interrupt(*_):
        raise mission["PriorityTarget"]
    with monkeypatch.context() as patch:
        patch.setattr(nav,"approach",interrupt)
        s = flow.request("step",s["ticket"])
        assert s["ticket"] and s["done"] == s["skipped"] == flow.steps == 0
        assert len(s["points"]) == 87 and not handled
    while s["ticket"]:
        s = flow.request("step", s["ticket"])
    assert s["done"] == 87 and not s["points"]
    assert len(set(handled)) == len(handled) == 87



@pytest.mark.parametrize("failure", ["blocked", "permanent", "hit_unconfirmed", "unchanged_tree", "scene"])
def test_desktop_recovery_budget(mission, monkeypatch, failure):
    attempts = []
    class Island(Driver):
        graph = Graph()
        origin = (0, 0, 0)
        trees = [1]

        def refresh(self,kinds=None):
            self.origin = self.sample()

        def approach(self, stop, log):
            super().approach(stop, log)
            attempts.append((stop["xyz"][0], stop["ground"]))
            if failure == "scene":
                raise ValueError("定位中断")
            if stop["xyz"][0] == 3 and (failure == "permanent" or (failure == "blocked" and len(attempts) == 1)):
                raise mission["ApproachBlocked"]("blocked")

    nav = Island()
    nav.radar_objects = [dict(id=50135, names=["test_1Tree_s"], xyz=(x, 0, 0),
                              state=dict(counter52=3, listCount=0)) for x in (3, 6, 9)]
    flow = mission["DesktopFlow"](nav)

    def perform(driver, stop):
        if failure == "unchanged_tree" and len(attempts) == 1:
            return Result(False, failure)
        if stop["xyz"][0] == 3 and failure == "hit_unconfirmed":
            return Result(False, failure)
        return Result(True, "verified")
    monkeypatch.setitem(mission["ACTIONS"], "chop", Action(resolve, perform))
    s = flow.request("begin", "chop")
    if failure == "scene":
        with pytest.raises(ValueError, match="定位中断"):
            flow.request("step", s["ticket"])
        assert not nav.held
        return
    while s["ticket"]:
        s = flow.request("step", s["ticket"])
    assert not nav.held
    assert s["done"] + s["skipped"] == 3
    assert s["done"] == (3 if failure in ("blocked", "unchanged_tree") else 2)
    assert len(attempts) == {"permanent": 5, "blocked": 4, "unchanged_tree": 4, "hit_unconfirmed": 3}[failure]
    if failure in ("blocked", "unchanged_tree"):
        assert attempts[0][1] != attempts[-1][1]
        assert [x for x, _ in attempts] == [3, 6, 9, 3]



def test_food_shortage_parks_only_chopping(mission, monkeypatch):
    class Island(Driver):
        graph = Graph()
        origin = (0, 0, 0)
        trees = [1]

        def refresh(self,kinds=None):
            self.origin = self.sample()

    nav = Island()
    nav.radar_objects = [
        dict(id=50135, names=["test_1Tree_s"], xyz=(3, 0, 0), state=dict(counter52=3, listCount=0)),
        dict(id=42014, names=["42014_Cre_test"], xyz=(9, 0, 0)),
    ]
    calls = []
    def perform(driver, stop):
        calls.append(stop["kind"])
        return Result(False, "no_stamina") if stop["kind"] == "chop" else Result(True, "removed")
    for kind in ("chop", "pickup"):
        monkeypatch.setitem(mission["ACTIONS"], kind, Action(resolve, perform))
    flow = mission["DesktopFlow"](nav)
    s = flow.request("begin", "chop,pickup")
    while s["ticket"]:
        s = flow.request("step", s["ticket"])
    assert calls == ["chop", "pickup"]
    assert s["reason"] == "no_stamina"
    assert s["done"] == 1 and s["skipped"] == 0 and len(s["points"]) == 1



def test_dig_repositions_before_cross_island_detour(mission, monkeypatch):
    class Island(Driver):
        graph = Graph()
        origin = (0, 0, 0)
        trees = []

        def refresh(self,kinds=None):
            self.origin = self.sample()

    nav = Island()
    model = "10202_Scene_199qita_tubao(Clone)"
    nav.radar_objects = [dict(id=10202,names=[model],xyz=(x,0,.3)) for x in (1.5,31.5)]
    calls = []
    def perform(driver,stop):
        calls.append((stop["xyz"][0],stop["ground"],stop["keep_shovel"]))
        return Result(False,"invalid_stance") if len(calls)==1 else Result(True,"dug")
    monkeypatch.setitem(mission["ACTIONS"],"dig",Action(resolve,perform))
    flow = mission["DesktopFlow"](nav)
    s = flow.request("begin","dig")
    while s["ticket"]:
        s = flow.request("step",s["ticket"])
    assert [x for x,_,_ in calls]==[1.5,1.5,31.5]
    assert [keep for _,_,keep in calls]==[True,True,False]
    assert calls[0][1]!=calls[1][1]
    assert s["done"]==2 and not s["skipped"]


def test_resume_nearby_tree_before_cross_island_detour(mission):
    # The blocked west-bank tree and the next measured stance from the full tour.
    choose = mission["retry_candidates"]
    p = (-30.3555, 1.208, 11.511)
    nearby = dict(ground=(-31.79, 1.2, 14.175), defer=60)
    remote = dict(ground=(.59, .6, 19.575))
    assert choose([nearby, remote], p, 58) == [remote]
    assert nearby in choose([nearby, remote], p, 59)
    assert choose([nearby], p, 58) == [nearby]


@pytest.mark.parametrize("ticket", ["water,chop", "pickup,water", "water,chop+food", "pickup,water+food","farm,water","farm,chop+food","pickup,farm"])
def test_desktop_rejects_mixed_watering(mission,ticket):
    nav = Driver()
    flow = mission["DesktopFlow"](nav)
    with pytest.raises(ValueError):
        flow.request("begin",ticket)
    assert not nav.allow_food and not flow.token and not nav.events


def test_desktop_water_tickets_and_food(mission,monkeypatch):
    from maapetit.agent.navigation import water
    nav = Driver()
    nav.camera_yaw = 0
    nav.graph = SimpleNamespace(set_origin=lambda _:None,route=lambda *_:dict(route=[1]))
    # Two separate beds, a wet bridge and an isolated pair.
    nav.flowers = [dict(id=20,xyz=water.world((x,0,0)),state=dict(waterFlag=int(x==1)))
                   for x in (0,1,2,8,9,10,20,21)]
    flow = mission["DesktopFlow"](nav)
    s = flow.request("survey","water")
    assert (s["total"],s["beds"],s["ticket"]) == (5,2,None)
    s = flow.request("begin","water+food")
    assert nav.allow_food
    flow.request("stop",None)
    assert not nav.allow_food
    with pytest.raises(ValueError):
        flow.request("step",s["ticket"])
    s = flow.request("begin","water")
    assert not nav.allow_food
    frame = np.zeros((720,1280,3),dtype=np.uint8)
    tools = flow.watering["WaterTools"]()
    for key,x,y in (("only",486,569),("tab",43,383)):
        icon = tools.icons[key]
        h,w = icon.shape[:2]
        frame[y:y+h,x:x+w] = icon
    def dock(nav,action,ref):
        nav.pos = water.world(action.stand)
        nav.yaw = action.yaw
        nav.action = action
        return nav.pos
    def hold(key,duration):
        assert key == "primary_action"
        for o in nav.flowers:
            if water.cell(o["xyz"]) in nav.action.area():
                o["state"]["waterFlag"] = 1
        return True
    nav.runtime = SimpleNamespace(_foreground_input=lambda:SimpleNamespace(wait=lambda _:None),
                                  capture=lambda:frame,hold_key=hold)
    g = flow.watering["pours"].__globals__
    monkeypatch.setitem(g,"dock",dock)
    monkeypatch.setitem(g,"transfer",lambda *_:None)
    monkeypatch.setitem(g,"refuel",lambda *_:False)
    first = s["ticket"]
    s = flow.request("step",first)
    assert s["done"]==2 and len(s["points"])==3 and s["ticket"]!=first
    with pytest.raises(ValueError):
        flow.request("step",first)
    s = flow.request("step",s["ticket"])
    assert s["done"]==5 and not s["ticket"] and not s["points"]
    assert not flow.request("begin","water+food")["ticket"] and not nav.allow_food
    assert all(o["state"]["waterFlag"]==0 for o in nav.flowers[-2:])


def test_water_stamina_stop(mission):
    from maapetit.agent.navigation import water
    nav = Driver()
    nav.flowers = [dict(id=1,xyz=water.world((x,0,0)),state=dict(waterFlag=0)) for x in range(3)]
    flow = mission["DesktopFlow"](nav)
    s = flow.request("begin","water+food")
    def low():
        raise flow.watering["StaminaLow"]()
    flow.garden.step = low
    s = flow.request("step",s["ticket"])
    assert s["reason"]=="water_stamina" and s["done"]==0 and not s["ticket"] and not nav.allow_food


def test_farm_survey_and_permission_reset(mission):
    from maapetit.agent.navigation import water
    nav = SimpleNamespace(sample=lambda:(0,0,0), flowers=[], crop_seeds={1:7},
                          crops=[dict(id=1,xyz=water.world((0,0,0)),state=dict(seed=7,waterFlag=0,raw60=1))])
    flow = mission["DesktopFlow"](nav)
    s = flow.request("survey","farm")
    assert s["watering"]=="farm" and s["points"][0]["kind"]=="farm" and not s["ticket"]
    assert flow.request("begin","farm+food")["ticket"] and nav.allow_food
    assert not flow.request("begin","water")["ticket"] and not nav.allow_food
    nav.crops[0]["state"]["raw60"] = 0
    assert flow.request("begin","farm")["total"]==0

def test_unreachable_bed_never_uses_tool_or_counts_as_watered(mission):
    from maapetit.agent.navigation import water
    nav = Driver()
    nav.graph = SimpleNamespace(set_origin=lambda _:None,route=lambda *_:dict(route=[]))
    nav.flowers = [dict(id=1,xyz=water.world((x,0,0)),state=dict(waterFlag=0)) for x in range(3)]
    flow = mission["DesktopFlow"](nav)
    s = flow.request("begin","water+food")
    s = flow.request("step",s["ticket"])
    assert (s["done"],s["skipped"],s["total"])==(0,3,3)
    assert not s["ticket"] and not nav.allow_food and s["reason"]=="unreachable"
