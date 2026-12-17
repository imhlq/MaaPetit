"""Rank identified species at target selection, outside the movement polling loop."""
import math
from collections import defaultdict
from . import field


def catalog(tables, profile, digest):
    if not digest or profile.get("catalog") != digest:
        return {}, {}
    quality = {int(k): v for k, v in profile["quality"].items()
               if k in profile["sections"] and v in (1, 2, 3)}
    models = defaultdict(set)
    for row in tables["entities"]["rows"]:
        if row.get("kind") in (66, 22, 26) and row.get("model"):
            models[row["model"].split("/")[-1]+"(Clone)"].add(row["id"])
    return quality, dict(models)


def fish_links(rows, quality):
    """A shadow is 20 cm below its entity. Require a unique match in both directions."""
    fish = [o for o in rows if o.get("id") in quality and 41000 <= o["id"] < 42000]
    links = {}
    for o in rows:
        model = o.get("model", "")
        if not model.startswith("Cre_3fish_") or not model.endswith("shadow(Clone)"):
            continue
        x,y,z = o["xyz"]
        for f in fish:
            if o["seen"] != f["seen"] or math.dist((x,y+.2,z), f["xyz"]) > .04:
                continue
            key = o["key"]
            links.setdefault(key, []).append(f)
    counts = defaultdict(int)
    for matches in links.values():
        for f in matches:
            counts[f["key"]] += 1
    return {key: matches[0]["id"] for key, matches in links.items()
            if len(matches)==1 and counts[matches[0]["key"]]==1}


class CaptureOrder:
    def __init__(self, data, mode):
        self.quality, self.models = data
        self.prefer_locked = mode in ("", "both")
        self.prefer_quality = mode in ("quality", "both")
        self.known = set()
        self.locked = set()
        self.links = {}
        self.warning = ""

    def update(self, tick, fish):
        book = tick.get("unlocked") or {}
        self.known = {int(k) for k,v in book.items() if isinstance(v, bool)}
        self.locked = {int(k) for k,v in book.items() if v is False}
        self.links = fish_links(tick.get("wildlife") or [], self.quality) if fish else {}
        self.warning = ""
        if not self.quality:
            self.warning = "生物目录版本不匹配，已按原路线选取。"
        elif self.prefer_locked and not book:
            self.warning = "暂未读到图鉴，未应用未解锁优先。"

    def species(self, row):
        options = self.models.get(row["model"])
        if not options:
            return self.links.get(row["key"])
        linked = row.get("linkedId")
        if linked is not None:
            return linked if linked in options else None
        return next(iter(options)) if len(options)==1 else None

    def counts(self, rows):
        """Count individuals on the filtered map, independent of sorting preferences."""
        ids = [self.species(row) for row in rows]
        identified = [i for i in ids if i in self.quality]
        known = [i for i in identified if i in self.known]
        return dict(identified=len(identified), known=len(known),
                    locked=sum(i in self.locked for i in known),
                    gold=sum(self.quality[i] == 3 for i in identified),
                    purple=sum(self.quality[i] == 2 for i in identified))

    def rank(self, row):
        ident = self.species(row)
        if ident not in self.quality:
            return (0, 0)
        return (-int(self.prefer_locked and ident in self.locked),
                1-self.quality[ident] if self.prefer_quality else 0)


def map_order(nav):
    # Nearby-only runs still need map counts without enabling ranking in the navigator.
    order = getattr(nav, "capture_order", None)
    if order is None and hasattr(nav, "species_data"):
        order = CaptureOrder(nav.species_data, "nearby")
    return order


def sample(nav, *, fish=False, order=None):
    order = order or getattr(nav, "capture_order", None)
    if order is None:
        return nav.sample()
    nav.target_time = -math.inf
    with field.scanning(nav, "selection"):
        pos = nav.sample()
    order.update(nav.latest, fish)
    return pos
