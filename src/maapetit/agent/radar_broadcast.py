"""Scope the configured radar publisher to a resident-assist task."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import mkdtemp
from threading import Thread

from maapetit.agent.file_io import read_json
from maapetit.paths import app_root
from maapetit.radar_client import available, home


def start_radar_broadcast(log) -> Path | None:
    if not available():
        log("独立雷达不可用，已跳过地图播报。")
        return None
    root = app_root()
    config = read_json(root / "config" / "fishing_web_broadcast.json")
    launcher = config.get("launcher") if isinstance(config, dict) else None
    shell = shutil.which("powershell.exe")
    if not isinstance(launcher, str) or not Path(launcher).is_file() or not shell:
        log("雷达播报未启动：找不到本地网页同步程序。")
        return None
    directory = None
    try:
        directory = Path(mkdtemp(prefix="maapetit-radar-"))
        stop_file = directory / "STOP"
        environment = {key: value for key, value in os.environ.items() if key.upper() != "PSMODULEPATH"}
        environment.update(
            PETITRADAR_HOME=str(home()),
            LIVESTATS_RADAR_STOP_FILE=str(stop_file),
            LIVESTATS_RADAR_OWNER=str(os.getpid()),
        )
        output = root / "logs" / "radar_broadcast.log"
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("ab") as stream:
            process = subprocess.Popen(
                [shell, "-NoProfile", "-NonInteractive", "-File", launcher, "-Radar"],
                cwd=Path(launcher).parent,
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
                env=environment,
            )
    except OSError:
        if directory is not None:
            shutil.rmtree(directory, ignore_errors=True)
        log("雷达播报未启动：无法启动网页同步程序。")
        return None

    def wait() -> None:
        process.wait()
        shutil.rmtree(directory, ignore_errors=True)

    Thread(target=wait, name="radar-broadcast", daemon=True).start()
    log("雷达播报已启动，正在等待实况地图数据。")
    return stop_file


def stop_radar_broadcast(stop_file: Path | None) -> None:
    if stop_file is not None:
        try:
            stop_file.touch()
        except OSError:
            pass
