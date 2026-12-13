import pytest

from maapetit.agent.navigation.memory_motion import Pace, Travel, Reroute, runway
from maapetit.agent.navigation.memory_walk import follow


def test_sprint_needs_a_stable_open_run_and_brakes_before_turn():
    clicks = []
    pace = Pace(lambda: clicks.append("toggle"))
    legs = [((0,0,8),False,False,False), ((4,0,8),False,False,True)]
    z = 0.
    for frame in range(19):
        p = (0,0,z)
        pace.update(p, frame*.1, runway(p, legs, 0))
        z += .4 if len(clicks) == 1 else .3
    assert clicks == ["toggle", "toggle"]
    assert not pace.fast
    assert runway((0,0,7), legs, 0) == 1


def test_brake_before_jump_and_hazard():
    for hazard in (False, True):
        clicks = []
        t = Travel(lambda: clicks.append(1), None, [(0,0,2)] if hazard else [])
        t.pace.fast = True
        steps = [((0,0,10 if hazard else 2),False,not hazard,False),
                 ((0,.6,2.6),True,False,True)]
        t.before_move((0,0,0), steps, 0, 1., 0, False)
        assert clicks == [1]


def test_sprinting_already_or_blocked_should_not_toggle_on():
    for speed in (4., 0.):
        pace = Pace(lambda: pytest.fail("unexpected toggle"))
        for i in range(9):
            pace.update((0,0,i*speed*.1), i*.1, 8.)


def test_predict_crossing_and_ignore_another_floor():
    t = Travel(lambda: None, None)
    steps = [((0,0,8),False,False,True)]
    t.observe([(1.2,0,2),(0,.6,1)], 0.)
    t.before_move((0,0,0), steps, 0, 0., 0., False)
    t.observe([(1.,0,2),(0,.6,1)], .1)
    with pytest.raises(Reroute, match="actor"):
        t.before_move((0,0,0), steps, 0, .1, 0., False)
    t.observe([], .2)
    t.before_move((0,0,0), steps, 0, .2, 0., False)


def test_stuck_recovers_and_preserves_destination():
    now = [0.]
    pos = [(0.,0.,0.)]
    goal = (0.,0.,6.)
    def plan(p, end, zones, check):
        assert end == goal and len(zones) == 1
        return dict(route=[p,(1.,0.,2.),end], jumps=[], distance=7.)
    travel = Travel(lambda: None, plan)
    def read():
        now[0] += .12
        if travel.replans:
            x, y, z = pos[0]
            pos[0] = (min(1., x+.25) if z<2 else max(0., x-.125), y, min(6., z+.25))
        return pos[0]
    end = follow(dict(route=[pos[0],goal], jumps=[], distance=6.), read,
                 lambda *_: None, lambda: None, lambda: None, clock=lambda: now[0], travel=travel)
    assert end[2] >= 5.68 and travel.replans == [("stuck", 7.)]
    event = Reroute("stuck", (0.,0.,0.), goal, 0., [])
    travel.replans *= 5
    with pytest.raises(ValueError, match="多次"):
        travel.recover(event, pos[0], goal, lambda: None)

def test_steering_corrects_long_leg_lateral_error():
    from maapetit.agent.navigation.memory_walk import steering
    # Moving north, one metre to the east of the planned line.
    assert steering((1,0,10), (0,0,0), (0,0,40)) < -.5


def test_transient_course_change_does_not_double_click():
    clicks = []
    pace = Pace(lambda: clicks.append(1))
    pace.switch(True, 2.)
    pace.update((0,0,0), 2.05, 2.)
    assert len(clicks) == 1
    pace.update((0,0,1), 2.31, 1.)
    assert len(clicks) == 2


@pytest.mark.parametrize("gap", [.4, 1., 1.645, 2., 6.])
def test_inferred_block_does_not_cover_goal(gap):
    start, end = (0.,0.,0.), (gap,0.,0.)
    def plan(p, goal, zones, check):
        center, radius = zones[0]
        assert radius < center[0] < gap-radius
        return {"route":[start,end], "distance":gap}
    travel = Travel(lambda: None, plan)
    travel.recover(Reroute("stuck",start,end,0.,[]),start,end,lambda:None)


@pytest.mark.parametrize("leaves", [True, False])
def test_actor_wait_preserves_exclusions_and_has_a_limit(leaves):
    start, end = (0.,0.,0.), (2.,0.,0.)
    calls = []
    def plan(p, goal, zones, check):
        assert zones[0] == ((-2.,0.,0.), .6)
        return None if len(zones)>1 else dict(route=[p,goal], distance=2.)
    travel = Travel(lambda: pytest.fail("toggle while waiting"), plan)
    travel.exclusions.append(((-2.,0.,0.), .6))
    event = Reroute("actor",start,end,0.,[(end,1.02)])
    def refresh():
        calls.append(1)
        travel.observe([] if leaves else [end], len(calls)*.12)
        return start
    if leaves:
        assert travel.recover(event,start,end,lambda:None,refresh)["route"][-1] == end
        assert len(calls) == 1
    else:
        with pytest.raises(ValueError, match="没有可用"):
            travel.recover(event,start,end,lambda:None,refresh)
        assert len(calls) == 32


def test_hazard_across_negative_bin_boundary_prevents_sprint():
    t = Travel(lambda: None, None, [(-7.1,0,1)])
    t.before_move((-6.9,0,0), [((-6.9,0,8),False,False,True)], 0, 1., 0., False)
    assert t.pace.open_since is None


def test_actor_wait_stops_on_displacement_or_cancellation():
    t = Travel(lambda: None, lambda *_: None)
    start, end = (0.,0.,0.), (2.,0.,0.)
    event = Reroute("actor",start,end,0.,[(end,1.02)])
    with pytest.raises(ValueError, match="位置变化"):
        t.recover(event,start,end,lambda:None,lambda:(0.,.6,0.))
    def cancel():
        raise InterruptedError
    with pytest.raises(InterruptedError):
        t.recover(event,start,end,cancel,lambda:pytest.fail("read after stop"))


def test_actor_clears_after_old_wait_limit(monkeypatch):
    from maapetit.agent.navigation import memory_motion
    now = [0.]
    monkeypatch.setattr(memory_motion.time,"monotonic",lambda:now[0])
    start, end = (0.,0.,0.), (2.,0.,0.)
    def plan(p, goal, zones, check):
        return None if zones else dict(route=[p,goal],distance=2.)
    travel = Travel(lambda:pytest.fail("toggle while waiting"),plan)
    def refresh():
        now[0] += .12
        travel.observe([end] if now[0]<2. else [],now[0])
        return start
    event = Reroute("actor",start,end,0.,[(end,1.02)])
    assert travel.recover(event,start,end,lambda:None,refresh)["route"][-1] == end
    assert 2. <= now[0] < 4.


def test_recovery_budget_tracks_real_progress_and_rejects_loops():
    def plan(p,goal,*_):
        return dict(route=[p,goal],jumps=[],distance=p[0])
    t = Travel(lambda:None,plan)
    def recover(x):
        pos, goal = (x,0,0), (0,0,0)
        t.recover(Reroute("landing",pos,goal,0.,[]),pos,goal,lambda:None)
    for x in (40,39,40,38,37,36,40,36,40,36):
        recover(x)
    assert len(t.replans) == 10
    with pytest.raises(ValueError,match="多次"):
        recover(40)
