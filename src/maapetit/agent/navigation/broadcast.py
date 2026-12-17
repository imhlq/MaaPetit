"""Publish only confirmed capture results from a single navigation run."""
from datetime import datetime
import os
from pathlib import Path
from typing import Any
import shutil

from maapetit.agent.file_io import read_json, write_json
from maapetit.agent.fishing_web_broadcast import TaskPublisher

KINDS = ("fish", "shore", "insect")


def stamp():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


class NavigationBroadcast(TaskPublisher):
    def __init__(self, root: Path, trace):
        super().__init__(root, lambda message, **kwargs: trace(broadcast=message))
        self.state: dict[str, Any] | None = None

    def begin(self, ticket):
        self.finish()
        parts = (ticket or "").partition("+")[0].split(",")
        kinds = [k for k in KINDS if k in parts]
        if not kinds:
            return
        config = read_json(self._root / "config/fishing_web_broadcast.json")
        if not isinstance(config, dict) or config.get("navigation") is not True:
            return
        launcher = config.get("launcher")
        shell = shutil.which("powershell.exe")
        if not shell or not isinstance(launcher, str) or not Path(launcher).is_file():
            self._log("寻路播报启动器不可用")
            return
        try:
            self._prepare()
            self.state = dict(startedAt=stamp(), status="running", endedAt=None,
                              active=kinds[0] if len(parts)==1 else None, lastCatch=None,
                              results=[dict(kind=k, done=0, skipped=0) for k in kinds])
            if not self.flush() or not self._launch(shell, launcher):
                self._cleanup()
                self.state = None
        except OSError:
            self.state = None
            self._log("寻路播报初始化失败")

    def flush(self):
        try:
            if self.state and self._directory.is_dir():
                write_json(self._state_path, dict(ownerPid=os.getpid(), navigation=self.state,
                                                  endedAt=self.state["endedAt"]))
                return True
        except OSError:
            self._log("寻路播报写入失败")
        return False

    def select(self, kind):
        if self.state and kind in (*KINDS, "pickup") and self.state["active"] != kind:
            self.state["active"] = kind
            self.flush()

    def caught(self, kind, name, rarity=None, radiant=False):
        if self.state and kind in KINDS:
            self.state["lastCatch"] = dict(kind=kind, name=(name or "")[:64], at=stamp(),
                                           rarity=rarity if rarity in ("gold","purple","normal") else None,
                                           radiant=bool(radiant))

    def update_result(self, result):
        if not self.state:
            return
        mixed = result.get("mixed")
        rows = mixed["results"] if mixed else [result | {"kind": result.get("net", {}).get("kind")}]
        for row in rows:
            for item in self.state["results"]:
                if row["kind"] == item["kind"]:
                    item.update(done=row["done"], skipped=row["skipped"])
        if result.get("ticket"):
            self.flush()
        else:
            reason = result.get("reason")
            self.finish("interrupted" if reason else "completed", reason)

    def finish(self, status="stopped", reason=None):
        if self.state:
            self.state.update(status=status, endedAt=stamp(), reason=reason)
            self.flush()
            self.state = None
