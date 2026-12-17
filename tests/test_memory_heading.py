import math

import pytest

from maapetit.agent.navigation.memory_heading import MouseHeading


def test_fast_feedback_needs_acknowledged_motion_and_wrap():
    angle = [358.]
    m = MouseHeading(lambda dx: None, lambda: 0, .0536, lambda: angle[0])
    assert m.sync_camera(0)
    assert m.steer(math.radians(2.),0,False)
    predicted = m.angle
    assert m.sync_camera(.033) and not m.confirmed
    assert m.angle == predicted
    angle[0] = 2.1
    assert m.sync_camera(.038) and m.confirmed
    assert m.angle == pytest.approx(math.radians(2.1))
    angle[0] = 6.
    assert m.sync_camera(.070) and m.confirmed
    assert m.angle == pytest.approx(math.radians(6.))
    angle[0] = None
    assert not m.sync_camera(.08) and not m.confirmed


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
