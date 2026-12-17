"""Single-tree mission with live feedback after every tool action."""
import math
import time

from . import field
from .field import align, equip, facing, pickup_detector, scanning, stands
from .mission import Result


def tree_key(tree):
    return tree["id"], tuple(round(v, 2) for v in tree["xyz"])


def partial_progress(state):
    """Validate a fresh three-hit tree independently of process-local history."""
    n = state.get("listCount")
    entries = state.get("rawEntries")
    return (n in (1, 2) and state.get("counter52") == 3-n and state.get("counter48") == 999-n
            and isinstance(entries, list) and len(entries) == n and all(x > 0 for x in entries))


def resolve(scene, spec):
    if set(spec) != {"id"} or (spec["id"] != "all" and type(spec["id"]) is not int):
        raise ValueError("砍树需要树种 id")
    stops = []
    for obj in scene.radar_objects:
        state = obj.get("state") or {}
        partial = partial_progress(state) and getattr(scene, "resume_states", {}).get(tree_key(obj)) == state
        if ((spec["id"] != "all" and obj["id"] != spec["id"]) or not any("_1Tree_" in n for n in obj["names"])
                or (not partial and (state.get("counter52") != 3 or state.get("listCount") != 0))):
            continue
        target = tuple(obj["xyz"])
        options = stands(scene.graph, target, scene.origin)
        if options:
            key = (obj["id"], target)
            stops.append(dict(id=obj["id"], xyz=target, ground=options[0], stands=options,
                              resource=key, consume=key, resume=state if partial else None))
    return stops


def match_state(trees, stop):
    hits = [t["state"] for t in trees if t["id"] == stop["id"]
            and math.dist(t["xyz"], stop["xyz"]) < .08]
    return hits[0] if len(hits) == 1 else None


def state_at(nav, stop):
    return match_state(nav.trees, stop)


def tree_lookup(trees):
    """Index one full roster only. Local action checks always use live samples."""
    bins = {}
    for tree in trees:
        x,_,z = tree["xyz"]
        bins.setdefault((math.floor(x),math.floor(z)),[]).append(tree)

    def lookup(obj):
        x,_,z = obj["xyz"]
        return match_state((t for i in range(math.floor(x-.08),math.floor(x+.08)+1)
                            for j in range(math.floor(z-.08),math.floor(z+.08)+1)
                            for t in bins.get((i,j),())),obj)
    return lookup


def _advanced(before, after):
    return (bool(before and after) and before["counter52"] > 0
            and after["counter52"] == before["counter52"] - 1
            and after["counter48"] == before["counter48"] - 1
            and after["listCount"] == before["listCount"] + 1)


def _valid_entries(state, prefix):
    entries = state.get("rawEntries")
    return (isinstance(entries, list) and len(entries) == state["listCount"]
            and entries[:len(prefix)] == prefix and all(x > 0 for x in entries))


def hit_confirmed(before, after, *, nearby=None, prefix=None):
    if not _advanced(before, after):
        return False
    previous = before.get("rawEntries")
    if isinstance(previous, list) and len(previous) == before["listCount"]:
        if after.get("rawEntries") is not None:
            return _valid_entries(after, previous)
    elif previous is not None or prefix is None:
        return False
    # Radar may verify the log length while its backing array is unreadable.
    # Require agreement between the nearby sample and a fresh full roster.
    n = before["listCount"]
    return (nearby == after and n in (0, 1, 2) and before["counter48"] == 999-n
            and before["counter52"] == 3-n and "rawEntries" in after
            and (after["rawEntries"] is None or _valid_entries(after, prefix)))


def _same_progress(stop, expected, current):
    return (current == expected or
            (current is not None and expected.get("rawEntries") is None
             and "known_entries" in stop and dict(current, rawEntries=None) == expected
             and _valid_entries(current, stop["known_entries"])))


def timber(site):
    return "_Item_201" in site["model"]


def tree_drop(site):
    return timber(site) or "_Item_204FruitRes" in site["model"]


def loose_stops(nav, pending_trees=()):
    for site in getattr(nav, "sites", None) or ():
        if not tree_drop(site):
            continue
        model = site["model"]
        ident = model.split("_", 1)[0]
        if not ident.isdigit():
            continue
        q = tuple(site["xyz"])
        if any(tree.get("resume") and math.dist(tree["xyz"], q) <= .95 for tree in pending_trees):
            # The remaining swings and their final sweep own this drop ring.
            continue
        hits = nav.graph._nearest(q, .38)
        options = [hits[0][1]] if hits else stands(nav.graph, q, nav.origin, .55)
        if options:
            key = int(ident), q
            yield dict(id=int(ident), xyz=q, model=model, resource=key, consume=key,
                       ground=options[0], stands=options)


def near_tree(trunk, point):
    # Rolling fruit can settle beyond the original drop ring, including on slopes.
    return abs(trunk[1]-point[1]) < .95 and math.hypot(trunk[0]-point[0],trunk[2]-point[2]) <= 2.4


def scan_drops(nav, *, beach=False, trees=False):
    """Request a fresh ground roster from the kernel on the current scene."""
    mode = "resources:sites,beach" if beach else "resources:sites"
    with scanning(nav, "resources" if trees else mode):
        pos = nav.sample()
    if nav.sites is None or (beach and nav.beach is None):
        raise ValueError("地面资源扫描中断")
    if not nav.wood_drops:
        raise ValueError("当前雷达不支持木材复核，请重启雷达后重试")
    return pos, [site for site in nav.sites if tree_drop(site)]


def remaining_trees(nav, completed, drops=None):
    """One end-of-run check for late drops. Assign each piece to one finished tree."""
    if drops is None:
        _, drops = scan_drops(nav)
    revisit = {}
    for site in drops:
        q = site["xyz"]
        nearby = (s for s in completed if near_tree(s["xyz"], q))
        tree = min(nearby, key=lambda s: math.dist(s["xyz"], q), default=None)
        if tree is not None:
            revisit[tree["resource"]] = dict(tree,attempt=0,defer=0,final_sweep=True)
    return list(revisit.values())


def defer_pickup(nav, stop):
    """Return control immediately. The next natural roster confirms this hold."""
    if getattr(nav, "drop_observer", None) is None:
        return False
    stop["check_after"] = time.perf_counter_ns()
    return True


def matches_drop(stop, site):
    if stop.get("cleanup_only"):
        return near_tree(stop["xyz"], site["xyz"])
    return site["model"] == stop["model"] and math.dist(stop["xyz"], site["xyz"]) < .12


def sweep(nav, stop, *, tree=False, pressed=False, pickup_pos=None):
    """Confirm the ground is clear and change stance if collection stalls."""
    _, check, release, _ = nav.controls()
    detector = pickup_detector(nav)
    rt = nav.runtime
    wait = rt._foreground_input().wait
    q = stop["xyz"]
    pressed = pressed or stop.get("pickup_pressed", False)

    def safe(p):
        return (not any(math.dist(p,o["xyz"]) < 1.25 for o in nav.beach)
                and not any(not tree_drop(o) and "_Item_" in o["model"] and
                            math.dist(p,o["xyz"]) < 1.25 for o in nav.sites))

    tried = []
    previous = None
    settled = False
    for attempt in range(17):
        check()
        # Use one kernel reply for pose, tree state and ground. An empty
        # result ends this stop immediately, including after a retry.
        if getattr(nav, "drop_observer", None) is not None:
            # A pre-interaction stance check only. "work" uses the existing
            # roster, unlike "resources:*" which forces a full discovery pass.
            with scanning(nav, "work"):
                p = nav.sample()
            if nav.sites is None or nav.beach is None or not nav.wood_drops:
                raise ValueError("地面资源扫描中断")
            drops = [s for s in nav.sites if tree_drop(s)]
            if tree and nav.drop_snapshot:
                # Local work is clipped at the avatar. Include the far side of
                # the trunk from the last scene-wide snapshot when repositioning.
                drops.extend(s for s in nav.drop_snapshot["sites"]
                             if math.dist(p,s["xyz"]) >= 2.5 and s not in drops)
        else:
            p, drops = scan_drops(nav, beach=True, trees=pickup_pos is not None)
        if pickup_pos is not None:
            if math.dist(p, pickup_pos) > .4 or not _same_progress(stop, stop["resume"], state_at(nav, stop)):
                return Result(False, "pickup_changed")
            pickup_pos = None
        nearby = [s for s in drops if (near_tree(q,s["xyz"]) if tree else
                  s["model"] == stop["model"] and math.dist(q,s["xyz"]) < .12)]
        if not nearby:
            if not pressed:
                return Result(False, "drop_unconfirmed" if tree else "object_unconfirmed")
            stop["verified_drops"] = drops
            return Result(True, "wood_cleared")
        nav.report(residual_drops=[(s["model"], s["xyz"]) for s in nearby])
        if attempt == 16:
            break
        loose = [s["xyz"] for s in nearby]
        target = min(loose, key=lambda v: math.dist(p,v))
        close = math.dist(p,target) <= 1.05
        # A pickup prompt may refer to another piece. Do not keep holding from
        # the same spot if the live count failed to decrease.
        stalled = previous is not None and len(loose) >= previous
        if close and safe(p) and not stalled:
            hit = detector.detect(rt.capture())
            if hit and hit.label == "拾取":
                check()
                nav.report(wood_pickup=target,remaining=len(loose),attempt=attempt+1)
                if not rt.hold_key("interact", .85 if tree else .10):
                    return Result(False,"input_failed")
                pressed = stop["pickup_pressed"] = True
                if defer_pickup(nav, stop):
                    return Result(True, "pickup_pending")
                previous = len(loose)
                settled = False
                continue
        if close and not settled:
            wait(.25)
            settled = True
            continue
        if len(tried) >= 5:
            break
        # Try the actual drop, then walkable points alongside it. Rank by
        # reachable pieces first, walking distance second.
        candidates = []
        for point in loose:
            hits = nav.graph._nearest(point,.38)
            options = [hits[0][1]] if hits else []
            options.extend(stands(nav.graph,point,p,.60))
            for stand in options:
                if (math.dist(p,stand) < .32 or any(math.dist(stand,v)<.30 for v in tried)
                        or not safe(stand)):
                    continue
                covered = sum(math.dist(stand,v) <= .90 for v in loose)
                candidates.append((-covered,math.dist(point,stand)+.35*math.dist(p,stand),stand,point))
        if not candidates:
            break
        _,_,ground,target = min(candidates,key=lambda x:x[:2])
        tried.append(ground)
        nav.report(collect_move=ground,remaining=len(loose))
        try:
            with scanning(nav, "motion"):
                nav.approach(dict(xyz=target,ground=ground,arrival_radius=.22),lambda _:None)
        finally:
            nav.travel = None
            release()
        previous = None
        settled = False
        wait(.25)
    return Result(False,"pickup_unconfirmed")


def resync_tree(nav, stop):
    # Only on ambiguous feedback. Normal swings stay on the nearby tree feed.
    with scanning(nav, "resources:trees"):
        nav.controls()[1]()
        nav.sample()
        return state_at(nav, stop)


def remember(nav, stop, state, previous):
    if state["rawEntries"] is not None:
        stop.pop("known_entries", None)
    elif previous["rawEntries"] is not None:
        stop["known_entries"] = previous["rawEntries"]
    stop["resume"] = state
    stop.pop("retry_state", None)
    stop.pop("pending_swing", None)
    if hasattr(nav, "resume_states"):
        key = tree_key(stop)
        if state["counter52"]:
            nav.resume_states[key] = state
        else:
            nav.resume_states.pop(key, None)


def chop(nav, stop):
    check = nav.controls()[1]
    adapter = nav.runtime._foreground_input()
    detector = pickup_detector(nav)
    if not detector.ready:
        return Result(False, "missing_pickup_template")
    with scanning(nav, "trees"):
        nav.sample()
        before = state_at(nav, stop)
        pending = stop.get("pending_swing") or stop.get("retry_state")
        if pending is not None:
            nearby = before
            if before != pending and not hit_confirmed(pending, before):
                before = resync_tree(nav, stop)
            if hit_confirmed(pending, before, nearby=nearby, prefix=stop.get("known_entries")):
                remember(nav, stop, before, pending)
                if not before["counter52"]:
                    stop["cleanup_only"] = True
            elif _same_progress(stop, pending, before) and not _advanced(pending, nearby):
                stop.pop("pending_swing", None)
            elif stop.get("retry_state") is not None:
                return Result(False, "tree_changed")
            else:
                return Result(False, "hit_unconfirmed")
        nav.report(tree=before)
        if not before:
            return Result(False, "tree_unconfirmed")
        if stop.get("resume") is not None and before != stop["resume"]:
            if not _same_progress(stop, stop["resume"], before):
                return Result(False, "tree_changed")
            stop["resume"] = before
            stop.pop("known_entries", None)
        if not stop.get("resume") and (before["counter52"] != 3 or before["listCount"]):
            return Result(False, "tree_unconfirmed")
        if stop.get("cleanup_only"):
            if before != stop.get("resume") or before["counter52"] != 0 or before["listCount"] != 3:
                return Result(False, "tree_changed")
            return sweep(nav,stop,tree=True)
        stamina = field.energy(nav)
        if stamina not in ("ready", "unavailable"):
            return Result(False, stamina)
        tool = equip(nav, "axe")
        nav.report(tool=tool.reason)
        if not tool.verified:
            return tool
        aligned = align(nav, stop, avatar=True)
        p = nav.sample()
        nav.report(stance=p, yaw=nav.yaw, camera=nav.camera_yaw, distance=math.dist(p, stop["xyz"]))
        if not aligned.verified:
            return aligned

        def prompt():
            check()
            hit = detector.detect(nav.runtime.capture())
            return hit.label if hit else None

        # Pickup uses a separate key. Keep the axe stance until the final hit,
        # including when resuming beside drops from an earlier swing.
        if prompt() not in (None, "拾取"):
            return Result(False, "occupied_before_chop")
        next_swing = 0.0
        recovered_miss = False
        while before["listCount"] < 3:
            i = before["listCount"]
            if next_swing:
                stamina = field.energy(nav)
                if stamina not in ("ready", "unavailable"):
                    return Result(False, stamina)
            remaining = next_swing - time.monotonic()
            if remaining > 0:
                adapter.wait(remaining)
            check()
            p = nav.sample()
            if not facing(nav, p, stop["xyz"], 22) or math.dist(p, stop["xyz"]) > 1.1:
                return Result(False, "stance_changed")
            current = state_at(nav, stop)
            if current is None or not _same_progress(stop, before, current):
                return Result(False, "tree_changed")
            before = current
            if not nav.runtime.hold_key("primary_action", .07):
                return Result(False, "swing_failed")
            after = None
            deadline = time.monotonic() + 1.7
            while time.monotonic() < deadline:
                check()
                nav.sample()
                after = state_at(nav, stop)
                if hit_confirmed(before, after) or (_advanced(before, after) and
                        (before.get("rawEntries") is None or after.get("rawEntries") is None)):
                    break
            nearby = after
            confirmed = hit_confirmed(before, after)
            if not confirmed:
                after = resync_tree(nav, stop)
                confirmed = hit_confirmed(before, after, nearby=nearby, prefix=stop.get("known_entries"))
                nav.report(resync=dict(before=before, nearby=nearby, after=after, confirmed=confirmed), swing=i+1)
            nav.report(swing=i+1, tree=after)
            if not confirmed or after is None:
                if _advanced(before, nearby):
                    stop["pending_swing"] = before
                    return Result(False, "hit_unconfirmed")
                if after == before and field.energy(nav, inspect_only=True) == "no_stamina":
                    if recovered_miss or not getattr(nav, "allow_food", False):
                        return Result(False, "no_stamina")
                    stamina = field.energy(nav, require_restore=True)
                    if stamina != "ready":
                        return Result(False, "no_stamina" if stamina == "unavailable" else stamina)
                    # A late hit must never trigger another input.
                    nav.sample()
                    if state_at(nav, stop) != before:
                        return Result(False, "tree_changed")
                    nav.report(retry_swing=i+1)
                    recovered_miss = True
                    continue
                # A previous drop may still be visible when a swing misses.
                if (after == before and not recovered_miss and not stop.get("retry_state")
                        and prompt() in (None, "拾取")):
                    nav.sample()
                    if state_at(nav, stop) == before:
                        stop["retry_state"] = before
                        return Result(False, "unchanged_tree")
                stop["pending_swing"] = before
                return Result(False, "hit_unconfirmed")
            remember(nav, stop, after, before)
            before = after
            # Count HUD sampling towards the recovery interval between strikes.
            next_swing = time.monotonic() + .62
        # Retries after this point must never consume stamina or swing again.
        stop.pop("retry_state", None)
        stop["cleanup_only"] = True
        adapter.wait(.62)
        for _ in range(8):
            if prompt() == "拾取":
                break
            adapter.wait(.13)
        else:
            return sweep(nav,stop,tree=True)
        pickup_pos = nav.sample()
        if not _same_progress(stop, before, state_at(nav,stop)):
            return Result(False, "tree_changed")
        if prompt() != "拾取":
            return sweep(nav,stop,tree=True)
        nav.report(pickup_attempt=1, prompt="拾取")
        if not nav.runtime.hold_key("interact", .85):
            return Result(False, "input_failed")
        stop["pickup_pressed"] = True
        if defer_pickup(nav, stop):
            return Result(True, "pickup_pending")
        return sweep(nav, stop, tree=True, pickup_pos=pickup_pos)
