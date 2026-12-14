"""Radar-guided shore approaches, with visual confirmation before each cast."""
import math
import time

from . import field


def gap(a,b):
    return math.hypot(a[0]-b[0],a[2]-b[2])


def shadows(tick,now,excluded):
    if tick.get("wildlife") is None:
        raise ValueError("鱼影雷达中断，请刷新地图")
    return [o for o in tick["wildlife"] if o.get("model","").startswith("Cre_3fish_")
            and o["model"].endswith("shadow(Clone)") and o["key"] not in excluded
            and 0 <= now-o["seen"] < (900 if gap(tick["xyz"],o["xyz"])<8 else 50000)]


def stands(graph,fish,origin):
    """Find dry approaches around a shadow. Never route to the water coordinate."""
    x,y,z = fish
    angle = field.bearing(fish,origin)
    candidates = []
    for i in range(12):
        a = angle+i*math.tau/12
        for r in (1.65,2.15,2.6):
            point = (x+math.sin(a)*r,y+.48,z+math.cos(a)*r)
            hits = graph._nearest(point,.38)
            if not hits:
                continue
            p = hits[0][1]
            if not (.18 < p[1]-y < .84 and 1.25 < gap(fish,p)<2.85):
                continue
            if all(gap(p,s)>.48 for s in candidates):
                candidates.append(p)
            break
    return candidates


def choose(nav,pos,rows):
    # Only evaluate shadow tracks near the best known shore, using one search.
    route = nav.graph.local_routes(pos)
    best = math.inf
    goal = None
    for o in sorted(rows,key=lambda v:gap(pos,v["xyz"])):
        q = o["xyz"]
        if gap(pos,q)>best+4.1:
            break
        for p in sorted(stands(nav.graph,q,pos),key=lambda v:math.dist(pos,v)):
            if math.dist(pos,p)>best+.48:
                break
            path = route(p,.05)
            if not path["route"]:
                continue
            score = path["distance"]+2*path["jumpCount"]+2*abs(gap(q,p)-1.7)
            if score<best:
                best = score
                goal = dict(ground=p,xyz=q,key=o["key"])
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
        if not self.vision.bite_ready or not self.coast.reticle_ready or get_fish_detector() is None:
            raise ValueError("鱼影模型或抛竿、咬钩模板缺失")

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
            fishes = f.filter_castable_inland_fishes(f.detect_inland_fish_shadows(img))
            candidates = [s for s in fishes if abs(s.cx-640)<280 and s.cy<410]
            nav.report(visible=[(int(s.cx),int(s.cy)) for s in fishes])
            if candidates:
                target = min(candidates,key=lambda s:abs(s.cx-640)+.25*s.dist_to_player)
                rt._foreground_input().wait(.12)
                check()
                frame = rt.capture()
                if frame is None or not self.vision.is_fishing_rod_equipped(frame):
                    return None
                second = f.filter_castable_inland_fishes(f.detect_inland_fish_shadows(frame))
                match = self.aim.match_fish_shadow(second,(target.cx,target.cy),
                                                   max_distance=95.,is_gold=target.is_gold)
                if match and abs(match.cx-640)<280 and match.cy<410:
                    return match
            rt._foreground_input().wait(.16)
        return None

    def idle(self,nav):
        from ..fishing_vision import is_idle_hud
        check = nav.controls()[1]
        for _ in range(18):
            check()
            frame = self.rt.capture()
            if frame is not None and is_idle_hud(self.vision,frame):
                return True
            self.rt._foreground_input().wait(.15)
        return False

    def cast(self,nav,target,index):
        from .. import fishing_shared as shared
        f,rt = self.lake,self.rt
        adapter = rt._foreground_input()
        side,direction = f.infer_cancel_hint(target)
        adapter.check()
        aim = self.aim.aim_and_cast_reticle(rt,adapter,self.coast,self.vision,mode="strict",
            initial_target=target,ocean_side=side,cancel_direction=direction,target_quality="all",
            fish_detector=f.detect_inland_fish_shadows,tracker=self.tracker,
            verify_fish_before_release=True,direct_first_move=True,predictive_lead=True,unhide_upward_on_miss=True)
        nav.report(aim=aim.status,cancel=aim.cancel_reason)
        if aim.status=="stamina":
            return "no_stamina"
        if aim.status=="cancelled":
            return "aim_cancelled"
        if aim.status!="hit_cast" and aim.status!="fallback_cast":
            return "fish_stopped"
        outcome = shared.finish_cast_and_reel(rt,adapter,self.vision,self.dialogue,nav.food_vision,
            policy=shared.CastReelPolicy("第 {cast_idx} 竿未确认入水","第 {cast_idx} 竿鱼影已离开",
                "第 {cast_idx} 竿收线未完成（{reel_outcome}）",self.aim.COAST_RED_LINE_ROI),bite_timeout=20.,reel_timeout=45.,
            record_harvest=False,cast_idx=index,
            detect_reticle=lambda img:self.aim.detect_runtime_reticle(self.coast,rt,img))
        nav.report(outcome=type(outcome).__name__)
        if isinstance(outcome,shared.CastCaught):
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

    def __init__(self,nav,blocked):
        self.blocked = blocked
        self.nav = nav
        self.angler = None
        self.done = self.skipped = self.meals = self.seconds = self.casts = 0
        self.failures = 0
        self.excluded = set()
        self.last = ""
        self.report = nav.report

    def update(self):
        nav = self.nav
        nav.target_time = -math.inf
        self.pos = nav.sample()
        self.rows = shadows(nav.latest,time.time_ns()//1000000,self.excluded)
        self.points = [dict(kind="fish",id=o["key"],xyz=o["xyz"]) for o in self.rows]

    def start(self,execute):
        self.nav.fish = True
        self.started = time.monotonic()
        self.update()
        self.limit = min(30,len(self.rows))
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
        if not track or not .7<gap(self.pos,track["xyz"])<3.5:
            return "lost"
        goal["xyz"] = track["xyz"]
        nav.allow_food = nav.allow_food and self.meals<2
        energy = field.energy(nav)
        if energy!="ready":
            return "no_stamina" if energy=="unavailable" else energy
        tool = field.equip(nav,"rod")
        if not tool.verified:
            return "fish_tool"
        aligned = field.align(nav,goal)
        if not aligned.verified and aligned.reason!="camera_unavailable":
            return aligned.reason
        check()
        p = nav.sample()
        assert self.angler is not None
        target = self.angler.confirm(nav)
        if not target:
            return "no_shadow"
        self.update()
        nav.report(drift=math.dist(p,self.pos),near=sum(gap(self.pos,o["xyz"])<4.5 for o in self.rows))
        if math.dist(self.pos,p)>.35 or not any(
                gap(self.pos,o["xyz"])<4.5 and abs(self.pos[1]-o["xyz"][1])<1.1 for o in self.rows):
            return "lost"
        check()
        self.casts += 1
        return self.angler.cast(nav,target,self.casts)

    def step(self):
        nav = self.nav
        if time.monotonic()-self.started>=600:
            return False,"fish_time"
        self.update()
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
            safe = status not in ("caught","miss","aim_cancelled") or self.angler.idle(nav)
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
        self.failures = 0 if status=="caught" else self.failures+1
        if not safe:
            return False,"fish_idle"
        self.update()
        if self.failures>=5:
            return False,"fish_failures"
        if self.seconds>=600:
            return False,"fish_time"
        return bool(self.points and self.done+self.skipped<self.limit),None
