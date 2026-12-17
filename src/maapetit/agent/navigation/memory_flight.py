"""Feedback during a jump. Ground contact is inferred from motion and the mesh."""
import math


class TakeoffMisaligned(ValueError):
    """Forward input released before a jump was sent."""


class Flight:
    def __init__(self, mouse=None):
        self.mouse = mouse
        self.probe = 0.
        self.ready = 0.
        self.events = []

    def prepare(self, pos, target, read, drive, release, clock):
        """Measure alignment after turning. Do not jump while still rotating."""
        if self.mouse is None:
            raise ValueError("起跳前缺少方向控制器")
        gap = math.hypot(target[0]-pos[0],target[2]-pos[2])
        start = clock()
        drive(("forward",), None)
        while True:
            p = read()
            elapsed = clock()-start
            remaining = math.hypot(target[0]-p[0],target[2]-p[2])
            if (remaining < .025 or abs(p[1]-pos[1]) > .22 or
                    math.dist(pos,p) > .55 or elapsed > .42):
                release()
                if math.dist(pos,p) > .8 or abs(p[1]-pos[1]) > .22:
                    raise ValueError("起跳前坐标不稳定，已停止")
                raise TakeoffMisaligned("起跳前未能稳定对准岸边")
            if gap < 1.8:
                if elapsed >= .09:
                    return p
                continue
            yaw = self.mouse.yaw()
            desired = math.atan2(target[0]-p[0],target[2]-p[2])
            if yaw is not None and abs(math.remainder(math.radians(yaw)-desired,math.tau)) <= .09:
                if elapsed >= .08:
                    return p
            elif elapsed >= .09 and self.mouse.sync_camera(clock()):
                self.mouse.steer(desired,clock(),True)

    def run(self, pos, target, read, drive, release, clock, grounded):
        dx, dz = target[0]-pos[0], target[2]-pos[2]
        gap = math.hypot(dx, dz)
        ux, uz = dx/gap, dz/gap
        held = ("forward",)
        start = clock()
        event = dict(start=start, origin=pos, target=target, gap=gap, peak=0., count=0)
        self.events.append(event)
        drive(held, gap)
        jump_down = forward = True
        # Limit input even when the game rejects a takeoff.
        nominal = .15 if gap < 1 else min(.58, max(.15, gap/4-.03))
        previous, last = pos, start
        steady = None
        try:
            while True:
                p = read()
                now = clock()
                elapsed = now-start
                step = math.dist(previous,p)
                if math.dist(pos,p) > 4 or step > 2:
                    raise ValueError("跳跃坐标突变，已停止")
                progress = (p[0]-pos[0])*ux + (p[2]-pos[2])*uz
                speed = ((p[0]-previous[0])*ux + (p[2]-previous[2])*uz)/max(now-last,.001)
                event["peak"] = max(event["peak"], p[1]-pos[1])
                event["count"] += 1
                lateral = (p[0]-pos[0])*uz - (p[2]-pos[2])*ux
                # Controlled experiment only. In two opposite probes the
                # camera rotated but the airborne velocity did not follow.
                if (self.probe and self.mouse and forward and gap > 1.8 and elapsed < .52
                        and progress > .25 and gap-progress > .9 and p[1]-pos[1] > .1
                        and "correction" not in event and self.mouse.sync_camera(now)):
                    aim = self.mouse.angle + math.radians(self.probe)
                    if self.mouse.steer(aim,now,True):
                        event["correction"] = [elapsed,lateral,self.probe]
                if jump_down and elapsed >= .075:
                    drive(held,None)
                    jump_down = False
                if forward and not jump_down:
                    # Use measured progress and a short braking horizon. Avoid
                    # extending the pulse on a blocked or unconfirmed takeoff.
                    predicted = progress + .08*max(0., min(speed,6.))
                    close = predicted >= gap
                    moving = gap > 1.8 and event["peak"] > .12 and speed > 1.
                    if close or elapsed >= nominal + (.10 if moving else 0.):
                        release()
                        forward = False
                        event.update(released=elapsed, along=progress, reason="range" if close else "limit")
                if not forward and elapsed >= .35 and step < .035:
                    if steady is None:
                        steady = (now,p)
                    if math.dist(steady[1],p) > .05:
                        steady = (now,p)
                    if now-steady[0] >= .12 and grounded(p):
                        event.update(end=now, landing=p, lateral=lateral)
                        self.ready = now+.38
                        return p
                else:
                    steady = None
                if elapsed > 1.85:
                    raise ValueError("未确认稳定跳跃落点，请刷新地图")
                previous, last = p, now
        finally:
            release()
