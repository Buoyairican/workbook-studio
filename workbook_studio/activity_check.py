"""Check every activity of a Book Format before a book is written.

Each block carries its own examples (its fixtures).  Before a book's first
batch, Studio runs every example through exactly what a pasted batch goes
through on this format: the block's validation, Studio's content checks,
answer mixing, printing and the answer key.

- When mixing would break a block's own rules, Studio keeps its answer order
  (``mixing_guard``); when a block's own example instruction asks for
  something Studio thought it could not do, Studio learns that it can.  Only
  batches that would always have been refused behave differently, and the
  pinned runtime modules are untouched.  (Examples test sizes, not wording,
  so the word checks are never judged by them.)
- Anything that still fails is reported on the book page, before any
  writing, instead of halfway through the book.
"""
from __future__ import annotations

import copy
from dataclasses import replace
from typing import Any

from .models import StudioError

_FIXTURES = ("minimum", "normal", "maximum")


def _examples(runtime, block_id: str) -> list[dict]:
    examples = []
    package = getattr(runtime, "packages", {}).get(block_id)
    try:
        fixtures = package.manifest().get("fixtures") if package is not None else None
    except (AttributeError, TypeError, ValueError):
        fixtures = None
    for name in _FIXTURES:
        if isinstance(fixtures, dict) and isinstance(fixtures.get(name), dict):
            examples.append(copy.deepcopy(fixtures[name]))
    try:
        examples.append(runtime.blocks.mock(block_id))
    except (StudioError, AttributeError, KeyError, TypeError, ValueError):
        pass
    usable = []
    for example in examples:
        try:
            runtime.blocks.validate(block_id, example)
        except (StudioError, KeyError, TypeError, ValueError):
            continue          # an example outside this format's limits says nothing here
        if example not in usable:
            usable.append(example)
    return usable


def _learn(profile, examples: list[dict]):
    """Let Studio's instruction check accept what the block's own examples ask for.

    Examples are written to test sizes, not wording (placeholder words that do
    not rhyme are normal there), so only the instructions are learned from.
    """
    from .content_quality import _ACTIONS, _NOUNS, _texts

    can = set(profile.can)
    for example in examples:
        for text in _texts(example, profile.ask_fields):
            lowered = text.lower()
            for need, pattern, _ in (*_ACTIONS, *_NOUNS):
                if need not in can and pattern.search(lowered):
                    can.add(need)
    return replace(profile, can=frozenset(can)) if can != set(profile.can) else profile


def _trouble(runtime, block_id: str, profile, examples: list[dict]) -> str | None:
    """Why this block's examples still cannot be saved and printed, if they cannot."""
    from .content_quality import arrange

    for example in examples:
        try:
            content = arrange(profile, example, "activity-check")[0] if profile else example
            runtime.blocks.validate(block_id, content)
            runtime.blocks.render(block_id, content)
            runtime.blocks.answer(block_id, content)
        except StudioError as exc:
            return " ".join((exc.message, *exc.details)).strip()
        except Exception as exc:        # a broken block must not break the book page
            return f"It could not be printed ({type(exc).__name__})."
    return None


def prepare(runtime) -> None:
    """Once per runtime: adjust checks to each block's own examples, then find what still fails."""
    if getattr(runtime, "_activity_checked", None) is not None:
        return
    from .mixing_guard import guard

    guard(runtime)
    profiles = getattr(runtime, "profiles", None)
    problems: list[dict[str, Any]] = []
    for block_id in list(getattr(runtime, "packages", {})):
        examples = _examples(runtime, block_id)
        profile = profiles.get(block_id) if isinstance(profiles, dict) else None
        if profile is not None and examples:
            profile = _learn(profile, examples)
            profiles[block_id] = profile
        reason = _trouble(runtime, block_id, profile, examples)
        if not reason and block_id in getattr(runtime, "_kept_in_order", ()):
            reason = ("Its own rules make both columns print in the same order, so every "
                      "answer sits straight across from its question and the child just "
                      "draws straight lines. Remove the rule that the two lists must be "
                      "equal, so Studio can mix the answer column.")
        if reason:
            package = runtime.packages[block_id]
            label = getattr(package, "label", None) or getattr(profile, "label", None) or block_id
            problems.append({"block": block_id, "label": label,
                             "problem": reason})
    runtime._activity_checked = problems


def report(runtime) -> list[dict[str, Any]]:
    prepare(runtime)
    return list(getattr(runtime, "_activity_checked", None) or [])
