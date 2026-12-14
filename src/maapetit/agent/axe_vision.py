"""Tool-wheel and equipped-axe recognition for memory-guided field work."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from maapetit.agent.daily.runtime import RESOURCE
from maapetit.agent.fishing_vision import (
    DIM_ROD_CC_THRESHOLD,
    DIM_ROD_MIN_BRIGHTNESS,
    ROD_ACTION_SCALES,
    ROD_ACTION_ROI,
    TOOL_TAB_CC_THRESHOLD,
    TOOL_TAB_ROI,
    TOOL_TAB_SQ_THRESHOLD,
    WHEEL_BADGE_ROI,
    WHEEL_CENTER_XY,
    WHEEL_SEARCH_ROI,
    dismiss_fishing_blocking_popup,
)
from maapetit.agent.game_view import DisplayProfile, scale_bottom_anchored_roi
from maapetit.agent.img_types import Frame

AXE_ACTION_CC_THRESHOLD: float = 0.62
WHEEL_AXE_CC_THRESHOLD: float = 0.62
WHEEL_AXE_DEFAULT_XY: tuple[int, int] = (784, 444)
VK_TAB: int = 0x09


def _resolve_tool_ring_vk(runtime) -> int:
    game_keys = getattr(runtime, "game_keys", None)
    if game_keys is not None and callable(getattr(game_keys, "get", None)):
        try:
            binding = game_keys.get("tool_ring")
            if getattr(binding, "kind", None) == "key":
                return int(binding.code)
        except Exception:
            pass
    return VK_TAB


class AxeVision:
    """Fast OpenCV HUD & tool-wheel matcher for the axe tool in normalized `1280x720`."""

    def __init__(
        self,
        image_root: Path = RESOURCE / "image" / "exploration",
        fishing_image_root: Path = RESOURCE / "image" / "fishing",
        profile: DisplayProfile = DisplayProfile.WINDOWED,
    ):
        self._image_root = image_root
        self._fishing_image_root = fishing_image_root
        self._fullscreen = profile == DisplayProfile.FULLSCREEN
        self._tool_tab: Frame | None = None
        self._axe_action_templates: list[Frame] = []
        self._wheel_axe_mask: Frame | None = None
        self._load_templates()

    @staticmethod
    def _load_bgr_path(path: Path) -> Frame | None:
        if not path.is_file():
            return None
        raw = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        if raw is None or raw.ndim != 3:
            return None
        return np.ascontiguousarray(raw[:, :, :3])

    @staticmethod
    def _load_gray_path(path: Path) -> Frame | None:
        if not path.is_file():
            return None
        raw = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        if raw is None or raw.ndim != 2:
            return None
        return np.ascontiguousarray(raw)

    def _load_templates(self) -> None:
        self._tool_tab = self._load_bgr_path(self._fishing_image_root / "tool_tab.png")
        axe_action = self._load_gray_path(self._image_root / "axe_action_icon.png")
        if axe_action is not None:
            scales = ROD_ACTION_SCALES if self._fullscreen else (1.0,)
            self._axe_action_templates = [
                axe_action
                if scale == 1.0
                else cv2.resize(axe_action, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
                for scale in scales
            ]
        self._wheel_axe_mask = self._load_gray_path(self._image_root / "wheel_axe_icon.png")

    @property
    def tool_tab_ready(self) -> bool:
        return self._tool_tab is not None

    @property
    def axe_action_ready(self) -> bool:
        return bool(self._axe_action_templates)

    @property
    def wheel_axe_ready(self) -> bool:
        return self._wheel_axe_mask is not None

    def is_tool_visible(self, frame: Frame | None, runtime=None) -> bool:
        """Confirm bottom-right `Tab` tool badge is visible (3D idle HUD active)."""
        if frame is None or frame.ndim != 3:
            return False
        v_scale = float(getattr(runtime, "capture_vertical_scale", 1.0)) if runtime is not None else 1.0
        rx, ry, rw, rh = scale_bottom_anchored_roi(TOOL_TAB_ROI, v_scale, pad_y=16)
        crop = frame[ry : ry + rh, rx : rx + rw]
        if crop.size and self._tool_tab is not None:
            th, tw = self._tool_tab.shape[:2]
            if crop.shape[0] >= th and crop.shape[1] >= tw:
                cc_map = cv2.matchTemplate(crop, self._tool_tab, cv2.TM_CCOEFF_NORMED)
                _, cc_val, _, max_loc = cv2.minMaxLoc(cc_map)
                if float(cc_val) >= TOOL_TAB_CC_THRESHOLD:
                    lx, ly = int(max_loc[0]), int(max_loc[1])
                    patch = crop[ly : ly + th, lx : lx + tw]
                    sq = 1.0 - float(cv2.matchTemplate(patch, self._tool_tab, cv2.TM_SQDIFF_NORMED)[0, 0])
                    if sq >= TOOL_TAB_SQ_THRESHOLD:
                        return True
        if runtime is not None and callable(getattr(runtime, "ocr", None)):
            for hit in runtime.ocr(roi=(rx, ry, rw, rh), frame=frame):
                if "tab" in getattr(hit, "text", "").lower():
                    return True
        return False

    def axe_action_score(
        self,
        frame: Frame | None,
        *,
        roi: tuple[int, int, int, int] = ROD_ACTION_ROI,
        min_brightness: int = 195,
    ) -> float:
        """Match the bottom-right white axe action silhouette."""
        if frame is None or frame.ndim != 3 or not self._axe_action_templates:
            return 0.0
        rx, ry, rw, rh = roi
        crop = frame[ry : ry + rh, rx : rx + rw]
        if not crop.size:
            return 0.0
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        v = hsv[:, :, 2]
        s = hsv[:, :, 1]
        h, w = v.shape

        def _match(mask: Frame) -> float:
            if int(np.count_nonzero(mask)) < 80:
                return 0.0
            return max(
                (
                    float(cv2.matchTemplate(mask, tpl, cv2.TM_CCOEFF_NORMED).max())
                    for tpl in self._axe_action_templates
                    if tpl.shape[0] <= h and tpl.shape[1] <= w
                ),
                default=0.0,
            )

        white_mask = ((v >= min_brightness) & (s <= 60)).astype(np.uint8) * 255
        nz = int(np.count_nonzero(white_mask))
        best = _match(white_mask) if nz >= 80 else 0.0
        if best >= AXE_ACTION_CC_THRESHOLD:
            return best

        fill_ratio = float(nz) / float(max(1, white_mask.size))
        if fill_ratio >= 0.14:
            hi_v = max(int(min_brightness) + 30, 225)
            hi_mask = ((v >= hi_v) & (s <= 55)).astype(np.uint8) * 255
            best = max(best, _match(hi_mask))
            if best < AXE_ACTION_CC_THRESHOLD:
                kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
                tophat = cv2.morphologyEx(v, cv2.MORPH_TOPHAT, kernel)
                th_mask = ((tophat >= 12) & (v >= min_brightness) & (s <= 65)).astype(np.uint8) * 255
                best = max(best, _match(th_mask))
        return best

    def is_axe_equipped(self, frame: Frame | None, runtime=None) -> bool:
        """Return True when the bottom-right HUD shows the axe as the active tool."""
        if frame is None:
            return False
        if self.axe_action_score(frame) >= AXE_ACTION_CC_THRESHOLD:
            return True
        return (
            self.is_tool_visible(frame, runtime=runtime)
            and self.axe_action_score(frame, min_brightness=DIM_ROD_MIN_BRIGHTNESS) >= DIM_ROD_CC_THRESHOLD
        )

    def find_wheel_axe_slot(self, frame: Frame | None) -> tuple[int, int] | None:
        """Locate the axe slot center `(x, y)` inside an open `Tab` radial tool wheel."""
        if frame is None or frame.ndim != 3 or self._wheel_axe_mask is None:
            return None
        rx, ry, rw, rh = WHEEL_SEARCH_ROI
        crop = frame[ry : ry + rh, rx : rx + rw]
        th, tw = self._wheel_axe_mask.shape[:2]
        if crop.shape[0] < th or crop.shape[1] < tw:
            return None
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        bright_bg = (hsv[:, :, 2] >= 170).astype(np.uint8) * 255
        bright_dil = cv2.dilate(bright_bg, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)))
        glyph_mask = ((hsv[:, :, 2] < 135) & (bright_dil > 0)).astype(np.uint8) * 255
        if int(np.count_nonzero(glyph_mask)) < 120:
            return None
        res = cv2.matchTemplate(glyph_mask, self._wheel_axe_mask, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        if float(max_val) < WHEEL_AXE_CC_THRESHOLD:
            return None
        return (rx + int(max_loc[0]) + tw // 2, ry + int(max_loc[1]) + th // 2)

    @staticmethod
    def is_wheel_slot_highlighted(frame: Frame | None, slot_xy: tuple[int, int]) -> bool:
        """Return True when the `Tab` wheel slot at `slot_xy` shows golden hover selection fill."""
        if frame is None or frame.ndim != 3:
            return False
        h, w = frame.shape[:2]
        cx, cy = int(slot_xy[0]), int(slot_xy[1])
        x0, y0 = max(0, cx - 48), max(0, cy - 48)
        x1, y1 = min(w, cx + 48), min(h, cy + 48)
        if x1 <= x0 or y1 <= y0:
            return False
        hsv = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
        gold = (
            (hsv[:, :, 0] >= 14)
            & (hsv[:, :, 0] <= 36)
            & (hsv[:, :, 1] >= 95)
            & (hsv[:, :, 2] >= 185)
        )
        return int(np.count_nonzero(gold)) >= 900


def ensure_axe_equipped(
    runtime,
    adapter,
    vision: AxeVision,
    *,
    frame: Frame | None = None,
    max_attempts: int = 3,
) -> bool:
    """Auto-switch to the axe via the `Tab` radial tool wheel if not currently holding an axe."""
    if not vision.axe_action_ready:
        return True

    curr = runtime.capture() if frame is None else frame
    if vision.is_axe_equipped(curr, runtime=runtime):
        return True

    if (
        curr is not None
        and vision.tool_tab_ready
        and not vision.is_tool_visible(curr, runtime=runtime)
        and callable(getattr(runtime, "ocr", None))
    ):
        cleared, refreshed = dismiss_fishing_blocking_popup(runtime, curr)
        if cleared and refreshed is not None:
            curr = refreshed
            if vision.is_axe_equipped(curr, runtime=runtime):
                return True

    from maapetit.agent.navigation.controller import relative_camera

    tool_vk = _resolve_tool_ring_vk(runtime)
    attempts = max(1, int(max_attempts))

    def _wheel_open(img: Frame | None) -> bool:
        if img is None:
            return False
        if callable(getattr(runtime, "find_text", None)):
            if runtime.find_text(("工具焕新", "工具换新"), roi=WHEEL_BADGE_ROI, frame=img) is not None:
                return True
        return vision.find_wheel_axe_slot(img) is not None

    def _axe_highlighted(img: Frame | None, slot_xy: tuple[int, int]) -> bool:
        if img is None:
            return False
        if vision.is_wheel_slot_highlighted(img, slot_xy):
            return True
        if callable(getattr(runtime, "find_text", None)):
            sx, sy = slot_xy
            label_roi = (max(0, sx - 75), max(0, sy - 95), 150, 68)
            if runtime.find_text(("斧头", "斧子", "伐木斧"), roi=label_roi, frame=img) is not None:
                return True
        return False

    for attempt in range(attempts):
        if runtime.stopped:
            return False
        fg_fn = getattr(adapter, "foreground", None)
        was_fg = bool(fg_fn()) if callable(fg_fn) else True
        adapter.check()
        if not was_fg:
            runtime.sleep(0.18)

        tab_held = False
        wheel_opened = False
        slot_xy = WHEEL_AXE_DEFAULT_XY
        try:
            if adapter.controller.post_key_down(tool_vk).wait().succeeded:
                adapter.held.add(tool_vk)
                tab_held = True
            runtime.sleep(0.28)
            wheel_frame = runtime.capture()
            if not _wheel_open(wheel_frame):
                runtime.sleep(0.22)
                wheel_frame = runtime.capture()
                wheel_opened = _wheel_open(wheel_frame)
            else:
                wheel_opened = True

            if wheel_opened:
                detected_slot = vision.find_wheel_axe_slot(wheel_frame)
                if detected_slot is not None:
                    slot_xy = detected_slot

                vx = int(slot_xy[0] - WHEEL_CENTER_XY[0])
                vy = round((slot_xy[1] - WHEEL_CENTER_XY[1]) / getattr(runtime, "capture_vertical_scale", 1.0))
                relative_camera(runtime.controller, vx, vy)
                runtime.sleep(0.15)
                sel_frame = runtime.capture()
                if not _axe_highlighted(sel_frame, slot_xy):
                    relative_camera(runtime.controller, int(round(vx * 1.4)), int(round(vy * 1.4)))
                    runtime.sleep(0.12)
                    sel_frame = runtime.capture()
                if not _axe_highlighted(sel_frame, slot_xy):
                    runtime.move(*slot_xy)
                    runtime.sleep(0.14)
        finally:
            if tab_held:
                adapter.release_key(tool_vk)

        if not wheel_opened:
            if attempt + 1 < attempts and not runtime.stopped:
                runtime.sleep(0.18)
                retry_frame = runtime.capture()
                if retry_frame is not None:
                    if vision.is_axe_equipped(retry_frame, runtime=runtime):
                        return True
                    if (
                        vision.tool_tab_ready
                        and not vision.is_tool_visible(retry_frame, runtime=runtime)
                        and callable(getattr(runtime, "ocr", None))
                    ):
                        cleared, refreshed = dismiss_fishing_blocking_popup(runtime, retry_frame)
                        if cleared and refreshed is not None and vision.is_axe_equipped(refreshed, runtime=runtime):
                            return True
            continue

        runtime.sleep(0.42)
        after_frame = runtime.capture()

        # Toggle-wheel fallback: click axe slot directly if wheel stays open after releasing Tab.
        if _wheel_open(after_frame):
            runtime.click(int(slot_xy[0]), int(slot_xy[1]), post_delay=0.42)
            after_frame = runtime.capture()
            if _wheel_open(after_frame):
                runtime.controller.post_click_key(tool_vk).wait()
                runtime.sleep(0.25)
                after_frame = runtime.capture()

        if vision.is_axe_equipped(after_frame, runtime=runtime):
            runtime.log("检测到当前未手持斧头，已自动通过工具轮盘切换为斧头。")
            return True

        if attempt + 1 < attempts and not runtime.stopped:
            runtime.sleep(0.22)
            recheck = runtime.capture()
            if vision.is_axe_equipped(recheck, runtime=runtime):
                runtime.log("检测到当前未手持斧头，已自动通过工具轮盘切换为斧头。")
                return True

    runtime.log("未能自动切换为斧头，请确认工具轮盘中已有斧头或手动手持斧头后重试。")
    return False
