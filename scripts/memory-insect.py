"""Bounded island net trials with opt-in quick food."""
import argparse
import json
import math
from pathlib import Path
import runpy
import time

import cv2

if "mission" not in globals():
    mission = runpy.run_path(str(Path(__file__).with_name("memory-mission.py")))
from maapetit.agent.navigation import field as field_actions, insect
api = mission["api"]
ROOT = Path(__file__).resolve().parents[1]


class Net:
    def __init__(self, *, shore=False):
        from maapetit.agent.tongs_vision import BugNetVision, TongsVision
        self.shore = shore
        self.label = "赶海夹" if shore else "捕虫网"
        self.offset = (145,85) if shore else (165,-29)
        prefix = "tongs" if shore else "net"
        self.prompt = (TongsVision if shore else BugNetVision)(ROOT / "resource/image/exploration")
        self.reader = None
        self.expected = None
        self.icons = {}
        for name in ("wheel", "tab"):
            icon = cv2.imread(str(ROOT / f"resource/image/nav/{prefix}_{name}.png"))
            if icon is None or not self.prompt.ready:
                raise ValueError(f"缺少{self.label}模板")
            self.icons[name] = icon

    def match(self, frame, name):
        h, w = frame.shape[:2]
        if w != 1280 or not 720 <= h <= 800:
            return False
        if name == "wheel":
            y = 360 + self.offset[1] + (h-720)//2
            x = 640 + self.offset[0]
            roi = frame[y-60:y+60, x-64:x+64]
        else:
            roi = frame[h-190:h-105, 1170:1270]
        result = cv2.matchTemplate(roi, self.icons[name], cv2.TM_CCOEFF_NORMED)
        return cv2.minMaxLoc(result)[1] >= .86

    def dismiss_first(self, nav, expected=None):
        if not self.reader:
            return None
        check = nav.controls()[1]
        rt = nav.runtime
        name = self.reader.first_catch(rt.capture(),shore=self.shore)
        if not name or (expected and name != expected):
            return None
        rt._foreground_input().wait(.2)
        check()
        if self.reader.first_catch(rt.capture(),shore=self.shore) != name:
            return None
        check()
        rt.press_key("skip",post_delay=.8)
        for i in range(24):
            check()
            frame = rt.capture()
            if self.match(frame,"tab"):
                return name
            if self.shore and i in (3,10) and self.reader.shore_panel(frame):
                rt.press_key("skip",post_delay=.45)
            rt._foreground_input().wait(.14)
        raise ValueError("捕获展示未结束")

    def equip(self, nav):
        nav.controls()[1]()
        if self.match(nav.runtime.capture(), "tab"):
            return
        frame = field_actions.select_tool(nav, lambda f:self.match(f,"wheel"),
                                         lambda f:self.match(f,"tab"), self.offset,.4,attempts=2)
        if frame is None:
            raise ValueError(f"无法确认{self.label}，停止")

    def swing(self, nav, evidence=None, *, seen=None, prompt_frame=None, track=None,
              prompt_hit=None, captured_at=None, timing=None):
        from maapetit.agent.fishing_vision import score_catch_toast_frame
        _, check, release, _ = nav.controls()
        rt = nav.runtime
        release()
        check()
        frame = rt.capture() if prompt_frame is None else prompt_frame
        hit = prompt_hit if prompt_frame is not None and captured_at is not None else self.prompt.detect(frame)
        if not hit or not self.match(frame, "tab") or score_catch_toast_frame(frame):
            return None
        check()
        if seen is not None and not 0 <= time.time_ns()//1000000-seen <= 400:
            return None
        if captured_at is not None and not 0 <= time.perf_counter()-captured_at <= .105:
            return None
        fiddler = track is not None and track["model"].startswith("43095_Cre_")
        if fiddler and not crab_contact_ready(nav,track,time.time_ns()//1000000):
            if timing:
                timing.age("contact_rejected_age",track["seen"])
            return None
        if timing and seen is not None:
            timing.age("strike_age", seen)
        pressed = time.perf_counter()
        if not rt.hold_key("primary_action", .07):
            raise ValueError("捕捉输入失败")
        best = 0.
        samples = []
        names = []
        started = time.monotonic()
        empty = False
        next_read = started
        departed = False
        action_hidden = False
        while time.monotonic()-started < 4.5:
            cycle = time.perf_counter()
            # The focused feed paces reads at 30 Hz. Fit image work inside
            # that interval until the tool recovers or the reward appears.
            fast = fiddler and not best and not empty and cycle-pressed < 1.0
            if not fast:
                rt._foreground_input().wait(.075)
            check()
            frame = rt.capture()
            # Banner is anchored to the vertical centre of the viewport.
            offset = (frame.shape[0]-720)//2
            frame720 = frame[offset:offset+720]
            score = score_catch_toast_frame(frame720)
            crop = frame720[330:480, :360]
            state = nav.food_vision.inspect_resident(frame, hud_clear=True, now=time.monotonic())
            empty |= state.low_stamina_toast
            if evidence:
                samples.append(crop.copy())
            if score > best:
                if timing and not best:
                    timing.record("first_reward",pressed)
                best = score
                if evidence:
                    cv2.imwrite(str(evidence / "gain.png"), crop)
            if score and self.reader:
                name = self.reader.read(crop)
                if name:
                    names.append(name)
            if track is not None and not best and not empty:
                # Follow the same creature during wind-up. Once the tool returns,
                # leave the feedback loop immediately if it is still escaping.
                now = time.monotonic()
                ready = self.match(frame,"tab")
                if timing and not ready and not action_hidden:
                    timing.record("tool_hidden",pressed)
                if timing and ready and action_hidden and "tool_return" not in timing.values:
                    timing.record("tool_return",pressed)
                action_hidden |= not ready
                if fast or now>=next_read or (ready and action_hidden):
                    if fiddler:
                        focused_sample(nav,track["key"])
                    else:
                        nav.target_time = -math.inf
                        nav.sample()
                    next_read = now+(.08 if fiddler else .16)
                    clock = pursuit_clock(nav.latest,(track["key"],track["model"])) if fiddler else time.time_ns()//1000000
                    departed = escaped_track(nav.latest,track,clock)
                    if timing:
                        timing.record("feedback_cycle",cycle)
                    if getattr(nav,"crab_history",None) is not None:
                        for o in nav.latest.get("wildlife") or ():
                            if (o["key"],o["model"])==(track["key"],track["model"]):
                                remember_crab(nav.crab_history,o)
                                break
                if ready and departed and (action_hidden or now-started>=.55):
                    if timing:
                        timing.record("resume_after_input",pressed)
                    return dict(swing=True,prompt=round(hit.icon_score,3),caught=None,
                                result="escaped",feedback_seconds=round(time.monotonic()-started,3))
            if (len(names) >= 2 and time.monotonic()-started > 1.25
                    and not score and self.match(frame, "tab")):
                break
        outcome, caught = insect.feedback(names, self.expected)
        if not self.match(frame,"tab"):
            first = self.dismiss_first(nav,caught)
            if first:
                outcome,caught = insect.feedback([first,first],self.expected)
        if not caught and empty:
            outcome = "no_stamina"
        if evidence and samples and not caught:
            cv2.imwrite(str(evidence / "feedback.jpg"), cv2.vconcat(samples[::max(1,len(samples)//10)]))
        return dict(swing=True, prompt=round(hit.icon_score, 3), gain_score=round(best, 1),
                    caught=caught, result=outcome)


def distance(p, q):
    return math.hypot(p[0]-q[0], p[2]-q[2])


def predict(previous, current):
    q = current["xyz"]
    if not previous or previous["key"] != current["key"] or previous["model"] != current["model"]:
        return q
    dt = (current["seen"]-previous["seen"])/1000
    if not .12 <= dt <= .35 or distance(q, previous["xyz"]) > 1.6*dt:
        return q
    return [q[i]+(q[i]-previous["xyz"][i])*.18/dt if i != 1 else q[i] for i in range(3)]


def targets(tick, models, now_ms):
    return sorted((o for o in tick.get("wildlife") or []
                   if o.get("model") in models and 0 <= now_ms-o["seen"] <= 400
                   and abs(o["xyz"][1]-tick["xyz"][1]) <= 2.2
                   and distance(o["xyz"], tick["xyz"]) <= 10),
                  key=lambda o: distance(tick["xyz"], o["xyz"]))


def escaped_track(tick, original, now):
    """Never chase a replacement or an old position after a swing."""
    if not tick.get("xyz"):
        return False
    return any(o["key"]==original["key"] and o["seen"]>original["seen"] and now-o["seen"]<=220
               and distance(o["xyz"],original["xyz"])>.25
               for o in targets(tick,{original["model"]},now))


def clear_stride(graph, p, angle, seconds, *, shore=False):
    """Check the braking point; shorten the step before rejecting a tight approach."""
    for duration in dict.fromkeys((seconds, min(.16,seconds), min(.075,seconds))):
        length = duration*3.4+.18
        end = [p[0]+length*math.sin(angle),p[1],p[2]+length*math.cos(angle)]
        if shore:
            # Follow the tide flat's slope, but never accept a clipped edge or a disconnected floor.
            rise = min(.4,.46*length)
            hits = graph._nearest((end[0],p[1]+rise,end[2]),.06,ground=True)
            if not hits or abs(hits[0][1][1]-p[1]) > rise:
                continue
        else:
            hits = graph._nearest(end,.16)
        if not hits or distance(hits[0][1],end)>.06:
            continue
        if shore:
            # _direct normally requires a planar chord for route simplification.
            # On short steps permit gentle undulations only through linked walk portals.
            if any(graph._direct(i,a,j,b,height_tolerance=.08)
                   for i,a,_ in graph._nearest(p,.15) for j,b,_ in hits):
                return duration
        elif api["walkable_segment"](graph,p,hits[0][1],[]):
            return duration
    return None


class ResumeTracking(Exception):
    """A fresh visual approach is now shorter than finishing the old ground route."""


def remember_crab(history, sample):
    if history:
        last = history[-1]
        if (sample["key"],sample["model"]) != (last["key"],last["model"]) or sample["seen"]-last["seen"]>320:
            history.clear()
        elif sample["seen"]<=last["seen"]:
            return
    history.append(sample)
    del history[:-3]


class NetNavigator(mission["FieldNavigator"]):
    watch = None
    priority = None
    crab_history = None

    def yield_ground(self,p,now):
        if self.priority and self.priority() and self.graph._nearest(p,.14):
            self.travel.pace.slow(now)
            self.travel = None
            raise mission["PriorityTarget"]

    def sample(self):
        watching_crab = self.watch and self.watch[1][1].startswith("43095_Cre_")
        if watching_crab and distance(self.last_pos,self.watch[2])<9:
            self.target_time = -math.inf
            self.focus_key = self.watch[1][0]
        try:
            p = super().sample()
        finally:
            self.focus_key = None
        if watching_crab and self.crab_history is not None:
            for o in self.latest.get("wildlife") or ():
                if (o["key"],o["model"])==self.watch[1]:
                    remember_crab(self.crab_history,o)
                    break
        if self.watch and self.travel and not self.plan["jumps"] and not self.travel.pace.fast:
            feed, lock, goal = self.watch
            tick = self.latest if isinstance(feed,Radar) else next(feed)
            if tick.get("xyz") and distance(p,tick["xyz"]) < 1.2:
                for obj in targets(tick,{lock[1]},time.time_ns()//1000000):
                    if obj["key"] == lock[0] and can_resume(self.graph,p,goal,obj["xyz"]):
                        raise ResumeTracking
        return p


def can_resume(graph,p,goal,q):
    gap = distance(p,q)
    if gap > 5 or abs(p[1]-q[1]) > 1.65 or not graph._nearest(p,.14):
        return False
    if gap <= 1.05:
        return True
    if distance(q,goal) < 1.05:
        return False
    hits = graph._nearest((q[0],p[1],q[2]),.16)
    return bool(hits and api["walkable_segment"](graph,p,hits[0][1],[]))


def detour(nav, p, goal, visited, check, trace, watch=None, *, shore=False):
    plan = insect.station(nav.graph,nav.top,p,goal,avoid=visited,check=check,shore=shore)
    if not plan:
        trace["status"] = "no_stance"
        return False
    _, point, route = plan
    visited.append(point)
    nav.watch = watch
    trace.update(stand=point,length=route["distance"],jumps=len(route["jumps"]))
    try:
        nav.approach(dict(ground=point,xyz=goal),lambda row:None)
        trace["status"] = "arrived"
        return True
    except ResumeTracking:
        trace["status"] = "intercept"
        return True
    except mission["ApproachBlocked"] as exc:
        trace["status"] = str(exc)[:30]
        return False
    finally:
        nav.watch = None
        nav.travel = None


def uncover(nav, obj):
    """Only interact with the unique pickup covering this live crab, once per approach."""
    if not obj["model"].startswith("43017_Cre_"):
        return None
    detector = field_actions.pickup_detector(nav)
    check = nav.controls()[1]
    with field_actions.scanning(nav,"resources:beach"):
        nav.target_time = -math.inf
        p = nav.sample()
        fresh = next((v for v in targets(nav.latest,{obj["model"]},time.time_ns()//1000000)
                      if v["key"]==obj["key"]),None)
        if fresh is None:
            return None
        match = next((b for b in nav.beach or () if b["id"] in mission["BEACH_MATERIALS"]
                      and math.dist(b["xyz"],fresh["xyz"])<.12),None)
        if not match or not mission["eligible"](p,nav.beach,match):
            return None
        check()
        hit = detector.detect(nav.runtime.capture())
        if not hit or hit.label!="拾取":
            return None
        check()
        if not nav.runtime.press_key("interact",post_delay=0.):
            raise ValueError("赶海拾取输入失败")
        nav.target_time = -math.inf
        return match["id"]


def pursuit_clock(tick,lock):
    now = time.time_ns()//1000000
    # The native reader may round one millisecond ahead. Recheck the clock
    # before treating that frame as a missing animal and braking.
    if any(o.get("seen")==now+1 and (o["key"],o["model"])==lock for o in tick.get("wildlife") or ()):
        time.sleep(.001)
        return time.time_ns()//1000000
    return now


def crab_contact_ready(nav,track,now_ms):
    """Reproject at key-down after braking and verifying the prompt."""
    history = nav.crab_history
    if not history or history[-1] != track or not 0 <= now_ms-track["seen"] <= 105:
        return False
    p = nav.last_pos
    _,contact,stable = insect.crab_aim(history,p,now_ms)
    goal = contact or track["xyz"]
    return stable and distance(p,goal)<=1.34 and field_actions.facing(nav,p,goal,24)


def focused_sample(nav,key):
    nav.target_time = -math.inf
    nav.focus_key = key
    try:
        return nav.sample()
    finally:
        nav.focus_key = None


def pursuit_sample(nav,feed,fast,lock=None):
    if isinstance(feed,Radar):
        # Read the target and avatar from the same request, never a cached
        # target from before the last controller tick.
        pos = focused_sample(nav,lock[0] if lock else None) if fast else nav.sample()
        return nav.latest,pos
    return next(feed,{}),nav.sample()


class PursuitTiming:
    """Per-attempt timings. A radar request includes any wait for its sampling slot."""
    def __init__(self):
        self.values = {}

    def record(self, name, start):
        self.values.setdefault(name, []).append((time.perf_counter()-start)*1000)

    def age(self, name, seen):
        self.values.setdefault(name, []).append(max(0, time.time_ns()/1e6-seen))

    def summary(self):
        result = {}
        for name, samples in self.values.items():
            ordered = sorted(samples)
            result[name] = dict(count=len(samples), p50=round(ordered[(len(samples)-1)//2],3),
                                p95=round(ordered[math.ceil(.95*len(samples))-1],3), maximum=round(ordered[-1],3))
        return result


def observe(nav, feed, tool, models, evidence, min_distance=0., *, lock=None):
    from maapetit.agent.navigation.memory_heading import MouseHeading
    from maapetit.agent.navigation.field import bearing, facing
    from maapetit.agent.navigation.memory_motion import Pace
    drive, check, release, toggle = nav.controls()
    rt = nav.runtime
    metrics = PursuitTiming()
    def turn(dx):
        t = time.perf_counter()
        nav.turn(dx)
        metrics.record("mouse_input",t)
    mouse = MouseHeading(turn, lambda: nav.yaw, nav.mouse_gain, lambda: nav.camera_yaw)
    history = []
    shore = getattr(tool,"shore",False)
    fiddler = bool(shore and lock and lock[1].startswith("43095_Cre_"))
    pace = Pace(toggle) if shore else None
    waiting_since = None
    waited = 0.
    fast_until = 0.
    face_pulses = 0
    cover = None
    reveal_until = 0.
    deferred = 0
    camera_missing = None
    visited = []
    traces = []
    last = nav.sample()
    started = time.monotonic()
    ages = []
    if fiddler:
        history = getattr(tool,"last_crab_samples",[])
        nav.crab_history = history
    moved = 0.
    progress = time.monotonic()
    anchor = last
    runs = turns = trims = 0
    walking = False
    missing = None
    closest = math.inf
    waiting = None
    aligned = None
    last_gap = math.inf

    def finish(reason):
        timing = (dict(samples=len(ages),mean_age_ms=round(sum(ages)/len(ages),1),
                       max_age_ms=max(ages)) if ages else {})
        return dict(result=reason, detours=traces, cover=cover, deferred=deferred, latency_ms=metrics.summary(), **timing,
                    face_pulses=face_pulses, wait_seconds=round(waited,2),
                    sprints=sum(k=="sprint" for k,_ in pace.events) if pace else 0, walked=round(moved,2), runs=runs, turns=turns, trims=trims,
                    closest=round(closest,2) if math.isfinite(closest) else None)

    def brake(*, stopping=False):
        nonlocal walking
        if walking:
            release()
            walking = False
        if pace and not stopping:
            if pace.fast:
                check()
            pace.slow(time.monotonic())

    try:
        while time.monotonic()-started < 18+waited:
            check()
            if getattr(nav,"priority",None) and nav.priority():
                raise mission["PriorityTarget"]
            # Fit image work inside the radar interval. Keep the last position
            # read as close as possible to the steering / strike decision.
            captured_at = time.perf_counter()
            frame = rt.capture()
            metrics.record("capture", captured_at)
            vision = time.perf_counter()
            equipped = tool.match(frame, "tab")
            early = equipped and last_gap < 1.8
            hit = tool.prompt.detect(frame) if early else None
            metrics.record("vision", vision)
            check()
            sampled = time.perf_counter()
            tick,p = pursuit_sample(nav,feed,fiddler,lock)
            metrics.record("radar_slot", sampled)
            deciding = time.perf_counter()
            if "xyz" not in tick:
                raise ValueError("生物雷达已中断")
            step = distance(p,last)
            moved += step
            last = p
            if not walking or distance(p, anchor) >= .16:
                progress, anchor = time.monotonic(), p
            elif time.monotonic()-progress > .85:
                return finish("stuck")
            if moved > 15:
                return finish("pursuit_limit")
            if distance(p,tick["xyz"]) > 1.2:
                brake()
                continue
            now_ms = pursuit_clock(tick,lock) if fiddler else time.time_ns()//1000000
            options = targets(tick, models, now_ms)
            if lock is not None:
                options = [x for x in options if (x["key"], x["model"]) == lock]
            else:
                options = [o for o in options if distance(p, o["xyz"]) >= min_distance]
            if not options:
                brake()
                if lock is None:
                    return finish("no_nearby_target")
                if not getattr(feed, "live", False):
                    return finish("lost")
                missing = missing or time.monotonic()
                if time.monotonic()-missing > 1.4:
                    return finish("lost")
                rt._foreground_input().wait(.06)
                continue
            missing = None
            obj = options[0]
            lock = obj["key"],obj["model"]
            if not fiddler and shore and obj["model"].startswith("43095_Cre_"):
                fiddler = True
                nav.crab_history = history
            if fiddler:
                remember_crab(history,obj)
            elif not history or history[-1]["seen"] != obj["seen"]:
                history = history[-2:]+[obj]
            check()
            if not equipped:
                brake()
                if time.monotonic()<reveal_until:
                    rt._foreground_input().wait(.06)
                    continue
                for _ in range(8):
                    rt._foreground_input().wait(.12)
                    check()
                    if tool.match(rt.capture(),"tab"):
                        break
                else:
                    raise ValueError("捕捉工具状态变化")
                continue
            # A nearby insect can light the same prompt as the locked one.
            actual_gap = distance(p,obj["xyz"])
            last_gap = actual_gap
            closest = min(closest,actual_gap)
            if actual_gap <= 1.4 and not early:
                vision = time.perf_counter()
                hit = tool.prompt.detect(frame)
                metrics.record("late_prompt", vision)
            now_ms = time.time_ns()//1000000
            stable = True
            if fiddler:
                ages.append(now_ms-obj["seen"])
                goal,closing,stable = insect.crab_aim(history,p,now_ms)
            else:
                goal = insect.intercept(history,p,shore=shore) if len(history)>=3 else predict(history[0],obj)
                closing = insect.closing_point(history,now_ms) if shore else None
            if closing and actual_gap<2.4:
                goal = closing
            gap = distance(p,goal)
            prompt = hit if actual_gap<=1.4 else None
            metrics.record("decision", deciding)
            metrics.age("decision_age", obj["seen"])
            agile = shore and (closing is not None or time.monotonic()<fast_until
                               or obj["model"].startswith("43095_Cre_"))
            if prompt and agile and now_ms-obj["seen"]>105:
                if actual_gap<.72 or not facing(nav,p,goal,24):
                    brake()
                nav.target_time = -math.inf
                deferred += 1
                continue
            if prompt and fiddler and not stable:
                # High transverse velocity is still actionable for steering,
                # but never strike on one ambiguous update.
                deferred += 1
                prompt = None
            if prompt and agile and not fiddler and not closing and insect.shore_motion(history)=="unknown":
                brake()
                deferred += 1
                rt._foreground_input().wait(.04)
                continue
            if prompt and agile and ((closing and gap>1.34) or not facing(nav,p,goal,24)):
                # Keep closing the gap or turn into the crossing instead of
                # striking where the target was when the icon appeared.
                deferred += 1
                prompt = None
            if prompt:
                brake()
                result = tool.swing(nav,evidence,seen=obj["seen"],prompt_frame=frame,
                                    track=obj if shore else None,prompt_hit=prompt,
                                    captured_at=captured_at,timing=metrics)
                if result:
                    return {**finish("swing"), "swing_gap":round(actual_gap,2),
                            "closing_gap":round(gap,2) if closing else None, **result}
                continue
            now = time.monotonic()
            if not mouse.sync_camera(now) or mouse.angle is None:
                brake()
                if camera_missing is None:
                    camera_missing = now
                if now-camera_missing>1.2:
                    return finish("camera_unavailable")
                rt._foreground_input().wait(.06)
                continue
            camera_missing = None
            angle = bearing(p,goal)
            error = insect.heading_error(angle,mouse.angle)
            motion = insect.shore_motion(history) if shore else "unknown"
            if motion=="fast" or (fiddler and closing and distance(closing,obj["xyz"])>.48):
                fast_until = now+.45
            if (shore and not cover and obj["model"].startswith("43017_Cre_")
                    and motion=="still" and actual_gap<=.92):
                brake()
                cover = uncover(nav,obj)
                if cover:
                    history.clear()
                    aligned = None
                    reveal_until = now+2.
                    continue
            # Stay on a stable catch point. Keep polling both the track and the
            # visual prompt; do not force an action on a timer.
            if shore and motion=="still" and .32<=actual_gap<=1.02 and not cover:
                brake()
                # A sideways arrival can face away from a rock even after camera alignment.
                if not facing(nav,p,goal,30) and abs(error)>6:
                    if now-mouse.last_turn>=.08:
                        mouse.steer(angle,now,False)
                        turns += 1
                    continue
                if not facing(nav,p,goal,30) and face_pulses<2 and actual_gap>.47:
                    check()
                    if not rt.hold_key("forward",.055):
                        raise ValueError("赶海朝向调整失败")
                    face_pulses += 1
                    rt._foreground_input().wait(.14)
                    continue
                waiting_since = waiting_since or now
                waited = min(12.,waited+now-waiting_since)
                waiting_since = now
                if waited>=12.:
                    return finish("hidden_timeout")
                rt._foreground_input().wait(.045)
                continue
            waiting_since = None
            mode = insect.stride(gap,error,walking,facing(nav,p,goal,22))
            if agile and gap<1.34 and not facing(nav,p,goal,24):
                mode = "turn" if abs(error)>6 else "trim"
            if closing and 1.34<gap<1.8 and abs(error)<8:
                mode = "walk"
            if fiddler and closing and gap>1.07 and abs(error)<(18 if walking else 10):
                mode = "walk"
            if mode != "walk":
                brake()
            if mode == "wait":
                aligned = aligned or now
                if now>=reveal_until and now-aligned > .85:
                    return finish("no_prompt")
                continue
            aligned = None
            turn_interval = .03 if fiddler and mouse.confirmed else .08
            if abs(error) > (3 if gap > 2 else 5) and now-mouse.last_turn >= turn_interval:
                metrics.age("turn_age",obj["seen"])
                mouse.steer(angle,now,False)
                turns += 1
            if mode == "turn":
                continue
            seconds = min(.26,max(.055,(gap-.63)/3.2)) if mode == "trim" else .31
            if closing and mode=="walk" and gap<1.8:
                seconds = .16
            if fiddler and mode=="trim":
                seconds = min(seconds,.075)
            if pace and mode=="walk":
                # Only sprint on a clear, aligned run toward a moving animal.
                open_run = (now<fast_until and gap>2.65 and abs(error)<9 and
                            clear_stride(nav.graph,p,mouse.angle,.70,shore=True)==.70)
                if walking:
                    pace.update(p,now,2.56 if open_run else 0.,sprint_room=2.5)
                if pace.fast and not open_run:
                    pace.slow(now)
                if pace.fast:
                    seconds = .45
            clear = clear_stride(nav.graph,p,mouse.angle,seconds,shore=shore)
            if clear is None:
                brake()
                waiting = waiting or now
                if now-waiting < (.65 if gap < 1.6 else .22):
                    continue
                if shore and traces and distance(obj["xyz"],traces[-1]["target"])>1.1:
                    # A catch area left by the animal is not a failed stand.
                    visited.clear()
                if len(visited)>=2 or len(traces)>=(5 if shore else 2):
                    return finish("pursuit_limit" if shore and len(traces)>=5 else "blocked")
                trace = dict(cause=insect.obstruction(nav.graph,p,mouse.angle),pos=p,
                             target=obj["xyz"],aim=goal,gap=round(gap,2))
                traces.append(trace)
                # Inside handoff range a prompt has already failed. Finish the lateral
                # reposition instead of immediately interrupting it at its origin.
                watch = None if shore and actual_gap<=1.4 else (feed,lock,goal)
                if not detour(nav,p,goal,visited,check,trace,watch,shore=shore):
                    # A lead can lie outside the last walkable strip. Fall back to the observed position.
                    if not (shore and trace["status"]=="no_stance" and distance(goal,obj["xyz"])>.2
                            and detour(nav,p,obj["xyz"],visited,check,trace,watch,shore=True)):
                        return finish(trace["status"] if trace["status"] == "no_stance" else "blocked")
                last = nav.sample()
                moved += distance(p,last)
                trace["landing"] = last
                if not fiddler:
                    history.clear()
                waiting = None
                mouse.last_turn = -math.inf
                continue
            waiting = None
            if clear < seconds:
                brake()
                seconds, mode = clear, "trim"
            if not 0 <= time.time_ns()//1000000-obj["seen"] <= 400:
                brake()
                continue
            check()
            if mode == "walk":
                if not walking:
                    metrics.age("walk_age",obj["seen"])
                    drive(["forward"],None)
                    walking = True
                    runs += 1
            else:
                trims += 1
                if not rt.hold_key("forward",seconds):
                    raise ValueError("行走输入失败")
        return finish("timeout")
    finally:
        if fiddler:
            tool.last_crab_samples = history
            nav.crab_history = None
        brake(stopping=True)


def attempt(nav, feed, tool, models, evidence, min_distance):
    _, check, release, _ = nav.controls()
    try:
        tool.equip(nav)
        check()
        energy = field_actions.energy(nav, inspect_only=True)
        if energy != "ready":
            return dict(result=energy)
        return observe(nav, feed, tool, models, evidence, min_distance)
    finally:
        release()


class Radar:
    """View the latest wildlife sample from the same pipe that drives navigation."""
    live = True

    def __init__(self,nav):
        self.nav = nav

    def __next__(self):
        if time.monotonic()-self.nav.target_time >= .18:
            self.nav.sample()
        return self.nav.latest


def approach(nav, pos, obj, feed):
    q = obj["xyz"]
    bearing = math.atan2(pos[0]-q[0],pos[2]-q[2])
    for r,delta in [(3,0),(2,1),(2,-1),(1,0),(3,math.pi)]:
        x,z = q[0]+r*math.sin(bearing+delta),q[2]+r*math.cos(bearing+delta)
        hits = nav.graph._nearest([x,nav.top,z],.45,ground=True)
        if not hits:
            continue
        point = hits[0][1]
        if abs(point[1]-q[1]) > 2.2 or distance(point,pos) < .4:
            continue
        route = nav.graph.point_route(pos,point,.12)
        if not route["route"]:
            continue
        nav.watch = feed,(obj["key"],obj["model"]),q
        try:
            nav.approach(dict(ground=point,xyz=q),lambda row:None)
            return "arrived"
        except ResumeTracking:
            return "arrived"
        except mission["ApproachBlocked"]:
            return "unreachable"
        finally:
            nav.watch = None
            nav.travel = None
    return "no_route"


def recovery(nav, feed, obj, outcome, *, shore=False, avoid=()):
    """Reacquire only this live track. A cached or vanished target cannot trigger a retry."""
    if shore and isinstance(feed,Radar):
        nav.target_time = -math.inf
    tick = next(feed)
    if not tick.get("xyz"):
        raise ValueError("生物雷达已中断")
    fresh = next((o for o in targets(tick,{obj["model"]},time.time_ns()//1000000)
                  if o["key"] == obj["key"]), None)
    if fresh is None:
        return False
    if outcome == "unconfirmed":
        return not shore or fresh["seen"]>obj["seen"]
    return detour(nav,nav.sample(),fresh["xyz"],list(avoid),nav.controls()[1],{},shore=shore)


def refresh_position(nav, feed, identity):
    """Verify the island and last position before accepting a new reader."""
    check = nav.controls()[1]
    check()
    if api["window"]() != nav.hwnd:
        raise ValueError("游戏窗口已更换")
    nav.feed.close()
    tick = nav.latest if isinstance(feed,Radar) else next(feed)
    nav.feed = api["iter_live"](tracking=True, working=lambda: nav.working or "motion", targets=lambda:nav.target_mode())
    scan = next(nav.feed)
    nav.focus_supported = scan.get("focusSupported", False)
    check()
    if (not identity.get("sceneKey") or not tick.get("xyz")
            or scan["island"].get("sceneKey") != identity["sceneKey"]
            or distance(scan["scene"]["avatarXYZ"], tick["xyz"]) > .8):
        raise ValueError("无法确认是同一地图，停止")
    nav.travel = None
    nav.ticket = None
    nav.target_time = -math.inf
    api["verify_surface"](nav,scan)
    nav.sample()


def camera_ready(nav, check):
    """After a tool change, require two fresh camera readings before picking a target."""
    start = time.monotonic()
    valid = missing = 0
    while time.monotonic() - start < 2:
        check()
        nav.target_time = -math.inf
        nav.sample()
        if nav.camera_yaw is None or not math.isfinite(nav.camera_yaw):
            valid = 0
            missing += 1
        else:
            valid += 1
            if valid == 2:
                break
        nav.runtime._foreground_input().wait(.06)
    return valid == 2, missing, round(time.monotonic() - start, 3)


def tour(nav, feed, tool, names, args, folder, items_by_id, identity, *, only=None):
    _,check,release,_ = nav.controls()
    attempted = set()
    started = time.monotonic()
    reconnects = 0
    meals = 0
    failures = 0
    def log(**row):
        nonlocal meals
        if row.get("food") == "shortcut":
            meals += 1
        row.update(elapsed=round(time.monotonic()-started,2),food_used=meals)
        if folder is None:
            return row
        line = json.dumps(row,ensure_ascii=False)
        with (folder / "events.jsonl").open("a",encoding="utf8") as out:
            print(line,file=out)
        print(line,flush=True)
        return row
    report = getattr(nav, "report", None)
    nav.report = log
    if not tool.match(nav.runtime.capture(),"tab"):
        tool.dismiss_first(nav)
    tool.equip(nav)
    switched = True
    log(start=True)
    while len(attempted) < args.limit:
        i = len(attempted)
        check()
        if time.monotonic()-started > args.seconds or failures >= 5:
            yield attempted,log(stop="net_failures" if failures >= 5 else "net_time")
            break
        if getattr(tool,"restore_after_star",False):
            tool.equip(nav)
            tool.restore_after_star = False
            switched = True
        if not tool.match(nav.runtime.capture(),"tab"):
            if not tool.dismiss_first(nav):
                yield attempted,log(stop="unexpected_screen")
                break
        nav.allow_food = meals < args.food_limit
        energy = field_actions.energy(nav)
        if energy != "ready":
            yield attempted,log(stop=energy)
            break
        if switched and getattr(args,"mixed",False) and isinstance(feed, Radar):
            ready, missing, elapsed = camera_ready(nav, check)
            if report:
                report(camera="ready" if ready else "missing", missing=missing, seconds=elapsed)
            if not ready:
                yield attempted,log(paused=True, result="camera_unavailable")
                continue
            switched = False
        order = getattr(nav, "capture_order", None) if only is None else None
        if order:
            mission["capture_order"].sample(nav)
        tick = next(feed)
        if "xyz" not in tick:
            raise ValueError("生物雷达已中断")
        if only is not None:
            tick = dict(tick,wildlife=[o for o in tick.get("wildlife") or [] if o["key"] == only])
        obj = insect.choose(tick,names,attempted,time.time_ns()//1000000,args.min_distance,order=order)
        if obj is None:
            yield attempted,log(stop="net_empty")
            if getattr(args,"mixed",False):
                continue
            break
        lock = obj["key"],obj["model"]
        attempted.add(lock)
        tool.expected = items_by_id.get(obj.get("linkedId")) or names[obj["model"]]
        segment = time.monotonic()
        evidence = folder / str(i+1) if args.evidence else None
        if evidence:
            evidence.mkdir()
        pos = nav.sample()
        gap = distance(pos,obj["xyz"])
        log(attempt=i+1,target=tool.expected,distance=round(gap,2),track=obj["key"],linked=obj.get("linkedId"))
        try:
            result = {}
            if gap > 7 or abs(pos[1]-obj["xyz"][1]) > 2.2:
                status = approach(nav,pos,obj,feed)
                if status != "arrived":
                    result = dict(result=status)
            if not result:
                result = observe(nav,feed,tool,names,evidence,lock=lock)
            release()
            first = result["result"]
            if first == "camera_unavailable" and getattr(args,"mixed",False):
                # No swing was made. Keep the target eligible and preserve the miss budget.
                if report:
                    report(camera="pursuit_lost")
                attempted.discard(lock)
                switched = True
                yield attempted,log(paused=True, result=first)
                continue
            first_seconds = round(time.monotonic()-segment,2)
            shore = getattr(tool,"shore",False)
            # A confirmed escape has already passed the HUD, stamina and live-track
            # checks in swing(). No second discovery or energy polling before pursuit.
            in_time = time.monotonic()-started < args.seconds
            resume = in_time and shore and first=="escaped"
            if in_time and (first in ("unconfirmed","no_prompt","stuck") or
                            (shore and first in ("blocked","no_stance","unreachable"))):
                avoid = [d["stand"] for d in result.get("detours",[]) if shore and "stand" in d]
                resume = (tool.match(nav.runtime.capture(),"tab")
                          and field_actions.energy(nav,inspect_only=True)=="ready"
                          and recovery(nav,feed,obj,first,shore=shore,avoid=avoid))
            if resume:
                retry_folder = evidence / "retry" if evidence else None
                if retry_folder:
                    retry_folder.mkdir()
                retry = observe(nav,feed,tool,names,retry_folder,lock=lock)
                result = dict(retry, initial=result,first_seconds=first_seconds)
        except mission["PriorityTarget"]:
            release()
            attempted.discard(lock)
            yield attempted,log(paused=True)
            continue
        except ValueError as exc:
            release()
            if "定位中断（scene-unavailable）" not in str(exc) or reconnects:
                log(index=i+1,target=tool.expected,seconds=round(time.monotonic()-segment,2),result="interrupted")
                raise
            reconnects += 1
            lost = log(index=i+1,target=tool.expected,seconds=round(time.monotonic()-segment,2),result="position_lost")
            refresh_position(nav,feed,identity)
            log(position_restored=True)
            yield attempted,lost
            continue
        failures = 0 if result.get("caught") else failures+1
        yield attempted,log(index=i+1,target=tool.expected,seconds=round(time.monotonic()-segment,2),**result)
    log(end=True)


def catalog(kind="insect"):
    tables = api["sdk_api"].client.catalog()["tables"]
    items = {row["id"]:row.get("name") for row in tables["items"]["rows"]}
    return target_catalog(tables,items,kind)


def target_catalog(tables,items,kind):
    if kind not in ("star","insect","shore"):
        raise ValueError("未知捕捉任务")
    names = {}
    all_names = set()
    for r in tables["entities"]["rows"]:
        if not r.get("model") or not items.get(r["id"]):
            continue
        if kind == "shore":
            # Task variants share models with wild crabs. Exclude shell/coral pickups and sand bags.
            model = r["model"].split("/")[-1]
            # 螯龙虾 disappears on approach and needs a separate stealth strategy.
            if (r.get("kind")==26 and 43000<=r["id"]<44000 and r["id"]!=43004
                    and model.startswith(f'{r["id"]}_Cre_')):
                names[model+"(Clone)"] = items[r["id"]]
                all_names.add(items[r["id"]])
            continue
        is_star = r["id"] == 25036 and r.get("kind") == 44
        if is_star or r.get("kind") == 66:
            # Notice incidental catches without adding them to the pursuit list.
            all_names.add(items[r["id"]])
            if is_star != (kind == "star"):
                continue
            model = r["model"].split("/")[-1]+"(Clone)"
            if model not in names or model.startswith(f'{r["id"]}_'):
                names[model] = items[r["id"]]
    if kind == "star" and not names:
        raise ValueError("当前目录缺少飞流星模型，请更新雷达目录")
    return items,names,all_names


class DailyStars:
    limit = 3

    def __init__(self,root):
        import hashlib
        from maapetit.agent.account_state import load_account_state
        uid = str(load_account_state(root).get("current_uid") or "default")
        account = hashlib.sha256(uid.encode()).hexdigest()[:24]
        self.root = root
        self.path = root/"config"/"flying-stars"/(account+".json")
        self.day = ""
        self.caught = self.attempts = 0
        self.refresh()

    def refresh(self,now=None,*,force=False):
        from maapetit.agent.daily.clock import server_day_key
        day = server_day_key(now)
        if self.day == day and not force:
            return False
        state = json.loads(self.path.read_text(encoding="utf8")) if self.path.exists() else {}
        if state.get("day") != day:
            state = {}
        self.day = day
        self.caught = int(state.get("caught",0))
        self.attempts = int(state.get("attempts",0))
        return True

    def record(self,success,now=None):
        from maapetit.agent.account_state import account_state_lock
        from maapetit.agent.file_io import write_json
        with account_state_lock(self.root):
            self.refresh(now,force=True)
            if self.caught >= self.limit:
                return
            self.attempts += 1
            self.caught += int(success)
            write_json(self.path,dict(day=self.day,caught=self.caught,attempts=self.attempts))


def daily_stars(nav):
    if getattr(nav,"daily_stars",None) is None:
        nav.daily_stars = DailyStars(ROOT)
    return nav.daily_stars


class DesktopNet:
    """Keep the live radar between desktop continuation tickets, never between runs."""

    def __init__(self, nav, kind="insect"):
        self.kind = kind
        self.nav = nav
        self.radar = self.steps = None
        self.report = nav.report
        self.done = self.skipped = self.meals = self.seconds = 0
        self.last = ""
        self.items,self.names,self.species = catalog(kind)
        self.map_order = None if kind == "star" else mission["capture_order"].map_order(nav)
        self.counts = None

    def close(self):
        if self.steps is not None:
            self.steps.close()
            self.steps = None
        self.nav.bugs = False
        if self.kind == "star" and not getattr(self.nav,"priority",None):
            self.nav.stars = False
        self.radar = None
        self.nav.report = self.report
        self.nav.allow_food = False
        self.nav.watch = None

    def refresh_points(self, attempted):
        assert self.radar is not None
        if self.map_order:
            mission["capture_order"].sample(self.nav, order=self.map_order)
            tick = self.nav.latest
        else:
            tick = next(self.radar)
        self.update(tick, attempted)

    def update(self, tick, attempted):
        if not tick.get("xyz"):
            raise ValueError("生物雷达已中断，请刷新地图")
        self.pos = tick["xyz"]
        now = time.time_ns()//1000000
        rows = [(i,o) for i,o in enumerate(tick.get("wildlife") or [])
                if o.get("model") in self.names and (o["key"],o["model"]) not in attempted
                and 0 <= now-o["seen"] < 50000]
        self.limit = self.done + self.skipped + len(rows)
        self.rows = [o for _,o in rows]
        self.points = [dict(kind=self.kind, id=i, xyz=o["xyz"]) for i,o in rows]
        if self.map_order:
            self.counts = self.map_order.counts(o for _,o in rows)

    def from_tick(self, tick):
        self.update(tick, self.attempted)

    def start(self, execute, *, tick=None):
        self.attempted = set()
        self.mixed = tick is not None
        self.nav.bugs = self.kind in ("insect","shore")
        if self.kind == "star":
            day = daily_stars(self.nav)
            day.refresh()
            if day.caught >= day.limit:
                self.pos = self.nav.sample()
                self.points,self.limit = [],0
                return False
            self.nav.stars = True
        self.nav.target_time = -math.inf
        self.radar = Radar(self.nav)
        if tick is None:
            self.refresh_points(set())
        else:
            self.from_tick(tick)
        # Mixed runs can receive the first target on a later shared tick.
        # tour() is a generator: no input is sent until this kind is selected.
        if not execute or (not self.limit and not self.mixed):
            return False
        tool = self.tool = Net(shore=self.kind=="shore")
        tool.reader = insect.GainReader(ROOT/"resource/model/ocr",self.species)
        args = self.args = argparse.Namespace(mixed=self.mixed,limit=math.inf,seconds=math.inf,food_limit=math.inf if self.nav.allow_food else 0,
                                  min_distance=0.,evidence=False)
        self.steps = tour(self.nav,self.radar,tool,self.names,args,None,self.items,self.nav.island)
        return True

    def step(self):
        assert self.steps is not None and self.radar is not None
        try:
            attempted,row = next(self.steps)
            self.attempted = attempted
        finally:
            if getattr(self.nav,"inputs",None):
                self.nav.inputs[2]()
        self.meals,self.seconds = row["food_used"],round(row["elapsed"])
        if row.get("paused"):
            if row.get("result") == "camera_unavailable":
                self.pos = self.nav.last_pos
                self.last = "等待相机朝向恢复，已保留目标"
                return True, "camera_unavailable"
            self.refresh_points(attempted)
            return True,None
        if "stop" in row:
            if row["stop"] == "net_empty" and self.kind in ("star","shore"):
                return False,self.kind+"_empty"
            return False,"net_stamina" if row["stop"] == "no_stamina" else row["stop"]
        result = row["result"]
        if self.kind == "star" or row.get("caught") == "飞流星":
            daily_stars(self.nav).record(row.get("caught") == "飞流星")
        if self.kind=="shore" and result=="other_insect" and row.get("caught") in self.species:
            result = "caught"
            row["target"] = row["caught"]
        self.done += int(result == "caught")
        if result == "caught" and self.kind in ("shore", "insect") and getattr(self.nav, "broadcast", None):
            self.nav.broadcast.caught(self.kind, row.get("caught"))
        self.skipped += int(result != "caught")
        labels = {"escaped":"出夹后目标逃离","hidden_timeout":"定点等待后仍无提示","caught":"已捕获","unconfirmed":"捕捉未确认","lost":"丢失","no_prompt":"没有捕捉提示",
                  "blocked":"受阻","no_stance":"无可达站位","no_route":"无路线","timeout":"超时",
                  "camera_unavailable":"未恢复相机朝向，跳过当前目标",
                  "no_stamina":"体力不足","position_lost":"定位中断","stuck":"卡住","pursuit_limit":"超出追踪范围"}
        self.last = row["target"] + " · " + ("捕获了"+row["caught"] if result == "other_insect"
                                         else labels.get(result,"未捕获"))
        if not self.mixed:
            self.refresh_points(attempted)
        if self.kind == "star" and self.nav.daily_stars.caught >= self.nav.daily_stars.limit:
            self.points = []
        return bool(self.points),None


class StarWatch:
    """Subscribe to nearby stars on the navigator's existing live stream."""
    radius = 15

    def __init__(self, nav):
        self.nav = nav
        self.items,self.names,self.species = catalog("star")
        self.daily = daily_stars(nav)
        self.last = ""
        self.ticket = self.lock = self.tool = None
        self.cooldown = {}
        self.busy = False
        self.identity = nav.island
        self.radar = Radar(nav)
        nav.priority = self.ready
        nav.target_time = -math.inf

    def close(self):
        self.nav.priority = None
        self.nav.stars = False

    def candidates(self):
        if self.daily.refresh():
            self.last = ""
            self.cooldown.clear()
        if self.daily.caught >= self.daily.limit:
            self.nav.stars = False
            return self.nav.last_pos,[]
        if not self.nav.stars:
            self.nav.stars = True
            self.nav.target_time = -math.inf
        tick = next(self.radar)
        if not tick.get("xyz") or tick.get("wildlife") is None:
            raise ValueError("飞流星雷达中断，请刷新地图")
        now = time.time_ns()//1000000
        rows = [o for o in tick["wildlife"] if o.get("model") in self.names
                and distance(tick["xyz"],o["xyz"]) <= self.radius
                and 0 <= now-o["seen"] < 900 and self.cooldown.get(o["key"],0) <= now]
        return tick["xyz"],rows

    def ready(self):
        return not self.busy and self.nav.stars and bool(self.candidates()[1])

    def status(self):
        import secrets
        pos,rows = self.candidates()
        self.ticket = self.lock = None
        if rows:
            self.lock = min(rows,key=lambda o:distance(pos,o["xyz"]))["key"]
            self.ticket = secrets.token_hex(16)
        return dict(points=[api["xz"](o["xyz"]) for o in rows],pos=api["xz"](pos),
                    ticket=self.ticket,attempts=self.daily.attempts,caught=self.daily.caught,last=self.last,
                    limit=self.daily.limit,radius=self.radius)

    def catch(self, flow, ticket):
        if not self.ticket or self.ticket != ticket:
            raise ValueError("飞流星任务已失效")
        self.ticket = None
        key = self.lock
        pos,rows = self.candidates()
        if not any(o["key"] == key for o in rows):
            self.last = "目标已离开"
            return self.status()
        nav = self.nav
        if distance(nav.sample(),pos)>1.2:
            raise ValueError("角色定位不一致，请刷新地图")
        report,food = nav.report,nav.allow_food
        self.busy = True
        try:
            nav.travel = None
            nav.allow_food = False
            if flow.watering:
                flow.watering["leave_precision"](nav)
            if flow.garden:
                flow.garden.steps = None
            if not self.tool:
                self.tool = Net()
                self.tool.reader = insect.GainReader(ROOT/"resource/model/ocr",self.species)
            args = argparse.Namespace(limit=1,seconds=90,food_limit=0,min_distance=0.,evidence=False)
            current = getattr(flow,"net",None)
            if getattr(flow,"mixed",None) is not None:
                flow.mixed.invalidate_tool()
            if current is not None and current.kind=="shore":
                current.tool.restore_after_star = True
            # Bind to the advertised track even if another star moves closer.
            steps = tour(nav,self.radar,self.tool,self.names,args,None,self.items,self.identity,only=key)
            try:
                _,row = next(steps)
            finally:
                steps.close()
            if "stop" in row:
                self.last = {"net_empty":"目标已离开","no_stamina":"体力不足"}.get(row["stop"],"未能开始捕获")
            else:
                success = row["result"] == "caught" and row.get("caught") == "飞流星"
                self.daily.record(success)
                self.last = "已捕获飞流星" if success else "本次未确认捕获"
            now = time.time_ns()//1000000
            self.cooldown = {k:t for k,t in self.cooldown.items() if t>now}
            self.cooldown[key] = now+60000
        finally:
            self.busy = False
            nav.report,nav.allow_food = report,food
            nav.travel = None
            if getattr(nav,"inputs",None):
                nav.inputs[2]()
                if not flow.token:
                    nav.inputs = None
        result = self.status()
        result["ticket"] = None
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", required=True)
    parser.add_argument("--evidence", action="store_true")
    parser.add_argument("--min-distance", type=float, default=0.)
    parser.add_argument("--limit",type=int,default=1)
    parser.add_argument("--seconds",type=int,default=300)
    parser.add_argument("--food-limit",type=int,default=0)
    args = parser.parse_args()
    folder = ROOT / ".build" / f"net-tour-{time.time_ns()}"
    folder.mkdir(parents=True)
    print(folder.name,flush=True)
    items,names,all_names = catalog()
    nav = NetNavigator()
    nav.mouse_gain = .0536
    tool = Net()
    tool.reader = insect.GainReader(ROOT/"resource/model/ocr",all_names)
    try:
        nav.load(render=False)
        nav.bugs = True
        _, _, release, _ = nav.controls()
        try:
            for _ in tour(nav,Radar(nav),tool,names,args,folder,items,nav.island):
                pass
        finally:
            release()
    finally:
        nav.feed.close()
        events = folder / "events.jsonl"
        if events.exists():
            stats = insect.summarize(json.loads(l) for l in events.read_text(encoding="utf8").splitlines())
            (folder / "summary.json").write_text(json.dumps(stats,ensure_ascii=False,indent=2),encoding="utf8")


if __name__ == "__main__":
    main()
