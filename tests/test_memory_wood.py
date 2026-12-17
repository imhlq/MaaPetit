from types import SimpleNamespace

import pytest

from maapetit.agent.navigation import field, wood
from maapetit.agent.navigation.mission import Result


def state(n):
    return dict(counter48=999-n, counter52=3-n, listCount=n, rawEntries=[2358]*n, fruitFlags=[])


def test_index_matches_live_lookup_across_tile_boundary():
    target = dict(id=1,xyz=(-.01,0,.99))
    near = dict(id=1,xyz=(.01,0,1.01),state=state(0))
    for trees in ([near],[near,near],[dict(near,id=2)],[dict(near,xyz=(0,.6,1))]):
        nav = SimpleNamespace(trees=trees)
        assert wood.tree_lookup(trees)(target) == wood.state_at(nav,target)


def test_swing_requires_matching_counters_and_append():
    for n in range(3):
        assert wood.hit_confirmed(state(n), state(n+1))
    assert not wood.hit_confirmed(state(0), state(2))
    assert not wood.hit_confirmed(state(1), dict(state(2), rawEntries=[22, 23]))
    assert not wood.hit_confirmed(state(2), dict(state(3), counter48=997))
    assert not wood.hit_confirmed(state(0), None)


def test_unreadable_log_requires_two_matching_samples_and_preserves_prefix():
    before = state(1)
    missing = dict(state(2), rawEntries=None)
    assert not wood.hit_confirmed(before, missing)
    assert not wood.hit_confirmed(before, missing, nearby=before)
    assert wood.hit_confirmed(before, missing, nearby=missing.copy())
    for invalid in (dict(missing, counter48=995), dict(missing, counter52=2),
                    dict(missing, listCount=3), dict(missing, rawEntries=[])):
        assert not wood.hit_confirmed(before, invalid, nearby=invalid)
    prefix = before["rawEntries"]
    for entries in ([42, 2358, 2358], [2358, 0, 2358], [2358]):
        bad = dict(state(3), rawEntries=entries)
        assert not wood.hit_confirmed(missing, bad, nearby=bad, prefix=prefix)
    assert wood._same_progress(dict(known_entries=prefix), missing, state(2))
    assert not wood._same_progress(dict(known_entries=prefix), missing, dict(state(2), rawEntries=[42, 2358]))


def test_stands_filter_height_and_pick_nearest():
    def nearest(p, radius):
        return [(0, (p[0], 2 if p[2] < 0 else 0, p[2]))]
    graph = SimpleNamespace(_nearest=nearest)
    tree = dict(id=50135, names=["50135_Env_1Tree_shanshu"], state=state(0), xyz=(0, 0, 0))
    scene = SimpleNamespace(graph=graph, origin=(0, 0, 3), radar_objects=[
        tree, dict(tree, state=None), dict(tree, state=state(1)),
        dict(tree, xyz=(3,0,0), state=dict(state(0), fruitFlags=[1]))])
    stops = wood.resolve(scene, {"id": 50135})
    assert len(stops) == 2
    assert stops[1]["xyz"] == (3,0,0)
    assert stops[0]["ground"] == (0., 0., 1.05)
    assert all(p[1] == 0 for p in field.stands(graph, tree["xyz"], scene.origin))


def test_yaw_wrap_and_ambiguous_tree():
    tree = dict(id=50135, state=state(0), xyz=(0, 0, 1))
    nav = SimpleNamespace(yaw=359, trees=[tree, tree])
    assert field.facing(nav, (0, 0, 0), tree["xyz"])
    assert not field.facing(nav, (0, 0, 2), tree["xyz"])
    assert wood.state_at(nav, tree) is None


@pytest.mark.parametrize("mode", ["ok", "resume", "loose", "other", "refuel", "late_hit", "no_hit", "no_prompt", "moved", "interrupted"])
def test_feedback_loop(monkeypatch, mode):
    from maapetit.agent.daily import exploration

    offset = int(mode == "resume")
    actions = []
    tree = dict(id=50135, state=state(offset), xyz=(0, 0, 1))
    if offset:
        tree["resume"] = tree["state"]
    adapter = SimpleNamespace(wait=lambda t: None)
    def press(key, duration):
        actions.append(key)
        if mode == "interrupted":
            raise InterruptedError
        if key == "primary_action" and mode != "no_hit":
            if mode in ("refuel", "late_hit") and len(actions) == 2:
                return True
            tree["state"] = state(offset + actions.count("primary_action") - int(mode == "refuel" and len(actions) > 2))
        return True

    def detect(frame):
        if mode == "other":
            return SimpleNamespace(label="对话")
        if mode in ("loose", "resume", "no_hit") or (tree["state"]["listCount"] == 3 and mode != "no_prompt"):
            return SimpleNamespace(label="拾取")
        return None

    detector = SimpleNamespace(ready=True, detect=detect)
    monkeypatch.setattr(exploration, "PickupDetector", lambda: detector)
    monkeypatch.setattr(wood, "equip", lambda *_: Result(True, "axe"))
    monkeypatch.setattr(wood, "align", lambda *a, **kw: Result(True, "aligned"))
    clock = iter(range(50))
    monkeypatch.setattr(wood, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    runtime = SimpleNamespace(_foreground_input=lambda: adapter, capture=lambda: None, hold_key=press)
    nav = SimpleNamespace(runtime=runtime, sites=[], beach=[], wood_drops=True, controls=lambda: (None, lambda: None, None, None),
                          sample=lambda: (1 if mode == "moved" and len(actions) == 4 else 0, 0, 0),
                          report=lambda **kw: None, yaw=0, camera_yaw=0, working=False, trees=[tree])
    if mode in ("refuel", "late_hit"):
        nav.allow_food = True

        def energy(driver, *, inspect_only=False, require_restore=False):
            if inspect_only:
                return "no_stamina"
            if require_restore and mode == "late_hit":
                tree["state"] = state(2)
            return "ready"

        monkeypatch.setattr(field, "energy", energy)
    if mode == "interrupted":
        with pytest.raises(InterruptedError):
            wood.chop(nav, tree)
    else:
        result = wood.chop(nav, tree)
        assert result.verified == (mode in ("ok", "resume", "loose", "refuel"))
        if mode == "no_hit":
            assert result.reason == "unchanged_tree"
            # An unexplained two-hit jump must never authorize another swing.
            tree["state"] = state(2)
            assert wood.chop(nav, tree).reason == "tree_changed"
    assert not nav.working
    expected = {"interrupted": 1, "no_hit": 1, "refuel": 4, "late_hit": 2, "other": 0}
    assert actions.count("primary_action") == expected.get(mode, 3-offset)
    assert actions.count("interact") == int(mode in ("ok", "resume", "loose", "refuel", "moved"))
    if mode in ("loose", "resume", "ok"):
        assert actions == ["primary_action"]*(3-offset) + ["interact"]


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("missing", [(), (1,), (2,), (1, 2, 3)])
def test_fruit_and_wood_are_collected_together_after_last_swing(monkeypatch, streaming, missing):
    flags = [[1,1], [1,0], [0,0], [0,0]]
    def observed(i):
        return dict(state(i),fruitFlags=flags[i],rawEntries=None if i in missing else [2332,2330,2326][:i])
    tree = dict(id=50295,xyz=(0,0,.8),state=observed(0))
    stop = dict(tree,ground=(0,0,0))
    actions = []
    after_release = []
    post_modes = []
    resyncs = []
    def sample():
        if nav.working == "resources:trees":
            resyncs.append(tree["state"]["listCount"])
        if actions and actions[-1] == "interact":
            post_modes.append(nav.working)
        return (0,0,0)
    def wait(seconds):
        if actions and actions[-1] == "interact":
            after_release.append(seconds)
    def press(key,duration):
        if key == "primary_action":
            i = tree["state"]["listCount"]+1
            tree["state"] = observed(i)
            nav.sites.append(dict(model="30104_Item_201Mucai_suimu(Clone)",xyz=(.3,0,.2)))
            if i < 3:
                nav.sites.append(dict(model="30169_Item_204FruitRes_lizi(Clone)",xyz=(0,0,.2)))
        else:
            assert key == "interact" and len(nav.sites) == 5 and duration == .85
            nav.sites.clear()
        actions.append(key)
        return True
    monkeypatch.setattr(wood,"equip",lambda *_:Result(True,"axe"))
    monkeypatch.setattr(wood,"align",lambda *a,**kw:Result(True,"aligned"))
    monkeypatch.setattr(field,"energy",lambda _: "ready")
    nav = SimpleNamespace(working=False,wood_drops=True,sites=[],beach=[],trees=[tree],yaw=0,camera_yaw=0,
        controls=lambda:(None,lambda:None,lambda:None,None),
        runtime=SimpleNamespace(_foreground_input=lambda:SimpleNamespace(wait=wait),
                                hold_key=press,capture=lambda:None),
        detector=SimpleNamespace(ready=True,detect=lambda _:SimpleNamespace(label="拾取") if nav.sites else None),
        sample=sample,report=lambda **kw:None)
    if streaming:
        nav.drop_observer = lambda frame: None
    result = wood.chop(nav,stop)
    assert result.verified
    if streaming:
        assert result.reason == "pickup_pending" and stop["check_after"] > 0
    assert actions == ["primary_action"]*3 + ["interact"]
    assert resyncs == [i for i in range(1,4) if i in missing or i-1 in missing]
    assert not nav.sites and tree["state"]==observed(3) and not nav.working
    assert not after_release
    assert post_modes == ([] if streaming else ["resources"])


@pytest.mark.parametrize("model",["30104_Item_201Mucai_suimu(Clone)","30169_Item_204FruitRes_lizi(Clone)"])
def test_prompt_disappears_but_drop_remains_behind_tree(model):
    target = (.8,0,0)
    pos = [(-1,0,0)]
    moves = []
    def approach(stop,log):
        moves.append(stop["ground"])
        pos[0] = stop["ground"]
    def press(key,duration):
        assert key=="interact" and pos[0]==target
        nav.sites.clear()
        return True
    nav = SimpleNamespace(working="trees",wood_drops=True,beach=[],
        controls=lambda:(None,lambda:None,lambda:None,None),
        runtime=SimpleNamespace(_foreground_input=lambda:SimpleNamespace(wait=lambda _:None),
                                hold_key=press,capture=lambda:None),
        detector=SimpleNamespace(detect=lambda _:SimpleNamespace(label="拾取") if pos[0]==target else None),
        sites=[dict(model=model,xyz=target)],
        graph=SimpleNamespace(_nearest=lambda q,r:[(0,q)]),sample=lambda:pos[0],
        approach=approach,report=lambda **kw:None)
    assert wood.sweep(nav,dict(xyz=(0,0,0)),tree=True,pressed=True).verified
    assert moves==[target] and not nav.sites and nav.working=="trees"
    nav.wood_drops=False
    with pytest.raises(ValueError,match="木材复核"):
        wood.sweep(nav,dict(xyz=(0,0,0)),tree=True,pressed=True)



@pytest.mark.parametrize("allow,configured,presses", [(False,True,0), (True,False,0), (True,True,1)])
def test_energy_shortcut_requires_opt_in_and_visible_slot(allow, configured, presses):
    actions = []
    adapter = SimpleNamespace(wait=lambda t: None)
    runtime = SimpleNamespace(_foreground_input=lambda: adapter, capture=lambda: object(),
                              press_key=lambda k, **opts: actions.append(k) or True)
    detector = SimpleNamespace(inspect_resident=lambda frame, **kw: SimpleNamespace(hud_visible=True,
                               food_configured=configured, hunger_zero=not actions, low_stamina_toast=False))
    nav = SimpleNamespace(runtime=runtime, controls=lambda: (None, lambda: None, None, None),
                          allow_food=allow, food_vision=detector, report=lambda **kw: None)
    assert field.energy(nav) == ("ready" if presses else "no_stamina")
    assert actions == ["food"] * presses


@pytest.mark.parametrize("readings,expected", [
    ([True, True, False, True], ["food"]),
    ([True, False, False, False, True, False, False, False], []),
])
def test_food_requires_recent_confirmation(readings, expected):
    actions = []
    frames = iter(readings)
    runtime = SimpleNamespace(_foreground_input=lambda: SimpleNamespace(wait=lambda t: None),
                              capture=lambda: object(), press_key=lambda k, **kw: actions.append(k) or True)
    detector = SimpleNamespace(inspect_resident=lambda frame, **kw: SimpleNamespace(
        hud_visible=True, food_configured=True, hunger_zero=False if actions else next(frames),
        low_stamina_toast=False))
    nav = SimpleNamespace(runtime=runtime, controls=lambda: (None, lambda: None),
                          allow_food=True, food_vision=detector, report=lambda **kw: None)
    assert field.energy(nav) == ("ready" if expected else "no_stamina")
    assert actions == expected


@pytest.mark.parametrize("progress", [1, 2, 3])
@pytest.mark.parametrize("pending_key", ["pending_swing", "retry_state"])
@pytest.mark.parametrize("missing", [False, True])
def test_late_swing_resumes_without_duplicate_input(monkeypatch, progress, pending_key, missing):
    before = state(progress-1)
    tree = dict(id=50135,xyz=(0,0,1),state=state(progress))
    if missing:
        tree["state"]["rawEntries"] = None
    stop = dict(tree, ground=(0,0,0))
    stop[pending_key] = before
    actions = []
    def press(key, duration):
        actions.append(key)
        if key == "primary_action":
            tree["state"] = state(tree["state"]["listCount"]+1)
        return True
    monkeypatch.setattr(wood,"equip",lambda *_:Result(True,"axe"))
    monkeypatch.setattr(wood,"align",lambda *a,**kw:Result(True,"aligned"))
    monkeypatch.setattr(field,"energy",lambda _: "ready")
    def sweep(*a,**kw):
        assert tree["state"] == (dict(state(3), rawEntries=None) if missing and progress == 3 else state(3))
        actions.append("sweep")
        return Result(True,"wood_cleared")
    monkeypatch.setattr(wood,"sweep",sweep)
    nav = SimpleNamespace(trees=[tree],sample=lambda:(0,0,0),report=lambda **kw:None,
        yaw=0,camera_yaw=0,controls=lambda:(None,lambda:None),
        detector=SimpleNamespace(ready=True,detect=lambda _:None),
        runtime=SimpleNamespace(hold_key=press,capture=lambda:None,
                                _foreground_input=lambda:SimpleNamespace(wait=lambda _:None)))
    assert wood.chop(nav,stop).verified
    assert actions == ["primary_action"]*(3-progress)+["sweep"]
    assert pending_key not in stop


def test_partial_tree_requires_exact_prior_state():
    t = dict(id=50135, names=["test_1Tree_s"], xyz=(0, 0, 1), state=state(1))
    scene = SimpleNamespace(graph=SimpleNamespace(_nearest=lambda p, radius: [(0, p)]),
                            origin=(0, 0, 0), radar_objects=[t], resume_states={})
    spec = {"id":"all"}
    assert not wood.resolve(scene, spec)
    scene.resume_states[(50135, (0, 0, 1))] = state(1)
    assert wood.resolve(scene, spec)[0]["resume"] == state(1)
    t["state"] = state(2)
    assert not wood.resolve(scene, spec)


def test_memory_chop_is_the_only_tree_workflow():
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]

    def load(path):
        return json.loads((root / path).read_bytes())

    fragments = [load(path) for path in load("interface.json")["import"]]
    assert not any(task["name"] == "tree_chopping" for f in fragments for task in f.get("task", []))
    assert not any(task["name"] == "tree_chopping" for f in fragments
                   for preset in f.get("preset", []) for task in preset["task"])
    assert "MaaPetit_TreeChopping" not in load("resource/pipeline/common.json")
    assert not any(key.startswith("TreeChopping_") for f in fragments for key in f.get("option", {}))
    for language in ("zh_cn", "en_us"):
        strings = load(f"resource/i18n/{language}.json")
        assert "option.InlandLakeFishing_SunHours.label" in strings
        assert "task.tree_chopping.label" not in strings


@pytest.mark.parametrize("stalled", [False, True])
def test_kernel_recheck_after_chop(monkeypatch, stalled):
    modes, holds, moves = [], [], []
    target = (.1,0,0) if stalled else (2.1,0,0)
    site = dict(model="30169_Item_204FruitRes_lizi(Clone)", xyz=target)
    stop = dict(id=50135,xyz=(0,0,0),cleanup_only=True,resume=state(3),pickup_pressed=True)

    def sample():
        modes.append(nav.working)
        if nav.working == "resources:sites,beach" and modes.count(nav.working) == 1:
            nav.sites = [site]
        return nav.pos

    def approach(s, log):
        assert s["arrival_radius"] == .22
        moves.append(s["ground"])
        nav.pos = s["ground"]

    def press(key, duration):
        assert key == "interact" and duration == .85
        holds.append(nav.pos)
        modes.append("hold")
        if moves:
            nav.sites.clear()
        return True

    monkeypatch.setattr(field, "energy", lambda *_: pytest.fail("cleanup used stamina"))
    nav = SimpleNamespace(working=False,wood_drops=True,sites=[],beach=[],pos=(0,0,0),
        trees=[dict(stop,state=state(3))],sample=sample,approach=approach,
        graph=SimpleNamespace(_nearest=lambda q,r:[(0,q)]),report=lambda **kw:None,
        controls=lambda:(None,lambda:None,lambda:None,None),
        runtime=SimpleNamespace(_foreground_input=lambda:SimpleNamespace(wait=lambda _:None),
                                hold_key=press,capture=lambda:None),
        detector=SimpleNamespace(ready=True,detect=lambda _:SimpleNamespace(label="拾取")))
    assert wood.chop(nav,stop).verified
    assert len(moves) == 1 and len(holds) == 1 + int(stalled)
    assert modes[-2:] == ["hold", "resources:sites,beach"] and not nav.working
    nav.trees[0]["state"] = state(0)
    assert wood.chop(nav,stop).reason == "tree_changed"


def test_global_scan_uses_kernel_ground_and_matches_only_completed_trees():
    wood_site = dict(model="30104_Item_201Mucai_suimu(Clone)", xyz=(.2,0,0))
    fruit = dict(model="30169_Item_204FruitRes_lizi(Clone)", xyz=(.3,0,0))
    def read():
        assert nav.working == "resources:sites"
        nav.sites = [wood_site,fruit,dict(fruit,xyz=(6,2,0)),dict(wood_site,xyz=(15,0,0))]
    nav = SimpleNamespace(working=False,sample=read,wood_drops=True)
    stops = [dict(xyz=(x,0,0),resource=x,cleanup_only=True,attempt=2) for x in (1,0,6)]
    assert wood.remaining_trees(nav,stops) == [dict(stops[1],attempt=0,defer=0,final_sweep=True)]
    assert not nav.working


@pytest.mark.parametrize("tree", [True, False])
def test_single_empty_scan_after_pickup_without_wait(tree):
    scans = []
    def sample():
        scans.append(nav.working)
        return (0,0,0)
    nav = SimpleNamespace(working=False,wood_drops=True,beach=[],sites=[],sample=sample,
        controls=lambda:(None,lambda:None,lambda:None,None),report=lambda **kw:None,
        runtime=SimpleNamespace(_foreground_input=lambda:SimpleNamespace(
            wait=lambda _:pytest.fail("unexpected wait after pickup"))),
        detector=SimpleNamespace(detect=lambda _:None))
    stop = dict(xyz=(0,0,0),pickup_pressed=True,model="30104_Item_201Mucai_suimu(Clone)")
    assert wood.sweep(nav,stop,tree=tree).verified
    assert scans == ["resources:sites,beach"] and not nav.working
    assert not wood.remaining_trees(nav,[stop],stop["verified_drops"])
    assert len(scans) == 1
