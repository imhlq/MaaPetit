from types import SimpleNamespace as NS

import numpy as np
import pytest

from maapetit.agent.navigation import earth


Q = (1.5,0.,1.5)
ORE = "39001_Env_6Ore_tiekuang(Clone)"
ROCK = dict(model=ORE,xyz=Q)
DROP = dict(model="30130_Item_202OreRes_tiekuangshi(Clone)",xyz=(1.5,0.,.9))
MOUND = "10202_Scene_199qita_tubao(Clone)"
SNOW = "10075_GameplayEntity_Season_XueDui02(Clone)"


def test_targets_require_unique_verified_resource():
    graph = NS(_nearest=lambda p,r:[(1,p)])
    mound = dict(id=10202,xyz=Q,names=[MOUND])
    scene = NS(graph=graph,origin=(0,0,0),sites=[ROCK,dict(model=MOUND,xyz=Q),dict(model=SNOW,xyz=Q)],
               radar_objects=[mound,mound,dict(mound,id=10367),dict(id=44122,names=[ORE],xyz=Q),
                              dict(id=39001,names=["bug",ORE],xyz=Q),dict(id=152005,names=[SNOW],xyz=Q)])
    dig, = earth.resolve(scene,{},kind="dig")
    assert len(dig["stands"]) == 4
    assert all(sum(a!=b for a,b in zip(p,Q))==1 for p in dig["stands"])
    mine, = earth.resolve(scene,{},kind="mine")
    assert mine["id"] == 39001
    assert not earth.resolve(scene,{},kind="snow")
    scene.radar_objects.append(dict(id=30270,names=[SNOW],xyz=Q))
    assert len(earth.resolve(scene,{},kind="snow")) == 1
    scene.sites = []
    assert not earth.resolve(scene,{},kind="dig")


def test_shovel_needs_both_template_matches():
    tool = earth.Shovel()
    for h in (720,800):
        frame = np.zeros((h,1280,3),np.uint8)
        for name,x,y in [("only",375,h-149),("tab",1188,h-178)]:
            assert not tool.active(frame)
            icon = tool.icons[name]
            height,width = icon.shape[:2]
            frame[y:y+height,x:x+width] = icon
        assert tool.active(frame)


@pytest.mark.parametrize("remaining,reason",[
    ([ROCK],"mine_unconfirmed"),([DROP],"pickup_unconfirmed"),([],"mine_cleared")])
def test_mine_final_rescan(remaining,reason):
    nav = NS(working=True,sites=[],controls=lambda:(None,lambda:None,None,None))
    def sample():
        assert nav.working=="resources:sites"
        nav.sites = remaining
        return Q
    nav.sample = sample
    result = earth.verify_cleared(nav,dict(model=ORE,xyz=Q))
    assert result.reason == reason
    assert result.verified == (not remaining)
    assert nav.working is True


@pytest.mark.parametrize("break_at,expected",[(2,True),(10,False)])
def test_mining_does_not_stop_at_first_drop(monkeypatch,break_at,expected):
    from maapetit.agent.daily import exploration
    actions = []
    def hold(key,seconds):
        actions.append(key)
        return True
    nav = NS(working=True,controls=lambda:(None,lambda:None,None,None),
             runtime=NS(hold_key=hold,capture=lambda:None,
                        _foreground_input=lambda:NS(wait=lambda _:None)))
    def sample():
        n = len(actions)
        nav.sites = ([ROCK] if n<break_at else []) + ([DROP] if n and "interact" not in actions else [])
        return (1.5,0.,.7)
    nav.sample = sample
    ok = earth.Result(True,"ready")
    monkeypatch.setattr(earth.field,"equip",lambda *_:ok)
    monkeypatch.setattr(earth.field,"align",lambda *a,**kw:ok)
    monkeypatch.setattr(earth.field,"facing",lambda *_:True)
    monkeypatch.setattr(earth.field,"energy",lambda _: "ready")
    monkeypatch.setattr(earth,"gain",lambda _:True)
    monkeypatch.setattr(exploration,"PickupDetector",lambda:NS(ready=True,
                        detect=lambda _:NS(label="拾取")))  # Nearby flowers keep the prompt visible.
    result = earth.mine(nav,dict(model=ORE,xyz=Q))
    assert result.verified is expected
    assert actions == (["primary_action"]*2+["interact"] if expected else ["primary_action"]*3)


def test_loose_ore_recovers_clusters_without_mining():
    nav = NS(graph=NS(_nearest=lambda p,r:[(0,p)]),
             sites=[DROP, dict(DROP,xyz=(.9,0.,1.5)), dict(DROP,xyz=(8.,0.,0.)), ROCK])
    stops = list(earth.loose_ore(nav))
    assert len(stops) == 2
    assert all(s["collecting"] and s["id"] == 30130 for s in stops)


def test_mine_empty_cache_and_late_residual(monkeypatch):
    actions = []
    nav = NS(working="sites", controls=lambda:(None,lambda:None), sites=[])
    def sample():
        nav.sites = [DROP] if nav.working == "resources:sites" and len(actions) < 2 else []
        return Q
    nav.sample = sample
    nav.runtime = NS(capture=lambda:None,_foreground_input=lambda:NS(wait=lambda _:None),
                     hold_key=lambda k,d:actions.append(k) is None)
    monkeypatch.setattr(earth, "gain", lambda _:True)
    stop = dict(model=ORE,xyz=Q)
    result = earth.finish_ore(nav,stop,NS(detect=lambda _:NS(label="拾取")))
    assert result.verified and stop["collecting"] and actions == ["interact","interact"]


def test_snow_aligns_after_missing_prompt(monkeypatch):
    events = []
    nav = NS(snow_reader=object(), detector=object(), sample=lambda:Q,sites=[dict(model=SNOW,xyz=Q)],
             controls=lambda:(None,lambda:None),report=lambda **kw:None,
             runtime=NS(capture=lambda:None,_foreground_input=lambda:NS(wait=lambda _:None),
                        press_key=lambda k,**kw:events.append(k) is None))
    monkeypatch.setattr(earth,"clear_prompt",lambda *_:bool(events))
    monkeypatch.setattr(earth.field,"align",lambda *a,**kw:events.append("align") or NS(verified=True))
    monkeypatch.setattr(earth,"removed",lambda *_:True)
    assert earth.snow(nav,dict(model=SNOW,xyz=Q)).verified
    assert events == ["align","interact"]


def test_snow_requires_exact_prompt_twice(monkeypatch):
    from maapetit.agent.daily import exploration
    commands = []
    nav = NS(snow_reader=object(),sample=lambda:Q,sites=[dict(model=SNOW,xyz=Q)],
             controls=lambda:(None,lambda:None,None,None),
             runtime=NS(capture=lambda:None,_foreground_input=lambda:NS(wait=lambda _:None),
                        press_key=lambda key,**kw:commands.append(key) is None))
    monkeypatch.setattr(exploration,"PickupDetector",lambda:None)
    checks = iter([True,False,True,True])
    monkeypatch.setattr(earth,"clear_prompt",lambda *_:next(checks))
    monkeypatch.setattr(earth,"removed",lambda *_:True)
    stop = dict(model=SNOW,xyz=Q)
    assert not earth.snow(nav,stop).verified and not commands
    assert earth.snow(nav,stop).verified and commands==["interact"]


@pytest.mark.parametrize("success", [True, False])
def test_dig_stows_before_next_leg_even_if_dig_unconfirmed(monkeypatch, success):
    keys = []
    ground = (1.5,0.,.9)
    nav = NS(controls=lambda:(None,lambda:None,None,None),sample=lambda:ground,
             sites=[dict(model=MOUND,xyz=Q)],yaw=0,report=lambda **kw:None,
             dock_site=lambda *_:None,
             runtime=NS(capture=lambda:None,_foreground_input=lambda:NS(wait=lambda _:None),
                        hold_key=lambda key,secs:keys.append(key) is None,
                        press_key=lambda key,**kw:keys.append(key) is None))
    monkeypatch.setattr(earth.Shovel,"match",lambda self, frame, key: "stow_tool" not in keys and (key=="tab" or "menu" not in keys))
    monkeypatch.setattr(earth,"gain",lambda _:False)
    monkeypatch.setattr(earth,"removed",lambda *_:success)
    result = earth.dig(nav,dict(ground=ground,xyz=Q,model=MOUND))
    assert result.verified == success
    assert keys == ["primary_action","menu","stow_tool"]


@pytest.mark.parametrize("frames,expected", [
    (["normal","empty"], ["stow_tool"]),
    (["hidden","normal","empty"], ["stow_tool"]),
    (["hidden","precision","normal","empty"], ["menu","stow_tool"]),
    (["precision","normal","normal","empty"], ["menu","stow_tool","stow_tool"]),
    (["precision","empty","empty"], ["menu"]),
    (["empty","empty"], []),
])
def test_shovel_cleanup_handles_hud_transitions(frames, expected):
    keys = []
    nav = NS(controls=lambda:(None,lambda:None),report=lambda **kw: None,
             runtime=NS(capture=iter(frames).__next__,_foreground_input=lambda:NS(wait=lambda _:None),
                        press_key=lambda key,**kw:keys.append(key)))
    shovel = NS(active=lambda frame:frame=="precision",match=lambda frame,key:frame in ("precision","normal"))
    earth.stow_shovel(nav,shovel)
    assert keys == expected


def test_two_mounds_allow_sprint_between_digs(monkeypatch):
    from maapetit.agent.navigation.memory_motion import Pace

    events = []
    nav = NS(controls=lambda:(None,lambda:None), yaw=0, report=lambda **kw:None,
             dock_site=lambda *_:None, held=False, precise=False)
    def equip(_):
        nav.held = nav.precise = True
        events.append("equip")
        return True

    def key(name, *args, **kwargs):
        events.append(name)
        if name == "menu":
            nav.precise = False
        elif name == "stow_tool":
            assert not nav.precise
            nav.held = False
        elif name == "sprint":
            assert not nav.held
        return True

    nav.runtime = NS(capture=lambda:(nav.held,nav.precise), press_key=key, hold_key=key,
                     _foreground_input=lambda:NS(wait=lambda _:None))
    nav.shovel = NS(equip=equip, active=lambda f:all(f), match=lambda f,k:f[0])
    monkeypatch.setattr(earth,"sample",lambda nav,stop:(stop["ground"],True))
    monkeypatch.setattr(earth,"gain",lambda _:False)
    monkeypatch.setattr(earth,"removed",lambda *_:True)
    def dig(x):
        assert earth.dig(nav,dict(ground=(x,0.,.9),xyz=(x,0.,1.5),model=MOUND)).verified

    dig(1.5)
    pace = Pace(lambda:key("sprint"))
    pace.update((1.5,0.,.9),0.,30.)
    pace.update((2.25,0.,.9),.25,29.25)
    assert pace.fast
    pace.update((30.,0.,.9),7.,1.5)
    assert not pace.fast
    dig(31.5)
    cycle = ["equip","primary_action","menu","stow_tool"]
    assert events == cycle + ["sprint","sprint"] + cycle


def test_scattered_ore_recovery_walks_to_remaining_pieces(monkeypatch):
    loose = [dict(DROP,xyz=(x,0.,z)) for x,z in ((.9,.9),(2.1,2.1))]
    moves = []
    nav = NS(sites=loose,pos=(1.94,0.,.83),sample=lambda:nav.pos,
             graph=NS(_nearest=lambda p,r:[(0,p)]),controls=lambda:(None,lambda:None))
    def approach(stop,report):
        nav.pos = stop["ground"]
        moves.append(nav.pos)
    def detect(_):
        return NS(label="拾取") if any(t["xyz"]==nav.pos for t in loose) else None
    def hold(key,seconds):
        assert key=="interact" and detect(None)
        loose.remove(next(t for t in loose if t["xyz"]==nav.pos))
        return True
    nav.approach = approach
    nav.runtime = NS(capture=lambda:None,hold_key=hold,_foreground_input=lambda:NS(wait=lambda _:None))
    monkeypatch.setattr(earth,"gain",lambda _:True)
    result = earth.collect_ore(nav,dict(model=ORE,xyz=Q),NS(detect=detect))
    assert result.verified and not loose
    assert moves == [Q,(.9,0.,.9),(2.1,0.,2.1)]
    assert nav.travel is None
