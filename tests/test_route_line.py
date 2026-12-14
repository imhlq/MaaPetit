from __future__ import annotations

import unittest

import cv2
import numpy as np
from numpy.typing import NDArray

from datetime import datetime, timedelta, timezone

from maapetit.agent.route_line import (
    SOIL_BROWN_V_MAX,
    TASK_DAY_S,
    TASK_DAY_V_MIN,
    LineLight,
    detect_route_line,
    detect_task_tiles,
    estimate_route_yaw_deg,
    game_hour_now,
    line_light,
    model_hour,
    observe_line_route,
    parse_sun_hours,
    set_line_light,
    sun_level,
)
from maapetit.agent.route_geometry import PLAYER_TILE_CENTER_XY

from .pond_world import _VirtualTileWorld

OX, OY = PLAYER_TILE_CENTER_XY


def hsv_bgr(h: int, s: int, v: int) -> tuple[int, int, int]:
    b, g, r = cv2.cvtColor(np.array([[[h, s, v]]], dtype=np.uint8), cv2.COLOR_HSV2BGR)[0, 0]
    return int(b), int(g), int(r)


def _straight(n: int = 8) -> dict[tuple[int, int], str]:
    return {(0, y): "path" for y in range(0, -n, -1)}


def _frame(cells, pos, *, lighting: str = "day", yaw: float = 0.0, canopy=(), trees=()) -> NDArray[np.uint8]:
    world = _VirtualTileWorld(
        cells,
        start_xy=pos,
        axe_equipped=True,
        enable_camera_yaw=True,
        camera_yaw_deg=yaw,
        route_style="line",
        lighting=lighting,
        occluded_canopy_cells=set(canopy),
        tree_cells=set(trees),
    )
    return world.capture()


class LineRouteVisionTests(unittest.TestCase):
    def test_rail_and_heading_come_from_the_line_by_day_and_night(self) -> None:
        for lighting in ("day", "night"):
            with self.subTest(lighting=lighting):
                view = observe_line_route(_frame(_straight(), (0.0, -2.0), lighting=lighting))
                self.assertEqual(view.lighting, lighting)
                assert view.rail_x is not None
                self.assertAlmostEqual(view.rail_x, OX, delta=3.0)
                assert view.skew_deg is not None
                self.assertAlmostEqual(view.skew_deg, 0.0, delta=0.5)
                self.assertGreater(view.ahead_px, 300.0)
                self.assertTrue(view.under_feet)
                self.assertFalse(view.end_ahead or view.hidden_ahead)
                self.assertEqual(view.branches, ())

                off = observe_line_route(_frame(_straight(), (0.3, -2.0), lighting=lighting))
                assert off.rail_x is not None
                self.assertAlmostEqual(off.rail_x - OX, -30.0, delta=4.0)

    def test_heading_matches_the_camera_yaw_sign_used_by_the_grid_alignment(self) -> None:
        # `estimate_grid_skew_deg` reads a `+8` deg camera yaw as about `-8`: the line must agree.
        for yaw in (8.0, -8.0, 18.0):
            view = observe_line_route(_frame(_straight(), (0.0, -2.0), yaw=yaw))
            assert view.skew_deg is not None
            self.assertAlmostEqual(view.skew_deg, -yaw, delta=1.0)

    def test_route_end_ahead_and_at_the_feet(self) -> None:
        ahead = observe_line_route(_frame(_straight(), (0.0, -5.0)))
        self.assertTrue(ahead.end_ahead)
        self.assertFalse(ahead.hidden_ahead)
        self.assertAlmostEqual(ahead.ahead_px, 2 * 75, delta=15)

        here = observe_line_route(_frame(_straight(), (0.0, -7.0)))
        self.assertEqual(here.ahead_px, 0.0)
        self.assertTrue(here.under_feet)

        past = observe_line_route(_frame(_straight(), (0.0, -7.8)))
        self.assertFalse(past.under_feet)
        self.assertGreater(past.behind_px, 100.0)

    def test_corner_branches_ahead_and_at_the_feet(self) -> None:
        cells = {**_straight(5), **{(x, -4): "path" for x in range(-1, -5, -1)}}
        for lighting in ("day", "night"):
            with self.subTest(lighting=lighting):
                two_ahead = observe_line_route(_frame(cells, (0.0, -2.0), lighting=lighting))
                west = two_ahead.branch("west")
                assert west is not None
                self.assertAlmostEqual(west.dy, -150.0, delta=12.0)
                self.assertIsNone(two_ahead.branch("east"))
                self.assertFalse(two_ahead.end_ahead)

                at_feet = observe_line_route(_frame(cells, (0.0, -4.0), lighting=lighting))
                west = at_feet.branch("west")
                assert west is not None
                self.assertAlmostEqual(west.dy, 0.0, delta=12.0)
                self.assertEqual(at_feet.ahead_px, 0.0)

    def test_z_bend_is_a_jog_off_the_players_own_leg_and_a_corner_is_not(self) -> None:
        # Live 12-12 12:00: close to a one-tile Z bend the next leg, seen above the head, won the fit and read as
        # the player standing a tile off the line; the route then turned there and walked off it.
        for lighting in ("day", "night"):
            for py in (-1.0, -2.6, -3.3, -4.0):
                with self.subTest(lighting=lighting, py=py):
                    view = observe_line_route(_frame(_z_bend(), (0.0, py), lighting=lighting))
                    assert view.rail_x is not None
                    self.assertAlmostEqual(view.rail_x, OX, delta=15)
                    east = view.branch("east")
                    assert east is not None
                    self.assertTrue(east.jog)
                    self.assertAlmostEqual(east.dy, -75.0 * (4.0 + py), delta=12.0)
        corner = {**{(0, y): "path" for y in range(0, -5, -1)}, **{(x, -4): "path" for x in range(1, 5)}}
        for py in (-1.0, -3.3):
            with self.subTest(corner=py):
                east = observe_line_route(_frame(corner, (0.0, py))).branch("east")
                assert east is not None
                self.assertFalse(east.jog)

    def test_line_running_into_a_tree_crown_is_hidden_not_ended(self) -> None:
        view = observe_line_route(_frame(_straight(9), (0.0, 0.0), canopy={(0, -4), (0, -5), (0, -6)}))
        self.assertTrue(view.hidden_ahead)
        self.assertFalse(view.end_ahead)

    def test_leaves_over_the_line_with_the_road_going_on_are_hidden_not_an_end(self) -> None:
        # Live 12-12 11:48: ginkgo leaves hung over the line (not the whole road) and the run stopped there as
        # if the route ended. The road's soil shows on past the leaves; a real end has grass there.
        frame = _frame(_straight(9), (0.0, -2.0))
        top = OY - 225
        soil = tuple(int(c) for c in frame[top + 20, OX - 22])
        cv2.rectangle(frame, (OX - 30, 0), (OX + 30, top), soil, -1)  # Line gone from here on, soil goes on.
        cv2.ellipse(frame, (OX - 6, top - 50), (26, 20), 0, 0, 360, (40, 200, 230), -1)  # Sunlit leaves.
        view = observe_line_route(frame)
        self.assertFalse(view.end_ahead)
        self.assertTrue(view.hidden_ahead)

    def test_task_tiles_beside_the_line_by_day_and_night(self) -> None:
        cells = {**_straight(), (1, -2): "chop", (-1, -3): "chop"}
        for lighting in ("day", "night"):
            with self.subTest(lighting=lighting):
                view = observe_line_route(_frame(cells, (0.0, -2.0), lighting=lighting))
                found = sorted((t.side, round(t.dx / 25) * 25, round(t.dy / 25) * 25) for t in view.tiles)
                self.assertEqual(found, [("east", 100, 0), ("west", -100, -75)])

    def test_a_line_on_sunlit_grey_road_counts_but_not_on_the_lavender_beach_sand(self) -> None:
        def strip_on(ground_hsv: tuple[int, int, int]) -> int:
            frame = np.full((720, 1280, 3), hsv_bgr(55, 150, 150), np.uint8)  # Grass.
            cv2.rectangle(frame, (270, 200), (330, 520), hsv_bgr(*ground_hsv), -1)
            cv2.rectangle(frame, (295, 200), (305, 520), hsv_bgr(107, 90, 240), -1)  # The pale-blue line.
            return int(np.count_nonzero(detect_route_line(frame)))

        # 12-12 00:13: in a crown's shade the line read 18 px wide with a blue glow (~7 px) along each edge,
        # so the soil started ~12 px off it on both sides (42 px from soil to soil).
        frame = np.full((720, 1280, 3), hsv_bgr(55, 150, 150), np.uint8)
        cv2.rectangle(frame, (260, 200), (340, 520), hsv_bgr(130, 40, 80), -1)
        cv2.rectangle(frame, (280, 200), (320, 520), hsv_bgr(118, 95, 110), -1)
        cv2.rectangle(frame, (291, 200), (309, 520), hsv_bgr(106, 95, 220), -1)
        self.assertGreater(int(np.count_nonzero(detect_route_line(frame))), 3000)

        self.assertGreater(strip_on((132, 30, 108)), 1000)  # 12-11 23:57: the far road in full sun.
        self.assertGreater(strip_on((10, 25, 80)), 1000)  # Shaded road.
        self.assertEqual(strip_on((149, 47, 117)), 0)  # 12-11 21:04: the night sand round the deck chair.

    def test_weaker_sun_and_crown_shade_still_show_the_line_and_the_sand(self) -> None:
        # Live 12-12 10:23: the sand read V ~150 (was >= 160 the night before) and the line in a ginkgo's
        # shadow read cyan-grey (hue ~85, V ~140): both were missed, so only 1 of the trees was chopped.
        frame = np.full((720, 1280, 3), hsv_bgr(45, 180, 85), np.uint8)  # Shaded grass.
        cv2.rectangle(frame, (OX - 30, 60), (OX + 30, 700), hsv_bgr(17, 145, 68), -1)  # Shaded soil road.
        cv2.rectangle(frame, (OX - 5, 60), (OX + 5, 700), hsv_bgr(88, 35, 140), -1)  # The line in shade.
        for cx in (OX - 100, OX + 100):  # Sand tiles beside the road in the weaker sun.
            cv2.rectangle(frame, (cx - 38, OY - 120), (cx + 38, OY - 68), hsv_bgr(19, 124, 150), -1)
        view = observe_line_route(frame)
        self.assertEqual(view.lighting, "day")
        assert view.rail_x is not None
        self.assertAlmostEqual(view.rail_x, OX, delta=3.0)
        self.assertGreater(view.ahead_px, 300.0)
        self.assertEqual(sorted(t.side for t in view.side_tiles()), ["east", "west"])

        # At night the same dimness in the line's pale blue is a white lounger on the beach, not the line.
        night = np.full((720, 1280, 3), hsv_bgr(130, 40, 80), np.uint8)
        cv2.rectangle(night, (OX - 30, 60), (OX + 30, 700), hsv_bgr(130, 40, 60), -1)
        cv2.rectangle(night, (OX - 5, 60), (OX + 5, 700), hsv_bgr(108, 40, 145), -1)
        self.assertEqual(int(np.count_nonzero(detect_route_line(night))), 0)

    def test_light_follows_the_server_clock_and_only_widens_the_defaults(self) -> None:
        # Server time is UTC+8 whatever the device's zone: 12-11 22:32 at UTC-5 is 12-12 11:32 on the server.
        device = datetime(2026, 12, 11, 22, 32, tzinfo=timezone(timedelta(hours=-5)))
        self.assertAlmostEqual(game_hour_now(device), 11.0 + 32 / 60, places=3)
        self.assertEqual(sun_level(3.0), 0.0)
        self.assertEqual(sun_level(21.0), 0.0)
        self.assertEqual(sun_level(17.0), 0.0)  # The game's sun is down by 17:00...
        self.assertAlmostEqual(sun_level(11.5), 1.0)  # ...so its arc peaks at 11:30.
        self.assertEqual(line_light(None), LineLight())
        self.assertEqual(line_light(23.0).soil_brown_v_max, SOIL_BROWN_V_MAX)
        noon, morning, dusk = line_light(11.5), line_light(9.4), line_light(16.0)
        # Fitted on the sunlit soil beside the line (98th pct V): 09:24 173 ... ~11:32 189, plus a 12 margin.
        self.assertGreaterEqual(noon.soil_brown_v_max, 189 + 12)
        self.assertGreaterEqual(morning.soil_brown_v_max, 173 + 10)
        self.assertEqual(noon.task_day_v_min, TASK_DAY_V_MIN)
        self.assertLess(dusk.task_day_v_min, TASK_DAY_V_MIN)  # Sand dims toward sunset.
        self.assertEqual(noon.task_day_s_max, TASK_DAY_S[1])
        self.assertGreaterEqual(line_light(16 + 7 / 60).task_day_s_max, 172)  # ...and deepens: 16:07 S <= 174.
        self.assertFalse(line_light(16.4).dusk)
        self.assertTrue(line_light(16.5).dusk)  # A 06:00-18:00 player had dusk sand at 18:38 (16:38 here).
        self.assertTrue(line_light(17.0).dusk)  # The game's sun is down by 17:00.
        self.assertTrue(line_light(18 + 25 / 60).dusk)  # 18:25 sand still read dusk grey-pink.
        self.assertFalse(line_light(21.0).dusk)
        for hour in [h / 4 for h in range(96)]:
            light = line_light(hour)
            self.assertGreaterEqual(light.soil_brown_v_max, SOIL_BROWN_V_MAX)
            self.assertLessEqual(light.task_day_v_min, TASK_DAY_V_MIN)
            self.assertGreaterEqual(light.task_day_s_max, TASK_DAY_S[1])

    def test_another_daylight_setting_moves_the_light_onto_the_default_clock(self) -> None:
        # The light model is measured on the game's default 气象钟 setting, sunrise 07:00 and sunset 16:00.
        for hour in (0.0, 5.5, 7.0, 11.5, 16.0, 18.25, 23.75):
            self.assertAlmostEqual(model_hour(hour), hour)
        # A player on 06:00-18:00: the day stretched onto 07:00-16:00, the evening shifted with the sunset.
        self.assertAlmostEqual(model_hour(6.0, 6.0, 18.0), 7.0)
        self.assertAlmostEqual(model_hour(12.0, 6.0, 18.0), 11.5)
        self.assertAlmostEqual(model_hour(18.0, 6.0, 18.0), 16.0)
        self.assertAlmostEqual(model_hour(18 + 38 / 60, 6.0, 18.0), 16 + 38 / 60)
        self.assertAlmostEqual(model_hour(19 + 34 / 60, 6.0, 18.0), 17 + 34 / 60)
        self.assertAlmostEqual(model_hour(5.5, 6.0, 18.0), 6.5)  # Before sunrise: counted back from it.
        self.assertEqual(line_light(18 + 38 / 60, 6.0, 18.0), line_light(16 + 38 / 60))
        self.assertTrue(line_light(18 + 38 / 60, 6.0, 18.0).dusk)
        self.assertGreater(line_light(17.0, 6.0, 18.0).sun or 0.0, 0.0)  # Still day for that player at 17:00.
        self.assertEqual(line_light(17.0, 6.0, 18.0), line_light(15.25))  # 11 of its 12 hours of day.
        self.assertEqual(line_light(21.0, 6.0, 18.0).sun, 0.0)

    def test_daylight_option_reads_the_game_setting_or_falls_back_to_the_default(self) -> None:
        self.assertEqual(parse_sun_hours("07:00", "16:00"), (7.0, 16.0, True))
        self.assertEqual(parse_sun_hours("6", "18"), (6.0, 18.0, True))
        self.assertEqual(parse_sun_hours(" 05:30 ", "19:00"), (5.5, 19.0, True))
        self.assertEqual(parse_sun_hours(None, None), (7.0, 16.0, True))  # An old config: the default.
        self.assertEqual(parse_sun_hours("18:00", "06:00"), (7.0, 16.0, False))
        self.assertEqual(parse_sun_hours("abc", "16:00"), (7.0, 16.0, False))
        self.assertEqual(parse_sun_hours("07:00", "24:00"), (7.0, 16.0, False))

    def test_daylight_option_rejects_a_day_or_night_shorter_than_the_game_allows(self) -> None:
        # The game keeps day and night each at least 6 hours.
        self.assertEqual(parse_sun_hours("06:00", "12:00"), (6.0, 12.0, True))
        self.assertEqual(parse_sun_hours("03:00", "21:00"), (3.0, 21.0, True))
        self.assertEqual(parse_sun_hours("10:00", "14:00"), (7.0, 16.0, False))  # A 4-hour day.
        self.assertEqual(parse_sun_hours("02:00", "22:00"), (7.0, 16.0, False))  # A 4-hour night.
        # Had a short day got through, the small hours would wrap back into dusk: read it as the default instead.
        self.assertEqual(model_hour(23.0, 10.0, 14.0), 23.0)
        self.assertFalse(line_light(23.0, 10.0, 14.0).dusk)

    def test_daylight_option_rejects_hours_or_minutes_out_of_range(self) -> None:
        self.assertEqual(parse_sun_hours("07:90", "16:00"), (7.0, 16.0, False))
        self.assertEqual(parse_sun_hours("07:00", "16:60"), (7.0, 16.0, False))
        self.assertEqual(parse_sun_hours("25:00", "16:00"), (7.0, 16.0, False))
        self.assertEqual(parse_sun_hours("-1:00", "16:00"), (7.0, 16.0, False))
        self.assertEqual(parse_sun_hours("06:30", "17:45"), (6.5, 17.75, True))

    def test_dusk_counts_night_sand_but_not_a_crown_edge_in_the_warm_night_window(self) -> None:
        def patch_hsv(h: int, s: int, v: int) -> NDArray[np.uint8]:
            hsv = np.zeros((720, 1280, 3), np.uint8)
            hsv[...] = (60, 200, 60)  # Dark grass.
            hsv[300:360, 300:400] = (h, s, v)
            return hsv

        dusk = line_light(17.5)
        grey = patch_hsv(20, 30, 120)  # Night's pale grey sand.
        shade = patch_hsv(90, 40, 70)  # Teal-grey sand under a crown.
        crown_edge = patch_hsv(14, 65, 100)  # The shaded edge of a ginkgo crown (12-12 17:22).
        for hsv in (grey, shade):
            self.assertGreater(int(np.count_nonzero(detect_task_tiles(hsv, "day", dusk)[300:360, 300:400])), 5000)
        self.assertEqual(int(np.count_nonzero(detect_task_tiles(crown_edge, "day", dusk)[300:360, 300:400])), 0)
        # At night the warm window stands (lamp-lit sand reads like that edge).
        self.assertGreater(int(np.count_nonzero(detect_task_tiles(crown_edge, "night")[300:360, 300:400])), 5000)

    def test_afternoon_sand_deepens_and_is_still_a_task_tile(self) -> None:
        # Live 12-12 16:07 (sun 0.47): the sand beside the road read S ~160 (noon: <= 149), over the noon cap of
        # 155, so not one tile was seen along the whole route. The soil beside it read S 176-197.
        frame = np.full((720, 1280, 3), hsv_bgr(56, 190, 90), np.uint8)  # Grass in the long shadows.
        cv2.rectangle(frame, (OX - 30, 60), (OX + 30, 700), hsv_bgr(13, 178, 104), -1)  # Shaded soil road.
        cv2.rectangle(frame, (OX - 5, 60), (OX + 5, 700), hsv_bgr(20, 20, 235), -1)  # The line.
        cv2.rectangle(frame, (OX + 70, OY - 120), (OX + 160, OY - 68), hsv_bgr(15, 190, 165), -1)  # Sunlit soil.
        cv2.rectangle(frame, (OX - 138, OY - 120), (OX - 62, OY - 68), hsv_bgr(17, 162, 150), -1)  # Sand.
        try:
            set_line_light(line_light(16 + 7 / 60))
            view = observe_line_route(frame)
            assert view.rail_x is not None
            self.assertAlmostEqual(view.rail_x, OX, delta=3.0)
            self.assertEqual([t.side for t in view.side_tiles()], ["west"])
            set_line_light(line_light(12.0))  # At noon that deep orange is no sand.
            self.assertEqual(observe_line_route(frame).side_tiles(), [])
        finally:
            set_line_light(LineLight())

    def test_sand_at_its_deepest_half_past_four_and_no_stone_path_strip(self) -> None:
        # Live 12-13 16:32 (default 07:00-16:00 daylight): the sand read S 161-188, over the cap the afternoon
        # rows gave then (~166), so no tile was seen; while the dark middle of a stone path east of the road
        # (H 5-15, S 45-80) passed the dusk grey-pink rule as a narrow strip, and every chop went into thin air.
        def frame_with(strip: tuple[int, int, int]) -> NDArray[np.uint8]:
            frame = np.full((720, 1280, 3), hsv_bgr(56, 180, 55), np.uint8)  # Grass in the long shadows.
            cv2.rectangle(frame, (OX - 30, 60), (OX + 30, 700), hsv_bgr(11, 208, 80), -1)  # Soil road.
            cv2.rectangle(frame, (OX - 5, 60), (OX + 5, 700), hsv_bgr(20, 20, 235), -1)  # The line.
            cv2.rectangle(frame, (OX - 138, OY - 120), (OX - 62, OY - 64), hsv_bgr(14, 178, 150), -1)  # Sand.
            cv2.rectangle(frame, (OX + 100, OY - 100), (OX + 126, OY - 34), hsv_bgr(*strip), -1)  # 27x67 strip.
            return frame

        try:
            set_line_light(line_light(16 + 32 / 60))
            view = observe_line_route(frame_with((9, 60, 85)))  # Stone path cobbles.
            assert view.rail_x is not None
            self.assertAlmostEqual(view.rail_x, OX, delta=3.0)
            self.assertEqual([t.side for t in view.side_tiles()], ["west"])
            # A sliver of sand the sand windows take (lit dusk sand, H 6-12 S 118-160) still counts, narrow or not.
            sliver = observe_line_route(frame_with((9, 140, 150)))
            self.assertEqual(sorted(t.side for t in sliver.side_tiles()), ["east", "west"])
        finally:
            set_line_light(LineLight())

    def test_line_between_sunlit_soil_counts_at_noon_but_ginkgo_leaves_are_not_soil(self) -> None:
        # Live 12-12 11:14 / ~11:32: the soil beside the line read V 180-189 in the noon sun (over the old
        # ceiling of 170), so the line ahead was dropped: a false route end, and pacing back and forth.
        def frame_with(flank_hsv: tuple[int, int, int]) -> NDArray[np.uint8]:
            frame = np.full((720, 1280, 3), hsv_bgr(45, 180, 120), np.uint8)  # Grass.
            cv2.rectangle(frame, (OX - 30, 60), (OX + 30, 700), hsv_bgr(*flank_hsv), -1)
            cv2.rectangle(frame, (OX - 5, 60), (OX + 5, 700), hsv_bgr(25, 40, 252), -1)  # The line in full sun.
            return frame

        sunlit_soil = frame_with((16, 172, 186))
        leaves = frame_with((25, 195, 190))  # A white stripe between sunlit ginkgo leaves is not the route.
        try:
            set_line_light(line_light(11.5))
            view = observe_line_route(sunlit_soil)
            assert view.rail_x is not None
            self.assertAlmostEqual(view.rail_x, OX, delta=3.0)
            self.assertGreater(view.ahead_px, 300.0)
            self.assertEqual(int(np.count_nonzero(detect_route_line(leaves))), 0)
            set_line_light(LineLight())  # No time (or night): the old ceiling.
            self.assertEqual(int(np.count_nonzero(detect_route_line(sunlit_soil))), 0)
        finally:
            set_line_light(LineLight())

    def test_dusk_sand_is_pink_the_yellow_grass_is_not_sand_and_the_shaded_line_reads_blue(self) -> None:
        # Live 12-12 17:01-17:06: after the game's sun went down the sand turned pink (in shade H ~5, S ~100;
        # still lit H ~9, S ~140) and the day window caught the yellow flower grass instead (H ~18, S ~145);
        # the line in shade read pale blue and dim (V ~138), so whole legs were lost.
        frame = np.full((720, 1280, 3), hsv_bgr(59, 146, 42), np.uint8)  # Grass in the evening shade.
        cv2.rectangle(frame, (OX - 30, 60), (OX + 30, 700), hsv_bgr(5, 130, 45), -1)  # Shaded soil road.
        cv2.rectangle(frame, (OX - 5, 60), (OX + 5, 700), hsv_bgr(116, 71, 138), -1)  # The line, pale blue.
        cv2.rectangle(frame, (OX - 138, OY - 120), (OX - 62, OY - 68), hsv_bgr(5, 100, 112), -1)  # Shaded sand.
        cv2.rectangle(frame, (OX + 62, OY - 120), (OX + 138, OY - 68), hsv_bgr(18, 145, 130), -1)  # Yellow grass.
        cv2.rectangle(frame, (OX + 62, OY + 40), (OX + 138, OY + 92), hsv_bgr(9, 140, 160), -1)  # Lit sand.
        # In a crown's shadow (12-12 17:16-17:23): grey-pink, in no fixed window, but far paler than the road.
        cv2.rectangle(frame, (OX - 138, OY + 40), (OX - 62, OY + 92), hsv_bgr(4, 70, 95), -1)
        try:
            set_line_light(line_light(17 + 4 / 60))
            view = observe_line_route(frame)
            self.assertEqual(view.lighting, "dusk")
            assert view.rail_x is not None
            self.assertAlmostEqual(view.rail_x, OX, delta=3.0)
            found = sorted((t.side, t.dy < 0) for t in view.side_tiles())
            self.assertEqual(found, [("east", False), ("west", False), ("west", True)])  # Not the grass.
            set_line_light(line_light(15.0))  # By day the same frame shows no line (too dim for white).
            self.assertIsNone(observe_line_route(frame).rail_x)
        finally:
            set_line_light(LineLight())

    def test_night_sand_warm_or_in_crown_shade_counts_a_lamp_lit_plaza_does_not(self) -> None:
        # Live 12-12 19:34 / 21:03: early in the night the sand kept some warmth (H ~10, S ~55) and under crowns
        # it was a dim teal-grey (V ~60): neither was pale-grey enough, so most trees were skipped. A grey plaza
        # beside the road read as pale as sand but cool, and was taken for task tiles. The line under the
        # crowns read dimmer than the night floor (V ~135) and the leg was lost.
        frame = np.full((720, 1280, 3), hsv_bgr(87, 210, 45), np.uint8)  # Night grass.
        cv2.rectangle(frame, (OX - 30, 60), (OX + 30, 700), hsv_bgr(100, 40, 35), -1)  # Night soil road.
        cv2.rectangle(frame, (OX - 5, 60), (OX + 5, 700), hsv_bgr(106, 168, 135), -1)  # The line, in shade.
        cv2.rectangle(frame, (OX - 138, OY - 120), (OX - 62, OY - 68), hsv_bgr(12, 55, 120), -1)  # Warm sand.
        cv2.rectangle(frame, (OX + 62, OY + 40), (OX + 138, OY + 92), hsv_bgr(92, 35, 62), -1)  # Shaded sand.
        cv2.rectangle(frame, (OX + 62, OY - 120), (OX + 138, OY - 68), hsv_bgr(135, 26, 150), -1)  # Plaza.
        try:
            set_line_light(line_light(21.0))
            view = observe_line_route(frame)
            self.assertEqual(view.lighting, "night")
            assert view.rail_x is not None
            self.assertAlmostEqual(view.rail_x, OX, delta=3.0)
            self.assertGreater(view.ahead_px, 300.0)
            found = sorted((t.side, t.dy < 0) for t in view.side_tiles())
            self.assertEqual(found, [("east", False), ("west", True)])  # Not the plaza.
        finally:
            set_line_light(LineLight())

    def test_line_in_a_sliver_between_crowns_with_soil_on_one_side_says_the_leg_goes_on(self) -> None:
        # Live 12-12 19:34: crowns met right above the head; past them the line showed in a sliver of road with
        # leaves on its left, too little soil around it to count as the line. Nothing ahead: the run ended there.
        leaves = hsv_bgr(72, 185, 60)
        frame = np.full((720, 1280, 3), hsv_bgr(87, 210, 45), np.uint8)  # Night grass.
        cv2.rectangle(frame, (OX - 30, 100), (OX + 30, 700), hsv_bgr(100, 40, 35), -1)  # Night soil road.
        cv2.rectangle(frame, (OX - 5, 100), (OX + 5, 700), hsv_bgr(106, 168, 170), -1)  # The line.
        cv2.rectangle(frame, (OX - 120, 190), (OX + 120, OY - 140), leaves, -1)  # A crown down to the head.
        cv2.rectangle(frame, (OX - 120, 100), (OX - 6, 190), leaves, -1)  # Another, left of the line.
        try:
            set_line_light(line_light(21.0))
            view = observe_line_route(frame)
            self.assertEqual(view.ahead_px, 0.0)
            self.assertTrue(view.hidden_ahead)
            self.assertIsNotNone(view.resume_ahead_px)
        finally:
            set_line_light(LineLight())

    def test_any_angle_yaw_reads_the_grid_from_the_line_and_its_soil_squares(self) -> None:
        cells = {**_straight(6), **{(x, -5): "path" for x in range(-1, -4, -1)}}
        for yaw, want in ((5.0, -5.0), (-20.0, 20.0), (40.0, -40.0), (60.0, 30.0), (90.0, 0.0), (180.0, 0.0)):
            with self.subTest(yaw=yaw):
                got = estimate_route_yaw_deg(_frame(cells, (0.0, -2.0), yaw=yaw))
                self.assertIsNotNone(got)
                assert got is not None
                self.assertAlmostEqual(got, want, delta=1.5)
        self.assertIsNone(estimate_route_yaw_deg(_frame({(0, 0): "chop"}, (0.0, 0.0))))

    def test_road_colored_hair_and_blue_props_are_not_the_line(self) -> None:
        # Live 12-11: light-blue hair matched the night road. A blob is not a thin stripe with soil on both
        # sides; neither is a striped blue deck chair standing on the grass.
        frame = _frame(_straight(), (0.0, -2.0), lighting="night")
        cv2.ellipse(frame, (642, 352), (30, 40), 0, 0, 360, (214, 159, 105), -1)
        for x in range(200, 330, 26):  # Deck chair stripes on the grass.
            cv2.rectangle(frame, (x, 400), (x + 13, 560), (176, 103, 53), -1)
        line = detect_route_line(frame)
        self.assertEqual(int(np.count_nonzero(line[400:560, 190:340])), 0)
        view = observe_line_route(frame)
        assert view.rail_x is not None
        self.assertAlmostEqual(view.rail_x, OX, delta=3.0)
        self.assertGreater(view.ahead_px, 300.0)


def _z_bend() -> dict[tuple[int, int], str]:
    """Up five tiles, one tile east, up five more."""
    return {**{(0, y): "path" for y in range(0, -5, -1)}, (1, -4): "path", **{(1, y): "path" for y in range(-5, -10, -1)}}
