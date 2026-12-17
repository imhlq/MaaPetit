from pathlib import Path
import runpy
from types import SimpleNamespace

import numpy as np
import pytest
from maapetit.agent.navigation import water as w


def test_diagonal_wet_bridge_and_height_separation():
    a = {(0,0,0):(1,0), (1,1,0):(1,1), (2,2,0):(1,1)}
    assert w.beds({**a, (3,3,1):(1,0), (4,4,1):(1,0)}) == [set(a)]
    assert w.cell((-32.699997, -.00192, -19.5)) == (-55, -33, 0)
    with pytest.raises(ValueError):
        w.cell((0,0,0))


@pytest.mark.parametrize("yaw,mid",[(0,(0,1,0)),(90,(1,0,0)),(180,(0,-1,0)),(270,(-1,0,0))])
def test_area(yaw,mid):
    a = w.Pour((0,0,0),yaw).area()
    assert len(a)==6 and mid in a and tuple(2*x for x in mid) in a
    assert (0,0,0) not in a


def test_real_six_and_mixed_water():
    m = w.Pour(w.cell((-32.1,0,-20.1)),0)
    assert {w.world(c) for c in m.area()} == {
        (x,0,z) for x in (-32.7,-32.1,-31.5) for z in (-19.5,-18.9)}
    target = min(m.area())
    flowers = {c:(1,int(c!=target)) for c in m.area()}
    opts = w.options({target},flowers,lambda p:p==w.world(m.stand))
    assert opts[m] == {target}
    assert w.plan({target},opts,w.world(m.stand)) == [m]
    flowers[target]=(1,1)
    assert w.plan(set(),{},(0,0,0))==[]


def test_partial_and_stale():
    a,b=(1,0,0),(2,0,0)
    before={a:(7,0),b:(8,0)}
    assert w.confirmed(before,{a:(7,1),b:(8,0)},{a,b})=={a}
    for bad in ({a:(7,1)}, {a:(9,1),b:(8,0)}, {a:(7,0),b:(8,1)}):
        with pytest.raises(ValueError):
            w.confirmed(before,bad,{a})


def test_shared_stand_and_blocked():
    q = (0,0,0)
    area = w.Pour(q,90).area() | w.Pour(q,270).area()
    choices = w.options(area,{c:(2,0) for c in area},lambda p:True)
    seq = w.plan(area,choices,w.world(q))
    assert len(seq)==2 and all(m.stand==q for m in seq)
    with pytest.raises(ValueError):
        w.plan(area,{},w.world(q))


def test_unknown_flag_and_duplicate():
    o = dict(id=1,xyz=(.3,0,.3),state={'waterFlag':0})
    with pytest.raises(ValueError):
        w.index([o,o])
    with pytest.raises(ValueError):
        w.index([dict(o,state=None)])


def test_turns_follow_approach_and_departure_without_moving_stations():
    q = (0,0,0)
    turns = [w.Pour(q,d) for d in (180,0,90,270)]
    next_stop = w.Pour((-3,0,0),0)
    route = w.order_turns(turns+[next_stop],w.world((0,-2,0)))
    assert [m.yaw for m in route[:-1]] == [0,90,180,270]
    assert set(route[:-1]) == set(turns)
    assert route[-1] == next_stop
    assert w.order_turns(turns,w.world(q),359)[0].yaw == 0


def test_chessboard_reuse_and_resume_after_watering():
    q = (0,0,0)
    moves = [w.Pour(q,d) for d in range(0,360,90)]
    area = {c for m in moves for c in m.area() if (c[0]+c[1])%2}
    flowers = {c:(1,0) for c in area}
    choices = w.options(area,flowers,lambda p:p==w.world(q))
    route = w.plan(area,choices,w.world(q))
    assert set(route)==set(moves)
    for m in route:
        for c in area & m.area():
            flowers[c] = (1,1)
        left = {c for c in area if flowers[c][1]==0}
        resume = w.plan(left,choices,w.world(q))
        assert m not in resume
        assert all(a.stand == q for a in resume)
    assert not left


@pytest.fixture
def trial():
    root = Path(__file__).resolve().parents[1]
    from maapetit.radar_client import available
    if not available():
        pytest.skip("需要独立安装 PetitRadar")
    return runpy.run_path(str(root / "scripts/memory-water.py"))


def test_food_wait_needs_stable_toolbar_and_never_repeats_food(trial):
    ref = np.zeros((720,1280,3), dtype=np.uint8)
    other = ref.copy()
    other[569:665,486:558] = 255
    frames = iter([ref,other,None,ref,ref,ref])
    adapter = SimpleNamespace(wait=lambda _:None)
    runtime = SimpleNamespace(capture=lambda:next(frames),_foreground_input=lambda:adapter)
    nav = SimpleNamespace(runtime=runtime,controls=lambda:(None,lambda:None))
    trial["wait_after_food"](nav,ref)
    assert next(frames,False) is False
    runtime.capture = lambda:other
    with pytest.raises(ValueError,match="未恢复"):
        trial["wait_after_food"](nav,ref)


def test_transfer_keeps_local_mode_but_requires_reference_for_jump(trial):
    leg = dict(route=[(0,0,0),(2,0,0)],jumps=[],distance=2.)
    nav = SimpleNamespace(sample=lambda:(0,0,0),graph=SimpleNamespace(point_route=lambda *_:leg))
    trial["transfer"](nav,(2,0,0),None,None)
    leg["jumps"] = [1]
    with pytest.raises(ValueError,match="参考帧"):
        trial["transfer"](nav,(2,0,0),None,None)


def test_local_and_visitor_water_and_wilted_seedlings():
    def crop(x,flag,dry,ident=120045):
        return dict(id=ident,xyz=w.world((x,0,0)),state=dict(seed=120038,waterFlag=flag,raw60=dry))
    seeds = {120045:120038}
    plots,active = w.crop_index([crop(0,0,1),crop(1,0,0),crop(2,1,0),crop(3,0,1,120051)],seeds)
    assert [value[1] for value in plots.values()] == [0,1,1,1]
    assert len(active)==3 and (3,0,0) not in active
    assert w.beds({(0,0,0)},minimum=1)==[{(0,0,0)}]
    for invalid in ([crop(1,1,1)], [crop(0,0,0)]*2, [dict(crop(1,0,0),state=None)]):
        with pytest.raises(ValueError):
            w.crop_index(invalid,seeds)


def test_dense_farm_and_adjacent_dry_flower():
    field = {(x,z,0) for x in range(5) for z in range(6)}
    flower = (-1,2,0)
    plants = {c:(1,0) for c in field|{flower}}
    choices = w.farm_options(field,plants,lambda _:True,field)
    route = w.plan(field,choices,w.world((-2,0,0)))
    assert field <= set().union(*(m.area() for m in route))
    assert all(flower not in m.area() and m.stand!=flower for m in route)
    assert any(m.stand in field for m in route)

def test_friend_droplets_require_consistent_confirmation():
    a,b=(0,0,0),(1,0,0)
    def flower(c,code):
        return dict(xyz=w.world(c),state=dict(waterFlag=1,waterCode=code,raw44=code*2))
    rows = [flower(a,2),flower(b,1)]
    assert w.assist_result(rows,{a},True)
    assert w.assist_result(rows,{a},False)
    assert not w.assist_result(rows,{b},False)
    for attempted in ({a,b},{b},{(3,0,0)}):
        with pytest.raises(ValueError,match='好友'):
            w.assist_result(rows,attempted,True)

def test_tour_keeps_dry_outsiders_and_defers_blocked_cells():
    bed = {(x,z,0) for x in range(-2,3) for z in range(-2,3)}
    remote = {(x,0,0) for x in (20,21,22)}
    other = {(-4,0,0)}
    plants = {c:(10,0) for c in bed|remote|other}
    plants[(2,2,0)] = (10,1)
    route, skipped = w.flower_tour([bed,remote],plants,(0,0,0),lambda p:p[0]<5,lambda:None)
    assert (0,0,0) in skipped and remote <= skipped
    dry = {c for c,(_,flag) in plants.items() if not flag}
    for m in route:
        assert m.stand not in plants
        assert m.area() & dry and not m.area() & other
        dry -= m.area()
    assert dry == skipped | other


def test_mesh_detour_rejects_shorter_straight_line():
    a,b = w.Pour((1,0,0),0),w.Pour((2,0,0),180)
    def path(p,q,radius):
        return dict(route=[p,q],distance=8 if q==w.world(a.stand) else 1,jumps=[])
    assert w.prefer_route([b],[a],w.world((0,0,0)),path,lambda:None)==[b]


def test_tour_cancelled_before_search():
    def cancel():
        raise InterruptedError
    with pytest.raises(InterruptedError):
        w.flower_tour([{(0,0,0)}],{(0,0,0):(1,0)},(0,0,0),lambda _:True,cancel)

@pytest.mark.parametrize("yaw,end,key", [
    (270,(0,0,.6),"right"),(270,(0,0,-.6),"left"),
    (90,(0,0,1.8),"left"),(0,(1.2,0,0),"right"),
    (180,(1.2,0,0),"left"),
])
def test_strafe_uses_camera_axis(yaw,end,key):
    assert w.sidestep((0,0,0),end,yaw,yaw+.01,yaw)==key


def test_strafe_requires_aligned_level_short_row():
    for end in ((0,0,3),(0,.6,.6),(.16,0,.6),(.6,0,0)):
        assert w.sidestep((0,0,0),end,270,270,270) is None
    for yaw,camera in ((270,None),(None,270),(270,272),(180,270)):
        assert w.sidestep((0,0,0),(0,0,.6),yaw,camera,270) is None


def test_four_way_station_replaces_four_single_stops():
    center = (0,0,0)
    crosses = [w.Pour(center,yaw) for yaw in range(0,360,90)]
    cells = [(0,2,0),(2,0,0),(0,-2,0),(-2,0,0)]
    seed = [w.Pour((2*x,2*z,h),(m.yaw+180)%360) for (x,z,h),m in zip(cells,crosses)]
    choices = {m:set(cells)&m.area() for m in seed+crosses}
    result = w.shared_stations(set(cells),choices,seed,(0,0,0),lambda:None)
    assert set(result)==set(crosses)
    assert len(result)==4


def test_dense_heuristic_falls_back_to_complete_seed():
    a,b = w.Pour((0,0,0),0),w.Pour((4,0,0),0)
    choices = {a:a.area(),b:{(4,1,0)}}
    assert w.shared_stations(choices[a]|choices[b],choices,[a,b],(0,0,0),lambda:None)==[a,b]
