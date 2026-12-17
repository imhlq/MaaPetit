"""Survey flower fields, or collect one confirmed field with long presses."""
import argparse
import json
import math
from pathlib import Path
import runpy

mission = runpy.run_path(str(Path(__file__).with_name("memory-mission.py")))
from maapetit.agent.navigation import field, harvest, water


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--anchor", type=int, nargs=3, metavar=("X", "Z", "LEVEL"),
                        help="Use a grid cell printed by the survey, not a changing bed number")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--bed-type", choices=("ordinary", "mutant"),
                        help="Only show or harvest matching beds. Live mode still requires an anchor.")
    args = parser.parse_args()
    if args.live and not args.anchor:
        parser.error("Select a field by its --anchor first")
    nav = mission["FieldNavigator"]()
    nav.mouse_gain = .0536
    flow = mission["DesktopFlow"](nav)
    def report(**row):
        print(json.dumps(row,ensure_ascii=False),flush=True)
    try:
        nav.load(render=False)
        if nav.island["sceneOnly"]:
            raise ValueError("未确认本星，无法核验花株状态")
        def scan():
            with field.scanning(nav,"garden"):
                p = nav.sample()
            if nav.flowers is None:
                raise ValueError("花田读取中断")
            indexed = water.index(nav.flowers)
            return p,set(harvest.mature(nav)),indexed

        def read():
            return scan()[:2]

        pos,ripe,flowers = scan()
        selected = None
        for bed in water.beds(flowers):
            info = water.classify_bed(bed,flowers,nav.flower_variants)
            if args.bed_type and info["bedType"] != args.bed_type:
                continue
            report(anchor=min(bed),flowers=len(bed),ripe=len(ripe & bed),**info)
            if args.anchor and tuple(args.anchor) in bed:
                selected = bed
        if not args.anchor:
            return
        if not selected:
            raise ValueError("未找到符合所选坐标和类型的花田")
        goals = selected & ripe
        protected = flowers.keys()-selected
        def reachable(p):
            hits = nav.graph._nearest(p,.10)
            return bool(hits and math.dist(p,hits[0][1])<.10)
        route,optimal = harvest.plan(goals,pos,reachable,protected=protected,yaw=nav.yaw)
        report(holds=len(route),optimal=optimal,stands=route)
        if args.live and goals:
            left = harvest.harvest_bed(nav,goals,protected,read,report)
            _,remaining = read()
            report(remaining=sorted(left | (remaining & goals)))
            if left or remaining & goals:
                raise ValueError("花田仍有未收获目标")
    finally:
        flow.reset()
        nav.feed.close()


if __name__ == "__main__":
    main()
