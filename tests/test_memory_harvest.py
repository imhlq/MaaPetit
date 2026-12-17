from itertools import combinations
from types import SimpleNamespace as NS

import pytest

from maapetit.agent.navigation import harvest as h, water


def solve(targets, **kw):
    return h.plan(targets,(0.,0.,0.),lambda _: True,**kw)


def test_centre_must_remain_pickable():
    ring = h.area((0,0,0))-{(0,0,0)}
    route,optimal = solve(ring)
    assert optimal and len(route)==2
    assert set(route)<=ring
    assert solve(ring|{(0,0,0)})==([(0,0,0)],True)
    with pytest.raises(ValueError):
        solve({(0,0,0)},protected={(1,0,0)})
    assert len(solve({(0,0,0),(0,0,1)})[0])==2


def test_minimum_against_exhaustive_three_by_three():
    cells = sorted(h.area((0,0,0)))
    for mask in range(1,512):
        goals = {c for i,c in enumerate(cells) if mask>>i&1}
        route,optimal = solve(goals)
        left = goals.copy()
        for q in route:
            assert q in left
            left -= h.area(q)
        assert optimal and not left
        for size in range(1,len(route)):
            for subset in combinations(goals,size):
                if all(b not in h.area(a) for a,b in combinations(subset,2)):
                    assert goals-set().union(*(h.area(c) for c in subset))


def test_replay_one_field_shape():
    rows = ["XXXXXX.XX","XXX.XXXX.","XX.XX.XXX","XXXXXXXXX","X.XXXXXX.",
            "X.XXXXXXX","XXXXXXXXX","XXXXX.XXX","XX.X.XX.X"]
    goals = {(x-4,-9-j,1) for j,row in enumerate(rows) for x,v in enumerate(row) if v=="X"}
    assert len(goals)==69
    path,optimal = solve(goals)
    assert optimal and len(path)==10
    path,_ = solve(goals,budget=0)
    for anchor in path:
        assert anchor in goals
        goals -= h.area(anchor)
    assert not goals


def test_feedback_changes_anchor_and_replans():
    live = {(x,0,0) for x in range(3)}
    pos = [water.world((1,0,0))]
    presses = []
    def hold(key,duration):
        assert key=="interact"
        centre = (0,0,0) if not presses else (2,0,0)
        presses.append(centre)
        live.difference_update(h.area(centre))
        return True
    def move(stop,log):
        pos[0]=stop["ground"]
    nav=NS(graph=NS(_nearest=lambda q,r:[(0,q)]),approach=move,sample=lambda:pos[0],
           controls=lambda:(None,lambda:None,lambda:None,None),
           detector=NS(detect=lambda _:NS(label="拾取")),
           runtime=NS(hold_key=hold,capture=lambda:None,_foreground_input=lambda:NS(wait=lambda _:None)))
    left=h.harvest_bed(nav,live.copy(),set(),lambda:(pos[0],live.copy()),lambda **kw:None)
    assert not left and not live and len(presses)==2


def test_dense_field_steering_and_reuse():
    live = {(x,z,1) for x in range(-16,-11) for z in range(-16,-9)}
    live -= {(-14,-16,1),(-13,-16,1),(-15,-12,1)}
    pos = [(-1.578687,.6091,-9.051448)]
    route,proof = h.plan(live,pos[0],lambda _:True)
    assert proof and len(route)==6
    distance,rotation = h.route_metrics(route,pos[0])
    assert distance<=12.08 and rotation<280
    records = []
    def move(stop,log):
        pos[0]=stop["ground"]
    def hold(key,duration):
        c = h.locate(pos[0])
        assert c in live
        live.difference_update(h.area(c))
        return True
    nav=NS(graph=NS(_nearest=lambda q,r:[(0,q)]),approach=move,sample=lambda:pos[0],
           controls=lambda:(None,lambda:None,lambda:None,None),
           detector=NS(detect=lambda _:NS(label="拾取")),
           runtime=NS(hold_key=hold,capture=lambda:None,_foreground_input=lambda:NS(wait=lambda _:None)))
    left = h.harvest_bed(nav,live.copy(),set(),lambda:(pos[0],live.copy()),
                         lambda **row:records.append(row))
    assert not left and not live
    assert [r["reused"] for r in records if "stand" in r] == [False]+[True]*5
    assert all(r["actual"] in r["centers"] for r in records if "held" in r)


def test_buds_define_bed_and_incidental_wild_pick_is_ignored():
    def flower(x, bud=False):
        return dict(id=2 if bud else 1, xyz=water.world((x,0,0)),
                    state=dict(waterFlag=0, budFlag=int(bud)))
    pos = water.world((0,0,0))
    nav = NS(island={"sceneOnly":False}, sample=lambda:pos, flower_plants={1},
             flowers=[flower(0), flower(1,True), flower(2,True), flower(4)],
             graph=NS(_nearest=lambda q,r:[(0,q)]), report=lambda **kw:None,
             controls=lambda:(None,lambda:None,lambda:None,None),
             detector=NS(detect=lambda _:NS(label="拾取")))
    def hold(key, duration):
        # Both the one ripe bed member and the wildflower disappear in this observation.
        nav.flowers = [o for o in nav.flowers if o["id"]==2]
        return True
    nav.runtime = NS(hold_key=hold, capture=lambda:None, _foreground_input=lambda:NS(wait=lambda _:None))
    task = h.IslandHarvest(nav, "none")
    assert task.left == {(0,0,0)}
    task.pick()
    assert not task.left and task.holds == 1
    nav.flowers = [flower(0), flower(1), flower(4)]
    assert not h.IslandHarvest(nav, "none").left
