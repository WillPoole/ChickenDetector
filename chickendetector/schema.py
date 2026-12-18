"""Structured observation returned by Claude for each analysed frame."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

Severity = Literal["info", "watch", "urgent"]

HealthSign = Literal[
    "lethargy",
    "hunched_or_fluffed",
    "isolated_from_flock",
    "limping_or_lameness",
    "eye_or_nasal_discharge",
    "swollen_face_or_eye",
    "pale_or_discoloured_comb",
    "abnormal_droppings",
    "feather_loss",
    "wound_or_blood",
    "pecking_injury",
    "open_mouth_breathing_or_gasping",
    "tail_down_or_penguin_stance",
    "not_eating_or_drinking",
    "lying_down_unusually",
    "dead_bird",
    "other",
]


class HealthFinding(BaseModel):
    bird: str = Field(description="Which bird: colour/breed and where it is in the frame.")
    sign: HealthSign
    details: str = Field(description="What exactly is visible that supports this sign.")
    possible_conditions: list[str] = Field(
        description="Conditions this sign can indicate, most likely first. Hedge appropriately."
    )
    severity: Severity
    confidence: float = Field(description="0.0-1.0 confidence that the sign is really present.")
    recommended_action: str


class PracticeIssue(BaseModel):
    issue: str = Field(description="Short name, e.g. 'empty waterer', 'wet bedding', 'eggs not collected'.")
    why_it_matters: str
    fix: str
    severity: Severity


class Observation(BaseModel):
    scene_visible: bool = Field(description="False if the frame is dark, blurred or blocked.")
    chickens_visible: int
    feed_level_pct: Optional[int] = Field(
        description="Estimated feeder fill 0-100, or null if no feeder is visible."
    )
    water_level_pct: Optional[int] = Field(
        description="Estimated waterer fill 0-100, or null if no waterer is visible."
    )
    eggs_visible: int = Field(description="Eggs visible anywhere in the frame (nest boxes, floor).")
    health_findings: list[HealthFinding]
    practice_issues: list[PracticeIssue]
    summary: str = Field(description="One or two sentences describing the scene.")

    def worst_severity(self) -> Severity | None:
        order = {"info": 0, "watch": 1, "urgent": 2}
        sevs = [f.severity for f in self.health_findings] + [p.severity for p in self.practice_issues]
        return max(sevs, key=order.__getitem__) if sevs else None

    def urgent_health(self) -> list[HealthFinding]:
        return [f for f in self.health_findings if f.severity == "urgent"]
