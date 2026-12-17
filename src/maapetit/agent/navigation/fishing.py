"""Radar-guided shore approaches, with visual confirmation before each cast."""
import math
import time

from . import capture_order, field


def gap(a,b):
    return math.hypot(a[0]-b[0],a[2]-b[2])


def shadows(tick,now,excluded):
    if tick.get("wildlife") is None:
        raise ValueError("鱼影雷达中断，请刷新地图")
    return [o for o in tick["wildlife"] if o.get("model","").startswith("Cre_3fish_")
            and o["model"].endswith("shadow(Clone)") and o["key"] not in excluded
            and 0 <= now-o["seen"] < (900 if gap(tick["xyz"],o["xyz"])<8 else 50000)]


# Leave room for a short approach error and shadow movement before visual lock.
CAST_LIMIT = 3.5
BANK_LIMIT = CAST_LIMIT - .25


def tidal(graph, fish):
    # Sea shadows and the lowest river both occur at -0.47. Only allow
    # low walk faces outside the measured river footprint and its seams.
    x,y,z = fish
    water = getattr(graph,"water",None)
    return bool(water) and abs(y+.47)<.04 and not any(
        (u,v) in water for u in range(math.floor(x)-1,math.floor(x)+2)
        for v in range(math.floor(z)-1,math.floor(z)+2))


def stands(graph, fish, origin):
    """Intersect nearby convex walk faces with the cast annulus in XZ."""
    x, y, z = fish
    low = -.14 if tidal(graph,fish) else .18
    cells = {i for u in range(math.floor(x-BANK_LIMIT), math.floor(x+BANK_LIMIT)+1)
             for v in range(math.floor(z-BANK_LIMIT), math.floor(z+BANK_LIMIT)+1)
             for i in graph.bins.get((u,v), ())}
    candidates = {}
    for i in sorted(cells):
        face = graph.faces[i]
        if max(p[1] for p in face) <= y+low or min(p[1] for p in face) >= y+.84:
            continue
        for a,b in zip(face, face[1:]+face[:1]):
            dx,dz = b[0]-a[0], b[2]-a[2]
            t = max(0., min(1., ((x-a[0])*dx+(z-a[2])*dz)/(dx*dx+dz*dz or 1)))
            edge = (a[0]+t*dx, a[1]+t*(b[1]-a[1]), a[2]+t*dz)
            d = gap(edge,fish)
            if d > BANK_LIMIT or not low < edge[1]-y < .84:
                continue
            # Move inward on this face, without snapping across a narrow channel.
            # When the closest edge is too close, solve the circle intersection.
            if d < 1.7:
                end = max(face, key=lambda p:gap(p,fish))
                ex,ez = end[0]-edge[0],end[2]-edge[2]
                length2 = ex*ex+ez*ez
                dot = (edge[0]-x)*ex+(edge[2]-z)*ez
                t = min(1.,(math.sqrt(dot*dot+length2*(1.7**2-d*d))-dot)/length2) if length2 else 0.
            else:
                end = tuple(sum(axis)/len(face) for axis in zip(*face))
                t = min(.5, min(.15,BANK_LIMIT-d)/(gap(edge,end) or 1))
            p = tuple(u+t*(v-u) for u,v in zip(edge,end))
            if not (1.25 < gap(p,fish) <= BANK_LIMIT and low < p[1]-y < .84):
                continue
            key = (round(p[0]*3),round(p[2]*3),round(p[1]*3))
            cost = gap(p,origin)+2*abs(gap(p,fish)-1.7)
            if key not in candidates or cost < candidates[key][0]:
                candidates[key] = cost,p
    return [p for _,p in candidates.values()]


def choose(nav,pos,rows):
    # Only evaluate shadow tracks near the best known shore, using one search.
    route = nav.graph.local_routes(pos)
    best = math.inf
    goal = None
    order = getattr(nav, "capture_order", None)
    best_rank = None
    stats = dict(total=len(rows), no_bank=0, no_route=0, reachable=0)
    seen = set()
    report = getattr(nav,"report",None)
    for rank,_,_,o in sorted((order.rank(r) if order else (),gap(pos,r["xyz"]),i,r)
                             for i,r in enumerate(rows)):
        if goal and rank != best_rank:
            break
        q = o["xyz"]
        if gap(pos,q)>best+4.1:
            break
        if tuple(q) in seen:
            continue
        seen.add(tuple(q))
        options = stands(nav.graph,q,pos)
        if not options:
            stats["no_bank"] += 1
            continue
        reachable = checked = False
        for p in sorted(options,key=lambda v:math.dist(pos,v)+2*abs(gap(q,v)-1.7)):
            if math.dist(pos,p)+2*abs(gap(q,p)-1.7)>best+.48:
                break
            path = route(p,.05)
            checked = True
            if path.get("routeStatus") in ("origin-off-mesh","no-mesh"):
                if report:
                    report(bank=dict(stats, origin=path["routeStatus"]))
                raise ValueError("当前地图未覆盖角色位置，请刷新地图")
            if not path["route"]:
                continue
            reachable = True
            score = path["distance"]+2*path["jumpCount"]+2*abs(gap(q,p)-1.7)
            if score<best:
                best = score
                best_rank = rank
                goal = dict(ground=p,xyz=q,key=o["key"],arrival_radius=.4)
        if reachable:
            stats["reachable"] += 1
        elif checked:
            stats["no_route"] += 1
    if report:
        stats["evaluated"] = len(seen)
        if goal:
            stats["distance"] = round(gap(goal["xyz"],goal["ground"]),2)
            stats["tidal"] = tidal(nav.graph,goal["xyz"])
        report(bank=stats)
    return goal


class Angler:
    def __init__(self,nav):
        # Import vision primitives only. Registering actions switches Maa to AgentServer.
        from .. import inland_fishing_vision as lake, coastal_vision as coast
        from ..coastal_ai import get_fish_detector
        from ..fishing_vision import FishingVision
        from ..daily.exploration import DialogueDetector
        self.aim = coast
        from ..game_view import DisplayProfile
        self.lake = lake
        self.rt = nav.runtime
        self.vision = FishingVision(fullscreen=self.rt.display_profile==DisplayProfile.FULLSCREEN)
        self.coast = coast.CoastalVision()
        self.dialogue = DialogueDetector(vertical_scale_fn=lambda:self.rt.capture_vertical_scale)
        self.tracker = coast.CoastalAdaptiveTracker()
        self.tidal = False
        if not self.vision.bite_ready or not self.coast.reticle_ready or get_fish_detector() is None:
            raise ValueError("鱼影模型或抛竿、咬钩模板缺失")

    def detect(self, frame):
        if self.tidal:
            return self.aim.detect_fish_shadows(frame,tracker=self.tracker)
        return self.lake.detect_inland_fish_shadows(frame)

    def confirm(self,nav):
        f = self.lake
        rt = self.rt
        check = nav.controls()[1]
        from .line_route import pitch_to_top_down
        pitch_to_top_down(rt,rt._foreground_input())
        for _ in range(8):
            check()
            img = rt.capture()
            if img is None or not self.vision.is_fishing_rod_equipped(img):
                return None
            fishes = f.filter_castable_inland_fishes(self.detect(img))
            candidates = [s for s in fishes if abs(s.cx-640)<280 and s.cy<410]
            nav.report(visible=[(int(s.cx),int(s.cy)) for s in fishes])
            if candidates:
                target = min(candidates,key=lambda s:abs(s.cx-640)+.25*s.dist_to_player)
                rt._foreground_input().wait(.12)
                check()
                frame = rt.capture()
                if frame is None or not self.vision.is_fishing_rod_equipped(frame):
                    return None
                second = f.filter_castable_inland_fishes(self.detect(frame))
                match = self.aim.match_fish_shadow(second,(target.cx,target.cy),
                                                   max_distance=95.,is_gold=target.is_gold)
                if match and abs(match.cx-640)<280 and match.cy<410:
                    return match
            rt._foreground_input().wait(.16)
        return None

    def idle(self,nav, *, caught=False):
        from ..fishing_vision import is_idle_hud, retract_cast_and_wait
        check = nav.controls()[1]
        adapter = self.rt._foreground_input()
        idle_frames = active_frames = 0
        retracted = False
        report = getattr(nav, "report", lambda **kw: None)
        previous = None
        # The reel loop may finish on a reticle or a single release frame.
        # Neither is proof that the result animation has finished.
        advanced = 0
        started = time.monotonic()
        while time.monotonic()-started < (10 if caught else 4):
            check()
            frame = self.rt.capture()
            dialogue = self.dialogue.detect(frame) if frame is not None else None
            clear = frame is not None and dialogue is None
            idle = clear and is_idle_hud(self.vision,frame)
            idle_frames = idle_frames + 1 if idle else 0
            if idle_frames >= 2:
                report(recovery="ready")
                return True
            # A click on an idle rod would cast again. Require positive active-slot
            # evidence over three frames, never just the absence of the Tab icon.
            line = clear and not idle and self.vision.rod_action_ready and self.vision.is_fishing_rod_active(frame)
            bite = line and self.vision.detect_bite(frame) is not None
            active = line and not bite and not retracted
            state = (getattr(dialogue,"kind","dialogue") if dialogue is not None else
                     "idle" if idle else "bite" if bite else "line" if line else "transition")
            if state != previous:
                report(recovery=state)
            # A late catch page may appear after the reel loop has returned.
            # Never advance a choice, arbitrary popup or unconfirmed catch.
            if caught and state == previous == "teardrop" and advanced < 3:
                check()
                self.rt.press_key("skip", post_delay=.45)
                advanced += 1
                previous = None
                continue
            previous = state
            active_frames = active_frames + 1 if active else 0
            # A newly released bobber still in flight ignores a retract click.
            # Match the over-water settle window in coastal_vision.
            if active_frames >= 3 and (not caught or time.monotonic()-started >= 1.05):
                check()
                retracted = True
                report(recovery="retract")
                self.rt.log("收竿后连续检测到鱼线仍在水中，尝试收回一次。", detail=True)
                idle_frames = int(retract_cast_and_wait(self.rt,adapter,self.vision,retries=1))
            adapter.wait(.15)
        self.rt.log("未确认鱼竿恢复空闲，停止后续寻路。", detail=True)
        report(recovery="timeout")
        return False

    def cast(self,nav,target,index):
        from .. import fishing_shared as shared
        f,rt = self.lake,self.rt
        adapter = rt._foreground_input()
        side,direction = f.infer_cancel_hint(target)
        adapter.check()
        aim = self.aim.aim_and_cast_reticle(rt,adapter,self.coast,self.vision,mode="strict",
            initial_target=target,ocean_side=side,cancel_direction=direction,target_quality="all",
            fish_detector=None if self.tidal else f.detect_inland_fish_shadows,tracker=self.tracker,
            verify_fish_before_release=True,direct_first_move=True,predictive_lead=True,unhide_upward_on_miss=True)
        nav.report(aim=aim.status,cancel=aim.cancel_reason)
        if aim.status=="stamina":
            return "no_stamina"
        if aim.status=="cancelled":
            return "aim_cancelled"
        if aim.status!="hit_cast" and aim.status!="fallback_cast":
            return "fish_stopped"
        broadcast = getattr(nav, "broadcast", None)
        recognize = bool(broadcast and broadcast.state)
        outcome = shared.finish_cast_and_reel(rt,adapter,self.vision,self.dialogue,nav.food_vision,
            policy=shared.CastReelPolicy("第 {cast_idx} 竿未确认入水","第 {cast_idx} 竿鱼影已离开",
                "第 {cast_idx} 竿收线未完成（{reel_outcome}）",self.aim.COAST_RED_LINE_ROI,
                on_landing=lambda phase:nav.report(recovery=phase)),bite_timeout=20.,reel_timeout=45.,
            record_harvest=recognize,detect_radiant=recognize,cast_idx=index,
            detect_reticle=lambda img:self.aim.detect_runtime_reticle(self.coast,rt,img))
        nav.report(outcome=type(outcome).__name__)
        if isinstance(outcome,shared.CastCaught):
            if recognize:
                broadcast.caught("fish", outcome.name, outcome.rarity, outcome.is_radiant)
            return "caught"
        if getattr(outcome,"stopped",False):
            return "fish_stopped"
        if isinstance(outcome,shared.CastStamina):
            return "no_stamina"
        if isinstance(outcome,(shared.CastMiss,shared.CastEscaped)):
            return "miss"
        return "fish_stopped"


class FishingTask:
    kind = "fish"
    mixed = False

    def __init__(self,nav,blocked):
        self.blocked = blocked
        self.map_order = capture_order.map_order(nav)
        self.nav = nav
        self.angler = None
        self.done = self.skipped = self.meals = self.seconds = self.casts = 0
        self.failures = 0
        self.excluded = set()
        self.last = ""
        self.report = nav.report

    def update(self, *, selecting=False):
        nav = self.nav
        nav.target_time = -math.inf
        self.pos = capture_order.sample(nav, fish=True, order=self.map_order) if selecting else nav.sample()
        self.from_tick(nav.latest, selecting=selecting)

    def from_tick(self, tick, *, selecting=True):
        self.pos = tick["xyz"]
        self.rows = shadows(tick,time.time_ns()//1000000,self.excluded)
        self.counts = self.map_order.counts(self.rows) if selecting and self.map_order else None
        self.limit = self.done + self.skipped + len(self.rows)
        self.points = [dict(kind="fish",id=o["key"],xyz=o["xyz"]) for o in self.rows]

    def start(self,execute, *, tick=None):
        self.nav.fish = True
        self.started = time.monotonic()
        if tick is None:
            self.update(selecting=True)
        else:
            self.from_tick(tick)
        return execute and bool(self.limit)

    def close(self):
        self.nav.fish = False
        self.nav.allow_food = False
        self.nav.report = self.report
        self.nav.target_time = -math.inf

    def attempt(self,goal):
        nav = self.nav
        check = nav.controls()[1]
        try:
            nav.approach(goal,lambda row:nav.report(**row))
        except self.blocked:
            return "blocked"
        nav.travel = None
        check()
        self.update()
        track = next((o for o in self.rows if o["key"]==goal["key"]),None)
        if track:
            nav.report(range=gap(self.pos,track["xyz"]))
        if not track or not .7<gap(self.pos,track["xyz"])<CAST_LIMIT:
            return "lost"
        goal["xyz"] = track["xyz"]
        energy = field.energy(nav)
        if energy!="ready":
            return "no_stamina" if energy=="unavailable" else energy
        tool = field.equip(nav,"rod")
        if not tool.verified:
            assert self.angler is not None
            nav.report(recovery="rod_"+tool.reason)
            if not self.angler.idle(nav):
                return "fish_idle"
            if not self.angler.vision.is_fishing_rod_equipped(nav.runtime.capture()):
                return "fish_tool"
        aligned = field.align(nav,goal)
        if not aligned.verified and aligned.reason!="camera_unavailable":
            return aligned.reason
        check()
        p = nav.sample()
        assert self.angler is not None
        self.angler.tidal = tidal(getattr(nav,"graph",None),goal["xyz"])
        target = self.angler.confirm(nav)
        if not target:
            return "no_shadow"
        self.update()
        nav.report(drift=math.dist(p,self.pos),near=sum(gap(self.pos,o["xyz"])<4.5 for o in self.rows))
        if math.dist(self.pos,p)>.35 or not any(
                o["key"] == goal["key"] and .7 < gap(self.pos,o["xyz"]) < CAST_LIMIT
                and abs(self.pos[1]-o["xyz"][1])<1.1 for o in self.rows):
            return "lost"
        check()
        self.casts += 1
        return self.angler.cast(nav,target,self.casts)

    def step(self):
        nav = self.nav
        self.update(selecting=True)
        if not self.rows:
            return False,"fish_empty"
        goal = choose(nav,self.pos,self.rows)
        if not goal:
            return False,"unreachable"
        _,check,release,_ = nav.controls()
        def report(**row):
            if row.get("food")=="shortcut":
                self.meals += 1
            self.report(**row)
        nav.report = report
        try:
            check()
            if self.angler is None:
                self.angler = Angler(nav)
            report(shore=goal)
            status = self.attempt(goal)
            safe = status not in ("caught","miss","aim_cancelled") or self.angler.idle(nav, caught=status=="caught")
            check()
        finally:
            release()
            nav.travel = None
            nav.report = self.report
        self.seconds = round(time.monotonic()-self.started)
        labels = dict(caught="已钓获",lost="鱼影已游离",miss="未钓获",no_shadow="未确认可抛竿鱼影",
                      aim_cancelled="瞄准未锁定",blocked="岸边受阻")
        self.last = labels.get(status,status)
        report(fishing=status)
        if status not in labels:
            return False,status
        self.excluded.add(goal["key"])
        self.done += int(status=="caught")
        self.skipped += int(status!="caught")
        # Changing tools and approaching another bank can let the radar target
        # escape before we even cast. It is already excluded from future picks.
        if status == "caught":
            self.failures = 0
        elif not self.mixed or status == "miss":
            self.failures += 1
        if not safe:
            return False,"fish_idle"
        if not self.mixed:
            self.update(selecting=True)
        if self.failures>=5:
            return False,"fish_failures"
        return bool(self.points),None
