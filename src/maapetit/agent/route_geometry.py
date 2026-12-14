"""Top-down frame geometry and landmark masks for pond navigation."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from maapetit.agent.img_types import Frame


PLAYER_TILE_CENTER_XY: tuple[int, int] = (640, 450)
GRID_STEP_X: int = 100
GRID_STEP_Y: int = 75


def build_route_hud_mask(h: int, w: int) -> Frame:
    """Return uint8 mask (`255` = static HUD corner to ignore) for normalized `1280x720` frames."""
    hud = np.zeros((h, w), dtype=np.uint8)
    sy = h / 720.0
    sx = w / 1280.0
    hud[: max(1, int(round(92 * sy))), :] = 255
    hud[: max(1, int(round(270 * sy))), : max(1, int(round(384 * sx)))] = 255
    hud[min(h, int(round(615 * sy))) :, : max(1, int(round(225 * sx)))] = 255
    hud[min(h, int(round(520 * sy))) :, min(w, int(round(955 * sx))) :] = 255
    return hud


def build_player_sprite_mask(h: int, w: int) -> Frame:
    """Return uint8 mask (`255` = 3D character head/torso/boots silhouette) in normalized `1280x720`.

    Ignore player clothing when tracking landmarks underfoot.
    """
    mask = np.zeros((h, w), dtype=np.uint8)
    sy = h / 720.0
    sx = w / 1280.0
    mask[
        max(0, int(round(306 * sy))) : min(h, int(round(395 * sy))),
        max(0, int(round(609 * sx))) : min(w, int(round(679 * sx))),
    ] = 255
    mask[
        max(0, int(round(395 * sy))) : min(h, int(round(459 * sy))),
        max(0, int(round(607 * sx))) : min(w, int(round(664 * sx))),
    ] = 255
    return mask


@dataclass(frozen=True)
class RouteLandmark:
    """Side marker observed while the main road runs vertically (`W` = forward along the road).

    `dx` / `dy` are measured from the player's feet `PLAYER_TILE_CENTER_XY`; `side` is classified from
    the tile's offset to the road column (`rail_x`): `'west'` / `'east'` for spurs beside the road (`A` / `D`),
    `'ahead'` for an inline tile further up the road, and `'center'` for a tile under/near the player.
    """

    center_xy: tuple[float, float]
    dx: float
    dy: float
    side: str
    area_px: int
    x0: int
    x1: int
