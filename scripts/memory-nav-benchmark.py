"""Offline benchmark. Replay the same start/target pairs on one radar snapshot."""
import argparse
import json
import math
from pathlib import Path
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from maapetit.radar_client import sdk
geometry = sdk().navigation
IslandPaths, compare_routes, detour = geometry.IslandPaths, geometry.compare_routes, geometry.detour


def report(name, values):
    if not values:
        return
    print(name, len(values), "median/P95/mean ms", *(round(n,2) for n in (
        statistics.median(values), sorted(values)[math.ceil(len(values)*.95)-1],
        statistics.mean(values))), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--map", type=Path, default=ROOT/".build/nav-island.json")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--legacy", action="store_true")
    parser.add_argument("--limit", type=int, default=60)
    args = parser.parse_args()
    origin, nav, river = json.loads(args.map.read_text(encoding="utf8"))
    records = [json.loads(line) for f in sorted((ROOT/".build").glob("nav-trial-*.jsonl"))
               for line in f.read_text(encoding="utf8").splitlines()][:args.limit]
    if not records:
        parser.error("No trial records. Check .build/nav-trial-*.jsonl and --limit.")
    t = time.perf_counter()
    if args.legacy:
        w = IslandPaths(nav,origin,jumps=False)
        g = IslandPaths(nav,origin,river=river)
    else:
        g = IslandPaths(nav,origin,river=river,deferred=True)
    top = max(v[1] for face in g.faces for v in face)+1
    print("build ms",round((time.perf_counter()-t)*1000,1),len(g.faces),len(g.points),flush=True)
    results = []
    for rec in records:
        p = rec["start"]
        x,z = rec["target"]
        q = (x,top,z)
        def compute():
            if args.legacy:
                g.set_origin(p)
                w.set_origin(p)
                a = g.route(q,.12,ground=True)
                b = w.route(q,.12,ground=True)
                return compare_routes(a,b) if a["route"] else b
            return g.point_route(p,q,.12,ground=True)
        t = time.perf_counter()
        plan = compute()
        ms = 1000*(time.perf_counter()-t)
        row = dict(ms=ms, distance=plan["distance"], cost=plan["routeCost"],
                   jumps=plan["jumpCount"], path=plan["route"])
        if len(plan["route"]) >= 2 and len(results)%3 == 0:
            a,b = plan["route"][:2]
            d = min(.9,math.dist(a,b))/max(.001,math.dist(a,b))
            zone = tuple(u+d*(v-u) for u,v in zip(a,b))
            t = time.perf_counter()
            alt = detour(g,p,plan["route"][-1],[(zone,.65)])
            row.update(replan=1000*(time.perf_counter()-t), alternate=alt and alt["distance"])
        results.append(row)
    args.output.write_text(json.dumps(results), encoding="utf8")
    for key in ("ms","replan"):
        report(key,[r[key] for r in results if key in r])
    print("reachable", sum(r["distance"] is not None for r in results),
          "detours", sum(r.get("alternate") is not None for r in results))


if __name__ == "__main__":
    main()
