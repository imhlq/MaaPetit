"""Compatibility entry point for the single-resource mission."""
from pathlib import Path
import runpy

if __name__ == "__main__":
    mission = runpy.run_path(str(Path(__file__).with_name("memory-mission.py")))
    ok = mission["main"]([{"kind": "pickup", "item": 30051, "optional": True}])
    raise SystemExit(0 if ok else 1)
