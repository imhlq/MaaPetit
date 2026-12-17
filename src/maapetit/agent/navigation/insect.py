"""Feedback and motion rules for short-range insect tracking."""
from copy import copy
import math
from pathlib import Path

import cv2
import numpy as np


class GainReader:
    """Read the gain banner and first-catch dialogue in bounded screen regions."""

    def __init__(self, folder: Path, names):
        from ..ort_ctypes import create_ort_session
        self.session = create_ort_session((folder / "rec.onnx").read_bytes(), intra_op_threads=2)
        if self.session is None:
            raise ValueError("捕获提示识别模型不可用")
        self.names = set(names)
        self.keys = [""] + (folder / "keys.txt").read_text(encoding="utf8").splitlines() + [" "]

    def line(self, strip):
        session = self.session
        if session is None:
            return None
        width = int(strip.shape[1]*48/strip.shape[0])
        resized = cv2.resize(strip, (width, 48)).astype(np.float32) / 127.5 - 1
        scores = session.run(resized.transpose(2, 0, 1)[None])[0]
        ids = scores.argmax(axis=1)
        text = "".join(self.keys[c] for i, c in enumerate(ids)
                       if c and (not i or c != ids[i-1]) and scores[i,c] >= .65)
        return text

    def read(self, crop):
        text = self.line(crop[69:95, 70:240])
        return text if text in self.names else None

    @staticmethod
    def shore_panel(frame):
        if frame is None or frame.shape[1]!=1280 or not 720<=frame.shape[0]<=800:
            return False
        return all(np.max(np.abs(frame[-167:-70,x:x+20].mean(axis=(0,1))-[208,228,233]))<10
                   for x in (380,880))

    def first_catch(self, frame, *, shore=False):
        if frame.shape[1] != 1280 or not 720 <= frame.shape[0] <= 800:
            return None
        panel = frame[-220:-40,340:940]
        if shore:
            if not self.shore_panel(frame):
                return None
            title = self.line(panel[67:101,120:480]) or ""
            if "抓到了" not in title:
                return None
            line = (self.line(panel[105:139,60:540]) or "").rstrip("。！!")
            return next((name for name in sorted(self.names,key=len,reverse=True)
                         if line.endswith(name)),None)
        if self.line(panel[68:101,244:352]) not in {"网到了！","网到了!"}:
            return None
        sentence = self.line(panel[105:138,60:540]) or ""
        if not sentence.startswith("第一次网到了"):
            return None
        return next((n for n in sorted(self.names,key=len,reverse=True)
                     if sentence.rstrip("。！!").endswith(n)),None)


def feedback(names, expected):
    # Require agreement on two independent frames. A lost track isn't a catch.
    for name in names:
        if name and names.count(name) >= 2:
            return ("caught" if name == expected else "other_insect"), name
    return "unconfirmed", None


def heading_error(goal, camera):
    return math.degrees(math.remainder(goal-camera, math.tau))


def stride(gap, error, walking, facing):
    """Use a wider steering corridor after launch. Brake before close turns."""
    if gap < .28 or (gap < .86 and facing):
        return "wait"
    if abs(error) > (15 if walking and gap > 2 else 7):
        return "turn"
    if gap < 1.8:
        return "trim"
    return "walk"


def choose(tick, models, attempted, now, min_distance=0., *, order=None):
    candidates = []
    for o in tick.get("wildlife") or ():
        if o.get("model") not in models or (o["key"],o["model"]) in attempted:
            continue
        age = (now-o["seen"])/1000
        dist = math.dist(o["xyz"][::2], tick["xyz"][::2])
        if 0 <= age < 50 and dist >= min_distance:
            candidates.append((order.rank(o) if order else (), dist + .16*age, o["key"], o))
    return min(candidates)[-1] if candidates else None


def summarize(events):
    """Count one target per attempt, including interrupted starts. Retries only add swings."""
    starts = {}
    results = {}
    for row in events:
        if "attempt" in row:
            starts[row["attempt"]] = row
        if "index" in row:
            results[row["index"]] = row
    groups = {}
    for index, start in starts.items():
        group = groups.setdefault(start["target"],dict(attempts=0,caught=0,swings=0,
                                                       timed=0,seconds=0.,failures={}))
        group["attempts"] += 1
        result = results.get(index,{})
        group["swings"] += int(result.get("swing",False))+int(result.get("initial",{}).get("swing",False))
        if "seconds" in result:
            group["timed"] += 1
            group["seconds"] = round(group["seconds"]+result["seconds"],2)
        reason = result.get("result","interrupted")
        if reason == "caught":
            group["caught"] += 1
        else:
            errors = group["failures"]
            errors[reason] = errors.get(reason,0)+1
    for g in groups.values():
        g["success_pct"] = round(100*g["caught"]/g["attempts"],1)
        g["mean_seconds"] = round(g["seconds"]/g["timed"],2) if g["timed"] else None
    return groups


def shore_motion(history):
    """Use distinct, recent radar ticks. A gap must not count as time spent hiding."""
    if len(history)<3:
        return "unknown"
    a,b,c = history[-3:]
    dt = [(v["seen"]-u["seen"])/1000 for u,v in ((a,b),(b,c))]
    if not all(.09<t<.45 for t in dt):
        return "unknown"
    dist = [math.dist(u["xyz"][::2],v["xyz"][::2]) for u,v in ((a,b),(b,c))]
    if sum(dist)<.045:
        return "still"
    if all(d/t>1.15 for d,t in zip(dist,dt)) and math.dist(a["xyz"][::2],c["xyz"][::2])>.85*sum(dist):
        return "fast"
    return "moving"


def crab_aim(history, pos, now_ms, *, windup=.38):
    """Predict the moving crab at steering and contact time in the XZ plane.

    Return the pursuit point, contact point and whether the last heading is
    sufficiently stable to strike. A reversal invalidates the old velocity.
    """
    c = history[-1]
    q = c["xyz"]
    age = (now_ms-c["seen"])/1000
    uncertain = q,None,False
    if not 0<=age<=.16 or len(history)<2:
        return uncertain
    b = history[-2]
    dt = (c["seen"]-b["seen"])/1000
    if not .025<=dt<=.32 or (b["key"],b["model"])!=(c["key"],c["model"]):
        return uncertain
    vx,vz = ((q[i]-b["xyz"][i])/dt for i in (0,2))
    speed = math.hypot(vx,vz)
    if speed>4.8:
        return uncertain
    stable = False
    if len(history)>=3:
        a = history[-3]
        prior = (b["seen"]-a["seen"])/1000
        if .025<=prior<=.32 and (a["key"],a["model"])==(c["key"],c["model"]):
            ux,uz = ((b["xyz"][i]-a["xyz"][i])/prior for i in (0,2))
            if speed<.24:
                return q,None,math.hypot(ux,uz)<.45
            # Use the new direction immediately, smoothing only coherent motion.
            if ux*vx+uz*vz >= .80*speed*math.hypot(ux,uz) and math.hypot(ux-vx,uz-vz)<1.35:
                vx,vz = .72*vx+.28*ux,.72*vz+.28*uz
                stable = True
    if speed<.24:
        return uncertain
    def at(t):
        h = min(t+age,1.55/speed)
        return [q[0]+vx*h,q[1],q[2]+vz*h]
    # Recompute time to reach the moving point, including the sample age.
    t = windup
    for _ in range(2):
        t = min(.78,max(windup,(math.dist(pos[::2],at(t)[::2])-.72)/4.2))
    return at(t),at(windup),stable


def closing_point(history, now_ms, windup=.38):
    """Short horizon for tongs contact, independent of path-planning lead."""
    if len(history)<3 or shore_motion(history) not in ("fast","moving"):
        return None
    a,b,c = history[-3:]
    age = (now_ms-c["seen"])/1000
    if not 0<=age<=.35:
        return None
    dt = (c["seen"]-b["seen"])/1000
    vx,vz = ((c["xyz"][i]-b["xyz"][i])/dt for i in (0,2))
    speed = math.hypot(vx,vz)
    if not .65<speed<4.8:
        return None
    # A sidestep after a stationary sample is usable. A reversal is not.
    if sum((b["xyz"][i]-a["xyz"][i])*v for i,v in ((0,vx),(2,vz)))<-.02:
        return None
    x,y,z = c["xyz"]
    horizon = min(windup+age,1.3/speed)
    return [x+vx*horizon,y,z+vz*horizon]


def intercept(history, pos, *, shore=False):
    """Lead only sustained, coherent travel. Stop leading at a reversal or during a burst."""
    latest = history[-1]
    q = latest["xyz"]
    if len(history) < 3:
        return q
    a,b = history[-3:-1]
    dt = (latest["seen"]-b["seen"])/1000
    prior = (b["seen"]-a["seen"])/1000
    if not (.1 < dt < .38 and .1 < prior < .38):
        return q
    v = [(q[i]-b["xyz"][i])/dt for i in (0,2)]
    u = [(b["xyz"][i]-a["xyz"][i])/prior for i in (0,2)]
    speed = math.hypot(*v)
    if not .16 < speed < (3.3 if shore else 1.65) or math.dist(v,u) > (.9 if shore else .6) or sum(x*y for x,y in zip(u,v)) <= 0:
        return q
    horizon = min(.72, max(0., (math.dist(pos[::2],q[::2])-.65)/3.2), (1.05 if shore else .64)/speed)
    return [q[0]+v[0]*horizon,q[1],q[2]+v[1]*horizon]


def station(graph, top, pos, target, *, avoid=(), check=lambda:None, shore=False):
    """Search the reachable part of the catch area, with the last leg facing the insect."""
    x,y,z = target
    angle = math.atan2(pos[0]-x,pos[2]-z)
    # All candidates share one shortest-path tree; leave the global navigator intact.
    if shore:
        route_to = graph.local_routes(pos)
    else:
        query = copy(graph)
        query.set_origin(pos, max_cost=min(17.,math.dist(pos,target)+5.))
        route_to = query.route
    best = None
    tested = set()
    for radius in ((.72,.52,1.02) if shore else (.56,.83)):
        for k in (0,1,-1,2,-2,3,-3,4,-4,5,-5,6):
            check()
            a = angle + math.pi*k/6
            probe = (x+radius*math.sin(a),top,z+radius*math.cos(a))
            hits = graph._nearest(probe,.19,ground=True)
            if not hits:
                continue
            p = hits[0][1]
            gap = math.dist(p[::2],target[::2])
            if not .33 < gap < (1.1 if shore else .95) or not -.35 <= y-p[1] <= (.5 if shore else 1.85):
                continue
            if any(math.dist(p,old)<.45 for old in avoid):
                continue
            key = tuple(round(c,2) for c in p)
            if key in tested or math.dist(pos,p) < (.62 if shore else .45):
                continue
            tested.add(key)
            if best and math.dist(pos,p) >= best[0]:
                continue
            route = route_to(p,.08)
            if not route["route"] or route["distance"] > 16 or len(route["jumps"]) > 2:
                continue
            # Allow a second terrace only on short routes; long flights age the observation.
            if len(route["jumps"]) == 2 and route["distance"] > 7:
                continue
            prev = next((v for v in reversed(route["route"][:-1]) if math.dist(v,p)>.28),pos)
            arrival = math.atan2(p[0]-prev[0],p[2]-prev[2])
            turn = abs(math.remainder(math.atan2(x-p[0],z-p[2])-arrival,math.tau))
            score = route["distance"]+3*len(route["jumps"])+.55*turn+2.5*abs(gap-(.72 if shore else .55))
            if not best or score < best[0]:
                best = score,p,route
    return best


def obstruction(graph,p,angle):
    """Classify why a short forward probe stopped without assuming physical contact."""
    if not graph._nearest(p,.15):
        return "origin_offset"
    end = (p[0]+.435*math.sin(angle),p[1],p[2]+.435*math.cos(angle))
    hits = graph._nearest(end,.16)
    if not hits:
        return "edge_or_height"
    if math.dist(hits[0][1][::2],end[::2]) > .06:
        return "clipped_endpoint"
    return "portal_or_turn"
