import math

import pytest

from maapetit.agent.navigation.memory_heading import MouseHeading


def test_wrap_and_saturation():
    dx = []
    m = MouseHeading(dx.append, lambda: 0, .0536)
    m.angle = math.radians(358)
    assert m.steer(math.radians(2), 0., False)
    assert dx == [75]
    assert not m.steer(math.radians(2), .05, False)
    assert m.steer(math.radians(160), .1, False)
    assert dx[-1] == 420


def test_rotating_avatar_is_not_camera_feedback():
    readings = iter([40, 80, 120, 155, 179, 179])
    m = MouseHeading(lambda _: None, lambda: next(readings), .0536)
    m.angle = math.pi
    for i in range(1, 6):
        m.observe(.05*i, 0.)
    assert not m.errors
    m.observe(.3, 0.)
    assert m.errors == [-1.0]


def test_acquire_checks_stability_and_releases():
    t = [0.]
    yaw = iter([None, 20, 60, 60])
    actions = []
    m = MouseHeading(lambda _: None, lambda: angle[0], .0536)
    angle = [None]
    def sample():
        t[0] += .05
        angle[0] = next(yaw)
        return (0.,0.,0.)
    m.acquire((0.,0.,0.),lambda keys,_: actions.append(keys),sample,
              lambda: actions.append(()),lambda:t[0])
    assert actions == [("forward",), ()]
    assert m.angle == pytest.approx(math.pi/3)


@pytest.mark.parametrize("gain", [0., -1., math.nan, math.inf])
def test_bad_gain(gain):
    with pytest.raises(ValueError):
        MouseHeading(lambda _: None,lambda: 0.,gain)
