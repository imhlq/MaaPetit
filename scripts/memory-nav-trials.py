"""Opt-in continuous foreground navigation trials. F8 cancels the whole series."""
import argparse
import ctypes
import json
import math
from pathlib import Path
import random
import runpy
import statistics
import time

api = runpy.run_path(str(Path(__file__).with_name("memory-nav.py")))
geometry = api["geometry"]
compare_routes, mix, clip_span, cells = geometry.compare_routes, geometry.mix, geometry.clip_span, geometry.cells


def labels(mesh, plan):
    path = plan["route"]
    jumps = [j["index"] for j in plan["jumps"]]
    tags = []
    if any(sum(map(math.dist, path[i+1:j], path[i+2:j+1])) <= 5
           for i, j in zip(jumps, jumps[1:])):
        tags.append("chain")
    if any(any(clip_span(path[i], path[i+1], rect)
               for cell in cells(path[i], path[i+1]) for rect in mesh.water.get(cell, ()))
           for i in jumps):
        tags.append("river")
    if plan["distance"] > 1.12*math.dist(path[0], path[-1]) or len(jumps) > 1:
        tags.append("complex")
    for i,(a,b) in enumerate(zip(path, path[1:])):
        length = math.hypot(b[0]-a[0], b[2]-a[2])
        if i in jumps or length < .5:
            continue
        dx, dz = (b[2]-a[2])/length, (a[0]-b[0])/length
        for j in range(math.ceil(length)):
            x,y,z = mix(a,b,(j+.5)/math.ceil(length))
            if all(not mesh._nearest((x+s*dx,y,z+s*dz),.08) for s in (-1.,1.)):
                tags.append("narrow")
                return tags
    return tags


class Trial(api["Navigator"]):
    def __init__(self):
        super().__init__()
        self.trace = []
        self.check = None
        self.tail = []
        self.samples = []

    def controls(self):
        drive, check, release, toggle = super().controls()
        self.check = check
        def move(keys, gap):
            if not gap and not self.trace and self.travel and not self.travel.replans:
                if len(self.probes) < 6:
                    self.probes.append((keys, self.point))
            if gap and self.travel and self.travel.flight:
                self.travel.flight.probe = self.probe_angle
            if gap:
                self.trace.append(["jump", self.point, round(gap,2)])
            drive(keys, gap)
        return move, check, release, toggle

    def sample(self):
        self.point = super().sample()
        if self.travel and self.travel.mouse:
            self.samples.append((round(time.monotonic(),4),self.point,self.yaw,
                                 len(self.travel.mouse.commands),len(self.trace),self.camera_yaw))
        self.tail = (self.tail + [list(map(lambda x: round(x,3),self.point))])[-12:]
        return self.point

    def guard(self):
        if self.check:
            self.check()
        if ctypes.windll.user32.GetAsyncKeyState(0x77):
            raise KeyboardInterrupt

    def pick(self, rng, kind, visited):
        p = self.sample()
        g, w = self.graph, self.graph.walking_view()
        g.set_origin(p)
        w.set_origin(p)
        if not g.start:
            raise ValueError("当前角色不在可行走网格")
        fallback = None
        for i in range(350):
            if i%10 == 0:
                self.guard()
            x = rng.uniform(self.xmin,self.xmax)
            z = rng.uniform(self.zmin,self.zmax)
            if any(math.dist((x,z), q)<4 for q in visited):
                continue
            target = x,self.top,z
            a = g.route(target,.025,ground=True)
            if not a["route"] or not 10 <= a["distance"] <= 60:
                continue
            plan = compare_routes(a,w.route(target,.025,ground=True))
            tags = labels(g, plan)
            if kind in tags or kind == "random":
                return (x,z)
            if fallback is None:
                fallback = x,z
        if not fallback:
            raise ValueError("未找到可达目标")
        return fallback

    def series(self, args, out):
        m = self.load()
        x,y,width,height = m["bounds"]
        self.xmin,self.xmax,self.zmin,self.zmax = x,x+width,-y-height,-y
        rng = random.Random(args.seed)
        targets = []
        for i in range(args.count):
            self.guard()
            kind = args.kinds[i%len(args.kinds)]
            if kind.startswith("retry-"):
                seed, number = kind.split("-")[1:]
                source = api["ROOT"]/".build"/f"nav-trial-{int(seed)}.jsonl"
                target = json.loads(source.read_text(encoding="utf-8").splitlines()[int(number)-1])["target"]
            else:
                target = self.pick(rng, kind, targets)
            targets.append(target)
            start = time.monotonic()
            try:
                preview = self.route(target)
            except ValueError as exc:
                if not kind.startswith("retry-") or "可到达的地面" not in str(exc):
                    raise
                print("SKIP", i+1, kind, self.point, str(exc), flush=True)
                continue
            p = self.plan["route"]
            row = dict(seed=args.seed, trial=i+1, requested=kind, target=target, start=self.point,
                       goal=p[-1], tags=labels(self.graph,self.plan), length=preview["distance"],
                       links=[p[j:j+2] for j in preview["jumps"]])
            self.trace = []
            self.probes = []
            self.samples = []
            self.tail = []
            self.guard()
            run = time.monotonic()
            print("BEGIN",i+1,row["tags"],row["length"],len(preview["jumps"]),flush=True)
            try:
                result = self.go(preview["ticket"])
                row["ok"] = result["gap"] <= .32 and abs(self.point[1]-p[-1][1]) <= .32
            except ValueError as exc:
                row.update(ok=False,error=str(exc))
                if "刷新地图" in str(exc) or not any(msg in str(exc) for msg in ("起跳","目标","落点","障碍","绕行","高度","方向")):
                    raise
            finally:
                if not row.get("ok"):
                    row["tail"] = self.tail
                    row["probes"] = self.probes
                row.update(seconds=round(time.monotonic()-run,3),planSeconds=round(run-start,3),
                           end=self.point, gap=round(api["horizontal"](self.point,p[-1]),3),
                           jumps=self.trace, replans=self.travel.replans if self.travel else [])
                row.update(skipped=self.travel.skipped if self.travel else 0, actors=self.travel.actors if self.travel else [], blockedJumps=list(self.crossings.blocked),
                           knownJumps=len(self.crossings.passed))
                if self.travel and self.travel.mouse:
                    row.update(samples=self.samples, flights=self.travel.flight.events,
                               direct=self.travel.mouse.direct, gain=self.mouse_gain, turns=self.travel.mouse.commands,
                               errors=self.travel.mouse.errors)
                print(json.dumps(row,ensure_ascii=False),file=out,flush=True)
                print("END",i+1,row.get("ok"),row["seconds"],row["gap"],row["replans"],
                      row.get("error",""),flush=True)
            self.guard()
            time.sleep(.25)


def summarize(path):
    rows = [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines()]
    for label in ("total", "random", "replay", "complex", "narrow", "river", "chain", "stuck"):
        def matches(r):
            if label in ("random", "replay"):
                return r["requested"].startswith("retry-") == (label=="replay")
            if label=="stuck":
                return any(reason=="stuck" for reason,_ in r["replans"])
            return label=="total" or label in r["tags"]
        group = [r for r in rows if matches(r)]
        if group:
            good = [r["seconds"] for r in group if r.get("ok")]
            print(label, f"{len(good)}/{len(group)} ({len(good)/len(group):.1%})",
                  f"total {sum(r['seconds'] for r in group):.2f}s",
                  f"success median {statistics.median(good):.2f}s" if good else "")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", required=True, action="store_true")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--count", type=int, choices=range(1,51), required=True)
    parser.add_argument("--kinds", nargs="+", default=["narrow","river","chain","complex","random"])
    parser.add_argument("--mouse-gain", type=float, help="实测水平转镜角度/输入单位")
    parser.add_argument("--air-probe", choices=(-3,0,3),type=int,default=0)
    args = parser.parse_args()
    n = Trial()
    n.mouse_gain = args.mouse_gain
    n.probe_angle = args.air_probe
    path = api["ROOT"]/".build"/f"nav-trial-{args.seed}.jsonl"
    path.parent.mkdir(exist_ok=True)
    try:
        with path.open("x",encoding="utf-8") as out:
            n.series(args,out)
    finally:
        n.feed.close()
    summarize(path)


if __name__ == "__main__":
    main()
