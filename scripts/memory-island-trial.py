"""Run the desktop mixed queue, recording each unique target and each attempt."""
import argparse
import json
import math
from pathlib import Path
import runpy
import time

mission = runpy.run_path(str(Path(__file__).with_name("memory-mission.py")))


def verify_stand(nav, stop):
    # Exercise the real approach and facing controller without tool input.
    nav.working = True
    try:
        nav.sample()
        state = mission["wood"].state_at(nav, stop)
        if not state:
            return mission["Result"](False, "tree_unconfirmed")
        result = mission["wood"].align(nav, stop, avatar=True)
        p = nav.sample()
        nav.report(stance=p, distance=math.dist(p, stop["xyz"]), yaw=nav.yaw, tree=state)
        return result
    finally:
        nav.working = False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--mouse-gain", required=True, type=float)
    parser.add_argument("--resume", action="append", type=Path, default=[])
    parser.add_argument("--kinds", choices=("pickup,chop", "pickup", "chop"), default="pickup,chop")
    parser.add_argument("--allow-food", action="store_true", help="仅在快捷食物配置且连续确认饥饿为零时使用")
    parser.add_argument("--stands-only", action="store_true")
    args = parser.parse_args()
    if args.stands_only:
        if args.kinds != "chop" or args.allow_food:
            parser.error("站位测试只支持无进食的砍树队列")
        wood = mission["wood"]
        mission["ACTIONS"]["chop"] = mission["Action"](wood.resolve, verify_stand)
    def key(resource):
        ident, xyz = resource
        return ident, tuple(round(v, 2) for v in xyz)

    prior = [json.loads(line) for path in args.resume for line in path.read_text(encoding="utf8").splitlines()]
    # A stance-only pass can never retire outstanding work.
    workload = []
    surveying = False
    for r in prior:
        if "manifest" in r:
            surveying = r.get("stands_only", False)
        if "manifest" in r or "start" in r or "outcome" in r or "swing" in r:
            if args.stands_only or not surveying:
                workload.append(r)
    prior = workload
    nav = mission["FieldNavigator"]()
    nav.mouse_gain = args.mouse_gain
    nav.allow_food = args.allow_food
    flow = mission["DesktopFlow"](nav)
    started = time.perf_counter()
    with args.output.open("x", encoding="utf8") as out:
        def log(**row):
            row["elapsed"] = round(time.perf_counter()-started, 3)
            print(json.dumps(row, ensure_ascii=False), file=out, flush=True)
            if "outcome" in row:
                print(flow.done, flow.skipped, row["outcome"], row["elapsed"], flush=True)

        nav.report = log
        try:
            nav.load(render=False)
            # Reconcile interrupted swings only when the current tree still has
            # exactly the last observed append-only record.
            nav.resume_states = {}
            for row in prior:
                if "start" in row:
                    current = key(row["start"])
                if "swing" in row and row.get("tree"):
                    nav.resume_states[current] = row["tree"]
            state = flow.request("begin", args.kinds)
            if prior:
                initial = next(r["manifest"] for r in prior if "manifest" in r)
                wanted = {key(r["key"]) for r in initial if r["kind"] in args.kinds.split(",")}
                # An earlier unconfirmed strike must agree with live counters before resuming.
                previous = {}
                bad_stands = {}
                for r in prior:
                    if "start" in r:
                        previous[key(r["start"])] = r
                    if "outcome" not in r:
                        continue
                    k = key(r["resource"])
                    if r["outcome"] in ("occupied_before_chop", "alignment_timeout", "invalid_stance", "hit_unconfirmed") and k in previous:
                        bad_stands.setdefault(k, []).append(previous[k]["stand"])
                    elif not r.get("deferred"):
                        wanted.discard(k)
                flow.pending = [s for s in flow.pending if key(s["resource"]) in wanted]
                for s in flow.pending:
                    k = key(s["resource"])
                    if k in bad_stands and "stands" in s:
                        others = [p for p in s["stands"] if all(math.dist(p, q) > .7 for q in bad_stands[k])]
                        s["stands"] = others or s["stands"]
                flow.total = len(flow.pending)
                log(not_visible=len(wanted) - flow.total)
            log(stands_only=args.stands_only, manifest=[dict(key=s["resource"],kind=s["kind"]) for s in flow.pending],
                scan=nav.scan_seconds, origin=nav.origin)
            print("queue",flow.total,flush=True)
            while state["ticket"] and flow.pending:
                if args.output.with_suffix(".stop").exists():
                    log(stopped=True)
                    break
                state = flow.request("step", state["ticket"])
            log(end=state["reason"], done=flow.done, skipped=flow.skipped, left=len(flow.pending))
            log(rescan=flow.request("survey", None)["points"])
        except Exception as exc:
            log(interrupted=str(exc), tail=nav.tail)
            raise
        finally:
            flow.reset()
            nav.feed.close()


if __name__ == "__main__":
    main()
