"""Turn observations into alerts: thresholds, persistence checks and de-duplication."""

from __future__ import annotations

import re
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Optional

from .config import AlertConfig
from .schema import Observation, Severity


@dataclass
class Alert:
    key: str            # stable identity used for cooldown de-duplication
    severity: Severity
    title: str
    body: str
    timestamp: datetime
    frame_path: Optional[str] = None


def _norm(text: str) -> str:
    """Normalise free-text issue names so 'Waterer empty' == 'empty waterer'."""
    words = re.findall(r"[a-z]+", text.lower())
    return " ".join(sorted(set(words)))


class RulesEngine:
    def __init__(self, cfg: AlertConfig):
        self.cfg = cfg
        self._last_sent: dict[str, datetime] = {}
        self._watch_seen: dict[str, deque[datetime]] = defaultdict(deque)
        self._practice_streak: dict[str, int] = defaultdict(int)
        self._eggs_seen: dict[date, bool] = {}
        self._checks: dict[date, int] = defaultdict(int)

    # ---- helpers ------------------------------------------------------
    def _cooled(self, key: str, now: datetime) -> bool:
        last = self._last_sent.get(key)
        return last is None or now - last >= timedelta(minutes=self.cfg.cooldown_minutes)

    def _emit(self, out: list[Alert], alert: Alert) -> None:
        if self._cooled(alert.key, alert.timestamp):
            self._last_sent[alert.key] = alert.timestamp
            out.append(alert)

    # ---- per-observation rules ---------------------------------------
    def evaluate(self, obs: Observation, ts: datetime, frame_path: str | None = None) -> list[Alert]:
        out: list[Alert] = []
        if not obs.scene_visible:
            return out
        day = ts.date()
        self._checks[day] += 1
        if obs.eggs_visible > 0:
            self._eggs_seen[day] = True

        self._levels(obs, ts, frame_path, out)
        self._health(obs, ts, frame_path, out)
        self._practice(obs, ts, frame_path, out)
        return out

    def _levels(self, obs: Observation, ts: datetime, fp: str | None, out: list[Alert]) -> None:
        for name, value, limit in (
            ("feed", obs.feed_level_pct, self.cfg.feed_low_pct),
            ("water", obs.water_level_pct, self.cfg.water_low_pct),
        ):
            if value is None or value >= limit:
                continue
            empty = value <= 5
            self._emit(out, Alert(
                key=f"level:{name}:{'empty' if empty else 'low'}",
                severity="urgent" if empty else "watch",
                title=f"{name.capitalize()} {'empty' if empty else 'low'} ({value}%)",
                body=f"The {name}er looks about {value}% full. Please top it up."
                     + (" Birds without water can suffer within hours." if name == "water" and empty else ""),
                timestamp=ts, frame_path=fp,
            ))

    def _health(self, obs: Observation, ts: datetime, fp: str | None, out: list[Alert]) -> None:
        window = timedelta(minutes=self.cfg.watch_window_minutes)
        for f in obs.health_findings:
            key = f"health:{f.sign}"
            conditions = ", ".join(f.possible_conditions[:3]) or "unclear"
            body = (f"{f.bird}: {f.details} Possible causes: {conditions}. "
                    f"Suggested: {f.recommended_action} (confidence {f.confidence:.0%})")
            title = f"{f.sign.replace('_', ' ').capitalize()} spotted"
            if f.severity == "urgent":
                self._emit(out, Alert(key, "urgent", title, body, ts, fp))
            elif f.severity == "watch":
                seen = self._watch_seen[key]
                seen.append(ts)
                while seen and ts - seen[0] > window:
                    seen.popleft()
                if len(seen) >= self.cfg.watch_repeat_count:
                    self._emit(out, Alert(key, "watch", title + " (repeatedly)", body, ts, fp))

    def _practice(self, obs: Observation, ts: datetime, fp: str | None, out: list[Alert]) -> None:
        current = {}
        for p in obs.practice_issues:
            if p.severity == "info":
                continue
            current[_norm(p.issue)] = p
        for k in list(self._practice_streak):
            if k not in current:
                del self._practice_streak[k]
        for k, p in current.items():
            self._practice_streak[k] += 1
            if p.severity == "urgent" or self._practice_streak[k] >= self.cfg.practice_repeat_count:
                self._emit(out, Alert(
                    key=f"practice:{k}",
                    severity=p.severity,
                    title=f"Poor practice: {p.issue}",
                    body=f"{p.why_it_matters} Fix: {p.fix}",
                    timestamp=ts, frame_path=fp,
                ))

    # ---- time-based rules --------------------------------------------
    def tick(self, now: datetime) -> list[Alert]:
        """Rules that depend on the clock rather than on a single frame."""
        out: list[Alert] = []
        day = now.date()
        if (now.time() >= self.cfg.no_eggs_by_time
                and self._checks[day] > 0
                and not self._eggs_seen.get(day)):
            self._emit(out, Alert(
                key=f"eggs:none:{day.isoformat()}",
                severity="watch",
                title="No eggs seen today",
                body=f"No eggs have been seen on camera by {self.cfg.no_eggs_by}. "
                     "If none were collected either, check for egg eating, hidden nests, "
                     "stress, moult, short daylight or a health issue.",
                timestamp=now,
            ))
        return out

    def camera_offline(self, since: datetime, now: datetime, offline_after_s: float) -> list[Alert]:
        out: list[Alert] = []
        if now - since >= timedelta(seconds=offline_after_s):
            mins = int((now - since).total_seconds() // 60)
            self._emit(out, Alert(
                key="camera:offline",
                severity="urgent",
                title="Coop camera offline",
                body=f"No picture from the coop camera for {mins} min. "
                     "Monitoring is paused until it reconnects.",
                timestamp=now,
            ))
        return out


def channels_for(alert: Alert, cfg: AlertConfig) -> tuple[bool, bool]:
    """Return (send_sms, send_email). Non-urgent texts are held back during quiet hours."""
    sms = alert.severity in cfg.sms_on
    if sms and alert.severity != "urgent" and cfg.in_quiet_hours(alert.timestamp.time()):
        sms = False
    email = alert.severity in cfg.email_on
    return sms, email
