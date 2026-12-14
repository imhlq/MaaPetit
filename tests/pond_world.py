"""Synthetic pond patrol world and shared tool recognition fixtures."""
from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np
from numpy.typing import NDArray

from maapetit.agent.game_keys import Binding, GameKeys
from maapetit.agent.fishing_vision import ROD_ACTION_ROI
from maapetit.agent.route_geometry import GRID_STEP_X, GRID_STEP_Y, PLAYER_TILE_CENTER_XY

ROOT = Path(__file__).resolve().parents[1]


def _stamp_axe_hud(frame: NDArray[np.uint8]) -> None:
    """Stamp the real binary `axe_action_icon.png` + `tool_tab.png` onto a synthetic 1280x720 frame."""
    axe_tpl = cv2.imread(
        str(ROOT / "resource" / "image" / "exploration" / "axe_action_icon.png"),
        cv2.IMREAD_GRAYSCALE,
    )
    tab_tpl = cv2.imread(
        str(ROOT / "resource" / "image" / "fishing" / "tool_tab.png"),
        cv2.IMREAD_COLOR,
    )
    if axe_tpl is not None:
        rx, ry, _, _ = ROD_ACTION_ROI
        ox, oy = rx + 27, ry + 50
        th, tw = axe_tpl.shape[:2]
        mask = axe_tpl > 127
        patch = frame[oy : oy + th, ox : ox + tw]
        patch[mask] = (245, 245, 245)
    if tab_tpl is not None:
        th, tw = tab_tpl.shape[:2]
        frame[565 : 565 + th, 1190 : 1190 + tw] = tab_tpl


def _make_wheel_frame(*, axe_xy: tuple[int, int] = (784, 444), highlighted: bool = False) -> NDArray[np.uint8]:
    """Render a synthetic 1280x720 open `Tab` radial tool wheel with the axe glyph at `axe_xy`."""
    frame = np.full((720, 1280, 3), (36, 150, 120), dtype=np.uint8)
    cx, cy = axe_xy
    fill_bgr = (70, 210, 248) if highlighted else (212, 232, 236)
    cv2.circle(frame, (cx, cy), 46, fill_bgr, -1)
    wheel_tpl = cv2.imread(
        str(ROOT / "resource" / "image" / "exploration" / "wheel_axe_icon.png"),
        cv2.IMREAD_GRAYSCALE,
    )
    assert wheel_tpl is not None
    th, tw = wheel_tpl.shape[:2]
    x0, y0 = cx - tw // 2, cy - th // 2
    glyph = wheel_tpl > 127
    sub = frame[y0 : y0 + th, x0 : x0 + tw]
    sub[glyph] = (52, 68, 82)
    return frame


class _OkJob:
    succeeded = True

    def wait(self):
        return self


_MOVE_CODES = (ord("W"), ord("A"), ord("S"), ord("D"))
SIM_SWING_S = 0.95  # Live game (12-11 17:05 recording): one held axe swing.
_OPPOSITE_KEY = {ord("W"): ord("S"), ord("S"): ord("W"), ord("A"): ord("D"), ord("D"): ord("A")}
_LUNGE_DIR = {ord("W"): (0.0, -1.0), ord("S"): (0.0, 1.0), ord("A"): (-1.0, 0.0), ord("D"): (1.0, 0.0)}


class _VirtualTileWorld:
    """2D continuous top-down world simulator for pond patrol tests."""

    def __init__(
        self,
        cells: dict[tuple[int, int], str],
        *,
        start_xy: tuple[float, float] = (0.0, 0.0),
        axe_equipped: bool = True,
        occluded_canopy_cells: set[tuple[int, int]] | None = None,
        start_view_canopy_cells: set[tuple[int, int]] | None = None,
        pickup_labels: set[tuple[float, float]] | None = None,
        tree_cells: set[tuple[int, int]] | None = None,
        camera_yaw_deg: float = 0.0,
        enable_camera_yaw: bool = False,
        pickup_walks_onto_spur: bool = False,
        slide_after_pickups: tuple[int, float] | None = None,
        yaw_kick_after_pickups: tuple[int, float] | None = None,
        speed_cells_s: float = 2.15,
        key_dead_s: float = 0.0,
        lateral_gain: float = 1.0,
        axe_blob_flicker: bool = False,
        turn_dead_s: float = 0.0,
        pickup_drift_y: float = 0.0,
        lateral_glide_cells: float = 0.0,
        forward_glide_cells: float = 0.0,
        pickup_walk_fraction: float = 1.0,
        swing_lunge_cells: float = 0.0,
        trunk_radius_cells: float = 0.86,
        route_style: str = "tiles",
        lighting: str = "day",
    ):
        self.cells = dict(cells)
        # Live 12-11 run: an axe swing with no trunk in front carries the character on in its facing direction
        # (~0.4-0.5 cells per swing); a trunk stops it.
        self.swing_lunge_cells = float(swing_lunge_cells)
        # Big trunks stop the character well short of their center: in the 12-11 run it stood ~0.4 cells off
        # the road column through every swing on a task tile one cell out (trunk two cells out).
        self.trunk_radius_cells = float(trunk_radius_cells)
        # "line": the road is 耕种土路 with a white line along its middle (pale blue at night), task tiles are
        # 原始沙土路 (tan by day, pale grey at night). "tiles": the original colored stone road.
        self.route_style = str(route_style)
        self.lighting = str(lighting)
        # Live 23:48 run: ~300 px/s (4 cells/s), the first ~0.08 s of every key press moves nothing, and
        # standing `A`/`D` pulses traveled far more than the nominal model (overshooting the road column).
        self.speed_cells_s = float(speed_cells_s)
        self.key_dead_s = float(key_dead_s)
        self.lateral_gain = float(lateral_gain)
        self._key_elapsed: dict[int, float] = {}
        # A movement key pointing away from the current facing first turns the character in place
        # (`turn_dead_s` per 90 deg). After a pickup the facing is neutral.
        self.turn_dead_s = float(turn_dead_s)
        self._facing: int | None = ord("W")
        self._key_dead: dict[int, float] = {}
        # Live 00:19 run: a standing `A`/`D` tap keeps sliding ~25 px after release (0.09 s -> 54 px).
        self.lateral_glide_cells = float(lateral_glide_cells)
        # Live 12-12 00:13 run: a `W` step from standing slid on ~10-25 px past its time-based travel.
        self.forward_glide_cells = float(forward_glide_cells)
        self._key_glide: dict[int, float] = {}
        # Holding the attack button swings once at once and again every `SIM_SWING_S` while it stays down.
        self._attack_held_s: float | None = None
        self.attack_presses = 0  # Times the attack button went down for a held swing.
        self.stand_lateral: list[int] = []  # Standing `A`/`D` presses, with `F` holds as separators.
        # The pickup auto-walk heads toward the dropped log: `fraction` of the way onto the spur, stopping
        # a little off the spur's row (world `y`, cells).
        self.pickup_drift_y = float(pickup_drift_y)
        self.pickup_walk_fraction = float(pickup_walk_fraction)
        # Live 23:48 run: the blue-grey axe blade beside the sprite segments as road on every other frame.
        self.axe_blob_flicker = bool(axe_blob_flicker)
        self._captures = 0
        # Live game: `W` into a trunk slides the character sideways once (screen-lateral grid units).
        self.slide_after_pickups = slide_after_pickups
        # Live 01:07 run: the game camera turned ~20 deg by itself right after a tree fell.
        self.yaw_kick_after_pickups = yaw_kick_after_pickups
        self.forward_yaws: list[float] = []  # Camera yaw at every `W` press.
        self._slide_armed: float | None = None
        self._slide_done = False
        # Live game: holding `F` auto-walks the character to the dropped log, i.e. onto the chopped spur.
        self.pickup_walks_onto_spur = bool(pickup_walks_onto_spur)
        self.occluded_canopy_cells = set(occluded_canopy_cells or ())
        # Crowns that hide these cells only from the starting camera angle (seen from the side they don't).
        self.start_view_canopy_cells = set(start_view_canopy_cells or ())
        # Floating item name labels ("金针菇" bubbles): road-colored, drawn upright above the item.
        self.pickup_labels = set(pickup_labels or ())
        self.tree_cells = set(tree_cells or ())
        self.camera_yaw_deg = float(camera_yaw_deg)
        self.enable_camera_yaw = bool(enable_camera_yaw)
        self.wx, self.wy = float(start_xy[0]), float(start_xy[1])
        self.axe_equipped = axe_equipped
        self.wheel_open = False
        self.wheel_highlighted = False
        self.stopped = False
        self.capture_vertical_scale = 1.0
        self.game_keys = GameKeys()
        self.bindings = self.game_keys
        self.held: set[int] = set()
        self.logs: list[str] = []
        self.swings = 0
        self.interact_holds: list[float] = []
        self.key_holds: list[tuple[int, float]] = []
        self.camera_moves: list[tuple[int, int]] = []
        self.toasts_queue: list[str] = []
        self._active_key_codes: set[int] = set()
        self.controller = self

    # --- Runtime & Controller methods ---
    def log(self, msg: str, detail: bool = False, **kwargs) -> None:
        del detail, kwargs
        self.logs.append(msg)

    def sleep(self, seconds: float) -> None:
        del seconds

    def move(self, x: int, y: int) -> None:
        if self.wheel_open and abs(x - 784) <= 40 and abs(y - 444) <= 40:
            self.wheel_highlighted = True

    def click(self, x: int, y: int, post_delay: float = 0.0) -> None:
        del x, y, post_delay

    def ocr(self, roi=None, frame=None):
        del roi, frame
        return []

    def find_text(self, keywords, roi=None, frame=None, ignore_case=False):
        del roi, frame, ignore_case
        if self.wheel_open and any("工具" in kw for kw in keywords):
            return SimpleNamespace(text="工具焕新", box=(1060, 60, 120, 36))
        if self.toasts_queue:
            active = self.toasts_queue[0]
            for kw in keywords:
                if kw in active:
                    return SimpleNamespace(text=active, box=(540, 180, 200, 40))
        return None

    def post_key_down(self, vk: int):
        if vk == 0x09:  # Tab
            self.wheel_open = True
        self._active_key_codes.add(vk)
        return _OkJob()

    def post_key_up(self, vk: int):
        self._active_key_codes.discard(vk)
        return _OkJob()

    def post_click_key(self, vk: int):
        if vk == ord("Z") and self.toasts_queue and "没有力气" in self.toasts_queue[0]:
            self.toasts_queue.pop(0)
        return _OkJob()

    # --- ForegroundInput adapter methods ---
    def check(self) -> None:
        return None

    def foreground(self) -> bool:
        return True

    def release(self) -> None:
        self._active_key_codes.clear()
        self.held.clear()

    def release_key(self, vk: int) -> None:
        if vk == 0x09 and self.wheel_open:
            self.wheel_open = False
            if self.wheel_highlighted:
                self.axe_equipped = True
        if vk in self._active_key_codes:
            # The game sees the same key-up as `_up`, so letting go still ends with the sideways glide.
            self._up(Binding("key", vk))
        self._active_key_codes.discard(vk)
        self.held.discard(vk)

    def release_mouse(self, button: int) -> None:
        self._active_key_codes.discard(button)
        if button == 0:
            self._attack_held_s = None

    def _down(self, binding: Binding) -> None:
        code = binding.code
        if binding.kind == "mouse":
            self._active_key_codes.add(code)
            if code == 0 and self._attack_held_s is None:
                self._attack_held_s = 0.0
                self.attack_presses += 1
                self.click_mouse(0)
            return
        moving = [c for c in self._active_key_codes if c in _MOVE_CODES]
        self._active_key_codes.add(code)
        self._key_elapsed[code] = 0.0
        self._key_glide[code] = 0.0
        if code == ord("F"):
            self.stand_lateral.append(code)
        if code == ord("W"):
            self.forward_yaws.append(self.camera_yaw_deg)
        if code not in _MOVE_CODES:
            return
        if moving:  # Steering while already walking never turns in place and does not glide.
            self._key_dead[code] = 0.0
            return
        turn = 0.0
        if self._facing is not None and self._facing != code:
            turn = 2.0 * self.turn_dead_s if _OPPOSITE_KEY[code] == self._facing else self.turn_dead_s
        self._key_dead[code] = turn + (self.key_dead_s if code in (ord("W"), ord("S")) else 0.0)
        self._facing = code
        if code in (ord("A"), ord("D")):
            self.stand_lateral.append(code)
            self._key_glide[code] = self.lateral_glide_cells
        elif code == ord("W"):
            self._key_glide[code] = self.forward_glide_cells

    def _up(self, binding: Binding) -> None:
        code = binding.code
        self._active_key_codes.discard(code)
        glide = self._key_glide.pop(code, 0.0)
        if glide > 0.0 and self._key_elapsed.get(code, 0.0) > self._key_dead.get(code, 0.0):
            if code == ord("W"):
                self._move(0.0, -glide)
            else:
                self._move(-glide if code == ord("A") else glide, 0.0)

    def wait(self, seconds: float, restore: bool = False) -> None:
        del restore
        dur = float(seconds)
        # Speed: ~2.1 grid tiles per second in calm walking mode -> 0.22s moves ~0.46 tiles.
        speed = self.speed_cells_s
        rad = math.radians(self.camera_yaw_deg) if self.enable_camera_yaw else 0.0
        cos_g, sin_g = math.cos(rad), math.sin(rad)
        if self._attack_held_s is not None and 0 in self._active_key_codes:
            prev, self._attack_held_s = self._attack_held_s, self._attack_held_s + dur
            # Swings at `k * SIM_SWING_S` (k >= 1) falling in `[prev, held)`; the one at 0 came with the press.
            k = max(1, math.ceil((prev - 1e-6) / SIM_SWING_S))
            while k * SIM_SWING_S < self._attack_held_s - 1e-6:
                self.click_mouse(0)
                k += 1
        for code in list(self._active_key_codes):
            if code == 0 and self._attack_held_s is not None:
                continue  # The held attack button (counted above).
            self.key_holds.append((code, dur))
            start = self._key_elapsed.get(code, 0.0)
            self._key_elapsed[code] = start + dur
            dead = self._key_dead.get(code, self.key_dead_s)
            eff = max(0.0, start + dur - max(start, dead)) if dead > 0.0 else dur
            dxs, dys = 0.0, 0.0
            if code == ord("W"):
                if self._slide_armed is not None:
                    dxs, self._slide_armed = self._slide_armed, None
                elif dead > 0.0 or dur >= 0.075:
                    dys = -eff * speed
            elif code == ord("S"):
                dys = eff * speed
            elif code == ord("A"):
                dxs = -eff * speed * self.lateral_gain
            elif code == ord("D"):
                dxs = eff * speed * self.lateral_gain
            elif code == ord("F"):
                self.interact_holds.append(dur)
                if self.yaw_kick_after_pickups is not None and len(self.interact_holds) == self.yaw_kick_after_pickups[0]:
                    self.camera_yaw_deg += float(self.yaw_kick_after_pickups[1])
                if (
                    self.slide_after_pickups is not None
                    and not self._slide_done
                    and len(self.interact_holds) >= self.slide_after_pickups[0]
                ):
                    self._slide_done = True
                    self._slide_armed = float(self.slide_after_pickups[1])
                if self.pickup_walks_onto_spur:
                    self._walk_onto_adjacent_spur()
                self._facing = None
                continue
            self._move(dxs, dys)

    def _move(self, dxs: float, dys: float) -> None:
        """Move by screen-aligned grid units (camera yaw applied), unless a tree trunk blocks it."""
        if dxs == 0.0 and dys == 0.0:
            return
        rad = math.radians(self.camera_yaw_deg) if self.enable_camera_yaw else 0.0
        cos_g, sin_g = math.cos(rad), math.sin(rad)
        nx = self.wx + (dxs * cos_g - dys * sin_g)
        ny = self.wy + (dxs * sin_g + dys * cos_g)
        # Solid tree-trunk collision backstop (`r <= 0.85` grid units from trunk center).
        blocked = any(math.hypot(nx - tx, ny - ty) < self.trunk_radius_cells for tx, ty in self.tree_cells)
        if not blocked:
            self.wx, self.wy = nx, ny

    def _draw_line_route(self, frame: NDArray[np.uint8], project, night: bool) -> None:
        soil = (44, 40, 38) if night else (32, 81, 133)
        line = (214, 159, 105) if night else (238, 240, 240)
        task = (120, 125, 121) if night else (88, 169, 204)
        paths = {c for c, k in self.cells.items() if k == "path"}
        for (gx, gy) in paths:
            cv2.fillConvexPoly(frame, project(float(gx), float(gy), 0.5, 0.5), soil)
        for (gx, gy), kind in self.cells.items():
            if kind == "chop":
                cv2.fillConvexPoly(frame, project(float(gx), float(gy), 0.42, 0.41), task)
        half = 0.1
        for (gx, gy) in paths:
            cv2.fillConvexPoly(frame, project(float(gx), float(gy), half, half), line)
            for nx, ny in ((gx + 1, gy), (gx, gy + 1)):
                if (nx, ny) in paths:
                    mx, my = 0.5 * (gx + nx), 0.5 * (gy + ny)
                    hx = 0.5 if nx != gx else half
                    hy = 0.5 if ny != gy else half
                    cv2.fillConvexPoly(frame, project(mx, my, hx, hy), line)

    def _walk_onto_adjacent_spur(self) -> None:
        here = (round(self.wx), round(self.wy))
        if self.cells.get(here) == "chop" and math.hypot(here[0] - self.wx, here[1] - self.wy) <= 0.3:
            return
        spurs = [
            cell
            for cell, kind in self.cells.items()
            if kind == "chop" and math.hypot(cell[0] - self.wx, cell[1] - self.wy) <= 1.25
        ]
        if spurs:
            tx, ty = min(spurs, key=lambda c: math.hypot(c[0] - self.wx, c[1] - self.wy))
            f = self.pickup_walk_fraction
            self.wx = self.wx + f * (float(tx) - self.wx)
            self.wy = self.wy + f * (float(ty) - self.wy) + self.pickup_drift_y

    def click_mouse(self, button: int, seconds: float = 0.05) -> bool:
        del seconds
        if button == 0:
            self.swings += 1
            lunge = _LUNGE_DIR.get(self._facing) if self._facing is not None else None
            if self.swing_lunge_cells > 0.0 and lunge is not None:
                self._move(lunge[0] * self.swing_lunge_cells, lunge[1] * self.swing_lunge_cells)
        return True

    def capture(self) -> NDArray[np.uint8]:
        if self.wheel_open:
            return _make_wheel_frame(highlighted=self.wheel_highlighted)

        night = self.route_style == "line" and self.lighting == "night"
        # Lawn grass background: HSV ~(37, 200, 146) -> BGR ~(32, 146, 120); teal in the dark.
        frame = np.empty((720, 1280, 3), dtype=np.uint8)
        cv2.rectangle(frame, (0, 0, 1280, 720), (73, 68, 13) if night else (32, 146, 120), cv2.FILLED)
        # Bare dirt strip on far right to continuously test zero dirt false-positives: BGR ~(95, 148, 210)
        if not self.enable_camera_yaw and self.route_style != "line":
            cv2.rectangle(frame, (960, 0, 320, 720), (95, 148, 210), cv2.FILLED)

        ox, oy = PLAYER_TILE_CENTER_XY
        rad = math.radians(self.camera_yaw_deg) if self.enable_camera_yaw else 0.0
        cos_g, sin_g = math.cos(rad), math.sin(rad)
        foreshorten = float(GRID_STEP_Y) / float(GRID_STEP_X)

        def _project_tile_poly(gx: float, gy: float, half_gx: float, half_gy: float) -> NDArray[np.int32]:
            corners = np.array(
                [
                    [gx - half_gx, gy - half_gy],
                    [gx + half_gx, gy - half_gy],
                    [gx + half_gx, gy + half_gy],
                    [gx - half_gx, gy + half_gy],
                ],
                dtype=np.float32,
            )
            rel_x = corners[:, 0] - float(self.wx)
            rel_y = corners[:, 1] - float(self.wy)
            xs = float(ox) + (rel_x * cos_g + rel_y * sin_g) * float(GRID_STEP_X)
            ys = float(oy) + (-rel_x * sin_g + rel_y * cos_g) * float(GRID_STEP_X) * foreshorten
            return np.round(np.stack([xs, ys], axis=1)).astype(np.int32)

        if self.route_style == "line":
            self._draw_line_route(frame, _project_tile_poly, night)
        for (gx, gy), kind in self.cells.items():
            if self.route_style == "line":
                continue
            if not self.enable_camera_yaw:
                cx = int(round(ox + (gx - self.wx) * GRID_STEP_X))
                cy = int(round(oy + (gy - self.wy) * GRID_STEP_Y))
                if cx < -80 or cx > 1360 or cy < -80 or cy > 800:
                    continue
                if kind == "path":
                    x0, x1 = max(0, cx - 49), min(1280, cx + 49)
                    y0, y1 = max(0, cy - 34), min(720, cy + 34)
                    frame[y0:y1, x0:x1] = (176, 192, 173)
                elif kind == "chop":
                    x0, x1 = max(0, cx - 41), min(1280, cx + 41)
                    y0, y1 = max(0, cy - 31), min(720, cy + 31)
                    frame[y0:y1, x0:x1] = (88, 169, 204)
            else:
                if kind == "path":
                    poly = _project_tile_poly(float(gx), float(gy), 0.49, 0.45)
                    cv2.fillConvexPoly(frame, poly, (176, 192, 173))
                elif kind == "chop":
                    poly = _project_tile_poly(float(gx), float(gy), 0.42, 0.41)
                    cv2.fillConvexPoly(frame, poly, (88, 169, 204))

        # Render orchard trees (trunk + emerald crown shifted slightly upward on screen so North spurs stay open!).
        for tx, ty in self.tree_cells:
            rel_x = float(tx) - float(self.wx)
            rel_y = float(ty) - float(self.wy)
            cx = int(round(ox + (rel_x * cos_g + rel_y * sin_g) * GRID_STEP_X))
            cy = int(round(oy + (-rel_x * sin_g + rel_y * cos_g) * GRID_STEP_Y))
            if -140 <= cx <= 1420 and -140 <= cy <= 840:
                cv2.circle(frame, (cx, cy), 26, (34, 52, 86), -1)  # Trunk
                cv2.circle(frame, (cx, cy - 38), 64, (62, 122, 75), -1)  # Emerald canopy

        # Render opaque emerald tree canopy over any occluded cells unless the player has stepped right onto it.
        start_view = abs(((self.camera_yaw_deg + 180.0) % 360.0) - 180.0) < 45.0
        for gx, gy in self.occluded_canopy_cells | (self.start_view_canopy_cells if start_view else set()):
            if math.hypot(gx - self.wx, gy - self.wy) <= 0.38:
                continue
            rel_x, rel_y = float(gx) - float(self.wx), float(gy) - float(self.wy)
            cx = int(round(ox + (rel_x * cos_g + rel_y * sin_g) * GRID_STEP_X))
            cy = int(round(oy + (-rel_x * sin_g + rel_y * cos_g) * GRID_STEP_Y))
            x0, x1 = max(0, cx - 48), min(1280, cx + 48)
            y0, y1 = max(0, cy - 36), min(720, cy + 36)
            if x1 <= x0 or y1 <= y0:
                continue  # Off screen (a negative bound would slice from the far edge instead).
            # Emerald canopy foliage: BGR (62, 122, 75) -> HSV ~(53, 126, 122)
            frame[y0:y1, x0:x1] = (62, 122, 75)

        for lx, ly in self.pickup_labels:
            rel_x, rel_y = float(lx) - float(self.wx), float(ly) - float(self.wy)
            cx = int(round(ox + (rel_x * cos_g + rel_y * sin_g) * GRID_STEP_X))
            cy = int(round(oy + (-rel_x * sin_g + rel_y * cos_g) * GRID_STEP_Y)) - 123
            x0, x1 = max(0, cx - 36), min(1280, cx + 36)
            y0, y1 = max(0, cy - 19), min(720, cy + 19)
            if x1 > x0 and y1 > y0:
                frame[y0:y1, x0:x1] = (176, 192, 173)

        self._captures += 1
        if self.axe_blob_flicker and self._captures % 2 == 0:
            frame[321:371, 680:696] = (176, 192, 173)  # Axe blade held in the right hand.

        if self.axe_equipped:
            _stamp_axe_hud(frame)
        return frame
