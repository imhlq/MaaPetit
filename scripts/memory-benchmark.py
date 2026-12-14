"""Local, read-only end-to-end timing. No personal results written to disk."""
import json
import math
from pathlib import Path
import subprocess
import sys
from time import perf_counter

root = Path(__file__).resolve().parents[1]
samples = int(sys.argv[1]) if len(sys.argv) > 1 else 30
if not 1 <= samples <= 200:
    raise SystemExit("Use 1..200 samples")
with subprocess.Popen([str(root / "python/python.exe"), "-I", "-B", "-X", "utf8", "scripts/memory-client.py"],
                      cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as reader:
    sender, replies = reader.stdin, reader.stdout
    assert sender and replies

    def poll(section):
        assert sender is not None and replies is not None
        start = perf_counter()
        sender.write((section + "\n").encode())
        sender.flush()
        response = json.loads(replies.readline())
        ms = (perf_counter() - start) * 1000
        if "error" in response:
            raise SystemExit(response["error"])
        data = response["data"]
        if section == "publication" and data["errors"]:
            raise SystemExit(data["errors"])
        for part in (data, data.get("shop", {}), data.get("market", {})):
            if part.get("home") is False:
                raise SystemExit("home mismatch")
        market = data.get("market", data)
        counts = [len(data.get("members", [])), len(market.get("quotes", [])),
                  len(data.get("shop", data).get("names", []))]
        expected = {"codex": 652, "shop": 1, "market": 3, "publication": 3}
        observed = counts[0] if section == "codex" else counts[2] if section == "shop" else counts[1]
        if observed < expected[section] or (section == "publication" and not counts[2]):
            raise SystemExit("incomplete " + section)
        return {"ms": round(ms, 2), "native": response["metrics"], "counts": counts}

    failures = []
    cold = poll("codex")
    print("cold", cold, flush=True)
    for section in ("codex", "market", "shop", "publication"):
        results = [poll(section) for _ in range(samples)]
        elapsed = sorted(r["ms"] for r in results)
        total = max(r["native"]["bytes"] for r in results)
        p95 = elapsed[math.ceil(.95*samples)-1]
        if samples >= 20:
            if p95 > (100 if section in ("codex", "market") else 200):
                failures.append(section + " latency")
            if total > cold["native"]["bytes"] / 100:
                failures.append(section + " volume")
            if any(r["native"]["cold"] or r["native"]["fallback"] for r in results):
                failures.append(section + " rediscovery")
        print(section, "n", samples, "counts", results[-1]["counts"],
              "p50", elapsed[math.ceil(.5*samples)-1], "p95", elapsed[math.ceil(.95*samples)-1],
              "maxBytes", total, "maxCalls", max(r["native"]["calls"] for r in results),
              "reduction%", round(100*(1-total/cold["native"]["bytes"]), 3),
              "cold", sum(r["native"]["cold"] for r in results), flush=True)
    sender.close()
    if failures:
        raise SystemExit("Regression: " + ", ".join(failures))
