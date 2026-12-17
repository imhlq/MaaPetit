"""Report aggregate connection and first-map times via the installed public API."""
import argparse
from pathlib import Path
import json
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from maapetit.radar_client import sdk


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=3, choices=range(1, 51))
    args = parser.parse_args()
    start = time.perf_counter()
    client = sdk().client
    with client.connect() as channel:
        print("Connected ms", round((time.perf_counter() - start) * 1000, 2))
        for _ in range(args.samples):
            start = time.perf_counter()
            reply = client.rpc(channel, op="join")
            if "scan" not in reply:
                raise SystemExit(reply.get("reason", "unavailable"))
            elapsed = time.perf_counter() - start
            status = client.rpc(channel, op="status")
            print(json.dumps(dict(ms=round(elapsed * 1000, 2), scans=status["scans"],
                                  hosts=status["launches"], objects=len(reply["scan"]["radar"]["objects"]))))


if __name__ == "__main__":
    main()
