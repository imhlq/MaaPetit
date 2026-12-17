import math
import time

import pytest

from maapetit.agent.navigation.memory_walk import DIRECTIONS, follow, horizontal


def route(points, jumps=()):
    return {"route": points, "distance": sum(map(math.dist, points, points[1:])),
            "jumps": [{"index": i} for i in jumps]}


@pytest.mark.parametrize("grounded", [False,True])
def test_takeoff_replans_only_after_ground_confirmation(monkeypatch,grounded):
    from types import SimpleNamespace
    from maapetit.agent.navigation import memory_walk as walk
    from maapetit.agent.navigation.memory_motion import Travel,Reroute
    p,lip,end = (0,0,.1),(0,0,0),(0,0,2)
    plans,failed = [],[]
    def leg(plan,*args):
        if plans:
            return end
        raise Reroute("takeoff",p,end,None,[],lip=lip)
    monkeypatch.setattr(walk,"_leg",leg)
    travel = Travel(None,lambda *args:plans.append(args) or route([p,end]),grounded=lambda _:grounded)
    travel.crossings = SimpleNamespace(blocked=set(),record=lambda *args:failed.append(args))
    def run():
        return follow(route([lip,end],[0]),lambda:p,None,lambda:None,lambda:None,travel=travel)
    if grounded:
        assert run()==end and len(plans)==1 and failed==[(lip,end,False)]
    else:
        with pytest.raises(ValueError,match="坐标不稳定"):
            run()
        assert not plans and not failed


class Sim:
    def __init__(self, yaw=0., speed=3., land=True):
        self.pos = (0., 0., 0.)
        self.yaw, self.speed, self.land = yaw, speed, land
        self.held = None
        self.now = 0.
        self.stops = self.jumps = 0

    def release(self):
        self.stops += int(bool(self.held))
        self.held = None

    def move(self, keys, gap):
        self.held = keys
        if gap:
            self.jumps += 1
            x, y, z = self.pos
            if self.land:
                self.pos = x, y+.6, z+gap
            self.release()

    def read(self):
        self.now += .05
        if self.held:
            a = self.yaw + DIRECTIONS.index(self.held)*math.pi/4
            x, y, z = self.pos
            self.pos = x+math.sin(a)*self.speed*.05, y, z+math.cos(a)*self.speed*.05
        return self.pos

    def run(self, plan, check=lambda: None):
        return follow(plan, self.read, self.move, check, self.release, clock=lambda: self.now)


@pytest.mark.parametrize("yaw", [0, .4, 1.57, 3.14, -1.1])
def test_long_run_and_turn(yaw):
    sim = Sim(yaw)
    plan = route([(0, 0, i) for i in range(36)] + [(10, 0, 35)])
    assert horizontal(sim.run(plan), plan["route"][-1]) <= .32
    assert sim.stops == 1


@pytest.mark.parametrize("lands", [True, False])
def test_jump_and_confirm_height(lands):
    plan = route([(0,0,0), (0,0,2), (0,.6,2.5), (0,.6,4), (0,1.2,4.5)], [1,3])
    sim = Sim(land=lands)
    if lands:
        assert sim.run(plan)[1] == 1.2
        assert sim.jumps == 2
    else:
        with pytest.raises(ValueError, match="落点"):
            sim.run(plan)
    assert sim.held is None


def test_block_and_stale_start():
    for pos in [(1, 0, 0), (0, 0, 0)]:
        sim = Sim(speed=0.)
        sim.pos = pos
        with pytest.raises(ValueError):
            sim.run(route([(0, 0, 0), (0, 0, 3)]))
        assert sim.stops == (0 if pos[0] else 1)


def test_cancel_while_running():
    sim = Sim()
    def stop():
        if sim.now > .3:
            raise RuntimeError("stop")
    with pytest.raises(RuntimeError, match="stop"):
        sim.run(route([(0, 0, 0), (0, 0, 3)]), stop)
    assert sim.held is None


def test_reader_timeout_releases_keys():
    sim = Sim()
    def stalled():
        if sim.held:
            time.sleep(.65)
        return sim.pos
    with pytest.raises(ValueError, match="超时"):
        follow(route([(0,0,0), (0,0,2)]), stalled, sim.move, lambda: None, sim.release)
    assert sim.stops == 1


def test_single_retry_only_when_still_on_step():
    sim = Sim(land=False)
    drive = sim.move
    def delayed(keys, gap):
        sim.land = sim.jumps == 1
        drive(keys, gap)
    plan = route([(0,0,0), (0,0,2), (0,.6,2.5)], [1])
    end = follow(plan, sim.read, delayed, lambda: None, sim.release, clock=lambda: sim.now)
    assert end[1] == .6 and sim.jumps == 2


def test_no_retry_after_failed_crossing():
    sim = Sim(land=False)
    with pytest.raises(ValueError, match="落点"):
        sim.run(route([(0,0,0), (0,0,2), (0,0,4.9)], [1]))
    assert sim.jumps == 1 and not sim.held


def test_calibration_when_start_is_the_takeoff():
    sim = Sim()
    result = sim.run(route([(0,0,0), (0,.6,.55), (0,.6,2)], [0]))
    assert sim.jumps == 1 and result[1] == .6
    assert horizontal(result,(0,.6,2)) <= .32


def test_no_blind_jump_if_edge_calibration_is_blocked():
    sim = Sim(speed=0.)
    with pytest.raises(ValueError, match="方向"):
        sim.run(route([(0,0,0), (0,0,2.8)], [0]))
    assert sim.jumps == 0 and not sim.held


def test_detect_sustained_wrong_way_motion():
    sim = Sim()
    def sample():
        if sim.now >= .6:
            sim.yaw = math.pi * .66
        return sim.read()
    end = follow(route([(0,0,0), (0,0,9)]), sample, sim.move, lambda: None,
                 sim.release, clock=lambda: sim.now)
    assert horizontal(end, (0,0,9)) <= .32


def test_slide_on_takeoff_reaims_once():
    sim = Sim()
    fired = []
    def drive(keys, gap):
        if not gap:
            sim.move(keys,gap)
            return
        fired.append(keys)
        sim.release()
        sim.pos = (.48,0.,2.) if len(fired) == 1 else (0.,.6,2.55)
    result = follow(route([(0,0,0), (0,0,2), (0,.6,2.55)], [1]),
                    sim.read, drive, lambda: None, sim.release, clock=lambda: sim.now)
    assert result == (0.,.6,2.55)
    assert len(fired) == 2 and fired[0] != fired[1]


def test_bank_replanning_uses_only_confirmed_position():
    from maapetit.agent.navigation.memory_motion import Travel
    sim = Sim(land=False)
    def plan(origin, goal, zones, check):
        assert goal == (0,0,4.9) and len(zones) == 1
        assert origin == sim.pos
        return route([origin, (2,0,2), (2,0,5), goal])
    travel = Travel(lambda: None, plan)
    result = follow(route([(0,0,0), (0,0,2), (0,0,4.9)], [1]), sim.read, sim.move,
                    lambda: None, sim.release, clock=lambda: sim.now, travel=travel)
    assert horizontal(result,(0,0,4.9)) <= .32
    assert travel.replans[0][0] == "bank" and sim.jumps == 1


@pytest.mark.parametrize("on_mesh", [True,False])
def test_offset_landing_requires_verified_ground(on_mesh):
    from maapetit.agent.navigation.memory_motion import Travel
    sim = Sim()
    def drive(keys,gap):
        if gap:
            sim.release()
            sim.pos = (1.42,.6,2.8)
        else:
            sim.move(keys,gap)
    travel = Travel(lambda:None, lambda a,b,*_:route([a,b]), grounded=lambda _: on_mesh)
    def run():
        return follow(route([(0,0,0), (0,0,2), (0,.6,2.55), (0,.6,5)], [1]),
                      sim.read, drive, lambda:None, sim.release, clock=lambda:sim.now, travel=travel)
    if on_mesh:
        assert horizontal(run(), (0,.6,5)) < .32
        assert travel.replans[0][0] == "landing"
    else:
        with pytest.raises(ValueError, match="落点"):
            run()
        assert not travel.replans


def test_descent_straight_to_next_takeoff_never_reverses():
    sim = Sim()
    between = []
    def drive(keys, gap):
        if gap:
            sim.release()
            sim.jumps += 1
            sim.pos = (0.,-.6,3.) if sim.jumps == 1 else (0.,-.6,5.8)
        else:
            if sim.jumps == 1:
                between.append(keys)
            sim.move(keys,gap)
    plan = route([(0,0,0), (0,0,2), (0,-.6,2.5), (0,-.6,3), (0,-.6,5.8)], [1,3])
    end = follow(plan, sim.read, drive, lambda:None, sim.release,clock=lambda:sim.now)
    assert sim.jumps == 2 and end == (0.,-.6,5.8)
    assert not between


def test_slide_along_original_floor_excludes_missed_takeoff():
    from maapetit.agent.navigation.memory_motion import Travel
    sim = Sim()
    def drive(keys,gap):
        if not gap:
            return sim.move(keys,gap)
        sim.release()
        sim.jumps += 1
        sim.pos = (1.45,0.,2.) if sim.jumps == 1 else (1.45,-.6,2.6)
    def replan(pos, goal, zones, check):
        assert zones[0][1] == .38 and pos == (1.45,0.,2.)
        return route([pos,(1.45,-.6,2.6),goal],[0])
    travel = Travel(lambda:None, replan, grounded=lambda p:p[1]==0)
    goal = (1.45,-.6,5.)
    end = follow(route([(0,0,0),(0,0,2),(0,-.6,2.6),goal],[1]), sim.read, drive,
                 lambda:None,sim.release,clock=lambda:sim.now,travel=travel)
    assert horizontal(end,goal) < .32 and travel.replans[0][0] == "ledge"


def test_small_platform_needs_two_consistent_axes(monkeypatch):
    from maapetit.agent.navigation import memory_walk as walk
    monkeypatch.setattr(walk.time, "sleep", lambda _: None)

    def measure(points):
        ticks = iter(range(20))
        positions = iter(points)
        return walk.calibrate_edge((0,0,0), lambda: next(positions), lambda *_: None,
                                   lambda: None, lambda: next(ticks))[1]

    assert measure([(0,0,-.1), (.1,0,-.1), (0,0,-.1), (0,0,0)]) == 0.
    assert measure([(0,0,-.1), (0,0,0), (0,0,-.1), (0,0,0)]) is None
    assert measure([(0,0,0)]*4) is None
    # Relative readings on the small river platform in trial 121316.
    assert abs(measure([(.116,0,-.089), (.093,0,-.066), (0,0,-.089), (0,0,.021)])) < .16


@pytest.mark.parametrize("on_mesh", [True, False])
def test_level_jump_to_adjacent_terrace_requires_confirmed_ground(on_mesh):
    from maapetit.agent.navigation.memory_motion import Travel
    sim = Sim()
    goal = (0.,.6,7.)
    def replan(pos, end, zones, check):
        assert end == goal and pos[1] == .6
        return route([pos,end])
    travel = Travel(lambda: None, replan, grounded=lambda _: on_mesh)
    def run():
        return follow(route([(0,0,0),(0,0,2),(0,0,4.5),goal],[1]),sim.read,sim.move,
                      lambda: None,sim.release,clock=lambda:sim.now,travel=travel)
    if on_mesh:
        assert math.dist(run(),goal) <= .32
        assert travel.replans[0][0] == "terrace"
    else:
        with pytest.raises(ValueError, match="落点"):
            run()


@pytest.mark.parametrize("landing", [(0.,-.6,3.1), (0.,0.,1.55)])
def test_missed_ascent_replans_from_verified_floor(landing):
    from maapetit.agent.navigation.memory_motion import Travel
    sim = Sim()
    goal = (0.,.6,6.)
    def drive(keys,gap):
        if gap:
            sim.release()
            sim.pos = landing
        else:
            sim.move(keys,gap)
    def replan(pos, end, zones, check):
        assert end == goal and pos == landing and zones[0][1] == .38
        raise InterruptedError
    travel = Travel(lambda: None, replan, grounded=lambda p:p[1]==landing[1])
    with pytest.raises(InterruptedError):
        follow(route([(0,0,0),(0,0,2),(0,.6,2.5),goal],[1]),sim.read,drive,
               lambda: None,sim.release,clock=lambda:sim.now,travel=travel)


def test_skip_redundant_bends_from_actual_position():
    from maapetit.agent.navigation.memory_motion import Travel
    sim = Sim()
    t = Travel(lambda:None,None)
    t.visible = lambda a,b,zones: True
    path = [(0,0,0),(.6,0,1),(-.45,0,2),(0,0,6)]
    end = follow(route(path), sim.read,sim.move,lambda:None,sim.release,
                 clock=lambda:sim.now,travel=t)
    assert t.skipped == 2
    assert abs(end[0]) < .01 and horizontal(end,path[-1]) <= .32


def test_lookahead_checks_actual_corridor_and_cannot_skip_jump():
    from maapetit.agent.navigation.memory_motion import Travel
    from maapetit.agent.navigation.memory_walk import lookahead, waypoints
    t = Travel(lambda:None,None)
    p = (0.,0.,0.)
    steps = list(waypoints(route([p,(.4,0,.5),(0,0,1),(0,0,3),(0,0,4)],[2])))
    t.visible = lambda a,b,zones: not zones
    t.observe([(.1,0,.6)],0.)
    assert lookahead(t,p,steps,0) == 0
    t.observe([],1.)
    t.exclusions = [((0,0,.6),.3)]
    assert lookahead(t,p,steps,0) == 0
    t.exclusions.clear()
    assert lookahead(t,p,steps,0) == 1
    assert lookahead(t,p,steps,1) == 1
    assert lookahead(t,p,steps,2) == 2

@pytest.mark.parametrize("first,last,accepted", [
    (0.1,0.1,True), (2.6,2.65,True), (2.6,3.1,False), (12.,12.,False), (-2.4,-2.4,False),
])
def test_resync_only_on_verified_leg(monkeypatch, first,last,accepted):
    from types import SimpleNamespace
    from maapetit.agent.navigation.memory_walk import resync_walk
    monkeypatch.setattr(time, "sleep", lambda _:None)
    travel = SimpleNamespace(grounded=lambda p:True, visible=lambda *a:True)
    def recover():
        points = iter([(first,0,0),(last,0,0)])
        return resync_walk(travel,(0,0,0),(2.5,0,0),(10,0,0),points.__next__,lambda:None)
    if accepted:
        assert recover() == (last,0,0)
        travel.grounded = lambda p:False
    with pytest.raises(ValueError,match="坐标突变"):
        recover()
