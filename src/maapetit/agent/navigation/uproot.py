"""Remove hybrid cultivars from ordinary beds, then close only the pit we just made."""
import csv
from datetime import datetime
import math
import time

from maapetit.paths import app_root
from . import earth, field, water
from .mission import Result

PIT = "10201_Env_11Crop_tukeng(Clone)"


def garden(nav):
    with field.scanning(nav, "flowers"):
        nav.origin = nav.sample()
        if nav.flowers is None:
            raise ValueError("花田读取中断")
        indexed = water.index(nav.flowers)
        if hasattr(nav, "bud_models"):
            if nav.flower_forms is None:
                raise ValueError("请重启雷达以加载花苞识别")
            seen = set()
            for form in nav.flower_forms:
                ident = nav.bud_models.get(form["model"])
                if ident is None:
                    continue
                c = water.cell(form["xyz"])
                if c in seen or (c in indexed and indexed[c][0] != ident):
                    raise ValueError("花苞与花株位置冲突，请刷新地图")
                seen.add(c)
                # Model-only buds have no verified watering state. Never pass these to watering.
                indexed.setdefault(c, (ident, None))
        return indexed


def resolve(nav, spec):
    if spec or nav.island.get("sceneOnly", True):
        raise ValueError("请独自在本星室外，点击地图上方的「确认当前在本星」后再清理")
    return targets(nav, garden(nav))


def targets(nav, flowers, beds=None):
    stops = []
    # Freeze membership for this run. Removing a bridge can split the remaining bed.
    for bed in beds if beds is not None else water.beds(flowers):
        info = water.classify_bed(bed, flowers, nav.flower_variants)
        if info["bedType"] != "ordinary" or info["unknown"]:
            continue
        for c in sorted(bed):
            ident = flowers[c][0]
            if not nav.flower_variants[ident]:
                continue
            q = water.world(c)
            options = list(earth.adjacent(nav.graph, q))
            stops.append(dict(kind="uproot", xyz=q, id=ident, resource=("uproot", c),
                              name=nav.flower_names.get(ident) or str(ident), anchor=min(bed),
                              stands=options, ground=options[0] if options else q))
    return stops


def pit(nav, q):
    with field.scanning(nav, "resources:sites"):
        nav.sample()
        if not nav.soil_pits or nav.sites is None:
            raise ValueError("雷达未提供土坑反馈，请重启并更新读取器")
        return earth.present(nav.sites, PIT, q)


def record(stop, status):
    path = app_root() / "logs" / "flower-uproot.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        if stream.tell() == 0:
            writer.writerow(["时间", "操作编号", "花株", "花株ID", "花田锚点", "X", "Y", "Z", "事件"])
        writer.writerow([datetime.now().isoformat(timespec="seconds"), stop["event"], stop["name"],
                         stop["id"], str(stop["anchor"]), *stop["xyz"], status])


def facing_pit(pos, yaw, stand, q):
    if yaw is None or math.dist(pos, stand) > .14:
        return False
    # Digging can turn the avatar toward the centre of the selected tile.
    # For a slightly off-centre stance that bearing is not a cardinal heading.
    def bearing(p):
        return math.degrees(math.atan2(q[0]-p[0], q[2]-p[2]))
    return any(abs(math.remainder(yaw-bearing(p), 360)) <= 3 for p in (stand, pos))


def wait_for_ground(nav, q, expect_pit):
    """Measure the tile transition independently of the avatar's animation."""
    rt = nav.runtime
    check = nav.controls()[1]
    deadline = time.monotonic() + 6
    consecutive = 0
    c = water.cell(q)
    rt._foreground_input().wait(.45)
    while time.monotonic() < deadline:
        check()
        rt._foreground_input().wait(.15)
        observed = pit(nav, q)
        plant = garden(nav).get(c)
        nav.report(ground_check=q, pit=observed, plant=plant, pos=nav.origin, yaw=nav.yaw)
        consecutive = consecutive + 1 if observed == expect_pit and plant is None else 0
        if consecutive == 2:
            return True
    return False


def shovel_ready(nav):
    check = nav.controls()[1]
    for _ in range(36):
        check()
        if nav.shovel.active(nav.runtime.capture()):
            return True
        nav.runtime._foreground_input().wait(.15)
    return False


def fill(nav, stop):
    """Never send a second dig to an empty or occupied tile."""
    q, stand = stop["xyz"], stop["ground"]
    c = water.cell(q)
    if nav.island.get("sceneOnly", True) or not stop.get("dug") or not shovel_ready(nav):
        return False
    if not pit(nav, q) or c in garden(nav):
        return False
    if not facing_pit(nav.origin, nav.yaw, stand, q):
        if math.dist(nav.origin, stand) > .17:
            return False
        g = water.cell(stand)
        yaw = 90 * water.DIRECTIONS.index((c[0]-g[0], c[1]-g[1]))
        nav.dock_site(water.Pour(g, yaw), nav.shovel)
        if not pit(nav, q) or c in garden(nav) or not facing_pit(nav.origin, nav.yaw, stand, q):
            return False
    nav.controls()[1]()
    if not nav.shovel.active(nav.runtime.capture()) or not nav.runtime.hold_key("primary_action", .07):
        return False
    return wait_for_ground(nav, q, False)


def perform(nav, stop):
    rt = nav.runtime
    check = nav.controls()[1]
    if nav.island.get("sceneOnly", True) or not nav.flower_variants.get(stop["id"]):
        return Result(False, "site_changed")
    q = stop["xyz"]
    c = water.cell(q)
    stand = water.cell(stop["ground"])
    yaw = 90 * water.DIRECTIONS.index((c[0]-stand[0], c[1]-stand[1]))
    if pit(nav, q) or garden(nav).get(c, (None,))[0] != stop["id"]:
        return Result(False, "site_changed")
    energy = field.energy(nav)
    if energy != "ready":
        return Result(False, "no_stamina" if energy == "unavailable" else energy)
    if not hasattr(nav, "shovel"):
        nav.shovel = earth.Shovel()
    shovel = nav.shovel
    if not shovel.equip(nav):
        return Result(False, "switch_failed")

    def aligned():
        return (math.dist(nav.origin, stop["ground"]) <= .14 and nav.yaw is not None
                and abs(math.remainder(nav.yaw-yaw, 360)) <= 3)

    try:
        nav.dock_site(water.Pour(stand, yaw), shovel)
        rt._foreground_input().wait(.25)
        if pit(nav, q) or garden(nav).get(c, (None,))[0] != stop["id"]:
            return Result(False, "site_changed")
        if not aligned() or not shovel.active(rt.capture()):
            return Result(False, "invalid_stance")
        stop["event"] = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        record(stop, "准备铲起")
        check()
        if not rt.hold_key("primary_action", .07):
            return Result(False, "input_failed")
        if not wait_for_ground(nav, q, True):
            record(stop, "铲起待核实")
            return Result(False, "uproot_unconfirmed")
        stop["dug"] = True
        record(stop, "已铲起")
        check()
        if not fill(nav, stop):
            record(stop, "填平待核实")
            return Result(False, "fill_unconfirmed")
        record(stop, "已填平")
        if not shovel_ready(nav):
            return Result(True, "filled_tool_busy")
        return Result(True, "filled")
    finally:
        check()
        if shovel.active(rt.capture()):
            rt.press_key("menu", post_delay=.85)
