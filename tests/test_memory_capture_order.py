from types import SimpleNamespace as NS

import pytest

from maapetit.agent.navigation import capture_order as order, fishing, insect


def candidate(key, x, model, **extra):
    return dict(key=key, xyz=[x, 0., 0.], model=model, seen=1000, **extra)


def test_catalog_verification_and_shared_model():
    tables = {"entities":{"rows":[dict(kind=66,id=i,model="x/bug") for i in (44001,44002)]}}
    profile = dict(catalog="good",sections={"44001":102,"44002":102},quality={"44001":1,"44002":3})
    assert order.catalog(tables,profile,"stale")==({}, {})
    prefs = order.CaptureOrder(order.catalog(tables,profile,"good"),"both")
    prefs.update(dict(unlocked={"44001":False,"44002":True}),False)
    row = candidate(1,1,"bug(Clone)")
    assert prefs.rank(row)==(0,0)
    assert prefs.rank(dict(row,linkedId=44001))==(-1,0)
    assert prefs.rank(dict(row,linkedId=44002))==(0,-2)
    assert prefs.rank(dict(row,linkedId=44003))==(0,0)


@pytest.mark.parametrize("mode,key", [("",2),("quality",1),("both",3),("nearby",4)])
def test_capture_order_and_unlock_refresh(mode,key):
    models = {str(k):{k} for k in range(1,5)}
    prefs = order.CaptureOrder(({1:3,2:1,3:2,4:1},models),mode)
    tick = dict(xyz=[0,0,0],wildlife=[candidate(k,x,str(k)) for k,x in [(1,6),(2,4),(3,8),(4,1)]],
                unlocked={"1":True,"2":False,"3":False})
    prefs.update(tick,False)
    assert insect.choose(tick,models,set(),1000,order=prefs)["key"]==key
    tick["unlocked"]["3"]=True
    prefs.update(tick,False)
    if mode=="both":
        assert insect.choose(tick,models,set(),1000,order=prefs)["key"]==2
        assert insect.choose(tick,models,{(2,"2")},1000,order=prefs)["key"]==1


def test_fish_requires_unique_simultaneous_match():
    shadow = candidate(1,2,"Cre_3fish_smallshadow(Clone)")
    fish = dict(key=5,xyz=[2,.2,0],id=41001,seen=1000)
    def link(*others):
        return order.fish_links([shadow,*others],{41001:3})
    assert link(fish)=={1:41001}
    assert not link(dict(fish,seen=999))
    assert not link(dict(fish,xyz=[2,0,0]))
    assert not link(fish,dict(fish,key=6))
    assert not link(fish,dict(shadow,key=2))


def test_fishing_prefers_reachable_species_and_falls_back(monkeypatch):
    rows = [candidate(i,x,"Cre_3fish_bigshadow(Clone)") for i,x in [(1,2),(2,15),(3,19)]]
    prefs = order.CaptureOrder(({41001:1,41002:3,41003:2},{}),"both")
    prefs.links = {1:41001,2:41002,3:41003}
    prefs.locked = {41003}
    limit = 20
    graph = NS(local_routes=lambda pos: lambda p,r:dict(route=p[0]<limit,distance=p[0],jumpCount=0))
    monkeypatch.setattr(fishing,"stands",lambda g,q,p:[q])
    nav = NS(graph=graph,capture_order=prefs)
    for limit,expected in ((20,3),(18,2),(5,1)):
        assert fishing.choose(nav,[0,0,0],rows)["key"]==expected
