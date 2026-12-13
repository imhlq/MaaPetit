import math

import pytest

from maapetit.agent.navigation.memory_flight import Flight
from maapetit.agent.navigation.memory_heading import MouseHeading


def test_stationary_camera_does_not_need_forward_probe():
    m = MouseHeading(lambda _:None,lambda:42.,.05,lambda:272.36)
    p = (1.,0.,3.)
    assert m.acquire(p,None,None,None,lambda:0.) == p
    assert m.angle is not None
    assert math.degrees(m.angle) == pytest.approx(272.36)
    assert m.direct == 1


def test_measured_range_and_stable_landing():
    t = [0.]
    inputs = []
    def read():
        t[0] += .05
        f = min(1., t[0]/.65)
        return (0.,.3*math.sin(math.pi*f),2.7*f)
    flight = Flight()
    end = flight.run((0.,0.,0.),(0.,0.,2.5),read,
                     lambda keys,gap:inputs.append(gap),lambda:inputs.append("up"),
                     lambda:t[0],lambda p: abs(p[1]) < .02)
    assert end[2] == 2.7
    assert inputs[:3] == [2.5,None,"up"]
    event = flight.events[0]
    assert event["reason"] == "range"
    assert event["released"] < event["end"] < flight.ready
    assert event["peak"] > .29


@pytest.mark.parametrize("stop", [True,False])
def test_cancellation_or_missing_mesh_releases(stop):
    t = [0.]
    released = []
    def read():
        t[0] += .05
        if stop:
            raise InterruptedError
        return (0.,0.,0.)
    with pytest.raises(InterruptedError if stop else ValueError):
        Flight().run((0.,0.,0.),(0.,0.,2.5),read,lambda *_: None,
                     lambda:released.append(True),lambda:t[0],lambda _:False)
    assert released



def test_takeoff_waits_for_body_to_follow_camera():
    t = [0.]
    def sample():
        t[0] += .045
        return (0.,0.,.05)
    m = MouseHeading(lambda _:None,lambda: 35 if t[0]<.14 else 0,.05,lambda:0.)
    f = Flight(m)
    assert f.prepare((0,0,0),(0,0,2.5),sample,lambda *_:None,lambda:None,
                     lambda:t[0]) == (0.,0.,.05)
    assert .14 < t[0] < .23


def test_reject_unaligned_takeoff_and_release():
    t = [0.]
    released = []
    def sample():
        t[0] += .045
        return (0.,0.,0.)
    m = MouseHeading(lambda _:None,lambda:90.,.05,lambda:0.)
    with pytest.raises(ValueError, match="起跳"):
        Flight(m).prepare((0,0,0),(0,0,2.5),sample,lambda *_:None,
                          lambda:released.append(True),lambda:t[0])
    assert released
