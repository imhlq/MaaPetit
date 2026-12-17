"""Long-press gathering on the island grid. A run keeps its original field boundary."""
import math
import time
from functools import lru_cache

from . import field, uproot, water


def area(cell):
    x,z,h = cell
    return {(x+i,z+j,h) for i in (-1,0,1) for j in (-1,0,1)}


def locate(pos):
    """Use the occupied cell even when travel stopped short of its centre."""
    x,y,z = pos
    return round((x-.3)/.6),round((z-.3)/.6),round(y/.6)


def _bits(mask):
    while mask:
        bit = mask & -mask
        yield bit
        mask ^= bit


def _order(points, start):
    """Shortest open walk for small covers, nearest neighbour plus 2-opt otherwise."""
    locations = [start] + [water.world(c) for c in points]
    def leg(a,b):
        return math.dist(locations[a],locations[b])

    todo = set(range(1,len(locations)))
    if len(todo) <= 10:
        @lru_cache(None)
        def shortest(a, rest):
            if not rest:
                return 0., ()
            def visit(b):
                length,path = shortest(b,rest-{b})
                return leg(a,b)+length,(b,)+path
            return min(visit(b) for b in rest)
        order = shortest(0,frozenset(todo))[1]
        shortest.cache_clear()
        return [points[i-1] for i in order]

    route = [0]
    while todo:
        b = min(todo,key=lambda x:(leg(route[-1],x),x))
        route.append(b)
        todo.remove(b)
    for _ in range(3):
        for i in range(1,len(route)-1):
            for j in range(i+1,len(route)):
                a,b,c = route[i-1],route[i],route[j]
                change = leg(a,c)-leg(a,b)
                if j+1 < len(route):
                    d = route[j+1]
                    change += leg(b,d)-leg(c,d)
                if change < -1e-6:
                    route[i:j+1] = reversed(route[i:j+1])
    return [points[i-1] for i in route[1:]]


def route_metrics(route, start, yaw=None):
    """Straight-line distance in metres and absolute steering in degrees."""
    distance = rotation = 0.
    for c in route:
        end = water.world(c)
        distance += math.dist(start,end)
        if end[0]!=start[0] or end[2]!=start[2]:
            angle = math.degrees(math.atan2(end[0]-start[0],end[2]-start[2]))
            if yaw is not None:
                rotation += abs(math.remainder(angle-yaw,360))
            yaw = angle
        start = end
    return distance,rotation


def _refine(route, start, yaw, full, bits, cells, candidates, cover):
    """Relocate two consecutive anchors together, keeping both travel metrics non-increasing."""
    cost = route_metrics(route,start,yaw)
    for i in range(len(route)-1):
        outside = sum(bits[c] for j,c in enumerate(route) if j not in (i,i+1))
        needed = full
        for b in _bits(outside):
            needed &= ~cover[b]
        # The first uncovered flower must be covered by one of the two.
        for a in _bits(candidates[needed & -needed]):
            rest = needed & ~cover[a]
            if cover[a] & outside or not rest:
                continue
            for b in _bits(candidates[rest & -rest]):
                if rest & ~cover[b] or cover[b] & (outside | a):
                    continue
                for pair in ([cells[a],cells[b]], [cells[b],cells[a]]):
                    trial = route[:i]+pair+route[i+2:]
                    score = route_metrics(trial,start,yaw)
                    if (score[0]<=cost[0]+1e-6 and score[1]<=cost[1]+1e-6
                            and (score[0]<cost[0]-1e-6 or score[1]<cost[1]-1e-6)):
                        route,cost = trial,score
    return route


def plan(targets, start, reachable, *, protected=frozenset(), blocked=frozenset(), budget=.12, yaw=None):
    """Minimum independent dominating set: a gathered flower cannot anchor a later hold.

    The proof flag applies only to the number of holds in this grid model.
    A timed-out search returns the best complete plan found, never a partial cover.
    """
    if not targets:
        return [], True
    cells = {1<<i:c for i,c in enumerate(sorted(targets))}
    bits = {c:b for b,c in cells.items()}
    cover = {}
    candidates = dict.fromkeys(cells,0)
    for b,c in cells.items():
        window = area(c)
        if c in blocked or not window.isdisjoint(protected) or not reachable(water.world(c)):
            continue
        cover[b] = sum(bits.get(t,0) for t in window)
        for t in _bits(cover[b]):
            candidates[t] |= b
    full = sum(cells)
    best = []
    seen = {}
    deadline = time.monotonic()+budget
    expired = False

    def search(rem,path):
        nonlocal best,expired
        if not rem:
            if not best or len(path)<len(best):
                best = path
            return
        if best and len(path)+1>=len(best):
            return
        # Always allow the first descent to seed a feasible cover.
        if (best or len(seen)>len(cells)) and time.monotonic()>=deadline:
            expired = True
            return
        if seen.get(rem,len(cells)+1)<=len(path):
            return
        seen[rem] = len(path)
        # Disjoint sets of possible anchors require separate presses.
        pools = sorted((candidates[t]&rem for t in _bits(rem)),key=int.bit_count)
        if not pools[0]:
            return
        used = lower = 0
        for pool in pools:
            if not pool & used:
                used |= pool
                lower += 1
        if best and len(path)+lower>=len(best):
            return
        p = water.world(cells[path[-1]]) if path else start
        for b in sorted(_bits(pools[0]),key=lambda b:(
                -(cover[b]&rem).bit_count(),math.dist(p,water.world(cells[b])),b)):
            search(rem & ~cover[b],path+[b])
            if expired or (best and len(path)+lower>=len(best)):
                break

    search(full,[])
    if not best:
        raise ValueError("未找到覆盖整片花田的可达拾取路线")
    route = _order([cells[b] for b in best],start)
    # Swap equivalent anchors to reduce walking while keeping every anchor
    # outside the footprint of the others. No turn is needed to pick.
    for i,c in enumerate(route):
        others = set(route)-{c}
        required = set(targets).difference(*(area(o) for o in others))
        prev = start if not i else water.world(route[i-1])
        def cost(x):
            pos = water.world(x)
            return math.dist(prev,pos) + (math.dist(pos,water.world(route[i+1])) if i+1<len(route) else 0.)
        route[i] = min((x for x in area(c) if bits.get(x) in cover and
                        area(x).isdisjoint(others) and required<=area(x)),
                       key=lambda x:(cost(x),x))
    return _refine(route,start,yaw,full,bits,cells,candidates,cover),not expired


def harvest_bed(nav, targets, protected, read, report, *, hold=.85):
    left = set(targets)
    for changed in presses(nav, targets, protected, read, report, hold=hold):
        left -= changed
    return left


def presses(nav, targets, protected, read, report, *, hold=.85):
    """Read returns (avatar position, current mature cells). Never expand the task."""
    _,check,release,_ = nav.controls()
    detector = field.pickup_detector(nav)
    rt = nav.runtime
    wait = rt._foreground_input().wait
    blocked = set()
    left = set(targets)
    route = []
    optimal = False
    @lru_cache(None)
    def reachable(p):
        hits = nav.graph._nearest(p,.10)
        return bool(hits and math.dist(p,hits[0][1]) < .10)

    for _ in range(2*len(targets)+3):
        check()
        if not left:
            return
        p, live = read()
        if not left <= live:
            raise ValueError("花田目标发生变化，请重新核对")
        outside = (live-targets) | protected
        started = time.perf_counter()
        reuse = bool(route) and all(c in left and area(c).isdisjoint(outside) for c in route)
        if not reuse:
            route,optimal = plan(left,p,reachable,protected=outside,blocked=blocked,yaw=getattr(nav,"yaw",None))
        stand = route[0]
        report(stand=stand,remaining=len(left),planned=len(route),optimal=optimal,reused=reuse,
               planning_ms=round((time.perf_counter()-started)*1000,2))
        goal = water.world(stand)
        if locate(p)!=stand:
            try:
                nav.approach(dict(ground=goal,xyz=goal,arrival_radius=.35),lambda _:None)
            finally:
                nav.travel = None
                release()
            wait(.22)
        check()
        p, before = read()
        actual = locate(p)
        window = area(actual)
        expected = window & left & before
        if (actual!=stand or actual not in expected or
                not window.isdisjoint(outside | (before-targets))):
            blocked.add(stand)
            route.clear()
            report(rejected=stand,actual=actual)
            continue
        for _ in range(3):
            check()
            hit = detector.detect(rt.capture())
            if hit and hit.label=="拾取":
                break
            wait(.12)
        else:
            blocked.add(stand)
            route.clear()
            report(no_prompt=stand,actual=actual)
            continue
        check()
        p = nav.sample()
        if locate(p)!=actual:
            continue
        yaw = getattr(nav,"yaw",None)
        if not rt.hold_key("interact",hold):
            raise ValueError("拾取输入失败")
        # Require repeat observations: an animation can temporarily hide a plant.
        changed = set()
        for _ in range(6):
            wait(.16)
            check()
            _,after = read()
            gone = before-after
            if gone and gone==changed:
                break
            changed = gone
        else:
            raise ValueError("未确认花株变化，停止重复输入")
        centers = sorted(c for c in window & left if area(c)&left==changed)
        report(held=hold,actual=actual,pos=p,yaw=yaw,centers=centers,
               expected=sorted(expected),removed=sorted(changed))
        if changed-targets:
            raise ValueError("花田外目标发生变化，停止拾取")
        if not centers:
            raise ValueError("实际采摘范围与已验证的花株覆盖范围不符")
        route = route[1:] if changed==expected else []
        left -= changed
        yield changed


def mature(nav):
    return {water.cell(o["xyz"]): o["id"] for o in nav.flowers
            if o["id"] in nav.flower_plants and o["state"].get("budFlag") == 0}


class IslandHarvest:
    """Freeze cultivar membership before either action can change bed topology."""

    def __init__(self, nav, mode):
        if nav.island.get("sceneOnly", True):
            raise ValueError("请在本星室外确认当前场景后再采花")
        self.nav = nav
        self.mode = mode
        flowers = uproot.garden(nav)
        # Count buds toward connectivity before selecting ripe targets or removing hybrids.
        beds = water.beds(flowers)
        ripe = mature(nav)
        self.ripe = {c: ripe[c] for bed in beds for c in bed if c in ripe}
        self.digs = uproot.targets(nav, flowers, beds) if mode != "none" else []
        if mode == "before":
            for stop in self.digs:
                self.ripe.pop(water.cell(stop["xyz"]), None)
        self.left = set(self.ripe)
        self.beds = [b & self.left for b in beds if b & self.left]
        self.batch = None
        self.route = None
        self.holds = 0
        self.collecting = bool(self.left) and (mode != "before" or not self.digs)
        self.dig_total = len(self.digs)

    def read(self):
        with field.scanning(self.nav, "garden"):
            pos = self.nav.sample()
            if self.nav.flowers is None:
                raise ValueError("花田读取中断")
            water.index(self.nav.flowers)
            current = mature(self.nav)
        if any(current.get(c) != self.ripe[c] for c in self.left if c in current):
            raise ValueError("采花目标品种已变化，请重新扫描")
        # Incidental wildflowers must neither block a stand nor invalidate a successful hold.
        return pos, current.keys() & self.ripe.keys()

    def pick(self):
        nav = self.nav
        if self.route is None:
            pos, live = self.read()
            if not self.left <= live:
                raise ValueError("待采花株发生变化，请重新扫描")
            self.batch = min((b for b in self.beds if b & self.left),
                             key=lambda b: min(math.dist(pos, water.world(c)) for c in b & self.left))
            self.route = presses(nav, self.batch & self.left, set(), self.read, nav.report)
        changed = next(self.route, None)
        if not changed:
            raise ValueError("当前花田仍有未完成的采摘目标")
        self.holds += 1
        self.left -= changed
        if not self.left.intersection(self.batch):
            self.route = None

    def recheck(self, stops):
        """A harvested plant must now match its own catalog bud at the original cell."""
        nav = self.nav
        flowers = uproot.garden(nav)
        verified = []
        for stop in stops:
            c = water.cell(stop["xyz"])
            ident = stop["id"]
            expected = nav.flower_buds.get(ident) if c in self.ripe else ident
            if expected and flowers.get(c, (None,))[0] == expected and nav.flower_variants.get(expected):
                verified.append(dict(stop, id=expected, name=nav.flower_names.get(expected) or str(expected)))
        return verified
