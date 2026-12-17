"""Local rolling game capture for confirmed, high-quality catches."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from importlib import import_module
import logging
from pathlib import Path
import re
import subprocess
from threading import BoundedSemaphore, RLock
import time
from uuid import uuid4

import cv2
import numpy as np

from maapetit.agent.img_types import Frame

from maapetit.agent.diagnostics import diagnostic_image
from maapetit.agent.fish_rarity import lookup_species_rarity, resolve_fish_rarity
from maapetit.agent.fishing_telegram import queue_telegram_replay
from maapetit.paths import app_root

_FPS = 30
_FALLBACK_FPS = 16
_SECONDS = 120
_SIZE = (960, 540)
_LOG = logging.getLogger(__name__)
_WRITER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fishing-replay")
_SLOTS = BoundedSemaphore(2)


def replay_caption(name, observed_rarity, radiant, mode, caught_at, duration):
    tier = lookup_species_rarity(name) or resolve_fish_rarity(name, observed_rarity)
    tier_text = {"gold": "金色", "purple": "紫色", "normal": "普通"}.get(tier, "未识别")
    if radiant:
        tier_text = "焕彩" if tier is None else f"焕彩 · {tier_text}"
    return (
        f"MaaPetit · {mode}\n鱼获：{name or '未识别鱼名'}\n品质：{tier_text}\n"
        f"捕获：{caught_at:%Y-%m-%d %H:%M:%S %z}\n录像：{duration:.1f} 秒"
    )


def encode_replay_mp4(source: Path, destination: Path) -> None:
    get_ffmpeg_exe = import_module("imageio_ffmpeg").get_ffmpeg_exe

    subprocess.run(
        [get_ffmpeg_exe(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
         "-i", str(source), "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "24",
         "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(destination)],
        check=True, capture_output=True, timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _write_clip(path: Path, frames: tuple[tuple[float, bytes], ...], caption: str, *, send_telegram=True) -> None:
    temporary = path.with_name(f"{uuid4().hex}.partial.avi")
    encoded = temporary.with_suffix(".mp4")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        writer = cv2.VideoWriter(str(temporary), cv2.VideoWriter.fourcc(*"MJPG"), _FPS, _SIZE)
        try:
            if not writer.isOpened():
                raise OSError("Cannot open fishing replay video writer")
            origin = frames[0][0]
            previous = None
            index = 0
            for stamp, jpeg in frames:
                frame = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
                if frame is None:
                    raise OSError("Cannot decode fishing replay frame")
                target = round((stamp - origin) * _FPS)
                while previous is not None and index < target:
                    writer.write(previous)
                    index += 1
                previous = frame
            if previous is not None:
                writer.write(previous)
        finally:
            writer.release()
        try:
            encode_replay_mp4(temporary, encoded)
        except (ImportError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
            fallback = path.with_suffix(".avi")
            temporary.replace(fallback)
            _LOG.warning("MP4 encoding failed (%s); AVI kept locally: %s", type(exc).__name__, fallback)
            return
        encoded.replace(path)
    except (OSError, cv2.error):
        _LOG.exception("Could not save fishing replay: %s", path)
        return
    finally:
        encoded.unlink(missing_ok=True)
        temporary.unlink(missing_ok=True)
    if send_telegram:
        queue_telegram_replay(path, caption)


class FishingReplay:
    def __init__(self, output_dir: Path | None = None, *, send_telegram=True):
        self.output_dir = output_dir if output_dir is not None else app_root() / "replays" / "fishing"
        self.frames: deque[tuple[float, bytes]] = deque(maxlen=_FPS * _SECONDS + 1)
        self.next_sample = 0.0
        self.active = False
        self._lock = RLock()
        self._native = None
        self._native_attempted = False
        self._last_write = None
        self._send_telegram = send_telegram

    def start(self, frame: Frame, hwnd: int | None = None) -> None:
        with self._lock:
            self.frames.clear()
            self.next_sample = 0.0
            self.active = True
            self.capture(frame, independent=True)
        if hwnd and not self._native_attempted:
            self._native_attempted = True
            try:
                WindowsCapture = import_module("windows_capture").WindowsCapture

                capture = WindowsCapture(window_hwnd=hwnd, cursor_capture=False, draw_border=False)

                def on_frame_arrived(frame, _control):
                    self.capture(frame.frame_buffer[:, :, :3], independent=True)

                def on_closed():
                    pass

                capture.event(on_frame_arrived)
                capture.event(on_closed)
                self._native = capture.start_free_threaded()
            except (ImportError, OSError, RuntimeError, TypeError) as exc:
                _LOG.info("Independent fishing capture unavailable (%s)", type(exc).__name__)

    def close(self) -> None:
        with self._lock:
            self.active = False
            self.frames.clear()
        if self._native is not None:
            try:
                self._native.stop()
            except (OSError, RuntimeError):
                _LOG.warning("Could not stop independent fishing capture", exc_info=True)
            finally:
                self._native = None

    def capture(self, frame: Frame, *, independent: bool = False) -> None:
        if not self.active:
            return
        if not independent and self._native is not None and not self._native.is_finished():
            return
        with self._lock:
            self._capture_sample(frame, _FPS if independent else _FALLBACK_FPS)

    def _capture_sample(self, frame: Frame, fps: int) -> None:
        now = time.monotonic()
        if not self.active or now < self.next_sample:
            return
        interval = 1 / fps
        self.next_sample = max(now, self.next_sample + interval) if self.next_sample else now + interval
        try:
            height, width = frame.shape[:2]
            scale = min(_SIZE[0] / width, _SIZE[1] / height)
            size = (max(1, round(width * scale)), max(1, round(height * scale)))
            resized = cv2.resize(frame, size, interpolation=cv2.INTER_AREA)
            resized, _ = diagnostic_image(resized, full_frame=True)
            left, top = (_SIZE[0] - size[0]) // 2, (_SIZE[1] - size[1]) // 2
            canvas = np.zeros((_SIZE[1], _SIZE[0], 3), dtype=np.uint8)
            canvas[top:top + size[1], left:left + size[0]] = resized
            ok, jpeg = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ok:
                self.frames.append((now, jpeg.tobytes()))
        except cv2.error:
            _LOG.exception("Could not buffer fishing replay frame")

    def finish_catch(self, name: str | None, rarity: str | None, radiant: bool, mode: str = "自动钓鱼") -> Path | None:
        tier = resolve_fish_rarity(name, rarity)
        cutoff = time.monotonic() - _SECONDS
        with self._lock:
            frames = tuple(item for item in self.frames if item[0] >= cutoff)
            self.frames.clear()
            self.active = False
        if (tier not in ("gold", "purple") and not radiant) or not frames:
            return None
        label = re.sub(r"[^\w-]", "_", name or "unknown")[:48]
        quality = "radiant" if radiant else tier
        caught_at = datetime.now().astimezone()
        duration = frames[-1][0] - frames[0][0] + 1 / _FPS
        caption = replay_caption(name, rarity, radiant, mode, caught_at, duration)
        path = self.output_dir / f"{caught_at:%Y%m%d-%H%M%S-%f}_{quality}_{label}_{uuid4().hex[:8]}.mp4"
        # Keep every confirmed catch. Backpressure applies only if both export slots are busy.
        _SLOTS.acquire()
        try:
            future = _WRITER.submit(_write_clip, path, frames, caption, send_telegram=self._send_telegram)
        except RuntimeError:
            _SLOTS.release()
            _LOG.exception("Could not queue fishing replay: %s", path)
            return None
        future.add_done_callback(lambda _: _SLOTS.release())
        self._last_write = future
        return path

    def after_writes(self, callback) -> None:
        # The single writer runs clips in submission order.
        if self._last_write is None:
            callback()
        else:
            self._last_write.add_done_callback(lambda _: callback())


def start_catch_replay(runtime, frame: Frame) -> None:
    replay = getattr(runtime, "fishing_replay", None)
    if replay is not None:
        info = getattr(getattr(runtime, "controller", None), "info", None)
        hwnd = info.get("hwnd") if isinstance(info, dict) else None
        replay.start(frame, hwnd if type(hwnd) is int and hwnd > 0 else None)


def close_catch_replay(runtime) -> None:
    replay = getattr(runtime, "fishing_replay", None)
    if replay is not None:
        replay.close()


def save_catch_replay(runtime, name: str | None, rarity: str | None, radiant: bool, mode: str) -> None:
    replay = getattr(runtime, "fishing_replay", None)
    if replay is not None:
        path = replay.finish_catch(name, rarity, radiant, mode)
        if path is not None:
            runtime.log(f"高级鱼录像已加入保存队列：{path.name}")
