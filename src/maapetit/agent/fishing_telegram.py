"""Optional Bot API delivery after a fishing replay is saved."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPSConnection, HTTPException
from datetime import datetime
from io import BytesIO
import json
import logging
from pathlib import Path
import re
from threading import BoundedSemaphore
from uuid import uuid4

import cv2
import numpy as np

from maapetit.agent.img_types import Frame

from maapetit.agent.diagnostics import diagnostic_image
from maapetit.paths import app_root

_LOG = logging.getLogger(__name__)
_UPLOADS = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fishing-telegram")
_SLOTS = BoundedSemaphore(8)


def _multipart_body(file, prefix, suffix):
    yield prefix
    yield from iter(lambda: file.read(256 * 1024), b"")
    yield suffix


def _send(
    media: Path | bytes, token: str, chat_id: str, thread_id: str = "", caption: str = "",
) -> None:
    is_photo = isinstance(media, bytes)
    filename = "fishing-event.jpg" if is_photo else media.name
    method, field, mime = (
        ("sendPhoto", "photo", "image/jpeg") if is_photo else ("sendVideo", "video", "video/mp4")
    )
    boundary = uuid4().hex
    topic_field = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="message_thread_id"\r\n\r\n{thread_id}\r\n'
        if thread_id else ""
    )
    streaming_field = (
        "" if is_photo else f'--{boundary}\r\nContent-Disposition: form-data; name="supports_streaming"\r\n\r\ntrue\r\n'
    )
    prefix = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat_id}\r\n'
        f'{topic_field}'
        f'{streaming_field}'
        f'--{boundary}\r\nContent-Disposition: form-data; name="caption"\r\n\r\n{caption[:1024]}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
        f'Content-Type: {mime}\r\n\r\n'
    ).encode("utf-8")
    suffix = f"\r\n--{boundary}--\r\n".encode("ascii")
    connection = HTTPSConnection("api.telegram.org", timeout=30)
    try:
        size = len(media) if is_photo else media.stat().st_size
        if size > 50_000_000:
            _LOG.warning("Telegram replay exceeds 50 MB; kept locally: %s", filename)
            return
        with (BytesIO(media) if is_photo else media.open("rb")) as file:
            connection.request("POST", f"/bot{token}/{method}", headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Content-Length": str(len(prefix) + size + len(suffix)),
            }, body=_multipart_body(file, prefix, suffix))
            response = connection.getresponse()
            payload = json.loads(response.read(65536))
            if response.status != 200 or not isinstance(payload, dict) or payload.get("ok") is not True:
                _LOG.warning("Telegram rejected %s (HTTP %s)", filename, response.status)
                return
        message = payload.get("result", {})
        if not message.get(field) or message.get("caption") != caption[:1024]:
            _LOG.warning("Telegram did not echo the expected %s or caption: %s", field, filename)
            return
        _LOG.info("Telegram accepted %s with caption: %s (message %s)", field, filename, message.get("message_id"))
    except (OSError, HTTPException, ValueError) as exc:
        _LOG.warning("Telegram delivery failed (%s): %s", type(exc).__name__, filename)
    finally:
        connection.close()


def queue_telegram_replay(path: Path, caption: str = "") -> None:
    _queue(path, caption)


def queue_fishing_event(runtime, frame, message: str) -> None:
    if getattr(runtime, "telegram_fishing_events", False) is not True or not isinstance(frame, np.ndarray):
        return
    _queue(frame, f"MaaPetit · 海岸巡逻\n{message}\n时间：{datetime.now().astimezone():%Y-%m-%d %H:%M:%S %z}")


def _send_event(frame: Frame, token: str, chat_id: str, thread_id: str, caption: str) -> None:
    try:
        height, width = frame.shape[:2]
        scale = min(1.0, 960 / max(width, height))
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        resized = cv2.resize(frame, size, interpolation=cv2.INTER_AREA)
        resized, _ = diagnostic_image(resized, full_frame=True)
        ok, jpeg = cv2.imencode(".jpg", resized, [cv2.IMWRITE_JPEG_QUALITY, 82])
        if ok:
            _send(jpeg.tobytes(), token, chat_id, thread_id, caption)
    except cv2.error:
        _LOG.warning("Could not encode fishing event screenshot")


def _queue(media: Path | Frame, caption: str) -> None:
    config = app_root() / "config" / "fishing_replay_telegram.json"
    try:
        settings = json.loads(config.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return
    except (ValueError, OSError):
        _LOG.warning("Could not read Telegram replay configuration")
        return
    if not isinstance(settings, dict) or settings.get("enabled") is not True:
        return
    token = str(settings.get("bot_token", "")).strip()
    chat_id = str(settings.get("chat_id", "")).strip()
    thread_id = str(settings.get("message_thread_id", "")).strip()
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token) or not re.fullmatch(r"[1-9][0-9]*", chat_id):
        _LOG.warning("Telegram replay requires a valid bot token and a positive private chat ID")
        return
    if thread_id and not re.fullmatch(r"[1-9][0-9]*", thread_id):
        _LOG.warning("Telegram replay topic ID must be a positive integer")
        return
    if not _SLOTS.acquire(blocking=False):
        _LOG.warning("Telegram fishing upload queue full")
        return
    try:
        if isinstance(media, Path):
            future = _UPLOADS.submit(_send, media, token, chat_id, thread_id, caption)
        else:
            future = _UPLOADS.submit(_send_event, media.copy(), token, chat_id, thread_id, caption)
    except RuntimeError:
        _SLOTS.release()
        _LOG.warning("Telegram fishing uploader unavailable")
        return
    future.add_done_callback(lambda _future: _SLOTS.release())
