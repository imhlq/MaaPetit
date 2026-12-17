"""Follow radar portals with continuous, cancellable foreground input."""
import math
import time
from concurrent.futures import ThreadPoolExecutor, wait

from .memory_motion import Reroute, distance as horizontal
from .memory_flight import TakeoffMisaligned

DIRECTIONS = (("forward",), ("forward", "right"), ("right",), ("backward", "right"),
              ("backward",), ("backward", "left"), ("left",), ("forward", "left"))
STEP = math.pi / 4


def bearing(p, q):
    return math.atan2(q[0] - p[0], q[2] - p[2])


def steering(pos, start, target):
    """Aim a short distance along the segment to bound eight-way steering drift."""
    dx, dz = target[0]-start[0], target[2]-start[2]
    length = math.hypot(dx, dz)
    if length < 1.45:
        return bearing(pos, target)
    along = ((pos[0]-start[0])*dx+(pos[2]-start[2])*dz)/length
    t = min(1., (max(0., along)+1.45)/length)
    return bearing(pos, (start[0]+t*dx, 0., start[2]+t*dz))


def waypoints(plan):
    path = plan["route"]
    jumps = {j["index"] for j in plan["jumps"]}
    for i, target in enumerate(path[1:]):
        if i+2 < len(path) and i not in jumps and i+1 not in jumps:
            a, b = path[i], path[i+2]
            if math.dist(a, target) + math.dist(target, b) - math.dist(a, b) < 1e-6:
                continue
        yield target, i in jumps, i+1 in jumps, i+2 == len(path)


def guarded_sample(pool, sample, check):
    # Never let a stalled native pipe leave a movement key down.
    pending = pool.submit(sample)
    limit = time.monotonic() + .5
    while not pending.done():
        check()
        if time.monotonic() >= limit:
            raise ValueError("坐标读取超时，已停止，请刷新地图")
        wait([pending], timeout=.012)
    check()
    return pending.result()


def resync_walk(travel, old, suspect, target, read, check):
    """Keys are up. Accept a reverted outlier or verified progress along this leg."""
    check()
    time.sleep(.14)
    first = read()
    time.sleep(.08)
    check()
    pos = read()
    reverted = math.dist(old,pos) <= .5
    advanced = (math.dist(suspect,pos) <= .8 and horizontal(old,pos) <= 4
                and horizontal(pos,target) < horizontal(old,target)
                and travel.visible and travel.visible(old,pos,[]))
    if (math.dist(first,pos) > .18 or not travel.grounded(pos)
            or not (reverted or advanced)):
        raise ValueError("坐标突变，无法确认原路线，导航已停止")
    return pos


def follow(plan, sample, drive, check, release, *, clock=time.monotonic, travel=None):
    limit = clock()+540
    def expires(route):
        return min(limit, clock()+18+route["distance"]*1.5+3*len(route["jumps"]))

    deadline = expires(plan)
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        def read():
            return guarded_sample(pool, sample, check)

        goal = plan["route"][-1]
        heading = None
        while True:
            try:
                end = _leg(plan, read, drive, check, release, clock, deadline, heading, travel)
                if horizontal(end,goal) > .32 or abs(end[1]-goal[1]) > .32:
                    raise ValueError("未到达原目标位置或高度，已停止")
                return end
            except Reroute as event:
                release()
                check()
                time.sleep(.14)
                pos = read()
                if travel is None or clock() >= deadline or horizontal(pos, event.pos) > .8:
                    raise ValueError("无法安全重新规划")
                if event.reason == "takeoff":
                    if not travel.grounded or not travel.grounded(pos) or abs(pos[1]-event.pos[1])>.22:
                        raise ValueError("起跳前坐标不稳定，已停止")
                    if travel.crossings and event.lip is not None:
                        travel.crossings.record(event.lip,event.target,False)
                # Do not reuse a bearing that just drove away from its waypoint.
                heading = None if event.reason == "bearing" else event.heading
                def refresh():
                    for _ in range(3):
                        check()
                        time.sleep(.04)
                    if clock() >= deadline:
                        raise ValueError("等待绕行超时，已停止")
                    return read()

                plan = travel.recover(event, pos, goal, check, refresh)
                # A walk around a river may be much longer than the failed shortcut.
                if travel.crossings and travel.crossings.blocked:
                    deadline = max(deadline, expires(plan))
    finally:
        release()
        pool.shutdown(wait=False, cancel_futures=True)


def calibrate_edge(pos, read, drive, release, clock):
    """Measure the camera basis before a jump with no walk-in distance."""
    probes = []
    for k in (4, 2, 6, 0):
        anchor = pos
        since = clock()
        drive(DIRECTIONS[k], None)
        try:
            while clock()-since < .28 and horizontal(pos, anchor) < .26:
                pos = read()
        finally:
            release()
        time.sleep(.09)
        pos = read()
        if abs(pos[1]-anchor[1]) > .32 or horizontal(anchor,pos) > .95:
            raise ValueError("起跳前坐标不稳定，已停止")
        if horizontal(pos,anchor) >= .21:
            return pos, bearing(anchor,pos)-k*STEP
        if horizontal(anchor,pos) >= .08 and abs(pos[1]-anchor[1]) <= .05:
            probes.append((k, bearing(anchor,pos)-k*STEP))
    # A tiny platform may stop every probe short. Two perpendicular inputs
    # must independently agree on the camera basis before a jump is allowed.
    pairs = [(abs(delta), angle+delta/2)
             for k, angle in probes for other, reference in probes
             if (k-other) % 4 == 2
             for delta in [math.remainder(reference-angle, math.tau)]]
    if pairs:
        error, estimate = min(pairs)
        if error <= math.radians(18):
            return pos, math.remainder(estimate, math.tau)
    return pos, None


def lookahead(travel, pos, steps, index):
    """Advance only through visible walking legs. Never skip a takeoff or jump."""
    if travel is None or travel.visible is None:
        return index
    last = index
    for i in range(index, min(index+6, len(steps)-1)):
        p, jump, lip, final = steps[i]
        if jump or lip or final or steps[i+1][1] or horizontal(pos,p) > 2.5:
            break
        last = i+1
    if last == index:
        return index
    zones = travel.exclusions + [(a,1.02) for a in travel.actors]
    for i in range(last,index,-1):
        if travel.visible(pos,steps[i][0],zones):
            travel.skipped += i-index
            return i
    return index


def landing(travel, start, pos, target, new, heading, retried, read):
    """Classify a settled landing once. Return position and whether to retry a step."""
    gap = horizontal(pos,target)
    step = .45 < abs(target[1]-pos[1]) < .78
    measured = travel is not None and travel.flight is not None
    history = travel.crossings if travel else None
    if not measured and (abs(new[1]-target[1]) > .32 or horizontal(new,target) > 1.15):
        time.sleep(.18)
        settled = read()
        if math.dist(settled,new) >= .075:
            raise ValueError("未确认跳跃落点，已停止")
        new = settled
    moved, miss = horizontal(pos,new), horizontal(new,target)
    rise = abs(new[1]-pos[1])
    wrong_floor = abs(new[1]-target[1]) > .32
    grounded = measured or bool(travel and travel.grounded and travel.grounded(new))
    if step and not retried and moved <= .78 and rise < .08 and .05 < miss <= .85:
        return new, True
    bank = (gap > 1.8 and abs(target[1]-pos[1]) < .28 and rise < .2 and
            ((measured and travel.flight.events[-1]["peak"] < .1 and miss > .55)
             or (moved < gap*.55 and miss > gap*.65)))
    if not wrong_floor and miss <= 1.15 and not bank:
        if history and grounded and math.dist(new,target) <= .32 and moved >= gap*.6:
            history.record(start,target,True)
        return new, False
    reason, zones = None, []
    if travel and bank:
        reason = "bank"
        zones = [(tuple((a+b)/2 for a,b in zip(pos,target)),.7)]
    elif grounded:
        if step and rise < .1 and moved < 1.8:
            reason, zones = "ledge", [(pos,.38)]
        elif wrong_floor and rise > .32 and (measured or (.5 <= rise <= .7 and moved >= .6)):
            reason = "terrace" if not step else "ledge"
            zones = [(pos,.38)] if step else []
        elif moved >= .6 and abs(new[1]-target[1]) <= .22 and miss <= 3.2:
            reason = "landing"
    if reason:
        if history and reason != "landing":
            history.record(start,target,False)
        raise Reroute(reason,new,target,heading,zones)
    if travel and travel.grounded and not grounded:
        raise ValueError("落点稳定但当前地图未覆盖脚下地面，请刷新地图")
    raise ValueError("未确认跳跃落点，已停止")


def _leg(plan, read, drive, check, release, clock, deadline, heading, travel):
    pos = read()
    start = plan["route"][0]
    if horizontal(pos, start) > .5 or abs(pos[1]-start[1]) > .45:
        raise ValueError("起点发生变化，请重新选点")
    current = None
    total = 0.
    suspect = None
    mouse = travel.mouse if travel is not None else None
    if mouse is not None:
        if mouse.angle is None or heading is None:
            pos = mouse.acquire(pos, drive, read, release, clock)
        heading = mouse.angle
    steps = list(waypoints(plan))
    if steps and steps[0][1]:
        steps.insert(0,(start,False,True,False))
    resume = -1
    for index, (target, jump, lip, final) in enumerate(steps):
        if index < resume:
            continue
        leg_start = steps[index-1][0] if index else start
        if index == resume:
            leg_start = pos
        retried = False
        best = math.inf
        progress = clock()
        tolerance = .24 if lip else .32 if final else .37
        while True:
            check()
            now = clock()
            if not jump and travel is not None and travel.yield_ground:
                travel.yield_ground(pos,now)
            gap = horizontal(pos, target)
            if not (jump or lip or final) and gap <= 2.5:
                ahead = lookahead(travel,pos,steps,index)
                if ahead > index:
                    resume = ahead
                    break
            if heading is None and ((lip and gap <= tolerance) or
                                    (travel is not None and current is not None and now-since > .32)):
                # A blocked initial W probe says nothing about the camera bearing.
                # Calibrate in another direction before treating it as a blocked route.
                release()
                current = None
                pos, heading = calibrate_edge(pos, read, drive, release, clock)
                if heading is None:
                    if travel is not None and gap > tolerance:
                        raise Reroute("stuck", pos, target, None, [])
                    raise ValueError("起跳前无法测得行走方向")
                progress, best = clock(), math.inf
                continue
            if gap <= tolerance and abs(pos[1]-target[1]) <= .32:
                if final and travel is not None:
                    travel.pace.slow(now)
                if final and current is not None:
                    release()
                    current = None
                    time.sleep(.14)
                    pos = read()
                    continue
                break
            if gap < best - .07:
                best, progress = gap, now
            if now >= deadline or total > plan["distance"]*1.65+3 or (travel is None and now-progress > 1.35):
                raise ValueError("未能持续接近目标，已停止，请检查障碍或重新选点")
            if gap < .025 or (not jump and gap < .6 and abs(pos[1]-target[1]) > .48):
                raise ValueError("角色高度与路线不符，请刷新地图")
            if jump and heading is None:
                raise ValueError("缺少起跳前的行走距离，请退后再试")
            angle = bearing(pos, target) if jump else steering(pos, leg_start, target)
            k = 0 if mouse or heading is None else round((angle-heading)/STEP) % 8
            if mouse is None and current is not None and heading is not None and not jump:
                # Hysteresis at sector boundaries avoids alternating keys on straight runs.
                if abs(math.remainder(angle-heading-current*STEP, math.tau)) < STEP*.61:
                    k = current
            if travel is not None:
                if gap > best + .95 and now-progress > .4:
                    travel.pace.slow(now)
                    raise Reroute("bearing", pos, target, None, [])
                travel.before_move(pos, steps, index, now, heading, now-progress > 1.35)
            if mouse is not None:
                direct = mouse.sync_camera(now)
                if not direct and mouse.yaw() is None:
                    release()
                    current = None
                    for _ in range(3):
                        pos = read()
                        if mouse.yaw() is not None:
                            break
                    else:
                        raise ValueError("人物朝向不可用，已停止")
                    continue
                if current is not None and not direct:
                    mouse.observe(now, since)
                delta = abs(math.remainder(angle-mouse.angle, math.tau))
                if current is not None and delta > math.radians(35):
                    release()
                    current = None
                turned = mouse.steer(angle, now, jump)
                heading = mouse.angle
                if turned and (jump or delta > math.radians(35)):
                    pos = read()
                    continue
            if jump and mouse is not None and travel.flight is not None:
                if now < travel.flight.ready or now-mouse.last_turn < .065:
                    release()
                    current = None
                    pos = read()
                    continue
                try:
                    pos = travel.flight.prepare(pos,target,read,drive,release,clock)
                except TakeoffMisaligned as exc:
                    raise Reroute("takeoff",pos,target,None,[],lip=leg_start) from exc
                gap = horizontal(pos,target)
                new = travel.flight.run(pos,target,read,drive,release,clock,travel.grounded)
            else:
                if k != current or jump:
                    current, since, anchor = k, now, pos
                    suspect = None
                    drive(DIRECTIONS[k], gap if jump else None)
                new = read()
            moved = horizontal(pos, new)
            total += moved
            if moved > (4 if jump else 2):
                release()
                if jump or travel is None or not travel.grounded:
                    raise ValueError("坐标突变，导航已停止")
                travel.pace.slow(clock())
                stable = resync_walk(travel, pos, new, target, read, check)
                if horizontal(stable,target) <= tolerance and abs(stable[1]-target[1]) <= .32:
                    pos, current = stable, None
                    continue
                raise Reroute("resync", stable, target, None, [])
            if jump:
                new, retry = landing(travel,leg_start,pos,target,new,heading,retried,read)
                if retry:
                    retried, current, pos, progress = True, None, new, clock()
                    continue
                # Downhill momentum can carry us straight to the next lip.
                # Do not backtrack to a nominal landing and reverse mid-jump.
                if not final:
                    next_point, next_jump, next_lip, _ = steps[index+1]
                    if (not next_jump and next_lip and horizontal(new,next_point) <= .24
                            and abs(new[1]-next_point[1]) <= .25):
                        pos, current = new, None
                        break
                jump, current, progress = False, None, clock()
                steps[index] = target, False, lip, final
            elif mouse is None and horizontal(anchor, new) >= .24 and clock()-since >= .09:
                measured = bearing(anchor, new)-k*STEP
                if heading is None:
                    heading = measured
                else:
                    error = math.remainder(measured-heading, math.tau)
                    if abs(error) < .55:
                        heading += .22*error
                        suspect = None
                    elif (suspect is not None and abs(math.remainder(measured-suspect, math.tau)) < .23
                          and horizontal(new,target) > best+.08):
                        # A single deflection could be a wall. Two consistent windows
                        # of wrong-way movement indicate a stale camera basis.
                        heading = measured
                        suspect = None
                    else:
                        suspect = measured
                anchor, since = new, clock()
            pos = new
    check()
    return pos
