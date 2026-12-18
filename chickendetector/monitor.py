"""The main loop: frames -> analysis -> storage -> rules -> notifications."""

from __future__ import annotations

import logging
import shutil
from collections import deque
from datetime import date, datetime, timedelta
from typing import Iterable, Optional

from .analyzer import Analyzer
from .capture import CameraOffline, Frame
from .config import Config
from .notify import Notifier
from .rules import Alert, RulesEngine, channels_for
from .schema import Observation
from .store import Store

log = logging.getLogger(__name__)


class Monitor:
    def __init__(self, cfg: Config, store: Store, analyzer: Analyzer, notifier: Notifier,
                 keep_frames_days: int = 14):
        self.cfg = cfg
        self.store = store
        self.analyzer = analyzer
        self.notifier = notifier
        self.rules = RulesEngine(cfg.alerts)
        self.recent: deque[Frame] = deque(maxlen=max(cfg.analysis.confirm_frames, 1))
        self.keep_frames_days = keep_frames_days
        self._day: Optional[date] = None
        self._was_offline = False

    # ---- alerts -------------------------------------------------------
    def _send(self, alerts: Iterable[Alert]) -> None:
        for a in alerts:
            want_sms, want_email = channels_for(a, self.cfg.alerts)
            sent_sms, sent_email = self.notifier.dispatch(a, want_sms, want_email)
            self.store.add_alert(a.timestamp, a.key, a.severity, a.title, a.body,
                                 a.frame_path, sent_sms, sent_email)

    # ---- day rollover -------------------------------------------------
    def _roll_day(self, now: datetime) -> None:
        today = now.date()
        if self._day is None:
            self._day = today
            return
        if today == self._day:
            return
        self.end_of_day(self._day)
        self._day = today

    def end_of_day(self, day: date) -> None:
        path = self.store.write_daily_note(day)
        log.info("Wrote daily note %s", path)
        if self.notifier.email:
            self.notifier.email.send_text(f"Coop daily notes for {day:%a %d %b}",
                                          path.read_text(encoding="utf-8"))
        self._prune_frames(day)

    def _prune_frames(self, today: date) -> None:
        cutoff = today - timedelta(days=self.keep_frames_days)
        for d in self.store.frames_dir.iterdir():
            try:
                if d.is_dir() and date.fromisoformat(d.name) < cutoff:
                    shutil.rmtree(d)
            except ValueError:
                continue

    # ---- processing ---------------------------------------------------
    def process(self, frame: Frame) -> Optional[Observation]:
        self._roll_day(frame.timestamp)
        self.recent.append(frame)
        frame_path = self.store.save_frame(frame.timestamp, frame.jpeg())

        obs = self.analyzer.analyze(frame)
        if obs is None:
            return None
        if obs.urgent_health() and self.cfg.analysis.confirm_frames > 0:
            log.info("Urgent finding, re-checking with %d frames", len(self.recent))
            confirmed = self.analyzer.confirm(list(self.recent))
            if confirmed is not None:
                obs = confirmed

        self.store.add_observation(frame.timestamp, obs, frame_path)
        log.info("%s | feed=%s water=%s eggs=%d birds=%d | %s",
                 frame.timestamp.strftime("%H:%M:%S"), obs.feed_level_pct, obs.water_level_pct,
                 obs.eggs_visible, obs.chickens_visible, obs.summary)

        alerts = self.rules.evaluate(obs, frame.timestamp, frame_path)
        alerts += self.rules.tick(frame.timestamp)
        self._send(alerts)
        return obs

    def offline(self, event: CameraOffline) -> None:
        now = datetime.now()
        self._roll_day(now)
        self._was_offline = True
        self._send(self.rules.camera_offline(event.since, now, self.cfg.camera.offline_after_s))

    def run(self, source: Iterable[Frame | CameraOffline]) -> None:
        for item in source:
            if isinstance(item, CameraOffline):
                self.offline(item)
                continue
            if self._was_offline:
                log.info("Camera back online")
                self._was_offline = False
            try:
                self.process(item)
            except Exception:  # keep monitoring even if one frame fails
                log.exception("Failed to process frame at %s", item.timestamp)
