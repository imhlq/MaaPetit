"""Project a scene inventory for display without changing task accounting."""


def special_scene(scan):
    scene = scan.get("scene", {})
    # Older readers can report a home HUD while the story map is active.
    return (scan["island"].get("ownership") == "special"
            or scene.get("name") == "GameSceneRoot_101_1"
            or "SceneMap_101(Clone)" in scene.get("maps", []))


def bag_summary(counts, rows):
    if not counts or 200002 not in counts:
        return {"items": None}
    visible = dict(counts)
    items = []
    for row in rows:
        key = row["id"]
        count = visible.pop(key, None)
        # Tool unlocks and shared currencies occupy no visible item slot.
        if count and row.get("code2") not in (10, 99):
            items.append({"name": row.get("name") or str(key), "count": count})
    items.extend({"name": str(key), "count": count} for key, count in visible.items())
    return {"coins": counts[200002], "items": items}
