"""Ordered stages of independently verifiable field work. No game I/O here."""
from collections.abc import Callable
from dataclasses import dataclass
import math
import time
from typing import Any


type Data = dict[str, Any]


@dataclass(frozen=True)
class Result:
    verified: bool
    reason: str


@dataclass(frozen=True)
class Action:
    # Resolve a specification against the current scene. Each stop supplies
    # xyz (subject) and ground (where to stand), plus action-specific data.
    resolve: Callable[[Any, Data], list[Data]]
    perform: Callable[[Any, Data], Result]


@dataclass
class Stage:
    kind: str
    action: Action
    stops: list[Data]
    limit: int
    optional: bool


def prepare(scene, specs, registry: dict[str, Action]) -> list[Stage]:
    """Validate the entire mission before enabling any input."""
    if not isinstance(specs, list) or not specs:
        raise ValueError("任务清单必须是非空数组")
    stages = []
    for spec in specs:
        if not isinstance(spec, dict) or not isinstance(spec.get("kind"), str):
            raise ValueError("每个阶段都需要 kind")
        kind = spec["kind"]
        if kind not in registry:
            raise ValueError(f"未注册的任务类型 {kind}")
        action = registry[kind]
        optional = spec.get("optional", False)
        limit = spec.get("limit")
        if type(optional) is not bool or ("limit" in spec and (type(limit) is not int or limit < 1)):
            raise ValueError("optional 必须是布尔值，limit 必须是正整数")
        stops = action.resolve(scene, {k: v for k, v in spec.items()
                                       if k not in ("kind", "optional", "limit")})
        for stop in stops:
            for key in ("xyz", "ground"):
                p = stop[key]
                if not isinstance(p, (list, tuple)) or len(p) != 3 or not all(type(x) in (int, float) and math.isfinite(x) for x in p):
                    raise ValueError(f"{kind} 的 {key} 坐标无效")
        stages.append(Stage(kind, action, stops, limit or len(stops), optional))
    return stages


@dataclass
class Budget:
    remaining: int | None = None


def execute_stop(nav, action, stop, log):
    """Run one planned stop for either the desktop scheduler or a CLI stage."""
    _, check, release, _ = nav.controls()
    try:
        check()
        nav.approach(stop, log)
        release()
        check()
        receipts = getattr(nav, "receipts", None)
        if receipts is not None:
            receipts.start_point(stop)
            check()
        result = action.perform(nav, stop)
        if receipts is not None and receipts.current is not None:
            receipts.current["outcome"] = result.reason
        check()
        return result, nav.sample()
    finally:
        release()


def run(stages, nav, order, log, *, live=False, limit=None) -> bool:
    """Only a verified action advances progress. Never replay ambiguous inputs."""
    budget = limit if isinstance(limit, Budget) else Budget(limit)
    if budget.remaining is not None and (type(budget.remaining) is not int or budget.remaining < 1):
        raise ValueError("运行上限必须是正整数")
    for i, stage in enumerate(stages, 1):
        if not stage.optional and not stage.stops:
            log(dict(stage=i, kind=stage.kind, status="no_targets"))
            return False
    pos = nav.sample()
    completed = 0
    consumed = set()
    for index, stage in enumerate(stages, 1):
        def emit(**event):
            log(dict(stage=index, kind=stage.kind, **event))

        pending = [s for s in stage.stops if s.get("resource", s.get("consume")) not in consumed]
        if not pending:
            emit(status="skipped" if stage.optional else "no_targets")
            if stage.optional:
                continue
            return False
        if live and completed:
            nav.controls()[1]()
            pos = nav.sample()
        count = min(stage.limit, len(pending))
        if budget.remaining is not None:
            count = min(count, budget.remaining)
        while count:
            # Long lists can return just a prefix and replan the remainder.
            planning = time.perf_counter()
            batch = order(nav.graph, pos, pending, count)[:count]
            if not batch:
                emit(status="unreachable")
                return False
            emit(tour=[s["xyz"] for s in batch], stands=[s["ground"] for s in batch],
                 planned=len(batch), plan_ms=round((time.perf_counter()-planning)*1000, 2))
            for stop in batch:
                if live:
                    start = time.monotonic()
                    result, pos = execute_stop(nav, stage.action, stop, log)
                    emit(xyz=stop["xyz"], id=stop.get("id"), status=result.reason,
                         verified=result.verified, seconds=round(time.monotonic()-start, 2),
                         pos=pos)
                    if not result.verified:
                        return False
                else:
                    pos = stop["ground"]
                if "consume" in stop:
                    consumed.add(stop["consume"])
                pending.remove(stop)
                count -= 1
                completed += 1
                if budget.remaining is not None:
                    budget.remaining -= 1
                if budget.remaining == 0:
                    log(dict(status="limit", completed=completed if live else 0, planned=completed))
                    return True
    log(dict(status="complete" if live else "preview", completed=completed if live else 0,
             planned=completed))
    return True
