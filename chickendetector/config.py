"""Configuration: YAML file for settings, environment (.env) for secrets."""

from __future__ import annotations

import os
from datetime import time
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

Severity = Literal["info", "watch", "urgent"]


class CameraConfig(BaseModel):
    url: str = "0"
    sample_interval_s: float = 60
    idle_interval_s: float = 600
    motion_threshold: float = 0.02
    max_width: int = 1280
    offline_after_s: float = 300


class FlockConfig(BaseModel):
    size: int = 6
    notes: str = ""


class AnalysisConfig(BaseModel):
    model: str = "claude-opus-5-5"
    routine_effort: str = "low"
    confirm_effort: str = "high"
    confirm_frames: int = 3


class AlertConfig(BaseModel):
    feed_low_pct: int = 20
    water_low_pct: int = 20
    cooldown_minutes: int = 120
    watch_repeat_count: int = 3
    watch_window_minutes: int = 30
    practice_repeat_count: int = 2
    no_eggs_by: str = "17:00"
    quiet_hours: list[str] = Field(default_factory=lambda: ["22:00", "06:00"])
    sms_on: list[Severity] = Field(default_factory=lambda: ["urgent", "watch"])
    email_on: list[Severity] = Field(default_factory=lambda: ["urgent", "watch"])

    @staticmethod
    def _t(s: str) -> time:
        h, m = s.split(":")
        return time(int(h), int(m))

    @property
    def no_eggs_by_time(self) -> time:
        return self._t(self.no_eggs_by)

    def in_quiet_hours(self, t: time) -> bool:
        if len(self.quiet_hours) != 2:
            return False
        start, end = self._t(self.quiet_hours[0]), self._t(self.quiet_hours[1])
        if start <= end:
            return start <= t < end
        return t >= start or t < end  # window crosses midnight


class StorageConfig(BaseModel):
    data_dir: Path = Path("data")
    notes_dir: Path = Path("notes")


class DashboardConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8080
    public_url: str = ""


class Config(BaseModel):
    camera: CameraConfig = Field(default_factory=CameraConfig)
    flock: FlockConfig = Field(default_factory=FlockConfig)
    analysis: AnalysisConfig = Field(default_factory=AnalysisConfig)
    alerts: AlertConfig = Field(default_factory=AlertConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    dashboard: DashboardConfig = Field(default_factory=DashboardConfig)


def load_config(path: str | Path | None = "config.yaml") -> Config:
    """Load config.yaml (if present) and .env (if present)."""
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:  # pragma: no cover
        pass
    if path and Path(path).exists():
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return Config.model_validate(data)
    return Config()


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()
