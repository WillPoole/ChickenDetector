from __future__ import annotations

from datetime import datetime

import pytest

from chickendetector.schema import HealthFinding, Observation, PracticeIssue


def make_obs(feed=80, water=80, eggs=0, health=(), practice=(), visible=True) -> Observation:
    return Observation(
        scene_visible=visible,
        chickens_visible=5,
        feed_level_pct=feed,
        water_level_pct=water,
        eggs_visible=eggs,
        health_findings=list(health),
        practice_issues=list(practice),
        summary="Hens scratching in the run.",
    )


def finding(sign="lethargy", severity="watch") -> HealthFinding:
    return HealthFinding(
        bird="Black hen by the feeder",
        sign=sign,
        details="Standing hunched with eyes closed.",
        possible_conditions=["general illness", "egg binding"],
        severity=severity,
        confidence=0.7,
        recommended_action="Pick her up and check her crop and vent.",
    )


def issue(name="wet bedding", severity="watch") -> PracticeIssue:
    return PracticeIssue(issue=name, why_it_matters="Ammonia and bacteria build up.",
                         fix="Replace the bedding.", severity=severity)


@pytest.fixture
def t0() -> datetime:
    return datetime(2026, 12, 18, 9, 0, 0)
