from maapetit.agent.navigation.scene_bag import bag_summary, special_scene


def test_story_map_with_legacy_reader():
    scan = {"scene": {"maps": ["SceneMap_3MainStar(Clone)"]}, "island": {"ownership": "home"}}
    assert not special_scene(scan)
    scan["scene"]["maps"].append("SceneMap_101(Clone)")
    assert special_scene(scan)
    assert special_scene({"island": {"ownership": "special"}})


def test_story_bag_empty_unknown_and_occupied():
    rows = [{"id": 200002, "code2": 99}, {"id": 20001, "code2": 10},
            {"id": 50235, "code2": 32, "name": "栀子花丛"}]
    counts = {200002: 10540, 20001: 1}
    assert bag_summary(None, rows) == {"items": None}
    assert bag_summary(counts, rows) == {"items": [], "coins": 10540}
    counts[50235] = 1
    assert bag_summary(counts, rows) == {"items": [{"name": "栀子花丛", "count": 1}], "coins": 10540}
    assert len(counts) == 3
