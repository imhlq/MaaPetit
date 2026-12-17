"""Two independent clients. Only aggregate counters and timing leave the test."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from maapetit.radar_client import sdk


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=15)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 600:
        parser.error("Use 1..600 seconds")
    client = sdk().client
    with client.connect() as first, client.connect() as second, ThreadPoolExecutor(2) as pool:
        if client.hello(first)["instance"] != client.hello(second)["instance"]:
            raise RuntimeError("Different services")
        joins = [pool.submit(client.rpc, pipe, op="join") for pipe in (first, second)]
        scans = [job.result().get("scan") for job in joins]
        if not all(scans) or scans[0]["sceneId"] != scans[1]["sceneId"]:
            raise RuntimeError("No common outdoor scene")
        scene = scans[0]["sceneId"]
        before = client.rpc(first, op="status")

        def sample(pipe, op, interval):
            times = []
            for _ in range(round(args.seconds / interval)):
                start = time.perf_counter()
                data = client.rpc(pipe, op=op, scene=scene)
                if data.get("reason") or data.get("error") or data.get("sceneId") != scene:
                    raise RuntimeError("Scene unavailable")
                dt = time.perf_counter() - start
                times.append(dt * 1000)
                time.sleep(max(0., interval - dt))
            times.sort()
            return dict(command=op, samples=len(times), ms_p50_p95_p99_max=[
                round(times[math.ceil(len(times)*p/100)-1], 3) for p in (50, 95, 99, 100)])

        jobs = [pool.submit(sample, first, "motion", .045), pool.submit(sample, second, "tick", .2)]
        results = [job.result() for job in jobs]
        status = client.rpc(first, op="status")
        delta = {k: status[k] - before[k] for k in ("scans", "launches")}
        print(json.dumps(dict(results=results, additional=delta)))
        if any(delta.values()):
            raise SystemExit("Unexpected cold scan during stable scene")


if __name__ == "__main__":
    main()
