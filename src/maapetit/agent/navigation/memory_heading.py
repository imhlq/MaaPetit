"""Mouse steering. Angles in radians except native avatar yaw and measured gain."""
import math


class MouseHeading:
    def __init__(self, turn, yaw, gain, camera=None):
        self.camera = camera
        self.direct = 0
        if not math.isfinite(gain) or not .01 <= gain <= .25:
            raise ValueError("无效的转镜标定值")
        self.turn = turn
        self.yaw = yaw
        self.gain = math.radians(gain)
        self.angle = None
        self.last_turn = -math.inf
        self.confirmed = False
        self.commands = []
        self.errors = []
        self.previous = None

    def sync_camera(self, now):
        value = self.camera() if self.camera else None
        self.confirmed = False
        if value is None or not math.isfinite(value):
            return False
        measured = math.radians(value)
        elapsed = now-self.last_turn
        # Accept an early observation only if it agrees with the commanded
        # rotation. An old camera frame must not undo the previous correction.
        if elapsed >= .065 or (elapsed >= .025 and self.angle is not None and
                abs(math.remainder(measured-self.angle, math.tau)) <= math.radians(.6)):
            self.angle = measured
            self.confirmed = True
            self.direct += 1
        return True

    def observed(self):
        yaw = self.yaw()
        if yaw is None or not math.isfinite(yaw):
            raise ValueError("人物朝向不可用，已停止")
        return math.radians(yaw)

    def acquire(self, pos, drive, read, release, clock):
        # Static avatar yaw need not follow the camera. A forward pulse
        # identifies the current basis even when a bank prevents translation.
        start = clock()
        if self.sync_camera(start) and self.angle is not None:
            return pos
        last = None
        drive(("forward",), None)
        try:
            while clock()-start < .48:
                p = read()
                if math.dist(p, pos) > .85 or abs(p[1]-pos[1]) > .18:
                    raise ValueError("方向标定时位移异常")
                if self.yaw() is None:
                    last = None
                    continue
                yaw = self.observed()
                if (last is not None and clock()-start >= .14
                        and abs(math.remainder(yaw-last, math.tau)) < math.radians(.6)):
                    self.angle = yaw
                    return p
                last = yaw
        finally:
            release()
        raise ValueError("人物朝向未稳定，已停止")

    def observe(self, now, held_since):
        actual = self.observed()
        start = max(self.last_turn, held_since)
        previous = self.previous
        self.previous = (now, actual)
        # A 180-degree turn takes several samples even after camera input
        # finishes. Only use settled forward facing as a camera observation.
        if now-start < .12 or previous is None or previous[0] < start:
            return
        if abs(math.remainder(actual-previous[1], math.tau)) > math.radians(.6):
            if now-start > .55:
                raise ValueError("人物方向持续变化，已停止")
            return
        if self.angle is None:
            raise ValueError("未标定初始方向")
        error = math.remainder(actual-self.angle, math.tau)
        self.errors.append(round(math.degrees(error), 2))
        if abs(error) > math.radians(30):
            raise ValueError("转镜方向偏差过大，请重新标定")
        self.angle = actual

    def steer(self, target, now, jump):
        heading = self.angle
        if heading is None:
            raise ValueError("未标定初始方向")
        delta = math.remainder(target-heading, math.tau)
        if abs(delta) <= math.radians(.45 if jump else 1.2):
            return False
        # Bound both mouse displacement and commanded rotation per sample.
        limit = min(420, int(math.radians(23)/self.gain))
        dx = max(-limit, min(limit, round(delta/self.gain)))
        self.turn(dx)
        self.confirmed = False
        self.angle = math.remainder(heading+dx*self.gain, math.tau)
        self.last_turn = now
        self.commands.append(dx)
        return True
