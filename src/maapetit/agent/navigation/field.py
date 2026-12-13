"""Shared positioning and tool operations for single-site field actions."""
import math
import time

from .memory_heading import MouseHeading
from .mission import Result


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
    from ..tree_chopping_vision import TreeChoppingVision, ensure_axe_equipped
    from ..fishing_vision import FishingVision, ensure_fishing_rod_equipped

    runtime = nav.runtime
    adapter = runtime._foreground_input()
    adapter.check()
    if tool == "axe":
        axe = TreeChoppingVision(profile=runtime.display_profile)
        ready = axe.axe_action_ready
        def switch(frame):
            return ensure_axe_equipped(runtime, adapter, axe, frame=frame, max_attempts=2)
        def active(frame):
            return axe.is_axe_equipped(frame, runtime=runtime)
    elif tool == "rod":
        rod = FishingVision(fullscreen=runtime.display_profile == DisplayProfile.FULLSCREEN)
        ready = rod.rod_action_ready
        def switch(frame):
            return ensure_fishing_rod_equipped(runtime, adapter, rod, frame=frame, max_attempts=2)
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
