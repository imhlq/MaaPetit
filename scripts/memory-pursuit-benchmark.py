"""Read-only pursuit timing. Uses live window frames and radar, never sends inputs."""
from argparse import ArgumentParser
import json
import math
from pathlib import Path
import runpy
from types import SimpleNamespace
import time

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = ArgumentParser()
    parser.add_argument("--samples",type=int,default=80)
    parser.add_argument("--feedback",choices=("legacy","serial"))
    parser.add_argument("--capture",choices=("Background","PrintWindow","FramePool"),default="PrintWindow")
    args = parser.parse_args()
    if not 1 <= args.samples <= 500:
        parser.error("Use 1..500 samples")
    api = runpy.run_path(str(ROOT / "scripts/memory-nav.py"))
    from maa.controller import Win32Controller
    from maa.define import MaaWin32InputMethodEnum as Input, MaaWin32ScreencapMethodEnum as Capture
    from maa.library import Library
    from maa.tasker import Tasker
    from maapetit.agent.daily.runtime import Runtime
    from maapetit.agent.navigation import insect
    client = api["sdk_api"].client
    tracking_interval = client.tracking_interval

    Library.open(ROOT / "maafw")
    Tasker.set_log_dir(str(ROOT / "logs/navigation"))
    Tasker.set_save_on_error(False)
    trial = runpy.run_path(str(ROOT / "scripts/memory-insect.py"))
    tool = trial["Net"](shore=True)
    controller = Win32Controller(api["window"](),getattr(Capture,args.capture),Input.Null,Input.Null)
    if not controller.post_connection().wait().succeeded:
        raise RuntimeError("Cannot capture game window")
    runtime = Runtime(SimpleNamespace(tasker=SimpleNamespace(controller=controller,stopping=False),
                                      get_node_data=lambda _:{}))
    island = client.connect()
    try:
        scan = client.rpc(island, op="join", task=True).get("scan")
        if not scan:
            raise RuntimeError("Radar scene is not ready")
        scene = scan["sceneId"]

        def read(op):
            row = client.rpc(island, op=op, scene=scene)
            if row.get("reason"):
                raise RuntimeError(row["reason"])
            return row

        tick = read("motion+bugs")
        nearest = min(tick["wildlife"],key=lambda obj: math.dist(tick["xyz"],obj["xyz"]),default=None)
        if not nearest:
            raise RuntimeError("No target for timing")
        key = nearest["key"]
        command = f"motion+bugs+focus:{key}"
        history = []
        previous = 0.
        stats = trial["PursuitTiming"]()
        prompts = 0
        if args.feedback:
            from maapetit.agent.fishing_vision import score_catch_toast_frame
            from maapetit.agent.food_vision import FoodVision
            food = FoodVision()
            distances = []
            if args.feedback == "legacy":
                command = "motion+bugs"
            previous = time.perf_counter()
            for i in range(args.samples+5):
                start = time.perf_counter()
                if args.feedback == "legacy":
                    time.sleep(.075)
                frame = runtime.capture()
                offset = (frame.shape[0]-720)//2
                score_catch_toast_frame(frame[offset:offset+720])
                inspect = time.perf_counter()
                food.inspect_resident(frame,hud_clear=True,now=time.monotonic())
                if i>=5:
                    stats.record("stamina",inspect)
                tool.match(frame,"tab")
                delay = previous+tracking_interval(command)-time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
                previous = time.perf_counter()
                tick = read(command)
                obj = next((o for o in tick["wildlife"] if o["key"]==key),None)
                if obj is None:
                    raise RuntimeError("Lost timing target")
                if i>=5:
                    distances.append(math.dist(tick["xyz"][::2],obj["xyz"][::2]))
                    stats.record("feedback_cycle",start)
                    stats.age("age",obj["seen"])
            print(json.dumps(dict(feedback=args.feedback,ms=stats.summary(),
                                  range_m=[round(min(distances),2),round(max(distances),2)])))
            return
        for i in range(args.samples+5):
            started = time.perf_counter()
            frame = runtime.capture()
            captured = time.perf_counter()
            tool.match(frame,"tab")
            # Exercise the near-target detector even if the observed animal is far away.
            hit = tool.prompt.detect(frame)
            visual = time.perf_counter()
            remaining = previous+tracking_interval(command)-visual
            if remaining > 0:
                time.sleep(remaining)
            sent = time.perf_counter()
            tick = read(command)
            returned = time.perf_counter()
            obj = next((o for o in tick["wildlife"] if o["key"]==key),None)
            if obj is None:
                raise RuntimeError("Lost timing target")
            history = (history+[obj])[-3:]
            insect.crab_aim(history,tick["xyz"],time.time_ns()//1000000)
            end = time.perf_counter()
            if i>=5:
                prompts += int(bool(hit))
                for name,dt in (("capture",captured-started),("vision",visual-captured),
                                ("radar",returned-sent),("aim",end-returned),("cycle",sent-previous),
                                ("frame_to_decision",end-started)):
                    stats.values.setdefault(name,[]).append(dt*1000)
                stats.age("decision_age",obj["seen"])
            previous = sent
        print(json.dumps(dict(backend=args.capture,ms=stats.summary(),prompts=prompts)))
    finally:
        island.close()


if __name__ == "__main__":
    main()
