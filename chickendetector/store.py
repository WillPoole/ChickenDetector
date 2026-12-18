"""SQLite storage for observations and alerts, plus daily Markdown notes."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from .schema import Observation

SCHEMA = """
CREATE TABLE IF NOT EXISTS observations (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    frame_path TEXT,
    feed_pct INTEGER,
    water_pct INTEGER,
    eggs INTEGER,
    chickens INTEGER,
    worst TEXT,
    summary TEXT,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS obs_ts ON observations(ts);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    key TEXT NOT NULL,
    severity TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    frame_path TEXT,
    sent_sms INTEGER DEFAULT 0,
    sent_email INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS alerts_ts ON alerts(ts);
CREATE TABLE IF NOT EXISTS egg_collections (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    count INTEGER NOT NULL
);
"""


@dataclass
class DaySummary:
    day: date
    checks: int
    peak_eggs_seen: int
    eggs_collected: int
    feed_min: Optional[int]
    feed_avg: Optional[float]
    water_min: Optional[int]
    water_avg: Optional[float]
    health: list[tuple[str, int]]     # (description, times seen)
    practice: list[tuple[str, int]]
    alerts: list[dict[str, Any]]

    @property
    def egg_estimate(self) -> int:
        return max(self.peak_eggs_seen, self.eggs_collected)


class Store:
    def __init__(self, data_dir: Path, notes_dir: Path):
        self.data_dir = Path(data_dir)
        self.notes_dir = Path(notes_dir)
        self.frames_dir = self.data_dir / "frames"
        for d in (self.data_dir, self.notes_dir, self.frames_dir):
            d.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.db = sqlite3.connect(self.data_dir / "coop.db", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # ---- writes -------------------------------------------------------
    def save_frame(self, ts: datetime, jpeg: bytes) -> str:
        day_dir = self.frames_dir / ts.strftime("%Y-%m-%d")
        day_dir.mkdir(exist_ok=True)
        path = day_dir / f"{ts:%H%M%S}.jpg"
        path.write_bytes(jpeg)
        return str(path)

    def add_observation(self, ts: datetime, obs: Observation, frame_path: str | None) -> int:
        with self._lock:
            cur = self.db.execute(
                "INSERT INTO observations (ts, frame_path, feed_pct, water_pct, eggs, chickens, worst, summary, data)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    ts.isoformat(timespec="seconds"),
                    frame_path,
                    obs.feed_level_pct,
                    obs.water_level_pct,
                    obs.eggs_visible,
                    obs.chickens_visible,
                    obs.worst_severity(),
                    obs.summary,
                    obs.model_dump_json(),
                ),
            )
            self.db.commit()
            return int(cur.lastrowid)

    def add_alert(self, ts: datetime, key: str, severity: str, title: str, body: str,
                  frame_path: str | None, sent_sms: bool, sent_email: bool) -> None:
        with self._lock:
            self.db.execute(
                "INSERT INTO alerts (ts, key, severity, title, body, frame_path, sent_sms, sent_email)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (ts.isoformat(timespec="seconds"), key, severity, title, body, frame_path,
                 int(sent_sms), int(sent_email)),
            )
            self.db.commit()

    def add_egg_collection(self, ts: datetime, count: int) -> None:
        with self._lock:
            self.db.execute("INSERT INTO egg_collections (ts, count) VALUES (?,?)",
                            (ts.isoformat(timespec="seconds"), count))
            self.db.commit()

    # ---- reads --------------------------------------------------------
    def _day_rows(self, table: str, day: date) -> list[sqlite3.Row]:
        with self._lock:
            return self.db.execute(
                f"SELECT * FROM {table} WHERE ts >= ? AND ts < ? ORDER BY ts",
                (day.isoformat(), (day + timedelta(days=1)).isoformat()),
            ).fetchall()

    def latest_observation(self) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self.db.execute("SELECT * FROM observations ORDER BY ts DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def recent_alerts(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.db.execute("SELECT * FROM alerts ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def history(self, hours: int = 48) -> list[dict[str, Any]]:
        cutoff = (datetime.now() - timedelta(hours=hours)).isoformat(timespec="seconds")
        with self._lock:
            rows = self.db.execute(
                "SELECT ts, feed_pct, water_pct, eggs FROM observations WHERE ts >= ? ORDER BY ts",
                (cutoff,),
            ).fetchall()
        return [dict(r) for r in rows]

    def day_summary(self, day: date) -> DaySummary:
        obs_rows = self._day_rows("observations", day)
        feeds = [r["feed_pct"] for r in obs_rows if r["feed_pct"] is not None]
        waters = [r["water_pct"] for r in obs_rows if r["water_pct"] is not None]
        health: Counter[str] = Counter()
        practice: Counter[str] = Counter()
        for r in obs_rows:
            o = Observation.model_validate_json(r["data"])
            for f in o.health_findings:
                health[f"[{f.severity}] {f.sign.replace('_', ' ')}: {f.bird}"] += 1
            for p in o.practice_issues:
                practice[f"[{p.severity}] {p.issue}"] += 1
        collected = sum(r["count"] for r in self._day_rows("egg_collections", day))
        return DaySummary(
            day=day,
            checks=len(obs_rows),
            peak_eggs_seen=max((r["eggs"] or 0 for r in obs_rows), default=0),
            eggs_collected=collected,
            feed_min=min(feeds) if feeds else None,
            feed_avg=round(sum(feeds) / len(feeds), 1) if feeds else None,
            water_min=min(waters) if waters else None,
            water_avg=round(sum(waters) / len(waters), 1) if waters else None,
            health=health.most_common(),
            practice=practice.most_common(),
            alerts=[dict(r) for r in self._day_rows("alerts", day)],
        )

    # ---- notes --------------------------------------------------------
    def write_daily_note(self, day: date) -> Path:
        s = self.day_summary(day)
        pct = lambda v: "n/a" if v is None else f"{v}%"  # noqa: E731
        lines = [
            f"# Coop notes: {day:%A %d %B %Y}",
            "",
            f"- Checks analysed: {s.checks}",
            f"- Eggs: about {s.egg_estimate} (peak seen on camera {s.peak_eggs_seen}, "
            f"logged as collected {s.eggs_collected})",
            f"- Feed: lowest {pct(s.feed_min)}, average {pct(s.feed_avg)}",
            f"- Water: lowest {pct(s.water_min)}, average {pct(s.water_avg)}",
            "",
            "## Health observations",
        ]
        lines += [f"- {d} (seen {n}x)" for d, n in s.health] or ["- Nothing of note"]
        lines += ["", "## Practice issues"]
        lines += [f"- {d} (seen {n}x)" for d, n in s.practice] or ["- None spotted"]
        lines += ["", "## Alerts sent"]
        lines += [f"- {a['ts'][11:16]} [{a['severity']}] {a['title']}" for a in s.alerts] or ["- None"]
        lines += ["", "_AI-generated observations from camera images, not a veterinary diagnosis._", ""]
        path = self.notes_dir / f"{day.isoformat()}.md"
        path.write_text("\n".join(lines), encoding="utf-8")
        return path

    def close(self) -> None:
        self.db.close()


def obs_dict(row: dict[str, Any]) -> dict[str, Any]:
    return json.loads(row["data"])
