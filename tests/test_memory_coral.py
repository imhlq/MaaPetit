from pathlib import Path
import runpy
from types import SimpleNamespace

import pytest


@pytest.fixture
def coral():
    root = Path(__file__).resolve().parents[1]
    from maapetit.radar_client import available
    if not available():
        pytest.skip("需要独立安装 PetitRadar")
    return runpy.run_path(str(root / "scripts/memory-mission.py"))


def item(x, ident=42017):
    return dict(id=ident, xyz=[x, 0, 0], names=[f"{ident}_Cre_test"])


def test_filter(coral):
    objects = [item(1), item(1), item(2, 42018), item(3, 42014), dict(item(4), names=[])]
    assert coral["targets"](objects) == {(1, 0, 0): 42017, (2, 0, 0): 42018}


def test_tour_uses_directed_jump_cost(coral):
    class Graph:
        origin = 0

        def _nearest(self, p, radius):
            return [(0, p)] if p[0] < 3 else []

        def set_origin(self, p):
            self.origin = p[0]

        def route(self, p, radius):
            return dict(route=[p], distance=abs(p[0] - self.origin),
                        jumpCount=int(self.origin == 0 and p[0] == 1))

    stops = coral["beach_stops"](Graph(), [item(1), item(2), item(3)], 30051)
    stops = coral["order"](Graph(), (0, 0, 0), stops)
    assert [s["xyz"][0] for s in stops] == [2, 1]


def test_avoid_other_materials(coral):
    eligible = coral["eligible"]
    stop = item(0)
    assert eligible((.4, 0, 0), [stop], stop)
    assert not eligible((.4, 0, 0), [stop, item(0, 42014)], stop)
    assert not eligible((.4, 0, 0), None, stop)
    assert not eligible((.4, 0, 0), [], stop)
    assert not eligible((0, 1, 0), [stop], stop)


def test_animation_still_present(coral):
    moving = dict(item(.1), xyz=[.1, .45, .1])
    assert coral["present"]([moving], item(0), 1.2)


def test_no_input_without_prompt(coral):
    fake = SimpleNamespace(
        beach=[item(0)], controls=lambda: (None, lambda: None, None, None),
        sample=lambda: (0, 0, 0),
        runtime=SimpleNamespace(capture=lambda: None,
                                _foreground_input=lambda: SimpleNamespace(wait=lambda delay: None)),
        detector=SimpleNamespace(detect=lambda frame: SimpleNamespace(label="对话")),
    )
    assert coral["interact"](fake, item(0)) == "prompt_unconfirmed"
