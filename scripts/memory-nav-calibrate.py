"""Bounded mouse yaw measurements on flat outdoor ground. No jump or sprint."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import runpy
import time

api = runpy.run_path(str(Path(__file__).with_name("memory-nav.py")))
from maapetit.agent.navigation.memory_walk import guarded_sample


def measure(nav, output, deltas, backward):
    nav.load()
    drive, check, release, _, turn = api["connect"](nav.hwnd, nav.alive, camera=True)
    pool = ThreadPoolExecutor(max_workers=1)
    start = time.monotonic()

    def read(phase, dx):
        p = guarded_sample(pool, nav.sample, check)
        print(json.dumps([round(time.monotonic()-start,4),phase,dx,p,nav.yaw,nav.camera_yaw]),file=output,flush=True)
        return p

    try:
        for dx in deltas:
            a = read("before",dx)
            yaw = nav.yaw
            if dx:
                turn(dx)
            for _ in range(7):
                b = read("turn",dx)
            if math.dist(a,b) > .08 or not nav.graph._nearest(b,.15):
                raise ValueError("起点不稳定")
            still = nav.yaw
            key = "backward" if backward else "forward"
            drive((key,),None)
            try:
                since = time.monotonic()
                while time.monotonic()-since < .32:
                    c = read(key,dx)
                    if math.dist(b,c) > 1.4 or abs(c[1]-b[1]) > .16:
                        raise ValueError("位移或高度异常")
            finally:
                release()
            for _ in range(6):
                c = read("stop",dx)
            d = api["horizontal"](b,c)
            angle = math.degrees(math.atan2(c[0]-b[0],c[2]-b[2]))%360
            print(dx,"camera",nav.camera_yaw,"yaw",yaw,still,nav.yaw,"motion",round(angle,2),round(d,3),flush=True)
            if d < .28 or abs(c[1]-b[1]) > .16:
                break
    finally:
        release()
        pool.shutdown(wait=False,cancel_futures=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live",required=True,action="store_true")
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--deltas",type=int,nargs="+",default=[0,40,-40])
    parser.add_argument("--backward",action="store_true")
    args = parser.parse_args()
    if len(args.deltas)>10 or any(abs(x)>900 for x in args.deltas):
        parser.error("最多 10 次，每次水平输入不超过 900")
    nav = api["Navigator"]()
    try:
        with args.output.open("x",encoding="utf8") as out:
            measure(nav,out,args.deltas,args.backward)
    finally:
        nav.feed.close()


if __name__ == "__main__":
    main()
