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


def test_stands_filter_height_and_pick_nearest():
    def nearest(p, radius):
        return [(0, (p[0], 2 if p[2] < 0 else 0, p[2]))]
    graph = SimpleNamespace(_nearest=nearest)
    tree = dict(id=50135, names=["50135_Env_1Tree_shanshu"], state=state(0), xyz=(0, 0, 0))
    scene = SimpleNamespace(graph=graph, origin=(0, 0, 3), radar_objects=[
        tree, dict(tree, state=None), dict(tree, state=state(1)),
        dict(tree, state=dict(state(0), fruitFlags=[1]))])
    stops = wood.resolve(scene, {"id": 50135})
    assert len(stops) == 1
    assert stops[0]["ground"] == (0., 0., 1.05)
    assert all(p[1] == 0 for p in field.stands(graph, tree["xyz"], scene.origin))


def test_yaw_wrap_and_ambiguous_tree():
    tree = dict(id=50135, state=state(0), xyz=(0, 0, 1))
    nav = SimpleNamespace(yaw=359, trees=[tree, tree])
    assert field.facing(nav, (0, 0, 0), tree["xyz"])
    assert not field.facing(nav, (0, 0, 2), tree["xyz"])
    assert wood.state_at(nav, tree) is None


@pytest.mark.parametrize("mode", ["ok", "resume", "refuel", "late_hit", "no_hit", "no_prompt", "moved", "interrupted"])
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
            tree["state"] = state(offset + len(actions) - int(mode == "refuel" and len(actions) > 2))
        return True

    def detect(frame):
        if (offset and not actions) or (offset + len(actions) == 3 + int(mode == "refuel") and mode != "no_prompt"):
            return SimpleNamespace(label="拾取")
        return None

    detector = SimpleNamespace(ready=True, detect=detect)
    monkeypatch.setattr(exploration, "PickupDetector", lambda: detector)
    monkeypatch.setattr(wood, "equip", lambda *_: Result(True, "axe"))
    monkeypatch.setattr(wood, "align", lambda *a, **kw: Result(True, "aligned"))
    clock = iter(range(50))
    monkeypatch.setattr(wood, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    runtime = SimpleNamespace(_foreground_input=lambda: adapter, capture=lambda: None, hold_key=press)
    nav = SimpleNamespace(runtime=runtime, controls=lambda: (None, lambda: None, None, None),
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
        assert result.verified == (mode in ("ok", "resume", "refuel"))
        if mode == "no_hit":
            assert result.reason == "unchanged_tree"
            tree["state"] = state(1)
            assert wood.chop(nav, tree).reason == "tree_changed"
    assert not nav.working
    expected = {"interrupted": 1, "no_hit": 1, "refuel": 4, "late_hit": 2}
    assert actions.count("primary_action") == expected.get(mode, 3-offset)
    assert actions.count("interact") == int(mode in ("ok", "resume", "refuel", "moved"))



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
