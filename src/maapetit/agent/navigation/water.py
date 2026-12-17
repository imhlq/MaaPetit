"""Grid coverage for flower beds. Dry cells and bed membership are distinct."""
import math
import time
from dataclasses import dataclass
from itertools import groupby, permutations

Cell = tuple[int, int, int]
DIRECTIONS = ((0, 1), (1, 0), (0, -1), (-1, 0))


def world(c: Cell) -> tuple[float, float, float]:
    x, z, level = c
    return round(.6*x+.3, 2), round(.6*level, 2), round(.6*z+.3, 2)


def cell(xyz) -> Cell:
    x, y, z = xyz
    key = round((float(x)-.3)/.6), round((float(z)-.3)/.6), round(float(y)/.6)
    if math.dist(world(key), xyz) > .08:
        raise ValueError("花株不在已标定网格内")
    return key


def index(flowers):
    result = {}
    for o in flowers:
        c = cell(o["xyz"])
        state = o.get("state") or {}
        flag = state.get("waterFlag")
        if c in result or flag not in (0, 1):
            raise ValueError("花株重叠或水分状态未确认")
        result[c] = (o["id"], flag)
    return result


def flower_catalog(tables):
    """Map plants and buds to the same cultivar. Colour tags also occur on ordinary flowers."""
    rows = tables.get("flowers", {}).get("rows", [])
    plants = {r["plant"] for r in rows if r.get("product") and r.get("flower")}
    variants = {r["id"]: "杂交花" in (r.get("tags13") or "").split(",")
                for r in tables.get("items", {}).get("rows", [])
                if r["id"] in plants}
    for r in rows:
        if r.get("bud") and r["plant"] in variants:
            variants[r["bud"]] = variants[r["plant"]]
    return plants, variants


def classify_bed(bed, flowers, variants):
    """Use all visible members, including buds and watered plants, before filtering targets."""
    hybrid = ordinary = 0
    for c in bed:
        flag = variants.get(flowers[c][0])
        if flag is True:
            hybrid += 1
        elif flag is False:
            ordinary += 1
    total = len(bed)
    # An unknown cultivar only blocks classification if it could change the majority.
    kind = None
    if hybrid * 2 > total:
        kind = "mutant"
    elif total and ordinary * 2 >= total:
        kind = "ordinary"
    return dict(bedType=kind, ordinary=ordinary, hybrid=hybrid, unknown=total-ordinary-hybrid)


def crop_index(crops, seeds):
    """Keep non-growing forms as occupied cells, without targeting them."""
    plots = {}
    seedlings = set()
    for o in crops:
        c = cell(o["xyz"])
        ident = o["id"]
        if c in plots:
            raise ValueError("种植格重叠，请刷新地图")
        if ident not in seeds:
            plots[c] = (ident, 1)
            continue
        state = o.get("state") or {}
        # A local pour clears raw60 while waterFlag stays 0. Visitor droplets set waterFlag.
        flag = state.get("waterFlag")
        dry = state.get("raw60")
        if (state.get("seed") != seeds[ident] or (flag,dry) not in ((0,1),(0,0),(1,0))):
            raise ValueError("幼苗种子或水分标记不一致，请刷新地图")
        plots[c] = (ident,int(dry == 0))
        seedlings.add(c)
    return plots,seedlings


def beds(flowers, *, minimum=3):
    left = set(flowers)
    result = []
    while left:
        todo = [left.pop()]
        for x, z, h in todo:
            for i in (-1, 0, 1):
                for j in (-1, 0, 1):
                    q = x+i, z+j, h
                    if q in left:
                        todo.append(q)
                        left.remove(q)
        if len(todo) >= minimum:
            result.append(set(todo))
    return sorted(result, key=lambda a: (-len(a), min(a)))


@dataclass(frozen=True, order=True)
class Pour:
    stand: Cell
    yaw: int

    def area(self) -> set[Cell]:
        x, z, h = self.stand
        if self.yaw not in (0, 90, 180, 270):
            raise ValueError("未标定的浇水方向")
        dx, dz = DIRECTIONS[self.yaw//90]
        return {(x+i*dx-j*dz, z+i*dz+j*dx, h) for i in (1, 2) for j in (-1, 0, 1)}


def options(targets, flowers, reachable, *, standable=frozenset()):
    choices = {}
    valid = {}
    for x, z, h in sorted(targets):
        for k, (dx, dz) in enumerate(DIRECTIONS):
            for i in (1, 2):
                for j in (-1, 0, 1):
                    q = x-i*dx+j*dz, z-i*dz-j*dx, h
                    if q in flowers and q not in standable:
                        continue
                    if q not in valid:
                        valid[q] = reachable(world(q))
                    m = Pour(q, k*90)
                    if valid[q] and m not in choices:
                        dry = {c for c in m.area() if c in flowers and flowers[c][1] == 0}
                        if dry <= targets:
                            choices[m] = dry
    return choices


def farm_options(targets, plants, reachable, seedlings):
    # Prefer empty stations. Dense interiors may need a walkable seedling tile.
    result = options(targets,plants,reachable)
    missing = targets.difference(*result.values())
    if missing:
        extra = options(targets,plants,reachable,standable=seedlings)
        result.update((m,cells) for m,cells in extra.items() if cells & missing)
    return result


def plan(targets, choices, start, budget=.3):
    """Seed with a complete greedy cover, then bound search by time and uncovered cells."""
    if not targets:
        return []
    initial = origin = start
    bits = {c: 1 << i for i,c in enumerate(sorted(targets))}
    by_mask = {}
    for m, cells in choices.items():
        mask = sum(bits[c] for c in cells if c in bits)
        if mask:
            by_mask.setdefault(mask, []).append(m)
    pools = {b: [m for m in by_mask if m & b] for b in bits.values()}
    if not all(pools.values()):
        raise ValueError("有待浇目标缺少可达站位")
    full = (1 << len(bits))-1
    left = full
    best = []
    while left:
        choice = max(by_mask, key=lambda m: (m & left).bit_count())
        best.append(choice)
        left &= ~choice
    end = time.monotonic() + budget
    seen = {}
    def search(rem, path):
        nonlocal best
        if not rem:
            if len(path) < len(best):
                best = path
            return
        if time.monotonic() >= end or seen.get(rem, len(best)) <= len(path):
            return
        seen[rem] = len(path)
        max_gain = max((m & rem).bit_count() for m in by_mask)
        if len(path)+math.ceil(rem.bit_count()/max_gain) >= len(best):
            return
        pool = min((pool for b,pool in pools.items() if rem & b), key=len)
        tried = []
        for m in sorted(pool, key=lambda m: -(rem & m).bit_count()):
            gain = m & rem
            if not any(gain & other == gain for other in tried):
                search(rem & ~gain, path+[m])
                tried.append(gain)
    search(full, [])
    # Merge pairs by moving one or both rectangles to a shared station.
    # This keeps the coverage and never increases the action count.
    from itertools import combinations
    stations = {}
    for mask, actions in by_mask.items():
        for m in actions:
            stations.setdefault(m.stand, []).append((mask, m))
    pairs = [(a | b, x, y) for entries in stations.values()
             for (a,x),(b,y) in combinations(entries,2)]
    remaining = full
    selected = []
    while len(best) >= 2:
        found = None
        for i,j in combinations(range(len(best)), 2):
            missing = remaining
            for k,mask in enumerate(best):
                if k != i and k != j:
                    missing &= ~mask
            if not missing:
                continue
            possible = [(u,x,y) for u,x,y in pairs if u & missing == missing]
            if possible:
                u,x,y = min(possible, key=lambda a: math.dist(start, world(a[1].stand)))
                found = i,j,u,x,y
                break
        if not found:
            break
        i,j,u,x,y = found
        selected.extend([x,y])
        remaining &= ~u
        best.pop(j)
        best.pop(i)
    result = []
    while best:
        # Prefer stations that cover multiple remaining rectangles by rotating.
        counts = {}
        for mask in best:
            for q in {m.stand for m in by_mask[mask]}:
                counts[q] = counts.get(q, 0)+1
        q = min(counts, key=lambda c: (math.dist(start, world(c)) - .9*(counts[c]-1), c))
        for mask in best.copy():
            action = next((m for m in by_mask[mask] if m.stand == q), None)
            if action:
                result.append(action)
                best.remove(mask)
        start = world(q)
    todo = result + selected
    route = []
    left_cells = set(targets)
    while todo:
        m = min(todo, key=lambda a: (math.dist(origin, world(a.stand)), a))
        todo.remove(m)
        if left_cells & choices[m]:
            route.append(m)
            left_cells -= choices[m]
            origin = world(m.stand)
    return order_turns(route, start=initial)


def sidestep(p, goal, yaw, camera, desired):
    """Return a local lateral key only if the camera and tool already face the row."""
    if (yaw is None or camera is None or abs(math.remainder(yaw-desired,360))>2
            or abs(math.remainder(camera-desired,360))>1 or abs(goal[1]-p[1])>.05):
        return None
    angle = math.radians(camera)
    dx,dz = goal[0]-p[0],goal[2]-p[2]
    forward = dx*math.sin(angle)+dz*math.cos(angle)
    side = dx*math.cos(angle)-dz*math.sin(angle)
    if abs(forward)>.10 or not .25<=abs(side)<=2.5:
        return None
    return "right" if side>0 else "left"


def order_turns(actions, start, yaw=None):
    """Minimize rotation at each stop, including arrival and departure bearings."""
    groups = [(q, list(dict.fromkeys(ms))) for q, ms in groupby(actions, key=lambda m: m.stand)]
    route = []
    for i, (q, moves) in enumerate(groups):
        pos = world(q)
        def bearing(a, b):
            return math.degrees(math.atan2(b[0]-a[0], b[2]-a[2]))
        incoming = bearing(start,pos) if math.dist(start,pos) > .17 else yaw
        outgoing = bearing(pos,world(groups[i+1][0])) if i+1 < len(groups) else None
        def cost(order):
            angles = [v for v in (incoming, *(m.yaw for m in order), outgoing) if v is not None]
            return sum(abs(math.remainder(a-b,360)) for a,b in zip(angles,angles[1:]))
        if len(moves) > 4:
            raise ValueError("站位方向异常")
        route.extend(min(permutations(moves), key=cost))
        start = pos
    return route


def compact(sequence, choices, start, check):
    """Improve an open tour without trading away any covered cell."""
    from collections import Counter
    from functools import lru_cache
    start = tuple(start)

    @lru_cache(maxsize=16384)
    def cost(a,b):
        if a == b:
            return 0.
        d = math.dist(a,b)
        # Ranking only: allow for stopping, slower planting moves and switching to a run.
        return .9 + min(d/1.2, 2.9 + d/3.8) + min(2.,abs(a[1]-b[1])*3)

    @lru_cache(maxsize=None)
    def position(m):
        return world(m.stand) if m else start

    @lru_cache(maxsize=32768)
    def edge(a,b):
        if not b:
            return 0.
        p,q = position(a),position(b)
        angle = math.degrees(math.atan2(q[0]-p[0],q[2]-p[2])) if p!=q else b.yaw
        turn = abs(math.remainder(angle-b.yaw,360))
        if a:
            turn += abs(math.remainder(angle-a.yaw,360))
        return cost(p,q)+(turn*.004 if phase>=5 else 0.)

    places = {}
    for m, cells in choices.items():
        for c in cells:
            places.setdefault(c,[]).append(m)
    moves = list(sequence)
    counts = Counter(c for m in moves for c in choices[m])
    for phase in range(10):
        check()
        if phase == 5:
            edge.cache_clear()
        before = moves.copy()
        # First shorten travel, then refine local directions with asymmetric turn costs.
        for i in range(len(moves)):
            if i%32 == 0:
                check()
            a = moves[i-1] if i else None
            b = moves[i]
            gain = 1e-6
            last = i
            reverse = 0.
            for j in range(i+1,min(i+160,len(moves))):
                c = moves[j]
                d = moves[j+1] if j+1 < len(moves) else None
                reverse += edge(moves[j-1],c)-edge(c,moves[j-1])
                saving = edge(a,b)+edge(c,d)-edge(a,c)-edge(b,d)+reverse
                if phase>=5 and (b.stand[2]!=c.stand[2] or math.dist(position(b),position(c))>4):
                    continue
                if saving > gain:
                    gain,last = saving,j
            if last > i:
                moves[i:last+1] = reversed(moves[i:last+1])
        for i in reversed(range(len(moves))):
            m = moves[i]
            required = {c for c in choices[m] if counts[c]==1}
            if not required:
                counts.subtract(choices[m])
                moves.pop(i)
                continue
            a = moves[i-1] if i else None
            b = moves[i+1] if i+1 < len(moves) else None
            def score(x):
                return edge(a,x)+edge(x,b)
            pool = min((places[c] for c in sorted(required)),key=len)
            candidate = min((x for x in pool if required <= choices[x]),key=score)
            if score(candidate) < score(m)-1e-6:
                counts.subtract(choices[m])
                counts.update(choices[candidate])
                moves[i] = candidate
        if moves == before and phase>=5:
            break
    return order_turns(moves,start)


def shared_stations(targets, choices, seed, start, check):
    """Beam search over sets of directions at each station. Keep the original as fallback."""
    from itertools import combinations
    k = len(seed)
    if k < 2 or k > 48 or len(targets)>128:
        return seed
    bits = {c:1<<i for i,c in enumerate(sorted(targets))}
    sites = {}
    for m in choices:
        sites.setdefault(m.stand,[]).append(m)
    groups = {}
    for moves in sites.values():
        for n in range(1,len(moves)+1):
            for combo in combinations(moves,n):
                mask = sum(bits[c] for c in set().union(*(choices[m] for m in combo)))
                if mask not in groups or len(groups[mask])>n:
                    groups[mask] = combo
    pools = {b: [(u,len(group)) for u,group in groups.items() if b&u] for b in bits.values()}
    # The largest remaining rectangles give an optimistic coverage bound.
    sizes = sorted((len(cells) for cells in choices.values()),reverse=True)
    ceiling = [sum(sizes[:i]) for i in range(k+1)]
    layers = [{} for _ in range(k+1)]
    layers[0][sum(bits.values())] = ()
    # On dense beds prioritize bundles averaging at least half a watering rectangle.
    # This is a heuristic, so failure must leave the complete seed intact.
    gain = 3 if len(targets)>=3*k else 0
    for i in range(k):
        check()
        if 0 in layers[i]:
            layers[k][0] = layers[i][0]
            break
        states = sorted(layers[i].items(),key=lambda pair:(pair[0].bit_count()+2*len(pair[1]),pair[0]))[:500]
        layers[i].clear()
        for rem,path in states:
            for mask,n in pools[rem & -rem]:
                if n+i>k or (mask&rem).bit_count()<gain*n:
                    continue
                r = rem&~mask
                if r.bit_count()>ceiling[k-i-n]:
                    continue
                layer = layers[i+n]
                if r not in layer or len(layer[r])>len(path)+1:
                    layer[r] = path+(mask,)
    moves = [m for u in layers[k].get(0,()) for m in groups[u]]
    if not moves or len({m.stand for m in moves}) >= len({m.stand for m in seed}):
        return seed
    route = []
    p = start
    while moves:
        m = min(moves,key=lambda a:math.dist(p,world(a.stand)))
        route.append(m)
        p = world(m.stand)
        moves.remove(m)
    return order_turns(route,start)


def prefer_route(original, candidate, start, path, check, *alternatives):
    """Compare actual mesh detours and jumps before accepting a geometric shortcut."""
    from functools import lru_cache

    @lru_cache(maxsize=512)
    def leg(a,b):
        if a == b:
            return 0.
        check()
        segment = path(a,b,.08)
        if not segment["route"]:
            return math.inf
        d = segment["distance"]
        jumps = len(segment["jumps"])
        return .9 + (2.9 + d/3.8 + jumps if jumps or d>5 else d/1.2)

    def score(actions):
        p = tuple(start)
        total = 2.3*len(actions)
        previous = None
        for m in actions:
            q = world(m.stand)
            total += leg(p,q)
            if previous is not None:
                bearing = math.degrees(math.atan2(q[0]-p[0],q[2]-p[2])) if p!=q else m.yaw
                if not sidestep(p,q,previous.yaw,previous.yaw,m.yaw):
                    total += .004*(abs(math.remainder(previous.yaw-bearing,360))
                                  +abs(math.remainder(bearing-m.yaw,360)))
            p,previous = q,m
        return total
    return min((original,candidate,*alternatives),key=score)


def flower_tour(beds, plants, start, reachable, check, budget=.3, *, path=None):
    """Plan only against the current grid, retaining blocked cells for the final tally."""
    dry = {c for bed in beds for c in bed if not plants[c][1]}
    todo = {i for i,b in enumerate(beds) if b & dry}
    origin = start
    choices = {}
    sequence = []
    shared = []
    skipped = set()
    while todo:
        check()
        def distance(i):
            return min(math.dist(origin,world(c)) for c in beds[i] & dry), i
        i = min(todo,key=distance)
        todo.remove(i)
        targets = beds[i] & dry
        available = options(targets,plants,reachable)
        missing = targets.difference(*available.values())
        skipped.update(missing)
        if targets == missing:
            continue
        choices.update(available)
        local = plan(targets-missing,available,origin,budget)
        sequence.extend(local)
        if path:
            shared.extend(shared_stations(targets-missing,available,local,origin,check))
        origin = world(sequence[-1].stand)
    result = compact(sequence,choices,start,check)
    if path:
        alternatives = [compact(shared,choices,start,check)] if shared != sequence else []
        result = prefer_route(sequence,result,start,path,check,*alternatives)
    covered = set().union(*(m.area() for m in result))
    if covered & {c for c,p in plants.items() if not p[1]} != dry-skipped:
        raise ValueError("规划覆盖范围变化，请重新扫描")
    return result,skipped


def assist_result(flowers, changed, visiting):
    """A dry flower watered during a visit gets the friend droplet, not the owner's."""
    if not changed:
        return False
    states = {cell(o["xyz"]): o.get("state") or {} for o in flowers}
    assisted = {c for c in changed if states.get(c,{}).get("waterCode")==2
                and states[c].get("waterFlag")==1 and states[c].get("raw44")==4}
    if (visiting or assisted) and assisted != changed:
        raise ValueError("未确认全部目标出现好友助浇水珠，已停止")
    return assisted == changed


def confirmed(before, after, intended):
    """Count only stable dry-to-wet transitions from the same flower."""
    if before.keys() != after.keys():
        raise ValueError("花田成员变化")
    wet = set()
    for c, (ident, flag) in before.items():
        if after[c] == (ident, flag):
            continue
        if c not in intended or flag != 0 or after[c] != (ident, 1):
            raise ValueError("存在计划外变化，请复扫")
        wet.add(c)
    return wet
