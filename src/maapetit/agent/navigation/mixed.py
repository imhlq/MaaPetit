"""One navigation session for mobile targets and ground pickups."""
from collections import Counter
import math
import secrets
import time

from . import capture_order

CAPTURES = {"fish", "shore", "insect"}
LOCAL_END = {"fish_empty", "net_empty", "shore_empty", "fish_failures", "net_failures",
             "unreachable", "drop_snapshot_missing", "fish_tool"}


class MixedRun:
    def __init__(self, flow, kinds, factory):
        self.flow = flow
        self.nav = flow.nav
        self.kinds = kinds
        self.food = self.nav.allow_food
        self.report = self.nav.report
        self.order = capture_order.map_order(self.nav)
        self.tasks = {k: factory(k) for k in kinds if k in CAPTURES}
        for task in self.tasks.values():
            task.map_order = self.order
            task.mixed = True
        self.finished = {}
        self.camera_paused = False
        self.last = self.active = ""
        self.started = time.monotonic()
        self.turns = Counter()
        self.tool = None
        self.closed = False

    def invalidate_tool(self):
        self.tool = None

    def close(self):
        if self.closed:
            return
        self.closed = True
        for task in self.tasks.values():
            task.close()
        self.nav.report = self.report
        self.nav.bugs = self.nav.fish = self.nav.allow_food = False
        self.nav.drop_observer = None
        self.nav.target_time = -math.inf

    def refresh(self, *, initial=False, execute=False):
        live = self.tasks.keys() - self.finished.keys()
        nav = self.nav
        if not live:
            return
        nav.bugs = bool(live & {"shore", "insect"})
        nav.fish = "fish" in live
        nav.target_time = -math.inf
        self.flow.pos = capture_order.sample(nav, fish=nav.fish, order=self.order)
        tick = nav.latest
        if tick.get("wildlife") is None:
            raise ValueError("生物雷达已中断，请刷新地图")
        if self.camera_paused or self.active == "fish":
            yaw = tick.get("cameraYaw")
            valid = yaw is not None and math.isfinite(yaw)
            self.report(camera="shared_ready" if valid else "shared_missing")
            if valid:
                self.camera_paused = False
        for kind, task in self.tasks.items():
            if kind not in live:
                continue
            if initial:
                task.start(execute, tick=tick)
            else:
                task.from_tick(tick)
            # An empty sample only removes candidates from this round of
            # choose(). Keep the category subscribed while other work exists.
        nav.bugs = nav.fish = False
        nav.target_time = -math.inf

    def start(self, execute):
        self.refresh(initial=True, execute=execute)
        return self.status(execute)

    def choose(self):
        pos = self.flow.pos
        def score(kind, xyz, rank=(0,0)):
            # Group nearby work with the current tool, but give every selected
            # category a turn before spending another batch on the same one.
            switch = 0 if kind == "pickup" or self.tool in (None, kind) else 3
            return self.turns[kind] // 3, rank, math.dist(pos, xyz) + switch, kind
        choices = [score("pickup", p["ground"]) for p in self.flow.pending]
        for kind, task in self.tasks.items():
            if kind in self.finished or (self.camera_paused and kind != "fish"):
                continue
            for row in task.rows:
                rank = self.order.rank(row) if self.order else (0,0)
                choices.append(score(kind, row["xyz"], rank))
        return min(choices)[-1] if choices else None

    @property
    def meals(self):
        return sum(t.meals for t in self.tasks.values())

    def step(self):
        kind = self.choose()
        if not kind:
            return self.status(False)
        self.active = kind
        self.report(selected=kind, previous=self.tool)
        nav = self.nav
        nav.allow_food = self.food
        nav.target_time = -math.inf
        if kind == "pickup":
            result = self.flow.field_step()
            reason = result["reason"]
            self.last = "采集"
            if not self.flow.pending:
                self.finished[kind] = reason
        else:
            task = self.tasks[kind]
            nav.bugs, nav.fish = kind != "fish", kind == "fish"
            if kind != "fish":
                # A paused generator may have equipped a tool without completing a turn.
                if self.tool != kind and hasattr(task, "mixed_report"):
                    task.tool.restore_after_star = True
                nav.report = getattr(task, "mixed_report", self.report)
            self.tool = kind
            try:
                more, reason = task.step()
            finally:
                task.mixed_report = nav.report
                nav.report = self.report
                nav.bugs = nav.fish = False
                nav.target_time = -math.inf
            self.flow.pos = task.pos
            self.last = task.last
            if reason == "camera_unavailable":
                # Yield to other work. Only a later shared sample can re-enable pursuit.
                self.camera_paused = True
                self.invalidate_tool()
                return self.status(True)
            if kind == "fish" and reason == "unreachable" and (
                    self.flow.pending or any(t.rows for k,t in self.tasks.items()
                                             if k != kind and k not in self.finished)):
                # Moving shadows can enter casting range during the next pursuit.
                task.rows, task.points = [], []
                self.last = "暂无可达钓位，先执行其他任务"
                return self.status(True)
            if reason in ("net_empty","shore_empty","fish_empty"):
                # Selection and the live pursuit feed can disagree. Let another
                # category run before sampling again, or finish if none remain.
                task.rows, task.points = [], []
                self.last = "当前目标已离开，重新选点"
                return self.status(True)
            if not more:
                self.finished[kind] = reason
                if reason == "fish_tool":
                    self.invalidate_tool()
                    self.last = "未确认鱼竿，已结束钓鱼"
        self.turns[kind] += 1
        if reason and reason not in LOCAL_END:
            return self.status(False, reason)
        if self.tasks.keys() - self.finished.keys():
            self.refresh()
        return self.status(True)

    def status(self, running, reason=None):
        flow = self.flow
        if self.camera_paused and not reason and not self.choose():
            running, reason = False, "camera_unavailable"
        live = [t for k,t in self.tasks.items() if k not in self.finished]
        points = [p for t in live for p in t.points]
        results = []
        for k in self.kinds:
            part = self.tasks.get(k, flow)
            remaining = len(flow.pending) if k == "pickup" else len(part.points)
            paused = self.camera_paused and k in ("shore", "insect")
            results.append(dict(kind=k, done=part.done, skipped=part.skipped,
                                remaining=0 if k in self.finished else remaining,
                                reason=self.finished.get(k, "camera_unavailable" if paused else None)))
        flow.token = secrets.token_hex(16) if running and (points or flow.pending) else None
        result = flow.snapshot(reason)
        result["points"].extend(dict(kind=p["kind"],id=p["id"],pos=p["xyz"][::2]) for p in points)
        result.update(total=flow.total + sum(t.limit for t in self.tasks.values()),
                      done=flow.done + sum(t.done for t in self.tasks.values()),
                      skipped=flow.skipped + sum(t.skipped for t in self.tasks.values()),
                      captureCounts=self.order.counts(r for t in live for r in t.rows) if self.order else None,
                      priorityWarning=getattr(self.order, "warning", ""),
                      mixed=dict(active=self.active, results=results, last=self.last,
                                 seconds=round(time.monotonic()-self.started), meals=self.meals))
        if not flow.token:
            self.close()
        return result
