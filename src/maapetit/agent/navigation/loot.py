"""Local task receipts. Persist changes only, never the entire inventory."""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path


def changes(before, after):
    if before is None or after is None:
        return None
    return {key: after.get(key, 0) - before.get(key, 0)
            for key in before.keys() | after.keys() if after.get(key) != before.get(key)}


class Receipts:
    def __init__(self, read, names, folder: Path):
        self.read = read
        self.names = names
        start = datetime.now().astimezone()
        self.started = start.isoformat(timespec="seconds")
        self.path = folder / start.strftime("%Y%m%d-%H%M%S-%f.json")
        self.before = self.sample()
        self.previous = None
        self.current = None
        self.rows = []
        self.recorded = Counter()
        self.unverified = 0
        self.summary = None

    def sample(self):
        try:
            counts = self.read()
        except (OSError, ValueError, KeyError, RuntimeError, EOFError, TypeError):
            return None
        if not isinstance(counts, dict) or not counts or not all(
                type(k) is int and type(n) is int and n > 0 for k,n in counts.items()):
            return None
        return counts.copy()

    def name(self, key):
        return self.names.get(key) or f"#{key}"

    def start_point(self, stop):
        # The next interaction boundary closes the prior pickup, after travel.
        # This also separates non-tree actions in mixed runs.
        counts = self.sample()
        self.close_point(counts)
        self.previous = counts
        self.current = dict(kind=stop["kind"], target=stop["id"], name=self.name(stop["id"]),
                            xyz=[round(v, 2) for v in stop["xyz"]], attempt=stop.get("attempt", 1),
                            cleanup=bool(stop.get("cleanup_only") or stop.get("collecting")),
                            time=datetime.now().astimezone().isoformat(timespec="seconds"),
                            outcome="interrupted")

    def close_point(self, counts):
        if self.current is None:
            return
        delta = changes(self.previous, counts)
        if delta is None:
            self.unverified += 1
        else:
            self.recorded.update(delta)
        self.rows.append(dict(self.current, changes=delta))
        self.current = None

    def finish(self, reason):
        if self.summary is not None:
            return self.summary
        if self.current is not None:
            self.close_point(self.sample())
        after = self.sample()
        net = changes(self.before, after)
        keys = sorted(self.recorded.keys() | (net or {}).keys())
        totals = [dict(id=k, name=self.name(k), recorded=self.recorded[k],
                       before=self.before.get(k, 0) if self.before is not None else None,
                       after=after.get(k, 0) if after is not None else None,
                       count=net.get(k, 0) if net is not None else self.recorded[k])
                  for k in keys]
        self.summary = dict(started=self.started, ended=datetime.now().astimezone().isoformat(timespec="seconds"),
                            reason=reason, verified=net is not None, unverified=self.unverified,
                            points=self.rows, totals=totals, file="logs/navigation/loot/" + self.path.name)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(self.summary, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(self.path)
        except OSError:
            self.summary["file"] = None
        return self.summary
