"""Book promises: what a book's listing promises, reserved on real pages.

A listing may promise "real vs silly word practice" or "12 short stories".
Nothing in a Book Format says which pages deliver that, so a book can ship
without it.  A promise names an activity, how many times it must appear, and
what those items must be:

    10 x Choice Question: one real CVC word and two made-up words
    8 x Classic: Read Passage [Read and review]: a short story of 3 to 5 sentences

Studio reserves that many slots of that activity (inside the named phase, when
one is given), spread evenly through the book, and tells the writer exactly
which slots must deliver it.  A promise that cannot get enough slots is shown
before any content is written, so it can be fixed in the Book Format.

Promises live in ``promises.json`` in the book folder.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import StudioError
from .storage import atomic_write_json

FILE = "promises.json"
MAX_PROMISES = 20
_LINE = re.compile(
    r"^\s*(?P<count>\d{1,3})\s*(?:x|×|\*)?\s*(?P<block>[^:\[\]]+?)\s*"
    r"(?:\[(?P<phase>[^\]]+)\])?\s*:\s*(?P<how>.+?)\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Promise:
    count: int
    block: str          # block ID
    how: str
    phase: str | None = None
    text: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"count": self.count, "block": self.block, "how": self.how,
                "phase": self.phase, "text": self.text}


def _simple(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower().replace("classic:", "")).strip()


def parse(text: str, blocks: Mapping[str, str], phases: Sequence[str]) -> list[Promise]:
    """Read promise lines against a format's blocks ({id: label}) and phase labels."""
    promises, problems = [], []
    by_name = {}
    for block_id, label in blocks.items():
        by_name[_simple(block_id)] = block_id
        by_name[_simple(label)] = block_id
        by_name[_simple(block_id.removeprefix("classic-"))] = block_id
    phase_names = {_simple(phase): phase for phase in phases}
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) > MAX_PROMISES:
        problems.append(f"Keep to {MAX_PROMISES} promises or fewer.")
    for number, line in enumerate(lines[:MAX_PROMISES], 1):
        match = _LINE.match(line)
        if not match:
            problems.append(f"Line {number}: write it as \"10 x Activity name: what each one "
                            "must be\".")
            continue
        block = by_name.get(_simple(match["block"]))
        if block is None:
            problems.append(f"Line {number}: \"{match['block'].strip()}\" is not an activity in "
                            f"this book's format. Use one of: {', '.join(blocks.values())}.")
            continue
        phase = None
        if match["phase"]:
            phase = phase_names.get(_simple(match["phase"]))
            if phase is None:
                problems.append(f"Line {number}: \"{match['phase']}\" is not a phase of this "
                                f"format. Use one of: {', '.join(phases)}.")
                continue
        count = int(match["count"])
        if not 1 <= count <= 200:
            problems.append(f"Line {number}: the number must be from 1 to 200.")
            continue
        promises.append(Promise(count, block, match["how"].strip()[:200], phase, line.strip()))
    if problems:
        raise StudioError("invalid_promises", "Check the book promises.", details=tuple(problems))
    return promises


def load(project: Path) -> list[Promise]:
    path = project / FILE
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return [Promise(int(item["count"]), str(item["block"]), str(item["how"]),
                        item.get("phase"), str(item.get("text", "")))
                for item in data.get("promises", [])]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise StudioError("invalid_promises", "The saved book promises cannot be read.") from None


def save(project: Path, promises: Sequence[Promise]) -> None:
    atomic_write_json(project / FILE, {"schema_version": 1,
                                       "promises": [item.as_dict() for item in promises]})


def assign(plan: Mapping[str, Any], promises: Sequence[Promise],
           phase_labels: Mapping[str, str]) -> tuple[dict[tuple[int, int], Promise], list[dict]]:
    """Reserve slots for every promise, spread evenly; report how many each got."""
    slots = [(page["page"], slot["slot"], slot["block"]["id"], page.get("phase"))
             for page in plan.get("pages", []) for slot in page.get("slots", [])]
    taken: dict[tuple[int, int], Promise] = {}
    report = []
    for promise in promises:
        candidates = [(page, slot) for page, slot, block, phase in slots
                      if block == promise.block and (page, slot) not in taken
                      and (promise.phase is None or phase_labels.get(phase) == promise.phase)]
        wanted = min(promise.count, len(candidates))
        chosen = [candidates[int((index + 0.5) * len(candidates) / wanted)]
                  for index in range(wanted)] if wanted else []
        for key in chosen:
            taken[key] = promise
        report.append({**promise.as_dict(), "reserved": len(chosen),
                       "pages": sorted({page for page, _ in chosen})})
    return taken, report
