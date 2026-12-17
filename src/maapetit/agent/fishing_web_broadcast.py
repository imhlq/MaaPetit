"""Connect a coastal fishing run to the locally configured web publisher."""
from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import mkdtemp
from threading import Thread

from maapetit.agent.file_io import read_json, write_json
from maapetit.agent.fishing_stats import stats_path
from maapetit.paths import app_root


class TaskPublisher:
    """Launch the configured publisher with a private control file per task."""

    def __init__(self, root: Path, log):
        self._root = root
        self._log = log
        self._directory: Path
        self._state_path: Path

    def _prepare(self):
        self._directory = Path(mkdtemp(prefix="maapetit-web-"))
        self._state_path = self._directory / "task.json"

    def _launch(self, shell: str, launcher: str) -> bool:
        root = self._root
        try:
            output = root / "logs" / "fishing_web_broadcast.log"
            output.parent.mkdir(parents=True, exist_ok=True)
            # WinPS must load its own modules even if MaaPetit inherited a PowerShell 7 environment.
            environment = {key: value for key, value in os.environ.items() if key.upper() != "PSMODULEPATH"}
            with output.open("ab") as stream:
                process = subprocess.Popen(
                    [shell, "-NoProfile", "-NonInteractive", "-File", launcher, "-Task", str(self._state_path)],
                    cwd=Path(launcher).parent,
                    stdin=subprocess.DEVNULL,
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    env=environment,
                )
        except OSError:
            self._cleanup()
            self._log("网页播报未启动：无法运行本地同步程序。")
            return False

        Thread(target=self._monitor, args=(process, output, self._directory), name="fishing-web-broadcast", daemon=True).start()
        self._log("已启动本轮网页播报。")
        return True

    def _monitor(self, process: subprocess.Popen[bytes], output: Path, directory: Path) -> None:
        code = process.wait()
        shutil.rmtree(directory, ignore_errors=True)
        if code:
            self._log(f"网页播报同步程序退出（{code}），日志：{output}", after_stop=True)

    def _cleanup(self) -> None:
        shutil.rmtree(self._directory, ignore_errors=True)


class FishingWebBroadcast(TaskPublisher):
    @classmethod
    def start(cls, tracker, log) -> FishingWebBroadcast | None:
        root = app_root()
        config = read_json(root / "config" / "fishing_web_broadcast.json")
        launcher = config.get("launcher") if isinstance(config, dict) else None
        shell = shutil.which("powershell.exe")
        if not isinstance(launcher, str) or not Path(launcher).is_file() or not shell:
            log("网页播报未启动：找不到本地同步程序。")
            return None

        try:
            broadcast = cls(root, tracker, log)
        except OSError:
            log("网页播报未启动：无法创建本轮的同步状态文件。")
            return None
        if not broadcast.update(tracker):
            broadcast._cleanup()
            return None
        return broadcast if broadcast._launch(shell, launcher) else None

    def __init__(self, root: Path, tracker, log):
        super().__init__(root, log)
        self._prepare()
        self._account_key = None
        self._session_id = tracker.session_id
        self._started_at = tracker.started_at

    def _write_state(self, account_key: str, status: str, ended_at: str | None = None) -> bool:
        if not self._directory.is_dir():
            return False
        try:
            write_json(self._state_path, {
                "ownerPid": os.getpid(),
                "ledger": str(stats_path(self._root, account_key)),
                "sessionId": self._session_id,
                "startedAt": self._started_at,
                "endedAt": ended_at,
                "status": status,
            })
        except OSError:
            self._log("网页播报状态写入失败。", after_stop=True)
            return False
        self._account_key = account_key
        return True

    def update(self, tracker) -> bool:
        return self._account_key == tracker.account_key or self._write_state(tracker.account_key, "running")

    def finish(self, tracker, status: str, replay) -> None:
        account_key = tracker.account_key
        ended_at = datetime.now().astimezone().isoformat()

        def report_finished() -> None:
            self._write_state(account_key, status, ended_at)

        if replay is None:
            report_finished()
        else:
            replay.after_writes(report_finished)
