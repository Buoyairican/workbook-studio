"""The density ladder.

Overflow is the only failure the renderer cannot prevent, because text length
varies. The response is a fixed five-rung ladder applied in order and stopped
as soon as the page fits. It always terminates, costs nothing and never calls
a model.

    1. spacing tier -> tight
    2. spacing tier -> very tight
    3. answer lines 3 -> 2
    4. shrink the icon group one size step
    5. truncate the last prompt sentence at a word boundary
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace

LADDER = ("spacing-1", "spacing-2", "answers", "icons", "truncate")


@dataclass(frozen=True)
class Density:
    rung: int = 0            # 0 = untouched, 5 = bottom of the ladder

    @property
    def spacing(self) -> str:
        return {0: "normal", 1: "tight"}.get(self.rung, "very-tight") if self.rung else "normal"

    @property
    def answer_cap(self) -> int | None:
        return 2 if self.rung >= 3 else None

    @property
    def icon_step(self) -> int:
        return 1 if self.rung >= 4 else 0

    @property
    def truncate(self) -> bool:
        return self.rung >= 5

    @property
    def exhausted(self) -> bool:
        return self.rung >= len(LADDER)

    def next(self) -> "Density":
        return replace(self, rung=min(self.rung + 1, len(LADDER)))

    def label(self) -> str:
        return "none" if self.rung == 0 else "+".join(LADDER[: self.rung])


_SENTENCE = re.compile(r"(?<=[.!?])\s+")

# Longest-text fields, in the order the truncator will try them.
TRUNCATABLE = ("passage", "body", "recap", "instruction", "tip", "prompt")


def truncate_last_sentence(text: str) -> str:
    """Drop the final sentence; if there is only one, cut at a word boundary."""
    parts = [p for p in _SENTENCE.split(text.strip()) if p]
    if len(parts) > 1:
        return " ".join(parts[:-1])
    words = text.split()
    if len(words) <= 6:
        return text
    keep = max(6, int(len(words) * 0.8))
    return " ".join(words[:keep]).rstrip(",;:") + "."


def apply_truncation(page: dict) -> dict:
    """Shorten the longest prose field of the last block on the page."""
    blocks = page.get("blocks", [])
    if not blocks:
        return page
    target = blocks[-1]
    for field in TRUNCATABLE:
        value = target.get(field)
        if isinstance(value, str) and len(value.split()) > 8:
            target[field] = truncate_last_sentence(value)
            return page
    return page
