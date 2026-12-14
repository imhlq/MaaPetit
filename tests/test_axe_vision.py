import unittest

import cv2
import numpy as np

from maapetit.agent.axe_vision import AxeVision, ensure_axe_equipped
from maapetit.agent.fishing_vision import ROD_ACTION_ROI
from .pond_world import ROOT, _make_wheel_frame, _stamp_axe_hud, _VirtualTileWorld


class AxeVisionTests(unittest.TestCase):
    def setUp(self):
        self.vision = AxeVision()

    def test_templates_loaded_and_distinguish_axe_from_fishing_rod(self) -> None:
        self.assertTrue(self.vision.axe_action_ready)
        self.assertTrue(self.vision.wheel_axe_ready)
        self.assertTrue(self.vision.tool_tab_ready)

        axe_frame = np.full((720, 1280, 3), (32, 146, 120), dtype=np.uint8)
        _stamp_axe_hud(axe_frame)
        self.assertTrue(self.vision.is_axe_equipped(axe_frame))

        # Stamp fishing rod icon instead -> must NOT match as axe!
        rod_frame = np.full((720, 1280, 3), (32, 146, 120), dtype=np.uint8)
        rod_tpl = cv2.imread(
            str(ROOT / "resource" / "image" / "fishing" / "rod_action_icon.png"),
            cv2.IMREAD_GRAYSCALE,
        )
        assert rod_tpl is not None
        rx, ry, _, _ = ROD_ACTION_ROI
        th, tw = rod_tpl.shape[:2]
        rod_frame[ry + 50 : ry + 50 + th, rx + 28 : rx + 28 + tw][rod_tpl > 127] = (245, 245, 245)
        self.assertFalse(self.vision.is_axe_equipped(rod_frame))

        wheel_frame = _make_wheel_frame(axe_xy=(784, 444))
        slot = self.vision.find_wheel_axe_slot(wheel_frame)
        self.assertIsNotNone(slot)
        assert slot is not None
        self.assertLessEqual(abs(slot[0] - 784), 6)
        self.assertLessEqual(abs(slot[1] - 444), 6)

    def test_ensure_axe_equipped_returns_immediately_when_already_holding_axe(self) -> None:
        world = _VirtualTileWorld({(0, 0): "path"}, axe_equipped=True)
        self.assertTrue(ensure_axe_equipped(world, world, self.vision))
