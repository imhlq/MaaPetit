"""Shared positioning and tool operations for single-site field actions."""
import math
import time
from contextlib import contextmanager

from .memory_heading import MouseHeading
from .mission import Result


@contextmanager
def scanning(nav, mode):
    """Request only this action's feedback and restore the enclosing scan on exit."""
    previous = getattr(nav, "working", False)
    nav.working = mode
    try:
        yield
    finally:
        nav.working = previous


def pickup_detector(nav):
    from ..daily.exploration import PickupDetector
    if not hasattr(nav, "detector"):
        nav.detector = PickupDetector()
    return nav.detector


def select_tool(nav, wheel, equipped, offset, hover, *, attempts=1):
    """Only steer a visible tool ring. Require a stable HUD after releasing it."""
    from .controller import relative_camera
    drive, check, release, _ = nav.controls()
    rt = nav.runtime
    wait = rt._foreground_input().wait

    def confirmed(match, delay, polls):
        wait(delay)
        previous = False
        for i in range(polls):
            if i:
                wait(.10)
            check()
            frame = rt.capture()
            hit = frame is not None and match(frame)
            if hit and previous:
                return frame
            previous = hit
        return None

    for _ in range(attempts):
        check()
        try:
            drive(["tool_ring"], None)
            if confirmed(wheel, .45, 8) is not None:
                check()
                if not relative_camera(rt.controller, *offset, humanize=False):
                    return None
                wait(hover)
        finally:
            release()
        frame = confirmed(equipped, .35, 11)
        if frame is not None:
            return frame
    return None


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


def stands(graph, target, origin, radius=1.05):
    x, y, z = target
    candidates = []
    for i in range(12):
        angle = i * math.tau / 12
        p = x + radius*math.sin(angle), y, z + radius*math.cos(angle)
        hits = graph._nearest(p, .16)
        if not hits:
            continue
        q = hits[0][1]
        if abs(q[1]-y) < .15 and abs(math.dist(q, target)-radius) < .16:
            candidates.append(q)
    return sorted(candidates, key=lambda q: math.dist(q, origin))


def equip(nav, tool):
    from ..game_view import DisplayProfile
    from ..axe_vision import AxeVision, ensure_axe_equipped
    from ..fishing_vision import FishingVision, ensure_fishing_rod_equipped

    runtime = nav.runtime
    adapter = runtime._foreground_input()
    adapter.check()
    if tool == "axe":
        if getattr(nav, "axe_profile", None) != runtime.display_profile or not hasattr(nav, "axe_vision"):
            nav.axe_vision = AxeVision(profile=runtime.display_profile)
            nav.axe_profile = runtime.display_profile
        axe = nav.axe_vision
        ready = axe.axe_action_ready
        def switch(frame):
            return ensure_axe_equipped(runtime, adapter, axe, frame=frame, max_attempts=2)
        def active(frame):
            return axe.is_axe_equipped(frame, runtime=runtime)
    elif tool == "rod":
        rod = FishingVision(fullscreen=runtime.display_profile == DisplayProfile.FULLSCREEN)
        ready = rod.rod_action_ready
        def switch(frame):
            # Navigation uses hold-and-release. A slot click after closing can cast.
            return ensure_fishing_rod_equipped(runtime, adapter, rod, frame=frame, max_attempts=2,
                                               allow_slot_click=False)
        active = rod.is_fishing_rod_equipped
    else:
        raise ValueError("不支持的工具")
    if not ready:
        return Result(False, "missing_tool_template")
    frame = runtime.capture()
    if active(frame):
        return Result(True, "already_equipped")
    if not switch(frame):
        return Result(False, "switch_failed")
    adapter.check()
    if not active(runtime.capture()):
        return Result(False, "tool_unconfirmed")
    return Result(True, "equipped")


def bearing(p, target):
    return math.atan2(target[0]-p[0], target[2]-p[2])


def facing(nav, pos, target, tolerance=15):
    return nav.yaw is not None and abs(math.remainder(
        math.degrees(bearing(pos, target))-nav.yaw, 360)) <= tolerance


def align(nav, stop, *, avatar=False):
    check = nav.controls()[1]
    mouse = MouseHeading(nav.turn, lambda: nav.yaw, nav.mouse_gain, lambda: nav.camera_yaw)
    target = stop["xyz"]
    deadline = time.monotonic() + 3
    stable = 0
    while time.monotonic() < deadline:
        check()
        p = nav.sample()
        now = time.monotonic()
        if math.dist(p, stop["ground"]) > .85 or math.dist(p[::2], target[::2]) < .25:
            return Result(False, "invalid_stance")
        if not mouse.sync_camera(now) or mouse.angle is None:
            return Result(False, "camera_unavailable")
        if now - mouse.last_turn < .08:
            continue
        angle = bearing(p, target)
        if abs(math.remainder(angle - mouse.angle, math.tau)) >= math.radians(2):
            stable = 0
            mouse.steer(angle, now, False)
            continue
        stable += 1
        if stable < 3:
            continue
        if not avatar:
            return Result(True, "camera_aligned")
        if math.dist(p, target) > .92 or not facing(nav, p, target):
            nav.runtime.hold_key("forward", .10)
            nav.runtime._foreground_input().wait(.20)
        check()
        p = nav.sample()
        if facing(nav, p, target) and .3 <= math.dist(p, target) <= 1.08 and abs(p[1]-target[1]) < .25:
            return Result(True, "avatar_aligned")
        stable = 0
    return Result(False, "alignment_timeout")
