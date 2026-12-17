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
        self.flower_variants = {20: False, 21: True}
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
    from maapetit.radar_client import available
    if not available():
        pytest.skip("需要独立安装 PetitRadar")
    return runpy.run_path(str(root / "scripts/memory-mission.py"))


def test_stop_releases_inputs_before_receipt_lookup(mission):
    nav = Driver()
    flow = mission["DesktopFlow"](nav)
    nav.inputs = nav.controls()
    nav.held = True

    def finish(reason):
        assert not nav.held and nav.inputs is None
        raise RuntimeError("inventory unavailable")

    nav.receipts = SimpleNamespace(finish=finish)
    with pytest.raises(RuntimeError, match="inventory unavailable"):
        flow.request("stop", None)
    assert not nav.held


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


def test_mixed_shovel_failure_does_not_cancel_snow(mission, monkeypatch):
    nav = Driver()
    nav.graph = Graph()
    nav.origin = nav.sample()
    nav.refresh = lambda kinds: None
    flow = mission["DesktopFlow"](nav)
    def sites(nav, spec, *, kind):
        q = (1 if kind == "dig" else 8,0,0)
        return [dict(id=1,xyz=q,ground=q,resource=(kind,q))]
    monkeypatch.setattr(mission["earth"], "resolve", sites)
    attempts = []
    def perform(nav, stop):
        attempts.append(stop["kind"])
        return Result(False, "shovel_unconfirmed") if stop["kind"] == "dig" else Result(True, "cleared")
    for k in ("dig", "snow"):
        monkeypatch.setitem(mission["ACTIONS"], k, Action(resolve, perform))
    state = flow.request("begin", "dig,snow")
    while state["ticket"]:
        state = flow.request("step",state["ticket"])
    assert attempts == ["dig"]*3 + ["snow"]
    assert (state["done"], state["skipped"]) == (1,1)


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
    ({"pickup"},"resources:beach,sites"),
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


def test_refresh_recovers_live_partial_trees_and_reserves_drops(mission):
    trees = [dict(id=ident, xyz=xyz, names=["test_1Tree_s"],
                  state=dict(counter48=998, counter52=2, listCount=1, rawEntries=[entry]))
             for ident, xyz, entry in [(50135,(28.5,1.8,3.9),2093), (50135,(28.5,1.8,2.1),2029),
                                       (50295,(25.5,1.8,-5.1),2028)]]
    sites = [dict(model="30104_Item_201Mucai_suimu(Clone)", xyz=(27.9,1.8,3.9)),
             dict(model="30169_Item_204FruitRes_lizi(Clone)", xyz=(25.5,1.8,-4.5))]
    nav = SimpleNamespace(radar_objects=trees,trees=trees,sites=sites,beach=[],graph=Graph(),
                          sample=lambda:(26,1.8,0),working=False)
    mission["FieldNavigator"].refresh(nav, {"pickup","chop"})
    stops = mission["wood"].resolve(nav, {"id":"all"})
    assert [s["resume"]["counter52"] for s in stops] == [2,2,2]
    assert not list(mission["wood"].loose_stops(nav, stops))
    assert len(list(mission["wood"].loose_stops(nav))) == 2
    nav.trees = [trees[0], trees[0]]
    mission["FieldNavigator"].refresh(nav, {"chop"})
    assert not nav.resume_states
    assert not mission["wood"].resolve(nav, {"id":"all"})


def test_three_unconfirmed_trees_do_not_cancel_other_work(mission, monkeypatch):
    nav = Driver()
    nav.graph = Graph()
    nav.origin = nav.sample()
    nav.refresh = lambda kinds: None
    nav.trees = [1]
    flow = mission["DesktopFlow"](nav)
    def targets(xs):
        return [dict(id=x,xyz=(x,0,0),ground=(x,0,0),resource=x) for x in xs]
    monkeypatch.setattr(mission["wood"], "resolve", lambda *_:targets([1,2,3]))
    monkeypatch.setattr(mission["earth"], "resolve", lambda *a,**kw:targets([10]))
    monkeypatch.setitem(mission["ACTIONS"], "chop", Action(resolve,lambda *_:Result(False,"hit_unconfirmed")))
    monkeypatch.setitem(mission["ACTIONS"], "dig", Action(resolve,lambda *_:Result(True,"dug")))
    state = flow.request("begin","chop,dig")
    while state["ticket"]:
        state = flow.request("step",state["ticket"])
    assert (state["done"],state["skipped"],state["reason"]) == (1,3,None)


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
        flow.request("begin", "fish,chop")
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
        calls.append((stop["xyz"][0],stop["ground"]))
        return Result(False,"invalid_stance") if len(calls)==1 else Result(True,"dug")
    monkeypatch.setitem(mission["ACTIONS"],"dig",Action(resolve,perform))
    flow = mission["DesktopFlow"](nav)
    s = flow.request("begin","dig")
    while s["ticket"]:
        s = flow.request("step",s["ticket"])
    assert [x for x,_ in calls]==[1.5,1.5,31.5]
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


def test_unavailable_garden_is_not_an_empty_island(mission):
    nav = Driver()
    nav.island = {"sceneOnly": True, "managedPlants": False}
    nav.flowers = []
    flow = mission["DesktopFlow"](nav)
    with pytest.raises(ValueError, match="植物状态未载入"):
        flow.request("survey","water")
    nav.island.update(managedPlants=True, ownership="visit")
    nav.flower_forms = [{}]
    with pytest.raises(ValueError, match="检测到花株"):
        flow.request("survey","water")


def test_desktop_water_tickets_and_food(mission,monkeypatch):
    from maapetit.agent.navigation import water
    nav = Driver()
    nav.camera_yaw = 0
    nav.graph = SimpleNamespace(set_origin=lambda _:None,route=lambda *_:dict(route=[1]))
    # Two separate beds, a wet bridge and an isolated pair.
    nav.flowers = [dict(id=21 if x in (0,1) else 20,xyz=water.world((x,0,0)),state=dict(waterFlag=int(x==1)))
                   for x in (0,1,2,8,9,10,20,21)]
    flow = mission["DesktopFlow"](nav)
    s = flow.request("survey","water")
    assert (s["total"],s["beds"],s["ticket"]) == (5,2,None)
    assert s["bedCounts"] == dict(ordinary=1, mutant=1, unknown=0)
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


@pytest.mark.parametrize("outcome,presses,dug,filled", [
    ("success", 2, 1, 1), ("fill_unconfirmed", 2, 1, 0), ("uproot_unconfirmed", 1, 0, 0),
    ("turned", 2, 1, 1), ("moved_away", 1, 1, 0), ("wrong_heading", 2, 1, 1),
    ("old_pit", 0, 0, 0), ("changed", 0, 0, 0),
])
def test_uproot_flow(mission, monkeypatch, tmp_path, outcome, presses, dug, filled):
    from maapetit.agent.navigation import uproot, water
    import csv

    nav = Driver()
    nav.island = {"sceneOnly": False}
    nav.flower_names = {21: "测试花苞"}
    nav.graph = SimpleNamespace(_nearest=lambda p, _: [(0, p)], set_origin=lambda _: None,
                                route=lambda p, _: dict(route=[p], distance=1, jumpCount=0))
    def flower(x, ident):
        return dict(id=ident, xyz=water.world((x, 0, 0)), state=dict(waterFlag=1, budFlag=1))
    # First bed has a hybrid bud. Second bed is majority hybrid. Last pair is isolated.
    nav.flowers = [flower(x, i) for x, i in zip((0,1,2,5,6,7,10,11),(20,21,20,21,21,20,21,20))]
    nav.soil_pits = True
    q = nav.flowers[1]["xyz"]
    hole = dict(model=uproot.PIT, xyz=q)
    nav.sites = [hole] if outcome == "old_pit" else []
    nav.shovel = SimpleNamespace(equip=lambda _: True, active=lambda _: True)
    nav.dock_site = lambda action, _: setattr(nav, "yaw", action.yaw)
    keys = []
    def press(key, duration):
        keys.append(key)
        if len(keys) == 1 and outcome != "uproot_unconfirmed":
            nav.flowers.pop(1)
            nav.sites.append(hole)
            if outcome == "turned":
                nav.pos = (nav.pos[0], nav.pos[1], nav.pos[2]-.07144)
                nav.yaw = 83.2
            if outcome == "moved_away":
                nav.pos = (nav.pos[0]+.6, nav.pos[1], nav.pos[2])
            if outcome == "wrong_heading":
                nav.yaw = 180
        elif len(keys) == 2 and outcome in ("success", "turned", "wrong_heading"):
            assert nav.yaw == (83.2 if outcome == "turned" else 90)
            nav.sites.clear()
            nav.yaw = 35
        return True
    nav.runtime = SimpleNamespace(capture=lambda: None, hold_key=press, press_key=lambda *a, **k: True,
                                  _foreground_input=lambda: SimpleNamespace(wait=lambda _: None))
    monkeypatch.setattr(uproot, "app_root", lambda: tmp_path)
    monkeypatch.setattr(uproot.field, "energy", lambda _: "ready")
    monkeypatch.setattr(uproot, "time", SimpleNamespace(monotonic=iter(range(100)).__next__))
    flow = mission["DesktopFlow"](nav)
    assert flow.request("survey", "uproot")["total"] == 1
    s = flow.request("begin", "uproot")
    if outcome == "changed":
        nav.flowers[1]["id"] = 20
    s = flow.request("step", s["ticket"])
    assert keys == ["primary_action"] * presses
    assert s["done"] == filled and sum(s["uprooted"].values()) == dug and not s["ticket"]
    if outcome.endswith("unconfirmed"):
        assert s["reason"] == outcome
    if outcome == "moved_away":
        assert s["reason"] == "fill_unconfirmed"
    if presses:
        with (tmp_path/"logs/flower-uproot.csv").open(encoding="utf-8-sig") as stream:
            events = [r["事件"] for r in csv.DictReader(stream)]
        assert events.count("已铲起") == dug and events.count("已填平") == filled
    nav.island["sceneOnly"] = True
    with pytest.raises(ValueError, match="本星"):
        flow.request("begin", "uproot")


@pytest.mark.parametrize("mode", ["harvest", "harvest-before", "harvest-after", "wrong-bud"])
def test_global_harvest_orders_and_rechecks_buds(mission, monkeypatch, mode):
    from maapetit.agent.navigation import harvest, water

    nav = Driver()
    nav.island = {"sceneOnly":False}
    nav.flower_plants = {20,21}
    nav.flower_buds = {20:30,21:31}
    nav.bud_models = {"ordinary":30,"hybrid":31}
    nav.flower_variants.update({30:False,31:True})
    nav.flower_names = {21:"变异株",31:"变异花苞"}
    nav.graph = SimpleNamespace(_nearest=lambda p, _: [(0,p)],set_origin=lambda _:None,
                                route=lambda p,_:dict(route=[p],distance=1,jumpCount=0))
    nav.detector = SimpleNamespace(detect=lambda _:SimpleNamespace(label="拾取"))
    # Two beds, an isolated hybrid and a wild pair. Only x=1 may be dug.
    nav.flowers = [dict(id=i,xyz=water.world((x,0,0)),state=dict(waterFlag=0,budFlag=0))
                   for x,i in [(0,20),(1,21),(2,20),(6,21),(7,21),(8,20),(12,21),(16,20),(17,21)]]
    nav.flower_forms = []
    events = []
    def hold(key, duration):
        assert key == "interact"
        window = harvest.area(harvest.locate(nav.pos))
        for o in nav.flowers.copy():
            c = water.cell(o["xyz"])
            if c not in window:
                continue
            events.append(("pick",c[0]))
            nav.flowers.remove(o)
            hybrid = o["id"] == 21 and not (mode=="wrong-bud" and c[0]==1)
            nav.flower_forms.append(dict(xyz=o["xyz"],model="hybrid" if hybrid else "ordinary"))
        return True
    nav.runtime = SimpleNamespace(capture=lambda:None,hold_key=hold,
                                  _foreground_input=lambda:SimpleNamespace(wait=lambda _:None))
    def dig(nav, stop):
        assert water.cell(stop["xyz"]) == (1,0,0)
        events.append(("dig",stop["id"]))
        nav.flowers = [o for o in nav.flowers if o["xyz"]!=stop["xyz"]]
        stop["dug"] = True
        return Result(True,"filled")
    monkeypatch.setitem(mission["ACTIONS"],"uproot",Action(resolve,dig))
    flow = mission["DesktopFlow"](nav)
    key = "harvest-after" if mode=="wrong-bud" else mode
    preview = flow.request("survey",key)
    assert len(preview["points"])==6 and not preview["ticket"] and not events
    s = flow.request("begin",key)
    for _ in range(10):
        if not s["ticket"]:
            break
        s = flow.request("step",s["ticket"])
    assert not s["ticket"] and not s["reason"]
    assert s["harvest"]["picked"] == (5 if mode=="harvest-before" else 6)
    assert {c for action,c in events if action=="pick"}.isdisjoint({12,16,17})
    assert s["harvest"]["filled"] == int(mode in ("harvest-before","harvest-after"))
    assert s["skipped"] == int(mode=="wrong-bud")
    if mode=="harvest-before":
        assert events[0]==("dig",21) and ("pick",1) not in events
    elif mode=="harvest-after":
        assert events[-1]==("dig",31) and ("pick",1) in events
    else:
        assert all(action=="pick" for action,_ in events)


@pytest.mark.parametrize("reuse", [False, True])
def test_chop_retries_and_final_map_recheck_count_once(mission, monkeypatch, reuse):
    class Island(Driver):
        graph = Graph()
        trees = [1]
        wood_drops = True
        def refresh(self,kinds=None):
            self.origin = self.sample()

    nav = Island()
    nav.radar_objects = [dict(id=50135,names=["test_1Tree_s"],xyz=(3,0,0),
                              state=dict(counter52=3,listCount=0))]
    nav.sites = [dict(model="30169_Item_204FruitRes_lizi(Clone)", xyz=(3,0,1))]
    calls = []
    def perform(driver, stop):
        calls.append((stop.get("cleanup_only",False),stop.get("final_sweep",False)))
        if len(calls) == 1:
            stop.update(cleanup_only=True,pickup_pressed=True)
            return Result(False,"pickup_unconfirmed")
        if stop.get("final_sweep"):
            nav.sites.clear()
        elif reuse:
            stop["verified_drops"] = list(nav.sites)
            # Motion samples clear nav.sites. A redundant scan here would
            # also lose the residual seen in the actual post-pickup reply.
            nav.sites.clear()
        return Result(True,"wood_cleared")

    monkeypatch.setitem(mission["ACTIONS"],"chop",Action(resolve,perform))
    flow = mission["DesktopFlow"](nav)
    s = flow.request("begin","chop")
    for _ in range(3):
        assert s["ticket"] and s["done"] == 0
        s = flow.request("step",s["ticket"])
    assert calls == [(False,False),(True,False),(True,True)]
    assert not s["ticket"] and s["total"] == s["done"] == 1 and s["skipped"] == 0


@pytest.mark.parametrize("mode", ["foreground", "background", "minimized", "denied", "closed", "cancel"])
def test_navigation_focuses_bound_window_once(mission, monkeypatch, mode):
    focus = mission["api"]["focus_game"]
    calls = []
    def activate(hwnd):
        calls.append(("focus",hwnd))
        return True  # Windows may report success before the window actually changes.
    def restore(handle, command):
        calls.append(("restore",handle.value,command))

    adapter = SimpleNamespace(hwnd=42,window_alive=lambda:mode!="closed",
        foreground=lambda:mode=="foreground" or (mode!="denied" and ("focus",42) in calls),
        minimized=lambda:mode=="minimized" and not calls,_activate_window=activate)
    user = SimpleNamespace(ShowWindow=restore,GetAsyncKeyState=lambda _:mode=="cancel")
    clock = iter([0., .1, 1.6])
    monkeypatch.setitem(focus.__globals__,"time",SimpleNamespace(monotonic=lambda:next(clock),sleep=lambda _:None))
    if mode in ("closed","cancel","denied"):
        with pytest.raises(ValueError,match={"closed":"窗口已变化","cancel":"已取消","denied":"未能自动切换"}[mode]):
            focus(adapter,42,lambda:True,user)
    else:
        focus(adapter,42,lambda:True,user)
    expected = [("restore",42,9)] if mode=="minimized" else []
    if mode in ("background","minimized","denied"):
        expected.append(("focus",42))
    assert calls == expected


@pytest.mark.parametrize("scenario", ["empty","late","missing","retry","persist","tail"])
def test_drop_frames_use_only_existing_motion_ticks(mission, monkeypatch, scenario):
    class Island(Driver):
        graph = Graph()
        trees = [1]
        drop_supported = True
        def refresh(self,kinds=None):
            self.origin = self.sample()

    nav = Island()
    nav.radar_objects = [dict(id=50135,names=["test_1Tree_s"],xyz=(x,0,0),
                              state=dict(counter52=3,listCount=0)) for x in
                         ([3,8] if scenario=="late" else [3])]
    item = dict(model="30169_Item_204FruitRes_lizi(Clone)",xyz=(3,0,1))
    calls = []
    def perform(driver, stop):
        calls.append((stop["xyz"][0], bool(stop.get("cleanup_only"))))
        n = len(calls)
        stop.update(cleanup_only=True,pickup_pressed=True,check_after=100*n)
        stale = scenario=="missing" or scenario in ("late","tail") and n==1
        residual = scenario=="persist" or (scenario=="retry" and n==1)
        driver.drop_snapshot = dict(stamp=100*n+int(not stale),sites=[item] if residual else [])
        return Result(True,"pickup_pending")

    def tail(after):
        assert scenario == "tail" and after==100
        return dict(stamp=101,sites=[item])
    if scenario != "missing":
        nav.final_drops = tail
    def forbid(*args, **kw):
        pytest.fail("post-pickup scan")
    monkeypatch.setattr(mission["wood"],"scan_drops",forbid)
    monkeypatch.setitem(mission["ACTIONS"],"chop",Action(resolve,perform))
    flow = mission["DesktopFlow"](nav)
    s = flow.request("begin","chop")
    s = flow.request("step",s["ticket"])
    if scenario=="late":
        assert s["done"] == 0 and s["ticket"]
        nav.drop_observer(dict(stamp=100,sites=[]))
        assert flow.done == 0
        for _ in range(2):
            nav.drop_observer(dict(stamp=110,sites=[item]))
        assert len(flow.pending)==2
    while s["ticket"]:
        assert len(calls)<4
        s = flow.request("step",s["ticket"])
    if scenario=="missing":
        assert s["reason"]=="drop_snapshot_missing" and s["done"]==0
    if scenario=="late":
        assert calls == [(3,False),(8,False),(3,True)]
    if scenario in ("retry","tail"):
        assert calls == [(3,False),(3,True)]
    if scenario=="persist":
        assert len(calls)==3
    assert s["skipped"] == int(scenario in ("persist","missing"))
    assert s["done"]+s["skipped"]==s["total"]
    assert not nav.drop_observer and not flow.drop_checks


@pytest.mark.parametrize("cancel", [False,True])
def test_task_receipt_reconciles_actual_bag_and_saves_once(mission, monkeypatch, tmp_path, cancel):
    import json
    class Island(Driver):
        graph = Graph()
        trees = [1]
        item_names = {30104:"碎木",30169:"李子",30058:"矿石",50135:"杉树",39000:"石矿",90:"食物"}
        def refresh(self,kinds=None):
            self.origin = self.sample()
        def task_inventory(self):
            return next(readings)

    nav = Island()
    monkeypatch.setitem(mission["api"],"ROOT",tmp_path)
    nav.radar_objects = [
        dict(id=50135,names=["test_1Tree_s"],xyz=(3,0,0),state=dict(counter52=3,listCount=0)),
        dict(id=39000,names=["39000_Env_6Ore_shikuang"],xyz=(10,0,0))]
    base = {30104:1,90:1,800:55}
    fruit = {30104:3,30169:2,800:55}
    mining = {**fruit,30058:3}
    after = {**(fruit if cancel else mining),30104:4}
    readings = iter([base,base,fruit]+([] if cancel else [mining])+[after])
    for kind in ("chop","mine"):
        monkeypatch.setitem(mission["ACTIONS"],kind,Action(resolve,lambda *_:Result(True,"collected")))
    flow = mission["DesktopFlow"](nav)
    s = flow.request("begin","mine,chop")
    s = flow.request("step",s["ticket"])
    assert s["ticket"] and s["loot"] is None
    if not cancel:
        s = flow.request("step",s["ticket"])
        assert not s["ticket"] and s["loot"]["verified"]
    receipt = flow.request("stop",None)["loot"]
    assert receipt["reason"] == ("stopped" if cancel else "completed")
    assert receipt["points"][0]["kind"]=="chop"
    assert receipt["points"][0]["changes"] == {30104:2,30169:2,90:-1}
    if not cancel:
        assert receipt["points"][1]["kind"]=="mine"
        assert receipt["points"][1]["changes"] == {30058:3}
    totals = {x["id"]:x for x in receipt["totals"]}
    assert totals[30104]["recorded"] == 2 and totals[30104]["count"] == 3
    assert totals[90]["after"] == 0 and totals[90]["count"] == -1
    assert 800 not in totals
    saved = json.loads((tmp_path/receipt["file"]).read_text(encoding="utf8"))
    assert saved["totals"] == receipt["totals"]
    assert len(list(tmp_path.rglob("*.json")))==1


def test_loot_missing_checkpoints_never_invent_zero_inventory(tmp_path):
    from maapetit.agent.navigation.loot import Receipts
    stop = dict(id=1,kind="mine",xyz=(0,0,0))
    for final in (None, {5:12}):
        reads = iter([{5:10},None,{5:11},final])
        book = Receipts(lambda:next(reads),{},tmp_path)
        book.start_point(stop)
        receipt = book.finish("stopped")
        assert receipt["unverified"] == 1 and receipt["points"][0]["changes"] is None
        assert receipt["verified"] == bool(final)
        if final:
            assert receipt["totals"][0]["count"]==2
        else:
            assert receipt["totals"]==[]
        assert book.finish("duplicate") is receipt


@pytest.mark.parametrize("reason", [None, "fish_idle", "fish_tool", "fish_failures", "unreachable"])
def test_mixed_capture_and_pickup_share_one_ticket_without_caps(mission, monkeypatch, reason):
    class Island(Driver):
        graph = Graph()
        last_pos = origin = (0,0,0)
        latest = {"xyz": origin, "wildlife": []}
        def refresh(self, kinds):
            assert kinds == {"pickup"}

    nav = Island()
    calls, closed = [], []
    flow = mission["DesktopFlow"](nav)
    env = type(flow).request.__globals__
    def collect(scene, spec):
        return [dict(id=1,resource=(1,(8,0,0)),xyz=(8,0,0),ground=(8,0,0))]
    monkeypatch.setitem(env,"collect",collect)
    def perform(driver, stop):
        calls.append(("pickup",driver.allow_food))
        return Result(True,"removed")
    monkeypatch.setitem(mission["ACTIONS"],"pickup",Action(resolve,perform))

    class Part:
        def __init__(self, kind):
            self.kind = kind
            self.args = SimpleNamespace()
            self.tool = SimpleNamespace()
            self.limit = 1
            self.done = self.skipped = self.meals = 0
            self.last = kind
        def start(self,execute,*,tick):
            self.from_tick(tick)
        def from_tick(self,tick):
            self.pos = tick["xyz"]
            self.rows = [dict(xyz=({"fish":1,"shore":2,"insect":3}[self.kind],0,0))]
            self.points = [dict(self.rows[0],id=1,kind=self.kind)]
        def step(self):
            assert nav.fish == (self.kind=="fish")
            assert nav.bugs == (self.kind!="fish")
            calls.append((self.kind,nav.allow_food))
            if reason=="unreachable" and self.kind=="fish" and len(calls)==1:
                return False,reason
            self.meals += int(nav.allow_food)
            self.done += 1
            if reason=="unreachable":
                return False,None
            return False,reason if self.kind=="fish" else None
        def close(self):
            closed.append(self.kind)
    monkeypatch.setattr(flow,"capture_task",Part)
    keys = "pickup,shore,insect,fish"
    survey = flow.request("survey",keys)
    assert survey["total"]==4 and not survey["ticket"] and not calls
    assert sorted(closed)==["fish","insect","shore"]
    closed.clear()
    s = flow.request("begin",keys+"+both+food")
    first = s["ticket"]
    flow.mixed.started -= 3600
    while s["ticket"]:
        assert len(calls)<4+int(reason=="unreachable")
        s = flow.request("step",s["ticket"])
        with pytest.raises(ValueError):
            flow.request("step",first)
    if reason=="fish_idle":
        assert s["reason"]=="fish_idle" and calls==[("fish",True)]
    elif reason=="unreachable":
        assert calls[:3]==[("fish",True),("shore",True),("fish",True)]
        assert s["done"]==4 and s["mixed"]["meals"]==3
    else:
        assert calls == [("fish",True),("shore",True),("insect",True),("pickup",True)]
        assert s["done"]==4 and s["mixed"]["meals"]==3
    flow.request("stop",None)
    assert sorted(closed)==["fish","insect","shore"]
    assert not nav.allow_food and not nav.fish and not nav.bugs


@pytest.mark.parametrize("recovers", [False, True])
def test_mixed_camera_pause_yields_to_fishing_and_rechecks_tool(mission, monkeypatch, recovers):
    nav = Driver()
    nav.origin = nav.last_pos = nav.pos
    nav.latest = dict(xyz=nav.pos, wildlife=[], cameraYaw=None)
    flow = mission["DesktopFlow"](nav)
    calls = []

    class Part:
        def __init__(self, kind):
            self.kind = kind
            self.tool = SimpleNamespace()
            self.limit = 1
            self.done = self.skipped = self.meals = 0
            self.last = ""
        def start(self, execute, *, tick):
            self.from_tick(tick)
        def from_tick(self, tick):
            self.pos = tick["xyz"]
            self.rows = self.points = [dict(kind=self.kind,id=1,xyz=(1 if self.kind=="shore" else 5,0,0))]
        def step(self):
            calls.append(self.kind)
            if len(calls)==1:
                return True, "camera_unavailable"
            if self.kind=="fish":
                nav.latest["cameraYaw"] = 0. if recovers else None
            else:
                assert self.tool.restore_after_star
            self.done += 1
            return False, None
        def close(self):
            pass

    monkeypatch.setattr(flow,"capture_task",Part)
    s = flow.request("begin","shore,fish")
    s = flow.request("step",s["ticket"])
    assert not s["skipped"] and s["mixed"]["results"][0]["remaining"]==1
    assert s["mixed"]["results"][0]["reason"]=="camera_unavailable"
    s = flow.request("step",s["ticket"])
    assert calls==["shore","fish"]
    if recovers:
        s = flow.request("step",s["ticket"])
        assert calls[-1]=="shore" and s["done"]==2
    else:
        assert s["reason"]=="camera_unavailable" and s["done"]==1
    assert not s["ticket"] and not s["skipped"]


def test_mixed_empty_category_rejoins_on_next_shared_tick(monkeypatch):
    from maapetit.agent.navigation import mixed
    nav = SimpleNamespace(allow_food=False,report=lambda **kw:None)
    flow = SimpleNamespace(nav=nav,pos=(0,0,0),pending=[])
    class Part:
        def __init__(self, kind):
            self.kind = kind
        def start(self,execute,*,tick):
            self.from_tick(tick)
        def from_tick(self,tick):
            self.rows = self.points = tick["wildlife"].get(self.kind, [])
    run = mixed.MixedRun(flow,["fish","shore"],Part)
    seen = []
    def sample(nav, **kwargs):
        seen.append((nav.bugs,nav.fish))
        return flow.pos
    monkeypatch.setattr(mixed.capture_order,"sample",sample)
    nav.latest = dict(wildlife={"fish":[dict(xyz=(3,0,0))]})
    run.refresh(initial=True,execute=True)
    assert run.choose()=="fish"
    nav.latest = dict(wildlife={"shore":[dict(xyz=(2,0,0))]})
    run.refresh()
    assert run.choose()=="shore"
    nav.latest = dict(wildlife={})
    run.refresh()
    assert run.choose() is None and seen==[(True,True)]*3


def test_mixed_selects_by_priority_then_distance_and_rotates():
    from maapetit.agent.navigation.mixed import MixedRun
    nav = SimpleNamespace(allow_food=False,report=lambda **kw:None)
    flow = SimpleNamespace(nav=nav,pos=(0,0,0),pending=[])
    tasks = {"fish":SimpleNamespace(rows=[dict(xyz=(1,0,0),rank=(0,0))]),
             "insect":SimpleNamespace(rows=[dict(xyz=(6,0,0),rank=(-1,0))])}
    run = MixedRun(flow,list(tasks),tasks.get)
    run.order = SimpleNamespace(rank=lambda row:row["rank"])
    assert run.choose()=="insect"
    run.turns["insect"]=3
    assert run.choose()=="fish"
    run.turns.clear()
    run.order=None
    assert run.choose()=="fish"
