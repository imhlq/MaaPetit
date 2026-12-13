"""Single-tree mission with live feedback after every tool action."""
import math
import time

from .field import align, equip, facing, stands
from .mission import Result


def resolve(scene, spec):
    if set(spec) != {"id"} or (spec["id"] != "all" and type(spec["id"]) is not int):
        raise ValueError("砍树需要树种 id")
    stops = []
    for obj in scene.radar_objects:
        state = obj.get("state") or {}
        fingerprint = obj["id"], tuple(round(v, 2) for v in obj["xyz"])
        partial = (state.get("counter52") in (1, 2)
                   and state["counter52"] + state.get("listCount", 0) == 3
                   and getattr(scene, "resume_states", {}).get(fingerprint) == state)
        if ((spec["id"] != "all" and obj["id"] != spec["id"]) or not any("_1Tree_" in n for n in obj["names"])
                or (not partial and (state.get("counter52") != 3 or state.get("listCount") != 0))
                or any(state.get("fruitFlags", []))):
            continue
        target = tuple(obj["xyz"])
        options = stands(scene.graph, target, scene.origin)
        if options:
            key = (obj["id"], target)
            stops.append(dict(id=obj["id"], xyz=target, ground=options[0], stands=options,
                              resource=key, consume=key, resume=state if partial else None))
    return stops


def state_at(nav, stop):
    hits = [t["state"] for t in nav.trees if t["id"] == stop["id"]
            and math.dist(t["xyz"], stop["xyz"]) < .08]
    return hits[0] if len(hits) == 1 else None


def hit_confirmed(before, after):
    if not before or not after:
        return False
    previous, drops = before.get("rawEntries"), after.get("rawEntries")
    return (before["counter52"] > 0
            and after["counter52"] == before["counter52"] - 1
            and after["counter48"] == before["counter48"] - 1
            and after["listCount"] == before["listCount"] + 1
            and isinstance(drops, list) and len(drops) == after["listCount"]
            and drops[:-1] == previous and drops[-1] > 0)


def energy(nav, *, inspect_only=False, require_restore=False):
    """Use the configured shortcut only on an explicit opt-in and stable empty HUD."""
    from ..food_vision import FoodVision
    runtime = nav.runtime
    if not hasattr(nav, "food_vision"):
        nav.food_vision = FoodVision()
    check = nav.controls()[1]
    adapter = runtime._foreground_input()
    empty = []
    for i in range(8):
        if i:
            adapter.wait(.09)
        check()
        frame = runtime.capture()
        if frame is None:
            return "unavailable"
        state = nav.food_vision.inspect_resident(frame, hud_clear=True, now=time.monotonic())
        if state.low_stamina_toast and (inspect_only or not getattr(nav, "allow_food", False)):
            return "no_stamina"
        require_restore |= bool(state.low_stamina_toast)
        if state.hud_visible and state.hunger_zero:
            empty.append(i)
            if inspect_only or not getattr(nav, "allow_food", False) or not state.food_configured:
                return "no_stamina"
        if i >= 2:
            if not empty and not require_restore:
                return "ready"
            if len(empty) >= 2 and empty[-1] == i and empty[-2] >= i-2:
                break
    else:
        return "no_stamina"
    check()
    nav.report(food="shortcut")
    if not runtime.press_key("food", post_delay=0.):
        return "input_failed"
    recovered = 0
    for _ in range(30):
        adapter.wait(.2)
        check()
        frame = runtime.capture()
        if frame is None:
            recovered = 0
            continue
        state = nav.food_vision.inspect_resident(frame, hud_clear=True, now=time.monotonic())
        recovered = recovered+1 if state.hud_visible and not state.hunger_zero and not state.low_stamina_toast else 0
        if recovered >= 4:
            adapter.wait(.45)
            nav.report(food="restored")
            return "ready"
    return "food_unconfirmed"


def chop(nav, stop):
    from ..daily.exploration import PickupDetector
    check = nav.controls()[1]
    adapter = nav.runtime._foreground_input()
    detector = PickupDetector()
    if not detector.ready:
        return Result(False, "missing_pickup_template")
    nav.working = True
    try:
        nav.sample()
        before = state_at(nav, stop)
        nav.report(tree=before)
        if stop.get("retry_state") is not None and before != stop["retry_state"]:
            return Result(False, "tree_changed")
        if (not before or any(before["fruitFlags"]) or
                (before != stop.get("resume") and (before["counter52"] != 3 or before["listCount"]))):
            return Result(False, "tree_unconfirmed")
        stamina = energy(nav)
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

        existing = prompt()
        if existing and not (existing == "拾取" and before == stop.get("resume")):
            return Result(False, "occupied_before_chop")
        next_swing = 0.0
        recovered_miss = False
        while before["listCount"] < 3:
            i = before["listCount"]
            if i > 0:
                stamina = energy(nav)
                if stamina not in ("ready", "unavailable"):
                    return Result(False, stamina)
            remaining = next_swing - time.monotonic()
            if remaining > 0:
                adapter.wait(remaining)
            check()
            p = nav.sample()
            if not facing(nav, p, stop["xyz"], 22) or math.dist(p, stop["xyz"]) > 1.1:
                return Result(False, "stance_changed")
            if state_at(nav, stop) != before:
                return Result(False, "tree_changed")
            if not nav.runtime.hold_key("primary_action", .07):
                return Result(False, "swing_failed")
            after = None
            deadline = time.monotonic() + 1.7
            while time.monotonic() < deadline:
                check()
                nav.sample()
                after = state_at(nav, stop)
                if hit_confirmed(before, after):
                    break
            nav.report(swing=i+1, tree=after, prompt=prompt())
            if after is None or not hit_confirmed(before, after):
                if after == before and energy(nav, inspect_only=True) == "no_stamina":
                    if recovered_miss or not getattr(nav, "allow_food", False):
                        return Result(False, "no_stamina")
                    stamina = energy(nav, require_restore=True)
                    if stamina != "ready":
                        return Result(False, "no_stamina" if stamina == "unavailable" else stamina)
                    # A late hit must never trigger another input.
                    nav.sample()
                    if state_at(nav, stop) != before:
                        return Result(False, "tree_changed")
                    nav.report(retry_swing=i+1)
                    recovered_miss = True
                    continue
                # Only an unchanged tree with no interaction prompt can be
                # revisited once. Revalidate the exact state on arrival.
                if after == before and not recovered_miss and not stop.get("retry_state") and not prompt():
                    nav.sample()
                    if state_at(nav, stop) == before:
                        stop["retry_state"] = before
                        return Result(False, "unchanged_tree")
                return Result(False, "hit_unconfirmed")
            before = after
            stop["resume"] = after
            if hasattr(nav, "resume_states"):
                key = stop["id"], tuple(round(v, 2) for v in stop["xyz"])
                if after["counter52"]:
                    nav.resume_states[key] = after
                else:
                    nav.resume_states.pop(key, None)
            # Count HUD sampling towards the recovery interval between strikes.
            next_swing = time.monotonic() + .62
        adapter.wait(.62)
        for _ in range(8):
            if prompt() == "拾取":
                break
            adapter.wait(.13)
        else:
            return Result(False, "drop_unconfirmed")
        pickup_pos = nav.sample()
        for attempt in range(2):
            check()
            if (math.dist(nav.sample(), pickup_pos) > .4 or state_at(nav, stop) != before
                    or prompt() != "拾取"):
                return Result(False, "pickup_changed")
            nav.report(pickup_attempt=attempt+1, prompt="拾取")
            if not nav.runtime.hold_key("interact", .85):
                return Result(False, "input_failed")
            adapter.wait(.35)
            if not prompt():
                adapter.wait(.35)
                settled = math.dist(nav.sample(), pickup_pos) <= .4
                final = state_at(nav, stop)
                nav.report(after_pickup=final)
                if settled and final == before and not prompt():
                    return Result(True, "pickup_prompt_cleared")
                break
        return Result(False, "pickup_unconfirmed")
    finally:
        nav.working = False
