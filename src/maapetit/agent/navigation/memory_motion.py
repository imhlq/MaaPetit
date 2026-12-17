"""Travel decisions based on radar distances, with no window or input dependencies."""
import math
import time


def distance(a, b):
    return math.hypot(a[0]-b[0], a[2]-b[2])


def corridor(a, b, p, radius):
    """Distance along a leg to a blocker, ignoring objects behind or on another floor."""
    dx, dz = b[0]-a[0], b[2]-a[2]
    length = math.hypot(dx, dz)
    if length < .001:
        return math.inf
    along = ((p[0]-a[0])*dx+(p[2]-a[2])*dz)/length
    t = min(1., along/length)
    if along <= 0 or abs(a[1]+t*(b[1]-a[1])-p[1]) > .43:
        return math.inf
    if math.hypot(p[0]-a[0]-t*dx, p[2]-a[2]-t*dz) < radius:
        return along
    return math.inf


def runway(pos, steps, index):
    """Look beyond mesh seams, stopping at a turn, jump or destination."""
    start = pos
    length = 0.
    initial = None
    for i in range(index, len(steps)):
        b, jump, lip, final = steps[i]
        if jump:
            break
        gap = distance(start, b)
        if gap > .06:
            angle = math.atan2(b[0]-start[0], b[2]-start[2])
            if initial is None:
                initial = angle
            if abs(math.remainder(angle-initial, math.tau)) > .42:
                break
            length += gap
        if lip or final or length >= 7:
            break
        start = b
    return length


class Pace:
    def __init__(self, toggle):
        self.toggle = toggle
        self.fast = False
        self.anchor = None
        self.last = -math.inf
        self.speed = None
        self.events = []
        self.open_since = None

    def update(self, pos, now, room, *, sprint_room=4.6):
        # Sprint is a toggle. Reconcile with measured motion before turning it on.
        if self.anchor is None:
            self.anchor = pos, now
        a, start = self.anchor
        if now-start >= .24:
            self.speed = distance(pos, a)/(now-start)
            self.anchor = pos, now
            if now-self.last > .48:
                if self.speed > 3.58:
                    self.fast = True
                elif 2.1 < self.speed < 3.28:
                    self.fast = False
        if room < sprint_room:
            self.open_since = None
        elif self.open_since is None:
            self.open_since = now
        # Don't send adjacent opposite toggles on a transient change of bearing.
        # At sprint speed this leaves over a metre for the final approach.
        if room < 2.35 and self.fast and now-self.last >= .28:
            self.slow(now)
        elif (self.open_since is not None and now-self.open_since >= .2
              and not self.fast and now-self.last >= 1.1
              and self.speed is not None and 2.1 < self.speed < 3.28):
            self.switch(True, now)

    def switch(self, fast, now):
        self.toggle()
        self.fast, self.last = fast, now
        self.open_since = None
        self.events.append(("sprint" if fast else "brake", self.speed))
        self.anchor = self.speed = None

    def slow(self, now):
        if self.fast:
            self.switch(False, now)
        self.anchor = self.speed = self.open_since = None


class Reroute(Exception):
    def __init__(self, reason, pos, target, heading, blockers, *, lip=None):
        super().__init__(reason)
        self.reason, self.pos, self.target = reason, pos, target
        self.heading, self.blockers = heading, blockers
        self.lip = lip


class Travel:
    def __init__(self, toggle, planner, hazards=(), grounded=None):
        self.mouse = None
        self.flight = None
        self.pace = Pace(toggle)
        self.planner = planner
        self.hazards = {}
        for p in hazards:
            self.hazards.setdefault((p[0]//7, p[2]//7), []).append(p)
        self.yield_ground = None
        self.grounded = grounded
        self.actors = []
        self.previous = None
        self.exclusions = []
        self.crossings = None
        self.visible = None
        self.skipped = 0
        self.replans = []
        self.checkpoint = None
        self.checkpoint_index = 0

    def observe(self, actors, now):
        self.actors = list(actors)
        if self.previous:
            old, stamp = self.previous
            dt = now-stamp
            if .025 <= dt <= .2 and old:
                for p in actors:
                    q = min(old, key=lambda v: math.dist(v, p))
                    speed = math.dist(p, q)/dt
                    if .25 < speed < 5:
                        scale = min(.32, .85/speed)/dt
                        self.actors.append(tuple(x+(x-y)*scale for x, y in zip(p, q)))
        self.previous = actors, now

    def before_move(self, pos, steps, index, now, heading, stalled):
        target, jump, _, _ = steps[index]
        room = runway(pos, steps, index) if heading is not None else 0.
        blockers = []
        x, z = pos[0]//7, pos[2]//7
        nearby = [p for i in (x-1, x, x+1) for j in (z-1, z, z+1)
                  for p in self.hazards.get((i, j), ())
                  if abs(p[0]-pos[0]) < 7 and abs(p[2]-pos[2]) < 7]
        start, traveled = pos, 0.
        for i in range(index, len(steps)):
            end, leap, lip, final = steps[i]
            if leap and i != index:
                break
            for p in nearby:
                room = min(room, traveled + corridor(start, end, p, 1.05))
            for p in self.actors:
                room = min(room, traveled + corridor(start, end, p, 1.45))
                if traveled + corridor(start, end, p, .78) < (4.2 if jump else 2.45):
                    if (p, 1.02) not in blockers:
                        blockers.append((p, 1.02))
            traveled += distance(start, end)
            if leap or lip or final or traveled > 5.8:
                break
            start = end
        if stalled or blockers:
            self.pace.slow(now)
            raise Reroute("actor" if blockers else "stuck", pos, target, heading, blockers)
        self.pace.update(pos, now, room)
        if jump:
            self.pace.slow(now)

    def recover(self, event, pos, goal, check, refresh=None):
        # Renew the local recovery budget only at a new low distance to
        # the original destination. Backtracking cannot keep a loop alive.
        remaining = max(math.dist(event.pos,goal), math.dist(pos,goal))
        if self.checkpoint is None:
            self.checkpoint = remaining
        elif remaining <= self.checkpoint-4.:
            self.checkpoint = remaining
            self.checkpoint_index = len(self.replans)
        if len(self.replans)-self.checkpoint_index >= 5:
            raise ValueError("多次绕行仍未有效接近目标，已停止")
        if event.reason == "stuck":
            gap = distance(event.pos, event.target)
            if gap < .02:
                raise ValueError("无法确定阻挡方向")
            # A synthetic disk must leave both the real position and goal usable.
            # Only shrink the inferred obstruction; never shrink a live actor.
            reach = min(.95, gap, distance(pos, goal)*.5)
            d = reach/gap
            center = tuple(a+(b-a)*d for a, b in zip(event.pos, event.target))
            radius = min(.76, distance(pos,center)*.82, distance(center,goal)*.78)
            if radius < .1:
                raise ValueError("距目标太近，无法可靠定位阻挡")
            self.exclusions.append((center, radius))
        if event.reason in ("bank", "ledge") and self.crossings is None:
            self.exclusions.extend(event.blockers)
        zones = self.exclusions + (event.blockers if event.reason == "actor" else [])
        plan = self.planner(pos, goal, zones, check)
        # A passing actor can temporarily close the only exit or cover the
        # goal. Keep keys up and replan only when the live observation changes.
        if event.reason == "actor" and not plan and refresh is not None:
            # A walking visitor can occupy the destination for several seconds.
            # Bound both elapsed time and observations, including planner time.
            until = time.monotonic()+4.
            for _ in range(32):
                if time.monotonic() >= until:
                    break
                check()
                current = refresh()
                if math.dist(current, pos) > .25:
                    raise ValueError("等待绕行时角色位置变化，已停止")
                updated = self.exclusions + [(p, 1.02) for p in self.actors]
                if updated != zones:
                    zones = updated
                    plan = self.planner(current, goal, zones, check)
                    if plan:
                        break
        if not plan and event.reason == "actor":
            raise ValueError("角色仍在占道，没有可用绕行路线，已停止")
        if not plan and self.crossings is not None and self.crossings.blocked:
            raise ValueError("已排除失败跳点，当前地图没有可用绕行路线")
        if not plan or math.dist(plan["route"][-1], goal) > .05:
            raise ValueError("障碍物附近没有可用绕行路线，已停止")
        self.replans.append((event.reason, plan["distance"]))
        return plan
