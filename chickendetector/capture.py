"""Video capture: reconnecting RTSP/USB/file reader with sampling and a motion gate."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterator, Optional

import cv2
import numpy as np

from .config import CameraConfig

log = logging.getLogger(__name__)


@dataclass
class Frame:
    timestamp: datetime
    image: np.ndarray  # BGR
    motion: float      # fraction of pixels changed since last analysed frame

    def jpeg(self, quality: int = 85) -> bytes:
        ok, buf = cv2.imencode(".jpg", self.image, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not ok:
            raise RuntimeError("JPEG encode failed")
        return buf.tobytes()


@dataclass
class CameraOffline:
    """Yielded while the stream cannot be read."""

    since: datetime


def resize(image: np.ndarray, max_width: int) -> np.ndarray:
    h, w = image.shape[:2]
    if w <= max_width:
        return image
    scale = max_width / w
    return cv2.resize(image, (max_width, int(h * scale)), interpolation=cv2.INTER_AREA)


class MotionGate:
    """Decides whether a frame is worth sending for analysis."""

    def __init__(self, threshold: float, sample_interval_s: float, idle_interval_s: float):
        self.threshold = threshold
        self.sample_interval = timedelta(seconds=sample_interval_s)
        self.idle_interval = timedelta(seconds=idle_interval_s)
        self._last_gray: Optional[np.ndarray] = None
        self._last_sent: Optional[datetime] = None

    @staticmethod
    def _gray(image: np.ndarray) -> np.ndarray:
        small = cv2.resize(image, (320, int(320 * image.shape[0] / image.shape[1])))
        return cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (5, 5), 0)

    def motion(self, image: np.ndarray) -> float:
        gray = self._gray(image)
        if self._last_gray is None or self._last_gray.shape != gray.shape:
            return 1.0
        diff = cv2.absdiff(gray, self._last_gray)
        return float(np.count_nonzero(diff > 25)) / diff.size

    def check(self, image: np.ndarray, now: datetime) -> Optional[float]:
        """Return the motion score if the frame should be analysed, else None."""
        if self._last_sent is not None and now - self._last_sent < self.sample_interval:
            return None
        m = self.motion(image)
        due_idle = self._last_sent is None or now - self._last_sent >= self.idle_interval
        if m >= self.threshold or due_idle:
            self._last_gray = self._gray(image)
            self._last_sent = now
            return m
        return None


def _open(url: str) -> cv2.VideoCapture:
    source: int | str = int(url) if url.isdigit() else url
    cap = cv2.VideoCapture(source)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap


def live_frames(cfg: CameraConfig) -> Iterator[Frame | CameraOffline]:
    """Yield analysable frames from a live source forever, reconnecting on failure."""
    gate = MotionGate(cfg.motion_threshold, cfg.sample_interval_s, cfg.idle_interval_s)
    offline_since: Optional[datetime] = None
    backoff = 2.0
    while True:
        cap = _open(cfg.url)
        if not cap.isOpened():
            offline_since = offline_since or datetime.now()
            log.warning("Camera not reachable, retrying in %.0fs", backoff)
            yield CameraOffline(offline_since)
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)
            continue
        log.info("Camera connected")
        backoff = 2.0
        while True:
            ok, image = cap.read()
            now = datetime.now()
            if not ok or image is None:
                log.warning("Lost camera stream")
                offline_since = now
                yield CameraOffline(offline_since)
                break
            offline_since = None
            m = gate.check(image, now)
            if m is not None:
                yield Frame(now, resize(image, cfg.max_width), m)
        cap.release()
        time.sleep(backoff)


def file_frames(path: str, cfg: CameraConfig, start: Optional[datetime] = None) -> Iterator[Frame]:
    """Yield analysable frames from a recorded video, using video time instead of wall time."""
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise FileNotFoundError(f"Cannot open video: {path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    start = start or datetime.now()
    gate = MotionGate(cfg.motion_threshold, cfg.sample_interval_s, cfg.idle_interval_s)
    index = 0
    try:
        while True:
            ok, image = cap.read()
            if not ok:
                break
            ts = start + timedelta(seconds=index / fps)
            index += 1
            m = gate.check(image, ts)
            if m is not None:
                yield Frame(ts, resize(image, cfg.max_width), m)
    finally:
        cap.release()
