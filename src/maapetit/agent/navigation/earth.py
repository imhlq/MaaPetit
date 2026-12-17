"""Grid digging, mining with drop collection, and seasonal snow clearing."""
import math
import time

import cv2

from . import field, water
from .mission import Result

KINDS = {"dig","mine","snow"}
MINES = {39000,39001,39002,39003,39004,39005,39006,39008,39009,39010}


def classify(ident, model):
    if ident == 10202 and model == "10202_Scene_199qita_tubao(Clone)":
        return "dig"
    if ident in MINES and model.startswith(("39000_Env_6Ore_","39001_Env_6Ore_","39002_Env_6Ore_",
                                             "39005_Env_6Ore_","39009_Env_6Ore_","39010_Env_6Ore_")):
        return "mine"
    if ident in (30269,30270,30271,30272) and model in (
            "10075_GameplayEntity_Season_XueDui01(Clone)", "10075_GameplayEntity_Season_XueDui02(Clone)"):
        return "snow"
    return None


def adjacent(graph,q):
    x,z,h = water.cell(q)
    for dx,dz in water.DIRECTIONS:
        p = water.world((x-dx,z-dz,h))
        hits = graph._nearest(p,.10)
        if hits and math.dist(hits[0][1],p)<.10:
            yield p


def resolve(scene,spec,*,kind):
    if spec:
        raise ValueError("地面资源按当前地图自动选择")
    result = {}
    for o in scene.radar_objects:
        model = next((s for s in o.get("names",[]) if classify(o["id"],s)==kind),None)
        if not model:
            continue
        q = tuple(o["xyz"])
        key = kind,tuple(round(c,2) for c in q)
        if key in result or key in getattr(scene,"finished_sites",set()):
            continue
        sites = getattr(scene,"sites",None)
        if sites is not None and not present(sites,model,q):
            continue
        if kind == "dig":
            try:
                options = list(adjacent(scene.graph,q))
            except ValueError:
                continue
        elif kind == "snow":
            options = field.stands(scene.graph,q,scene.origin,.65)
            for radius in (.85, 1.05):
                if options:
                    break
                options = field.stands(scene.graph,q,scene.origin,radius)
        else:
            options = field.stands(scene.graph,q,scene.origin,1.1)
        if options:
            result[key] = dict(kind=kind,model=model,id=o["id"],xyz=q,stands=options,ground=options[0],
                               resource=key,consume=key)
    return list(result.values())


def present(sites,model,q):
    return any(t["model"]==model and math.dist(t["xyz"],q)<.1 for t in sites)


def sample(nav,stop):
    nav.controls()[1]()
    p = nav.sample()
    if nav.sites is None:
        raise ValueError("地面资源扫描中断")
    return p,present(nav.sites,stop["model"],stop["xyz"])


def gain(frame):
    from ..fishing_vision import score_catch_toast_frame
    top = (frame.shape[0]-720)//2
    return bool(score_catch_toast_frame(frame[top:top+720]))


def removed(nav,stop):
    deadline = time.monotonic()+4.5
    missing = 0
    banner = False
    while time.monotonic()<deadline:
        _,exists = sample(nav,stop)
        missing = 0 if exists else missing+1
        banner |= gain(nav.runtime.capture())
        if missing >= 3 and banner:
            return True
    return False


class Shovel:
    def __init__(self):
        from maapetit.paths import app_root
        folder = app_root()/"resource/image/nav"
        self.icons = {k:cv2.imread(str(folder/f"dig_{k}.png")) for k in ("only","wheel","tab")}
        if any(v is None for v in self.icons.values()):
            raise ValueError("缺少铲子模板")
        self.icons["only"] = self.icons["only"][5:26,9:71]

    def match(self,f,k):
        if f is None or f.shape[1]!=1280 or not 720<=f.shape[0]<=800:
            return False
        h = f.shape[0]-720
        if k=="wheel":
            crop = f[185+h//2:285+h//2,700:795]
        elif k=="tab":
            crop = f[520+h:610+h,1160:1270]
        else:
            crop = f[550+h:615+h,335:480]
        return cv2.minMaxLoc(cv2.matchTemplate(crop,self.icons[k],cv2.TM_CCOEFF_NORMED))[1]>.86

    def active(self,f):
        return self.match(f,"only") and self.match(f,"tab")

    def equip(self,nav):
        check = nav.controls()[1]
        rt = nav.runtime
        f = rt.capture()
        equipped = self.match(f,"tab")
        if not equipped:
            f = field.select_tool(nav,lambda frame:self.match(frame,"wheel"),
                                  lambda frame:self.match(frame,"tab"),(107,-127),.5,attempts=2)
            if f is None:
                nav.report(shovel="wheel_or_slot_missing")
                return False
        if not self.active(f):
            check()
            rt.press_key("precision_planting",post_delay=.25)
        for _ in range(10):
            check()
            if self.active(rt.capture()):
                nav.report(shovel="equipped" if not equipped else "already_in_hand")
                return True
            rt._foreground_input().wait(.1)
        nav.report(shovel="precision_missing")
        return False


def stow_shovel(nav, shovel):
    """Leave precision mode before travel. The next stance is planned later."""
    rt = nav.runtime
    check = nav.controls()[1]
    check()
    frame = rt.capture()
    if not shovel.match(frame, "tab"):
        rt._foreground_input().wait(.15)
        check()
        frame = rt.capture()
        if not shovel.match(frame, "tab"):
            return
    if shovel.active(frame):
        rt.press_key("menu", post_delay=.85)
        check()
        frame = rt.capture()
    # A reward animation can hide the HUD or swallow the first stow input.
    # Never toggle a tool back on when the shovel icon has already gone.
    if not shovel.match(frame, "tab"):
        rt._foreground_input().wait(.15)
        check()
        frame = rt.capture()
    for _ in range(2):
        if not shovel.match(frame, "tab"):
            return
        check()
        rt.press_key("stow_tool", post_delay=.45)
        check()
        frame = rt.capture()
    if shovel.match(frame, "tab"):
        nav.report(shovel="stow_unconfirmed")


def dig(nav,stop):
    if not hasattr(nav,"shovel"):
        nav.shovel = Shovel()
    shovel = nav.shovel
    rt = nav.runtime
    check = nav.controls()[1]
    try:
        if not shovel.equip(nav):
            return Result(False,"shovel_unconfirmed")
        x,z,h = water.cell(stop["xyz"])
        stand = water.cell(stop["ground"])
        yaw = 90*water.DIRECTIONS.index((x-stand[0],z-stand[1]))
        nav.dock_site(water.Pour(stand,yaw),shovel)
        rt._foreground_input().wait(.25)
        p,exists = sample(nav,stop)
        if not exists:
            return Result(False,"site_changed")
        if (h!=stand[2] or math.dist(p,stop["ground"])>.14 or nav.yaw is None
                or abs(math.remainder(nav.yaw-yaw,360))>3):
            return Result(False,"invalid_stance")
        frame = rt.capture()
        for _ in range(6):
            if shovel.active(frame) and not gain(frame):
                break
            check()
            rt._foreground_input().wait(.16)
            frame = rt.capture()
        if not shovel.active(frame):
            return Result(False,"tool_unconfirmed")
        if gain(frame):
            return Result(False,"invalid_stance")
        p,exists = sample(nav,stop)
        if not exists or math.dist(p,stop["ground"])>.14 or nav.yaw is None or abs(math.remainder(nav.yaw-yaw,360))>3:
            return Result(False,"invalid_stance")
        check()
        nav.report(dig_gap=round(math.dist(p,stop["ground"]),3),yaw=nav.yaw,desired=yaw)
        if not rt.hold_key("primary_action",.07):
            return Result(False,"input_failed")
        ok = removed(nav,stop)
        return Result(ok,"dug" if ok else "dig_unconfirmed")
    finally:
        stow_shovel(nav, shovel)


def drops(nav,q):
    return [t for t in nav.sites if "_Item_202" in t["model"] and math.dist(q,t["xyz"])<1.7]


def loose_ore(nav):
    """One pickup per ground cluster, including drops left by earlier runs."""
    sites = getattr(nav, "sites", None) or []
    points = [s for s in sites if "_Item_202" in s["model"] and s["model"].split("_")[0].isdigit()]
    while points:
        site = points.pop()
        q = tuple(site["xyz"])
        hits = nav.graph._nearest(q, .18)
        if not hits or math.dist(hits[0][1], q) > .18:
            continue
        points = [s for s in points if math.dist(q, s["xyz"]) >= 1.7]
        key = "ore", q
        yield dict(id=int(site["model"].split("_")[0]), xyz=q, model=site["model"],
                   resource=key, consume=key, ground=hits[0][1], collecting=True)


def ore_snapshot(nav, stop):
    with field.scanning(nav, "resources:sites"):
        sample(nav, stop)
    loose = drops(nav, stop["xyz"])
    if hasattr(nav, "report"):
        nav.report(ore=len(loose), rock=mine_present(nav, stop["xyz"]))
    return loose


def finish_ore(nav, stop, detector):
    # Once the rock breaks, retries must never swing at an empty tile.
    stop["collecting"] = True
    for _ in range(2):
        result = collect_ore(nav, stop, detector)
        if not result.verified:
            return result
        result = verify_cleared(nav, stop)
        if result.reason != "pickup_unconfirmed":
            return result
    return result


def collect_ore(nav,stop,detector):
    check = nav.controls()[1]
    rt = nav.runtime
    wait = rt._foreground_input().wait
    q = stop["xyz"]
    received = False
    for turn in range(8):
        p,_ = sample(nav,stop)
        loose = drops(nav,q)
        if not loose:
            loose = ore_snapshot(nav, stop)
            if not loose:
                return Result(received,"ore_collected" if received else "drop_unconfirmed")
        nearest = min(loose,key=lambda t:math.dist(p,t["xyz"]))["xyz"]
        hit = detector.detect(rt.capture())
        if not hit or hit.label!="拾取" or math.dist(p,nearest)>1.1:
            # Move towards the centre of the remaining cluster, then individual pieces.
            centre = tuple(sum(o["xyz"][i] for o in loose)/len(loose) for i in range(3))
            goal = centre if not turn and math.dist(p,centre)>.65 else nearest
            if math.dist(p,goal)>.6:
                hits = nav.graph._nearest(goal,.18)
                if not hits:
                    return Result(False,"pickup_changed")
                try:
                    nav.approach(dict(xyz=q,ground=hits[0][1]),lambda _:None)
                finally:
                    nav.travel = None
                if hasattr(nav,"report"):
                    nav.report(collect_move=goal,remaining=len(loose))
            wait(.32)
            p,_ = sample(nav,stop)
            loose = drops(nav,q)
            hit = detector.detect(rt.capture())
            if not loose or min(math.dist(p,o["xyz"]) for o in loose)>1.1 or not hit or hit.label!="拾取":
                if turn<2:
                    continue
                return Result(False,"pickup_unconfirmed")
        check()
        if not rt.hold_key("interact",.95):
            return Result(False,"input_failed")
        wait(.2)
        end = time.monotonic()+2.2
        while time.monotonic()<end:
            sample(nav,stop)
            received |= gain(rt.capture())
            if len(drops(nav,q))<len(loose):
                wait(.35)
                sample(nav,stop)
                received |= gain(rt.capture())
                if drops(nav,q):
                    break
                if received:
                    return Result(True,"ore_collected")
    return Result(False,"pickup_unconfirmed")


def mine_present(nav,q):
    return any("_Env_6Ore_" in t["model"] and math.dist(t["xyz"],q)<.25 for t in nav.sites)


def verify_cleared(nav,stop):
    """Force a fresh roster, independent of avatar distance and the pickup animation."""
    loose = ore_snapshot(nav,stop)
    if mine_present(nav,stop["xyz"]):
        return Result(False,"mine_unconfirmed")
    if loose:
        return Result(False,"pickup_unconfirmed")
    return Result(True,"mine_cleared")


def mine(nav,stop):
    detector = field.pickup_detector(nav)
    if not detector.ready:
        return Result(False,"missing_pickup_template")
    tool = field.equip(nav,"axe")
    if not tool.verified:
        return tool
    aligned = field.align(nav,stop,avatar=True)
    if not aligned.verified:
        return aligned
    rt = nav.runtime
    check = nav.controls()[1]
    wait = rt._foreground_input().wait
    q = stop["xyz"]
    # One hit can produce no visible drop. Keep mining until the rock itself disappears.
    for burst in range(3):
        p,exists = sample(nav,stop)
        if not exists:
            return Result(False,"site_changed")
        if not .35<=math.dist(p,q)<=1.1 or not field.facing(nav,p,q,18):
            return Result(False,"stance_changed")
        if burst:
            energy = field.energy(nav)
            if energy!="ready":
                return Result(False,"no_stamina" if energy=="unavailable" else energy)
            p,exists = sample(nav,stop)
            if not exists or math.dist(p,q)>1.1 or not field.facing(nav,p,q,18):
                return Result(False,"stance_changed")
        check()
        if hasattr(nav,"report"):
            nav.report(burst=burst+1,gap=round(math.dist(p,q),3),yaw=nav.yaw)
        if not rt.hold_key("primary_action",2.55):
            return Result(False,"input_failed")
        wait(.55)
        p,_ = sample(nav,stop)
        if math.dist(p,q)>1.25:
            return Result(False,"stance_changed")
        if not mine_present(nav,q):
            # The final ore can land later than the rock disappears.
            wait(1.1)
            sample(nav,stop)
            if not mine_present(nav,q):
                break
    else:
        return Result(False,"mine_unconfirmed")
    return finish_ore(nav,stop,detector)


def clear_prompt(frame,reader,detector):
    from ..daily.exploration import INTERACT_F_ROI, INTERACT_F_CC_THRESHOLD, INTERACT_F_SQ_THRESHOLD
    if frame is None or frame.shape[1]!=1280 or not 720<=frame.shape[0]<=800:
        return False
    x,y,w,h = INTERACT_F_ROI
    y += (frame.shape[0]-720)//2
    icon,_ = detector._templates()
    if icon is None:
        return False
    sq,cc,_,dy = detector._match_bgr(frame[y:y+h,x:x+w],icon)
    if sq<INTERACT_F_SQ_THRESHOLD or cc<INTERACT_F_CC_THRESHOLD:
        return False
    center = y+dy+icon.shape[0]//2
    strip = frame[center-15:center+15,878:1060]
    # The two-character label occupies only ~40 px in a 182 px pill.
    # Keep all trailing glyphs so a longer interaction cannot match by prefix.
    ink = (strip[2:-2].min(axis=2) > 170).sum(axis=0)
    cols = (ink >= 2).nonzero()[0]
    if not len(cols):
        return False
    text = reader.line(strip[:, max(0, int(cols[0])-5):int(cols[-1])+6])
    return (text or "").strip() == "清扫"


def snow(nav,stop):
    from maapetit.paths import app_root
    from .insect import GainReader
    if not hasattr(nav,"snow_reader"):
        nav.snow_reader = GainReader(app_root()/"resource/model/ocr",["清扫"])
    detector = field.pickup_detector(nav)
    rt = nav.runtime
    confirmed = 0
    for attempt in range(6):
        if attempt:
            rt._foreground_input().wait(.12)
        p,exists = sample(nav,stop)
        if not exists:
            return Result(False,"site_changed")
        gap = math.dist(p,stop["xyz"])
        if gap <= 1.15 and clear_prompt(rt.capture(),nav.snow_reader,detector):
            confirmed += 1
            if confirmed == 2:
                break
        else:
            if confirmed:
                return Result(False,"snow_prompt_missing")
            if attempt == 1:
                nav.report(snow="align", gap=round(gap,2))
                aligned = field.align(nav,stop,avatar=True)
                if not aligned.verified:
                    return aligned
    else:
        return Result(False,"snow_prompt_missing")
    nav.controls()[1]()
    if hasattr(nav,"report"):
        nav.report(snow="prompt_confirmed")
    if not rt.press_key("interact",post_delay=.1):
        return Result(False,"input_failed")
    ok = removed(nav,stop)
    return Result(ok,"cleared" if ok else "clear_unconfirmed")


def perform(nav,stop):
    with field.scanning(nav,"sites"):
        kind = stop["kind"]
        p,exists = sample(nav,stop)
        if stop.get("collecting"):
            if mine_present(nav,stop["xyz"]):
                return Result(False,"mine_unconfirmed")
            return finish_ore(nav,stop,field.pickup_detector(nav))
        if not exists or math.dist(p,stop["ground"])>.85:
            return Result(False,"site_changed")
        if kind!="snow":
            energy = field.energy(nav)
            if energy!="ready":
                return Result(False,"no_stamina" if energy=="unavailable" else energy)
        return {"mine":mine,"dig":dig,"snow":snow}[kind](nav,stop)
