"""Validate continuous watering across flower beds, using the memory-edition desktop navigator."""
import argparse
import csv
import json
import math
from pathlib import Path
import runpy
import time

import cv2

mission = globals().get('mission') or runpy.run_path(str(Path(__file__).with_name('memory-mission.py')))
from maapetit.agent.navigation import field as field_actions, water
from maapetit.agent.diagnostics import diagnostic_image
from maapetit.agent.navigation.memory_heading import MouseHeading


started = time.monotonic()
journal = None


def log(**kw):
    line = json.dumps(dict(elapsed=round(time.monotonic()-started,3), **kw), ensure_ascii=False)
    print(line, flush=True)
    if journal is not None:
        print(line, file=journal, flush=True)


def refuel(nav, ref):
    status = field_actions.energy(nav)
    if status == "food_unconfirmed":
        guard(nav,ref)
        log(food="awaiting_next_pour")
        return True
    if status == "no_stamina":
        raise StaminaLow()
    if status != "ready":
        raise ValueError("快捷补给未确认，停止作业 " + status)
    guard(nav,ref)
    return False


def read(nav, full=False, kind=None):
    island = getattr(nav, "island", {})
    if full and not island.get("managedPlants", not island.get("sceneOnly")):
        raise ValueError("植物状态未载入，请回到室外主画面并刷新地图")
    with field_actions.scanning(nav,'garden' if full else 'water'):
        p = nav.sample()
        if nav.flowers is None:
            raise ValueError("植物反馈不可用")
        flowers = water.index(nav.flowers)
        if full and kind == "water" and not flowers:
            with field_actions.scanning(nav, "flowers"):
                nav.sample()
                if getattr(nav, "flower_forms", None):
                    raise ValueError("检测到花株，但浇水状态未载入，请刷新地图")
        if kind is None:
            return p,flowers
        if getattr(nav,"crops",None) is None:
            if kind == "farm":
                raise ValueError("种植田块未载入，请更新雷达并刷新地图")
            return p,flowers
        crops,seedlings = water.crop_index(nav.crops,nav.crop_seeds)
        if crops.keys() & flowers.keys():
            raise ValueError("花株和农作物坐标冲突，请刷新地图")
        if full:
            nav.water_members = seedlings if kind == "farm" else set(flowers)
        return p,flowers | crops


def guard(nav, ref, path=None):
    nav.controls()[1]()
    f = nav.runtime.capture()
    if f is None or (not hasattr(ref,"active") and f.shape != ref.shape):
        raise ValueError("游戏画面尺寸变化")
    if path:
        cv2.imwrite(str(path), diagnostic_image(f, full_frame=True)[0])
    if not watering_mode(f,ref):
        raise ValueError("未确认精准种植工具模式")
    return f


def watering_mode(f,ref):
    if hasattr(ref,"active"):
        return ref.active(f)
    return f is not None and f.shape == ref.shape and all(
        cv2.absdiff(f[y,x],ref[y,x]).mean() <= 22 for y,x in (
            (slice(569,665),slice(486,558)), (slice(383,458),slice(43,118))))


def wait_after_food(nav,ref):
    adapter = nav.runtime._foreground_input()
    adapter.wait(2.6)
    stable = 0
    for _ in range(24):
        adapter.wait(.15)
        nav.controls()[1]()
        stable = stable+1 if watering_mode(nav.runtime.capture(),ref) else 0
        if stable >= 3:
            return
    raise ValueError("补给后未恢复只浇水模式")


def face(nav, degrees, *, travel=False, goal=None):
    mouse = MouseHeading(nav.turn, lambda: nav.yaw, nav.mouse_gain, lambda: nav.camera_yaw)
    until = time.monotonic()+3
    stable = 0
    settled = 0
    corrected = False
    while time.monotonic() < until:
        nav.controls()[1]()
        p = nav.sample()
        now = time.monotonic()
        if nav.camera_yaw is None or nav.yaw is None:
            continue
        if not mouse.sync_camera(now):
            raise ValueError(f"朝向未确认 {nav.yaw} / {nav.camera_yaw}")
        if now-mouse.last_turn < .08:
            continue
        if mouse.steer(math.radians(degrees), now, False):
            stable = 0
            continue
        if travel:
            return p
        stable = stable+1 if abs(math.remainder(nav.yaw-degrees, 360)) < 3 else 0
        settled += 1
        if not stable and settled >= 5 and not corrected:
            if goal is None:
                raise ValueError("缺少站位中心")
            delta = math.radians(degrees)
            forward = (goal[0]-p[0])*math.sin(delta)+(goal[2]-p[2])*math.cos(delta)
            key = "forward" if forward > 0 else "backward"
            log(correction=key, before=nav.yaw, desired=degrees)
            drive, check, release, _ = nav.controls()
            try:
                drive([key], None)
                nav.runtime._foreground_input().wait(.065)
            finally:
                release()
            nav.runtime._foreground_input().wait(.28)
            corrected = True
        if stable >= 3:
            return p
    raise ValueError(f"转向超时 {nav.yaw} / {nav.camera_yaw}")


def transfer(nav, goal, ref, normal):
    pos = nav.sample()
    if math.dist(pos,goal) < .17:
        return
    route = nav.graph.point_route(pos,goal,.08)
    if not route['route']:
        raise ValueError("跨田路径不可达")
    if not route['jumps'] and route['distance'] <= 5:
        return
    if normal is None:
        raise ValueError("需要普通模式水壶参考帧")
    template = None if isinstance(normal,WaterTools) else cv2.imread(str(normal))
    if not isinstance(normal,WaterTools) and (template is None or template.shape != ref.shape):
        raise ValueError("普通模式参考帧无效")
    def normal_tool():
        nav.controls()[1]()
        f = nav.runtime.capture()
        if isinstance(normal,WaterTools):
            return normal.normal(f)
        assert template is not None
        return f is not None and f.shape == ref.shape and all(
            cv2.matchTemplate(f[y,x], template[y,x], cv2.TM_CCOEFF_NORMED).item()>.8
            for y,x in ((slice(681,705),slice(580,705)), (slice(540,599),slice(1190,1248)),
                        (slice(650,690),slice(1065,1100))))
    def check_tool():
        for _ in range(15):
            if normal_tool():
                return
            nav.runtime._foreground_input().wait(.12)
        raise ValueError("普通模式水壶未确认")
    if not normal_tool():
        guard(nav,ref)
        nav.runtime.press_key("menu",post_delay=.85)
        check_tool()
    if isinstance(normal,WaterTools):
        normal.visiting |= normal.match(nav.runtime.capture(),"home",774,12,0)
    try:
        nav.approach(dict(ground=goal,xyz=goal), lambda row:log(travel=row))
    finally:
        nav.travel = None
    nav.runtime._foreground_input().wait(.35)
    check_tool()
    nav.runtime.press_key("precision_planting",post_delay=.85)
    guard(nav,ref)


def dock(nav, action, ref):
    goal = water.world(action.stand)
    drive, check, release, _ = nav.controls()
    ad = nav.runtime._foreground_input()
    lateral_used = False
    for _ in range(9):
        p = nav.sample()
        gap = math.dist(p, goal)
        if gap < .155:
            p = face(nav, action.yaw, goal=goal)
            if math.dist(p, goal) < .17:
                return p
            continue
        route = nav.graph.point_route(p,goal,.08)
        if not route['route'] or route['jumps'] or route['distance'] > 5:
            raise ValueError("种植模式需要同层短距离站位")
        waypoint = next((v for v in reversed(route['route'][1:]) if
                         mission["api"]["walkable_segment"](nav.graph,p,v,[])), None)
        if waypoint is None:
            raise ValueError("无可直达拐点")
        if math.dist(p,waypoint)<.22:
            waypoint = next((v for v in route["route"][1:] if math.dist(p,v)>.22),goal)
            if math.dist(p,waypoint)>.6:
                waypoint = tuple(u+.25*(v-u)/math.dist(p,waypoint) for u,v in zip(p,waypoint))
        gap = math.dist(p,waypoint)
        angle = math.degrees(math.atan2(waypoint[0]-p[0],waypoint[2]-p[2]))
        side = None
        if not lateral_used and math.dist(waypoint,goal)<.08:
            side = water.sidestep(p,goal,nav.yaw,nav.camera_yaw,action.yaw)
            if side:
                angle_rad = math.radians(nav.camera_yaw)
                dx,dz = math.cos(angle_rad),-math.sin(angle_rad)
                length = (goal[0]-p[0])*dx + (goal[2]-p[2])*dz
                endpoint = (p[0]+length*dx,p[1],p[2]+length*dz)
                if not mission["api"]["walkable_segment"](nav.graph,p,endpoint,[]):
                    side = None
                else:
                    waypoint = endpoint
                    gap = abs(length)
                    lateral_used = True
        log(p=p,waypoint=waypoint,angle=angle,key=side or "forward")
        if not side:
            face(nav, angle, travel=True)
        guard(nav, ref)
        check()
        try:
            drive([side or "forward"], None)
            deadline = time.monotonic()+gap/1.15+.4
            while time.monotonic() < deadline:
                check()
                here = nav.sample()
                d = math.dist(here, waypoint)
                if side and (nav.camera_yaw is None or nav.yaw is None or
                             abs(math.remainder(nav.camera_yaw-action.yaw,360))>1 or
                             abs(math.remainder(nav.yaw-action.yaw,360))>2):
                    break
                if d < (.095 if side else .14) or d > gap+.15 or abs(here[1]-goal[1])>.15:
                    break
        finally:
            release()
        ad.wait(.26)
        if not side and math.dist(nav.sample(), waypoint) >= gap-.035:
            break
    raise ValueError("停靠未收敛")


def navigator(allow_food):
    nav = mission['FieldNavigator']()
    nav.mouse_gain = .0536
    nav.allow_food = allow_food
    nav.report = log
    return nav


class StaminaLow(ValueError):
    def __init__(self):
        super().__init__("耐力不足，请补充耐力后继续")


class WaterTools:
    """Small HUD references only. Runtime supplies width-normalized frames."""
    def __init__(self):
        root = Path(__file__).resolve().parents[1] / "resource/image/nav"
        self.visiting = False
        self.icons = {}
        for key in ("only","tab","toggle","can","plant","wheel","plant_light","toggle_light","home"):
            icon = cv2.imread(str(root / f"water_{key}.png"))
            if icon is None:
                raise ValueError("缺少水壶识别资源")
            self.icons[key] = icon

    def match(self, frame, key, x, y, anchor=1.):
        if frame is None or frame.shape[1] != 1280 or not 720 <= frame.shape[0] <= 800:
            return False
        y += round(anchor*(frame.shape[0]-720))
        icon = self.icons[key]
        if key == "tab":
            # Transparent corners change with the sky. Match the selected tool itself.
            icon = icon[12:-12,12:-12]
            x += 12
            y += 12
        h,w = icon.shape[:2]
        return cv2.matchTemplate(frame[y:y+h,x:x+w],icon,cv2.TM_CCOEFF_NORMED).item() > .8

    def active(self, frame):
        return self.match(frame,"only",486,569) and self.match(frame,"tab",43,383,.5)

    def normal(self, frame):
        return (self.match(frame,"can",1190,540)
                and all(any(self.match(frame,key+suffix,x,y) for suffix in ("","_light"))
                        for key,x,y in (("toggle",580,681),("plant",1065,650))))

    def equip(self, nav):
        check = nav.controls()[1]
        rt = nav.runtime
        check()
        f = rt.capture()
        if self.active(f):
            return
        if not self.normal(f):
            rt._foreground_input().wait(.35)
            check()
            f = rt.capture()
            if self.active(f):
                return
            if not self.normal(f):
                f = field_actions.select_tool(nav,lambda frame:self.match(frame,"wheel",558,491,.5),
                                              self.normal,(-59,158),.35)
                if f is None:
                    raise ValueError("未识别水壶，请手动切至精准种植的「只浇水」再开始")
        self.visiting |= self.match(f,"home",774,12,0)
        check()
        rt.press_key("precision_planting",post_delay=.85)
        guard(nav,self)


def leave_precision(nav):
    tools = WaterTools()
    check = nav.controls()[1]
    if tools.active(nav.runtime.capture()):
        check()
        nav.runtime.press_key("menu",post_delay=.85)
        check()
        if not tools.normal(nav.runtime.capture()):
            raise ValueError("退出精准浇水模式失败")


class DesktopWater:
    def __init__(self,nav,kind="water"):
        self.nav = nav
        self.kind = kind
        self.assisting = False
        self.skipped = set()
        nav.travel = None
        nav.ticket = None
        self.pos,self.flowers = read(nav,True,kind)
        members = getattr(nav,"water_members",self.flowers)
        self.beds = water.beds(members,minimum=1 if kind=="farm" else 3)
        self.bed_counts = None
        if kind == "water":
            types = [water.classify_bed(b,self.flowers,nav.flower_variants)["bedType"] for b in self.beds]
            self.bed_counts = dict(ordinary=types.count("ordinary"), mutant=types.count("mutant"),
                                   unknown=types.count(None))
        self.left = {c for bed in self.beds for c in bed if not self.flowers[c][1]}
        self.total = len(self.left)
        self.steps = None

    def points(self):
        return [dict(kind=self.kind,id=self.flowers[c][0],xyz=water.world(c)) for c in sorted(self.left)]

    def run(self):
        from types import SimpleNamespace
        nav = self.nav
        if nav.camera_yaw is None:
            raise ValueError("相机方向未确认，请刷新地图")
        tools = WaterTools()
        route = None
        beds = self.beds
        if self.kind == "water":
            check = nav.controls()[1]
            nav.graph.set_origin(self.pos)
            def reachable(p):
                return bool(nav.graph.route(p,.08)['route'])
            route,self.skipped = water.flower_tour(
                beds,self.flowers,self.pos,reachable,check,path=getattr(nav.graph,"point_route",None))
            self.left -= self.skipped
            if not self.left:
                yield
                return
            # Keep the entire tour in one generator so adjacent beds can share a stop.
            beds = [self.left.copy()]
        todo = {i for i,b in enumerate(beds,1) if b & self.left}
        while todo:
            self.pos = nav.sample()
            def distance(i):
                return min(math.dist(self.pos,water.world(c)) for c in beds[i-1] & self.left)
            field = min(todo,key=lambda i:(distance(i),i))
            todo.remove(field)
            args = SimpleNamespace(test="pour",plan=None,normal=tools,output=None,
                                   stamina=len(self.left),limit=2*len(self.left),allow_food=nav.allow_food,
                                   bed=field,then=[],kind=self.kind,route=route)
            for changed,pos,fresh in pours(nav,args,self.flowers,beds,tools):
                if self.kind == "water":
                    self.assisting = water.assist_result(nav.flowers,changed,tools.visiting or self.assisting)
                self.flowers = fresh
                self.pos = pos
                self.left -= changed
                yield
            if self.left & beds[field-1]:
                raise ValueError("仍有待浇花株，请重新扫描")

    def step(self):
        if self.steps is None:
            self.steps = self.run()
        try:
            next(self.steps)
        except StopIteration:
            raise ValueError("浇花计划已结束，请重新扫描")


def pours(nav,args,flowers,beds,ref):
    kind = getattr(args,"kind",None)
    i = 0
    pending = False
    last = None
    budget = args.stamina
    fields = [args.bed, *args.then]
    if any(not 1 <= field <= len(beds) for field in fields):
        raise ValueError("花田编号无效")
    rows = []
    if args.plan:
        with args.plan.open(encoding='utf-8-sig') as f:
            rows = list(csv.reader(f))[1:]
    for field in fields:
        origin, fresh = read(nav,True,kind)
        if fresh != flowers:
            raise ValueError("转场期间植物状态变化")
        bed = beds[field-1]
        left = {c for c in bed if not flowers[c][1]}
        sequence = getattr(args,"route",None)
        if sequence is None:
            nav.graph.set_origin(origin)
            def reachable(p):
                return bool(nav.graph.route(p,.08)['route'])
            choices = (water.farm_options(left,flowers,reachable,bed) if kind=="farm"
                       else water.options(left,flowers,reachable))
            sequence = [] if args.plan else water.plan(left,choices,origin)
            if args.plan:
                sequence = [water.Pour(water.cell(tuple(map(float,r[3:6]))),int(r[6]))
                            for r in rows if int(r[1])==field]
                sequence = [m for m in sequence if m.area() & left]
                if any(m not in choices for m in sequence) or left-set().union(*(m.area() for m in sequence)):
                    raise ValueError("方案与当前花田不匹配")
                sequence = water.order_turns(sequence, origin, nav.camera_yaw)
        log(bed=field, total=len(bed), dry=len(left), plan=[(water.world(m.stand),m.yaw) for m in sequence])
        if not args.test or not left:
            continue
        log(field=field, start_dry=len(left), origin=origin)
        if isinstance(ref,WaterTools):
            ref.equip(nav)
        while sequence and i < args.limit and left:
            m = sequence.pop(0)
            targets = left & m.area()
            if not targets:
                continue
            if args.test == 'pour' and len(targets) > budget:
                log(paused="stamina_budget", remaining=len(left), budget=budget)
                return
            i += 1
            if m.stand != last:
                transfer(nav, water.world(m.stand), ref, args.normal)
            guard(nav,ref)
            if args.test=='pour' and not pending:
                pending = refuel(nav,ref)
            pos = dock(nav,m,ref)
            log(step=i,reuse=last==m.stand,stand=m.stand,position=pos,yaw=nav.yaw,camera=nav.camera_yaw)
            nav.runtime._foreground_input().wait(.28)
            pos, local = read(nav,kind=kind)
            region = m.area() & flowers.keys()
            if (m.area() & local.keys() != region or
                    any(local.get(c)!=flowers[c] for c in region) or
                    math.dist(pos,water.world(m.stand))>.17 or nav.yaw is None or
                    abs(math.remainder(nav.yaw-m.yaw,360))>3):
                raise ValueError("站位或植物发生变化")
            guard(nav,ref,args.output/f'{i}-before.jpg' if args.output else None)
            log(expected=len(targets))
            if args.test=='dock':
                return
            nav.controls()[1]()
            if not nav.runtime.hold_key("primary_action",.09):
                raise ValueError("输入失败")
            start = time.monotonic()
            wet = set()
            while time.monotonic()-start<2.6:
                nav.controls()[1]()
                _,local = read(nav,kind=kind)
                wet = {c for c in targets if local.get(c)==(flowers[c][0],1)}
                if wet==targets:
                    break
            log(confirmed=len(wet),delay=round(time.monotonic()-start,3))
            nav.runtime._foreground_input().wait(max(.2,1.9-(time.monotonic()-start)))
            frame = guard(nav,ref,args.output/f'{i}-after.jpg' if args.output else None)
            _,fresh=read(nav,True,kind)
            changed = water.confirmed(flowers, fresh, targets)
            if (not changed and not wet and not pending and args.allow_food and i < args.limit
                    and nav.food_vision.inspect(frame).should_eat):
                nav.runtime._foreground_input().wait(.1)
                if nav.food_vision.inspect(guard(nav,ref)).should_eat:
                    log(food="insufficient_for_batch", needed=len(targets))
                    nav.controls()[1]()
                    if not nav.runtime.press_key("food",post_delay=.1):
                        raise ValueError("快捷食物输入失败")
                    # The eating animation temporarily hides the planting toolbar.
                    wait_after_food(nav,ref)
                    pending = True
                    sequence.insert(0,m)
                    continue
            if not changed and not wet and not pending:
                state = nav.food_vision.inspect(frame)
                if state.hunger_zero or state.low_stamina_toast:
                    raise StaminaLow()
            if not changed or changed != wet:
                raise ValueError("局部反馈与复扫未确认同一批植物，停止重试")
            if pending:
                log(food="verified_by_pour")
                pending = False
            last = m.stand
            flowers = fresh
            left -= changed
            budget -= len(changed)
            if changed != targets:
                sequence.insert(0, m)
                log(replanned=len(sequence))
            log(remaining=len(left), budget=budget, cells=sorted(changed))
            yield changed,pos,fresh
        if left:
            return
        log(completed=field)
        if i >= args.limit:
            return

def main():
    global journal
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bed',type=int,required=True)
    parser.add_argument('--then', type=int, nargs='*', default=[])
    parser.add_argument('--normal', type=Path)
    parser.add_argument('--plan',type=Path)
    parser.add_argument('--reference',type=Path)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--test', choices=['dock','pour'])
    parser.add_argument('--limit',type=int,default=1)
    parser.add_argument('--stamina',type=int,default=0,help='本轮可消耗的耐力上限，试浇必须显式指定')
    parser.add_argument('--allow-food', action='store_true', help='仅本轮确认耐力不足时允许使用已配置快捷食物')
    args = parser.parse_args()
    if args.test == 'pour' and args.stamina < 1:
        parser.error("请指定可用耐力预算")
    nav = navigator(args.allow_food)
    try:
        nav.load(render=False)
        expected = water.index(o for o in nav.radar_objects if any('_3Flower_' in n for n in o['names']))
        origin, flowers = read(nav, True)
        if expected != flowers:
            raise ValueError("花株状态变化，重新扫描")
        if args.test and nav.camera_yaw is None:
            # Retry acquisition only before sending any input, on the same window and garden.
            hwnd = nav.hwnd
            for attempt in range(2):
                log(camera_rescan=attempt+1)
                nav.feed.close()
                nav = navigator(args.allow_food)
                nav.load(render=False)
                origin, fresh = read(nav,True)
                if nav.hwnd != hwnd or fresh != flowers:
                    raise ValueError("刷新相机时窗口或花田发生变化")
                if nav.camera_yaw is not None:
                    break
            else:
                raise ValueError("无法确认相机朝向")
        beds = water.beds(flowers)
        ref = None
        if args.test:
            if not args.output or not args.reference or args.limit < 1:
                raise ValueError("需要本地只浇水参考帧、输出目录和正数动作上限")
            ref = cv2.imread(str(args.reference))
            if ref is None or ref.shape[:2] != (720,1280):
                raise ValueError("只浇水参考帧无效")
            args.output.mkdir(exist_ok=False)
            journal = (args.output/'events.jsonl').open('x', encoding='utf8')
            nav.controls()
            nav.runtime._foreground_input().wait(.3)
        for _ in pours(nav,args,flowers,beds,ref):
            pass
    except Exception as exc:
        log(interrupted=str(exc))
        raise
    finally:
        if getattr(nav,"inputs",None):
            nav.inputs[2]()
        nav.feed.close()
        if journal is not None:
            journal.close()
            journal = None


if __name__=="__main__":
    main()
