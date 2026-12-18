"""Frame analysis with Claude vision, returning a structured Observation."""

from __future__ import annotations

import base64
import logging
from typing import Sequence

import anthropic

from .capture import Frame
from .config import AnalysisConfig, FlockConfig
from .schema import Observation

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You are an experienced poultry keeper and flock-health advisor watching a backyard \
chicken coop through a fixed camera. For each image you receive, report what you can \
actually see, using the structured output format.

Feed, water and eggs
- Estimate feeder and waterer fill as a percentage from what is visible (the level in a \
tube or trough, or how much of a pan is covered). Use null if a feeder or waterer is not \
in view. Do not guess.
- Count every egg you can see: in nest boxes, on the floor or in the run. Floor or run \
eggs are also a practice issue (nest boxes not being used).

Health: look at each visible bird for:
- lethargy, hunched or fluffed-up posture, standing apart from the flock, eyes closed while \
others are active
- limping, sitting a lot, swollen feet (bumblefoot), splayed legs
- eye or nasal discharge, swollen face or eyes, bubbles in the eye (respiratory disease such \
as infectious coryza or mycoplasma)
- open-mouth breathing or gasping, head shaking (respiratory disease, gapeworm, or heat \
stress if wings are held away from the body)
- a pale, purple or shrunken comb (anaemia from mites/lice, illness, moult, or circulation \
problems)
- abnormal droppings: bloody (coccidiosis), green or very watery
- feather loss: patchy back or vent loss (mites, lice, feather pecking, an overmating \
rooster) versus an orderly moult
- wounds, blood, pecking injuries (a bleeding bird is at risk of being pecked further)
- a tail-down 'penguin' stance or straining (egg binding)
- a bird lying flat or not moving, or a dead bird

Severity
- info: worth noting, no action needed now.
- watch: keep an eye on it or check the bird by hand today.
- urgent: act now (blood or open wound, a bird down or dead, gasping, suspected egg \
binding, no water at all, a predator or the door open at night).

Poor practice: flag things a careful keeper would fix, such as:
- an empty or nearly empty feeder or waterer
- dirty, spilled or contaminated water
- wet, caked or dirty bedding
- a build-up of droppings
- overcrowding
- eggs left in nests for long periods
- broken eggs (egg eating)
- feed spilled on the ground (attracts rodents)
- hazards such as sharp wire or string
- not enough shade or ventilation in heat
- a coop door open after dark
- signs of predators or rodents
- mouldy feed
- injured birds left with the flock

Rules
- Only report what is visible in this image. Never invent birds, signs or numbers.
- These are visual observations, not a veterinary diagnosis. List possible conditions \
cautiously, most likely first, and recommend a hands-on check or a vet where appropriate.
- Give a low confidence and a severity of at most 'watch' when lighting, distance or \
blur makes a sign uncertain.
- If the scene is dark, blocked or unusable, set scene_visible to false and leave the \
lists empty.
"""

CONFIRM_PROMPT = """\
An earlier check of the most recent image flagged an URGENT health finding. These are the \
last {n} frames, oldest first (the final one is the newest). Look again carefully across \
all of them. Keep a finding 'urgent' only if the frames clearly support it; otherwise \
lower its severity. Return your observation for the newest frame."""


def _image_block(frame: Frame) -> dict:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": base64.standard_b64encode(frame.jpeg()).decode("ascii"),
        },
    }


class Analyzer:
    def __init__(
        self,
        cfg: AnalysisConfig,
        flock: FlockConfig,
        client: anthropic.Anthropic | None = None,
    ):
        self.cfg = cfg
        self.flock = flock
        self.client = client or anthropic.Anthropic()
        self._system = [
            {"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}},
        ]

    def _context(self, frame: Frame) -> str:
        return (
            f"Flock: {self.flock.size} birds. {self.flock.notes}\n"
            f"Local time of this frame: {frame.timestamp:%Y-%m-%d %H:%M} "
            f"({frame.timestamp:%A})."
        )

    def _call(self, content: list[dict], effort: str) -> Observation | None:
        try:
            response = self.client.beta.messages.parse(
                model=self.cfg.model,
                max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=self._system,
                output_config={"effort": effort},
                output_format=Observation,
                messages=[{"role": "user", "content": content}],
            )
        except anthropic.RateLimitError as e:
            log.warning("Rate limited by the Claude API: %s", e)
            return None
        except anthropic.APIStatusError as e:
            log.error("Claude API error %s: %s", e.status_code, e.message)
            return None
        except anthropic.APIConnectionError as e:
            log.error("Could not reach the Claude API: %s", e)
            return None

        if response.stop_reason == "refusal":
            log.warning("Analysis declined: %s", getattr(response.stop_details, "explanation", ""))
            return None
        if response.stop_reason == "max_tokens":
            log.warning("Analysis truncated at max_tokens")
            return None
        return response.parsed_output

    def analyze(self, frame: Frame) -> Observation | None:
        """Routine analysis of a single frame."""
        content = [_image_block(frame), {"type": "text", "text": self._context(frame)}]
        return self._call(content, self.cfg.routine_effort)

    def confirm(self, frames: Sequence[Frame]) -> Observation | None:
        """Re-check an urgent finding with several recent frames at higher effort."""
        frames = list(frames)[-self.cfg.confirm_frames :]
        content: list[dict] = []
        for i, f in enumerate(frames, 1):
            content.append({"type": "text", "text": f"Frame {i} at {f.timestamp:%H:%M:%S}:"})
            content.append(_image_block(f))
        content.append(
            {
                "type": "text",
                "text": self._context(frames[-1]) + "\n\n" + CONFIRM_PROMPT.format(n=len(frames)),
            }
        )
        return self._call(content, self.cfg.confirm_effort)
