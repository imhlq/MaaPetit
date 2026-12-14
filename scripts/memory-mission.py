"""Run ordered, radar-backed missions. Preview by default."""
import argparse
import json
import math
from pathlib import Path
import runpy
import time
import sys

api = runpy.run_path(str(Path(__file__).with_name("memory-nav.py")))
from tools.island_tour import best_order  # ty: ignore[import-not-found]
from tools.live_radar import BEACH_MATERIALS  # ty: ignore[import-not-found]


from maapetit.agent.navigation.field import align as face
from maapetit.agent.navigation import earth, field as field_actions, wood
from functools import partial
from maapetit.agent.navigation.mission import Action, Budget, Result, execute_stop, prepare, run


def targets(objects, item=30051):
    result = {}
    for o in objects:
        ident = o.get("id")
        if BEACH_MATERIALS.get(ident) != item:
            continue
        if not any(n.startswith(f"{ident}_Cre_") for n in o.get("names",[])):
            continue
        result[tuple(o["xyz"])] = ident
    return result


def beach_stops(graph, objects, item):
    stops = []
    for p,ident in targets(objects, item).items():
        hits = graph._nearest(p,.65)
        if hits and abs(p[1]-hits[0][1][1]) < .32:
            stops.append(dict(id=ident,xyz=p,ground=hits[0][1]))
    return stops


def nearest(graph, start, stops):
    # A path cannot be shorter than its chord, allowing for both mesh snaps.
    options = sorted((math.dist(start, q), i, j, q)
                     for i, s in enumerate(stops)
                     for j, q in enumerate(s.get("stands", [s["ground"]])))
    best = math.inf
    winner = None
    local = graph.local_routes(start) if options and hasattr(graph,"local_routes") else None
    point_budget = 4 if options and options[0][0] < 12 and hasattr(graph, "point_route") else 0
    allowance = local.snap + .021 if local else .48
    for k, (distance, i, _, q) in enumerate(options):
        if distance > best + allowance:
            break
        if local:
            route = local(q,.02)
            # Retain the original walking comparison for the first few stands.
            if k < point_budget and route["jumps"]:
                route = graph.compare_walk(start,q,.02,route)
        elif k < point_budget:
            route = graph.point_route(start,q,.02)
        else:
            if k == point_budget:
                graph.set_origin(start)
            route = graph.route(q,.02)
        if not route["route"]:
            continue
        score = route["distance"] + 2 * route["jumpCount"]
        if getattr(graph, "jump_cost", 0) == FIELD_JUMP_COST:
            score = route["routeCost"]
        if score < best:
            best = score
            winner = stops[i], q
    if winner is None:
        return []
    stop, stop_point = winner
    stop["ground"] = stop_point
    return [stop]


def order(graph, start, stops, limit=None):
    if not stops:
        return []
    if len(stops) == 1 and "stands" not in stops[0] and math.dist(start, stops[0]["ground"]) <= .6:
        return stops
    # For large sets, visit the cheapest reachable target and resample.
    greedy = len(stops) > 10 or limit == 1 or any("stands" in s for s in stops)
    if greedy:
        return nearest(graph, start, stops)
    cost = []
    for source in [start]+[s["ground"] for s in stops]:
        graph.set_origin(source)
        row = []
        for stop in stops:
            route = graph.route(stop["ground"],.02)
            row.append(route["distance"]+2*route["jumpCount"] if route["route"] else None)
        cost.append(row)
    _, indices = best_order(cost, limit)
    return [stops[i] for i in indices]


def present(beach, stop, radius=.12):
    return any(o["id"]==stop["id"] and math.dist(o["xyz"],stop["xyz"])<radius for o in beach)


def eligible(pos,beach,stop):
    return (beach is not None and math.dist(pos,stop["xyz"]) <= .92 and present(beach,stop)
            and all((o["id"] == stop["id"] and math.dist(o["xyz"],stop["xyz"]) < .12)
                    or math.dist(o["xyz"],pos)>1.4 for o in beach))


class ApproachBlocked(ValueError):
    """A local route failed before interaction, with the scene still valid."""


class FieldNavigator(api["Navigator"]):
    def __init__(self):
        super().__init__()
        self.tail = []

    def sample(self):
        pos = super().sample()
        self.tail = (self.tail+[pos])[-8:]
        return pos

    def dock_site(self, action, tool):
        if not hasattr(self,"site_dock"):
            self.site_dock = runpy.run_path(str(Path(__file__).with_name("memory-water.py")),
                                             init_globals={"mission":globals()})["dock"]
        return self.site_dock(self,action,tool)

    def refresh(self, kinds=None):
        self.travel = None
        self.ticket = None
        kinds = STATIC if kinds is None else kinds
        groups = []
        if "pickup" in kinds:
            groups.append("beach")
        if "chop" in kinds:
            groups.append("trees")
        if kinds & earth.KINDS:
            groups.append("sites")
        mode = "resources" if len(groups)==3 else "motion"
        if 0 < len(groups) < 3:
            mode = "resources:"+",".join(groups)
        with field_actions.scanning(self, mode):
            self.origin = self.sample()
        if "pickup" in kinds and self.beach is None:
            raise ValueError("资源刷新失败")
        if kinds & earth.KINDS and self.sites is None:
            raise ValueError("地面资源扫描中断")
        if not kinds & {"pickup","chop"}:
            return
        lookup = wood.tree_lookup(self.trees) if "chop" in kinds else None
        updated = []
        for obj in self.radar_objects:
            if "pickup" in kinds and obj["id"] in BEACH_MATERIALS:
                continue
            if lookup and any("_1Tree_" in n for n in obj["names"]):
                obj = dict(obj, state=lookup(obj))
            updated.append(obj)
        if "pickup" in kinds:
            updated.extend(self.beach)
        self.radar_objects = updated

    def bind(self,runtime):
        self.runtime = runtime

    def controls(self):
        if getattr(self,"inputs",None) is None:
            drive, check, release, toggle, self.turn = api["connect"](
                self.hwnd,self.alive,camera=True,bind=self.bind)
            self.inputs = drive,check,release,toggle
        self.inputs[1]()
        return self.inputs

    def approach(self, stop, log):
        try:
            self._approach(stop, log)
        except ValueError as exc:
            if not str(exc).startswith(("未到达任务站位", "目标楼层", "未到达原目标", "未能持续接近",
                    "多次绕行", "距目标太近", "角色仍在占道", "障碍物附近", "已排除失败跳点",
                    "缺少起跳前", "请点击可到达", "无法确定阻挡方向")):
                raise
            raise ApproachBlocked(str(exc)) from exc

    def _approach(self, stop, log):
        p = self.sample()
        x, _, z = stop["ground"]
        if math.dist(p, stop["ground"]) > .6:
            preview = self.route((x, z),origin=p)
            if math.dist(self.plan["route"][-1], stop["ground"]) > .12:
                raise ValueError("目标楼层不一致")
            log(dict(target=stop["xyz"], length=preview["distance"], jumps=len(preview["jumps"])))
            log(self.go(preview["ticket"]))
            if math.dist(self.sample(), stop["ground"]) > .85:
                raise ValueError("未到达任务站位")


def interact(nav, stop):
    _,check,_,_ = nav.controls()
    for _ in range(5):
        check()
        pos = nav.sample()
        if eligible(pos,nav.beach,stop):
            break
    else:
        return "object_unconfirmed"
    for _ in range(3):
        check()
        frame = nav.runtime.capture()
        hit = nav.detector.detect(frame)
        if hit and hit.label == "拾取":
            break
        nav.runtime._foreground_input().wait(.12)
    else:
        return "prompt_unconfirmed"
    check()
    if not eligible(nav.sample(),nav.beach,stop):
        return "moved"
    check()
    if not nav.runtime.press_key("interact",post_delay=0.):
        return "input_failed"
    started = time.monotonic()
    until = started+3
    missing = 0
    while time.monotonic()<until:
        check()
        p = nav.sample()
        if nav.beach is None or math.dist(p,pos)>.5:
            break
        missing = 0 if present(nav.beach,stop,1.2) else missing+1
        if missing >= 5 and time.monotonic()-started >= 1.:
            return "removed"
    return "pickup_unconfirmed"


def beach(scene, spec):
    if set(spec) != {"item"} or spec["item"] not in (30050, 30051):
        raise ValueError("海滩物品仅支持 30050、30051")
    stops = beach_stops(scene.graph, scene.radar_objects, spec["item"])
    for stop in stops:
        stop["resource"] = (stop["id"], stop["xyz"])
    return stops


def collect(scene, spec):
    stops = beach(scene, spec)
    for stop in stops:
        stop["consume"] = stop["resource"]
    return stops


def pickup(nav, stop):
    field_actions.pickup_detector(nav)
    with field_actions.scanning(nav, "navigate"):
        status = interact(nav, stop)
    return Result(status == "removed", status)


def inspect_beach(nav, stop):
    check = nav.controls()[1]
    with field_actions.scanning(nav, "navigate"):
        for _ in range(3):
            check()
            pos = nav.sample()
            if nav.beach is None or not present(nav.beach, stop) or math.dist(pos, stop["xyz"]) > .92:
                return Result(False, "object_unconfirmed")
    return Result(True, "observed")


def facing_stop(scene, spec):
    if set(spec) != {"stand", "look_at"}:
        raise ValueError("定向需要 stand 和 look_at 三维坐标")
    return [dict(ground=spec["stand"], xyz=spec["look_at"])]


STATIC = {"pickup","chop"} | earth.KINDS
TOOLS = {"chop","dig","mine"}
ACTIONS = {
    **{k:Action(partial(earth.resolve,kind=k),earth.perform) for k in earth.KINDS},
    "chop": Action(wood.resolve, wood.chop),
    "pickup": Action(collect, pickup),
    "inspect": Action(beach, inspect_beach),
    "face": Action(facing_stop, face),
}


def retry_candidates(available, pos, steps):
    """After one intervening stop, reconsider local detours before leaving the area."""
    ready = [s for s in available if int(s.get("defer", 0)) <= steps]
    if not ready:
        return available
    def distance(s):
        return min(math.dist(pos, p) for p in s.get("stands", [s["ground"]]))
    next_gap = min(map(distance, ready))
    return ready + [s for s in available if s.get("defer") == steps + 1
                    and distance(s) + 4 < next_gap / 2]


class PriorityTarget(Exception):
    """Yield a safe travel segment before consuming the pending task."""


# Allow roughly two seconds of walking for takeoff, landing and acceleration.
FIELD_JUMP_COST = 6.


class DesktopFlow:
    """One bounded request per stop. The next step needs a fresh continuation ticket."""
    def __init__(self, nav, net_factory=None):
        self.net_factory = net_factory
        self.net = None
        self.nav = nav
        if not hasattr(nav, "resume_states"):
            nav.resume_states = {}
        self.token = None
        self.pending = []
        self.nav.finished_sites = set()
        self.nav.report = lambda **event: None
        self.garden = None
        self.watering = None

    def reset(self):
        self.travel_graph = None
        if self.net is not None:
            self.net.close()
            self.net = None
        self.nav.allow_food = False
        self.garden = None
        self.token = None
        self.pending = []
        if getattr(self.nav, "inputs", None):
            self.nav.inputs[2]()
            self.nav.inputs = None

    def snapshot(self, reason=None):
        return dict(points=[dict(kind=s["kind"], id=s["id"], pos=api["xz"](s["xyz"]))
                            for s in self.pending], pos=api["xz"](self.pos),
                    total=self.total, done=self.done, skipped=self.skipped,
                    reason=reason, ticket=self.token, missingTrees=self.missing_trees)

    def net_status(self, running, reason=None):
        net = self.net
        assert net is not None
        self.missing_trees = False
        self.pending,self.pos = net.points,net.pos
        self.total,self.done,self.skipped = net.limit,net.done,net.skipped
        if running:
            self.token = api["secrets"].token_hex(16)
        else:
            net.close()
            self.net = None
        return dict(self.snapshot(reason),net=dict(kind=net.kind,last=net.last,meals=net.meals,seconds=net.seconds))

    def water_status(self, running, reason=None):
        garden = self.garden
        assert garden is not None
        self.pending = garden.points()
        self.pos = garden.pos
        self.skipped = len(garden.skipped)
        self.done = self.total-len(self.pending)-self.skipped
        if not self.pending and self.skipped and not reason:
            reason = "unreachable"
        if running and self.pending:
            self.token = api["secrets"].token_hex(16)
        else:
            self.nav.allow_food = False
        return dict(self.snapshot(reason), watering=garden.kind, assisting=garden.assisting,
                    beds=sum(bool(b & garden.left) for b in garden.beds))

    def request(self, action, ticket):
        if action == "stop":
            self.reset()
            return {}
        if action in ("survey", "begin"):
            self.reset()
            if action == "begin" and ticket and ticket.endswith("+food"):
                ticket = ticket.removesuffix("+food")
                selected = set(ticket.split(","))
                if ticket not in ("star","insect","shore","fish","water","farm") and not (selected <= STATIC and selected & TOOLS):
                    raise ValueError("请选择有效的任务")
                self.nav.allow_food = True
            if ticket == "fish":
                from maapetit.agent.navigation.fishing import FishingTask
                self.net = FishingTask(self.nav,ApproachBlocked)
                return self.net_status(self.net.start(action=="begin"))
            if ticket in ("insect","star","shore") and self.net_factory:
                self.net = self.net_factory(self.nav,ticket)
                return self.net_status(self.net.start(action == "begin"))
            if ticket in ("water","farm"):
                if self.watering is None:
                    self.watering = runpy.run_path(str(Path(__file__).with_name("memory-water.py")),
                                                  init_globals={"mission":globals()})
                self.garden = self.watering["DesktopWater"](self.nav,ticket)
                self.missing_trees = False
                self.total = self.garden.total
                self.skipped = 0
                return self.water_status(action == "begin")
            kinds = STATIC if action == "survey" else set((ticket or "").split(","))
            if not kinds or not kinds <= STATIC:
                raise ValueError("请选择有效的任务")
            self.nav.refresh(kinds)
            self.pos = self.nav.origin
            self.missing_trees = "chop" in kinds and not self.nav.trees and any(
                any("_1Tree_" in n for n in o["names"]) for o in self.nav.radar_objects)
            if action == "begin" and "chop" in kinds and self.missing_trees:
                raise ValueError("树木状态未载入，请刷新地图或单独选择采集")
            groups = {}
            if "pickup" in kinds:
                groups["pickup"] = [s for item in sorted(set(BEACH_MATERIALS.values()))
                                    for s in collect(self.nav, {"item": item})]
            if "chop" in kinds:
                groups["chop"] = wood.resolve(self.nav, {"id": "all"})
            for kind in sorted(kinds & earth.KINDS):
                groups[kind] = earth.resolve(self.nav,{},kind=kind)
            unique = {s["resource"]: dict(s, kind=k) for k, group in groups.items() for s in group}
            self.pending = list(unique.values())
            self.total = len(self.pending)
            self.done = self.skipped = self.steps = self.failures = 0
            self.tools_paused = False
            if action == "begin" and self.pending:
                if hasattr(self.nav.graph, "travel_view"):
                    cost = FIELD_JUMP_COST if kinds & {"dig","mine"} else self.nav.graph.jump_cost
                    self.travel_graph = self.nav.graph.travel_view(cost)
                self.token = api["secrets"].token_hex(16)
            return self.snapshot()
        if action != "step" or not self.token or ticket != self.token:
            raise ValueError("任务已失效，请重新开始")
        self.token = None
        if self.net is not None:
            try:
                return self.net_status(*self.net.step())
            except PriorityTarget:
                return self.net_status(True)
        if self.garden is not None:
            assert self.watering is not None
            try:
                self.garden.step()
            except PriorityTarget:
                self.garden.steps = None
                self.garden.pos = self.nav.sample()
            except self.watering["StaminaLow"]:
                self.garden.pos = self.nav.sample()
                return self.water_status(False,"water_stamina")
            return self.water_status(True)
        if self.travel_graph is None:
            return self.field_step()
        graph = self.nav.graph
        try:
            self.nav.graph = self.travel_graph
            return self.field_step()
        finally:
            self.nav.graph = graph

    def field_step(self):
        started = time.perf_counter()
        self.pos = self.nav.sample()
        available = [s for s in self.pending if not self.tools_paused or s["kind"] not in TOOLS]
        if not available:
            return self.snapshot("no_stamina")
        eligible_now = retry_candidates(available, self.pos, self.steps)
        batch = nearest(self.nav.graph, self.pos, eligible_now or available)
        if not batch and eligible_now and len(eligible_now) != len(available):
            batch = nearest(self.nav.graph, self.pos, available)
        if not batch:
            for s in available:
                self.nav.report(outcome="unreachable", resource=s["resource"], kind=s["kind"])
            self.skipped += len(available)
            self.pending = [s for s in self.pending if s not in available]
            return self.snapshot("unreachable")
        self.steps += 1
        stop = batch[0]
        kind = stop["kind"]
        if kind == "dig":
            others = [s for s in available if s is not stop]
            # A hint only. The next step still replans and verifies the actual tool.
            stop["keep_shovel"] = earth.reuse_shovel(stop["ground"], others)
        attempt = stop.get("attempt", 0) + 1
        stop["attempt"] = attempt
        self.nav.report(start=stop["resource"], kind=kind, attempt=attempt,
                        origin=self.pos, stand=stop["ground"], planning=round(time.perf_counter()-started, 3))
        def record(row):
            if "target" in row or "replans" in row:
                self.nav.report(**row)

        blocked = False
        try:
            result, self.pos = execute_stop(self.nav, ACTIONS[kind], stop, record)
            ok, status = result.verified, result.reason
        except PriorityTarget:
            self.steps -= 1
            stop["attempt"] -= 1
            self.pos = self.nav.sample()
            self.token = api["secrets"].token_hex(16)
            return self.snapshot()
        except ApproachBlocked as exc:
            self.nav.controls()[1]()
            self.pos = self.nav.sample()
            ok, status, blocked = False, str(exc), True
        if status == "no_stamina":
            self.tools_paused = True
            self.nav.report(outcome=status, verified=False, deferred=True, kind=kind,
                            resource=stop["resource"], seconds=round(time.perf_counter()-started, 3))
            if any(s["kind"] not in TOOLS for s in self.pending):
                self.token = api["secrets"].token_hex(16)
                return self.snapshot()
            return self.snapshot(status)
        can_reposition = status == "unchanged_tree" and any(
            math.dist(q, stop["ground"]) > .7 for q in stop.get("stands", []))
        repeat = can_reposition or blocked or status in ("alignment_timeout", "invalid_stance", "prompt_unconfirmed", "occupied_before_chop")
        fatal = False
        if ok:
            if kind in earth.KINDS:
                self.nav.finished_sites.add(stop["resource"])
            self.done += 1
            self.failures = 0
        elif repeat and attempt < 3:
            # A shovel can try another adjacent tile before leaving the area.
            delay = 2
            if "stands" in stop:
                alternatives = [q for q in stop["stands"] if math.dist(q, stop["ground"]) > .7]
                if alternatives:
                    stop["stands"] = alternatives
                    if kind == "dig" and status == "invalid_stance":
                        delay = 0
            stop["defer"] = self.steps + delay
        else:
            self.skipped += 1
            if status not in ("object_unconfirmed", "tree_unconfirmed", "occupied_before_chop"):
                self.failures += 1
            fatal = self.failures >= 3 or status in (
                "switch_failed", "missing_tool_template", "tool_unconfirmed", "camera_unavailable",
                "input_failed", "swing_failed", "missing_pickup_template", "food_unconfirmed")
        deferred = not ok and repeat and attempt < 3
        self.nav.report(outcome=status, verified=ok, deferred=deferred, kind=kind,
                        resource=stop["resource"], attempt=attempt, pos=self.pos,
                        seconds=round(time.perf_counter()-started, 3))
        if not deferred:
            self.pending.remove(stop)
        if fatal:
            return self.snapshot(status)
        if self.pending:
            self.token = api["secrets"].token_hex(16)
        return self.snapshot()


def requests(args, default):
    if default is not None:
        yield default
    for path in args.plan:
        yield json.loads(path.read_text(encoding="utf-8-sig"))
    if args.resident:
        for line in sys.stdin:
            if line.strip():
                yield json.loads(line)


def serve(nav, plans, log, *, live=False, limit=None, resident=False):
    started = time.perf_counter()
    nav.load(render=False)
    log(dict(status="ready", scan_ms=round(nav.scan_seconds*1000),
             load_ms=round((time.perf_counter()-started)*1000), origin=nav.origin))
    budget = Budget(limit)
    for index, specs in enumerate(plans, 1):
        start = time.perf_counter()
        if index > 1 or resident:
            if live and getattr(nav, "inputs", None):
                nav.inputs[1]()
            kinds = {s.get("kind") for s in specs if isinstance(s,dict)}
            if "inspect" in kinds:
                kinds.add("pickup")
            nav.refresh(kinds)
        log(dict(mission=index, reused=index > 1, origin=nav.origin,
                 refresh_ms=round((time.perf_counter()-start)*1000, 2)))
        stages = prepare(nav, specs, ACTIONS)
        for i, (spec, stage) in enumerate(zip(specs, stages), 1):
            if stage.kind == "chop":
                trees = [o for o in nav.radar_objects if o["id"] == spec["id"]]
                log(dict(found=len(trees), states=sum(bool(o.get("state")) for o in trees),
                         candidates=len(stage.stops)))
            if stage.kind in ("inspect", "pickup"):
                found = targets(nav.radar_objects, spec["item"])
                resolved = {s["xyz"] for s in stage.stops}
                log(dict(stage=i, found=len(found), unresolved=[p for p in found if p not in resolved]))
        ok = run(stages, nav, order, log, live=live, limit=budget)
        log(dict(mission=index, ok=ok, seconds=round(time.perf_counter()-start, 3)))
        if not ok or budget.remaining == 0:
            return ok
    return True


def main(default=None):
    parser = argparse.ArgumentParser()
    parser.set_defaults(plan=[], resident=False)
    if default is None:
        parser.add_argument("--plan", type=Path, action="append")
        parser.add_argument("--resident", action="store_true", help="从标准输入逐行接收 JSON 任务数组，EOF 退出")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--mouse-gain", type=float)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if default is None and not args.plan and not args.resident:
        parser.error("请指定 --plan 或 --resident")
    if args.live and (args.mouse_gain is None or not .01 <= args.mouse_gain <= .25):
        parser.error("实测需要有效的 --mouse-gain")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit 必须为正整数")
    nav = FieldNavigator()
    nav.mouse_gain = args.mouse_gain
    try:
        with args.output.open("x", encoding="utf8") as out:
            def log(row):
                message = json.dumps(row, ensure_ascii=False)
                print(message, file=out, flush=True)
                print(message, flush=True)
            try:
                nav.report = lambda **data: log(data)
                return serve(nav, requests(args, default), log, live=args.live, limit=args.limit, resident=args.resident)
            except ValueError as exc:
                log(dict(error=str(exc), tail=nav.tail))
                raise
    finally:
        nav.feed.close()


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
