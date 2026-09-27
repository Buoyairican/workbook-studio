"""Studio's page planner, version 2: pages never repeat more than 3 times in a row.

The first planner (``format_v2_planner``) scores each page for variety but
could still choose a fourth identical page in a row when a progression phase
offers few activities, for example three 1/3-page blocks and two full-page
blocks with full pages limited to one in four.  The finished plan then failed
its own variety check, and the message asked the writing AI to change an
outline that never decides the blocks.

This version chooses pages with the same scores and adds two rules:

- a page that would copy the previous page is scored down, so runs of
  identical pages are rarer;
- a fourth identical page in a row is never chosen.  Studio takes the next
  best page: another recipe, other blocks of the phase, or, as a last resort,
  the same blocks in another order.

If a phase can only ever make one page, that is a Book Format problem, and the
message says so in plain words instead of asking the AI to try again.

It lives in its own file on purpose: books are pinned to the planner source
they were made with, so books made with earlier formats keep their plans.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from itertools import permutations

from .format_v2_planner import (
    MAX_IDENTICAL_RUN, RECIPES, OutlineError, PlannerBlock, _sections, _tiebreak,
)

__all__ = ["expand_outline", "PhaseVarietyError", "PlannerBlock", "OutlineError"]

REPEAT_PENALTY = 4.0         # a page identical to the one before it


class PhaseVarietyError(OutlineError):
    """A phase's activities can only make one page; the Book Format must change."""


def _layout(chosen) -> tuple:
    return tuple((units, block.id) for block, units in chosen)


def _options(index, by_size, *, max_slots, usage, previous_recipe, previous_ids,
             previous_layout, last_full, seed, avoid_previous):
    options = []
    for name, slots in RECIPES:
        if len(slots) > max_slots or any(not by_size[size] for size, _ in slots):
            continue
        on_page: Counter[str] = Counter()
        chosen = []
        stretch_penalty = 0.0
        for position, (size, units) in enumerate(slots):
            stretched = units > size
            block = min(by_size[size], key=lambda item: (
                on_page[item.id], stretched and not item.grows,
                avoid_previous and item.id in previous_ids,
                usage[item.id], item.id in previous_ids,
                _tiebreak(seed, index, position, item.id)))
            on_page[block.id] += 1
            chosen.append((block, units))
            if stretched and not block.grows:
                stretch_penalty += 2.5 * (units - size)
        if index % 2 and name not in ("three-thirds", "five-fifths", "full-page"):
            chosen = list(reversed(chosen))      # alternate where the big block sits
        score = stretch_penalty + sum(usage[block_id] for block_id in on_page)
        score += 2 * sum(count - 1 for count in on_page.values())
        score += 1.5 * len(set(on_page) & previous_ids)
        if name == previous_recipe:
            score += 3
        if name == "full-page" and index - last_full < 4:
            score += 20
        if _layout(chosen) == previous_layout:
            score += REPEAT_PENALTY
        options.append((score, _tiebreak(seed, index, name, avoid_previous), name, chosen))
    return options


def expand_outline(outline: Mapping, *, schedule: Sequence[str],
                   phase_blocks: Mapping[str, Sequence[PlannerBlock]],
                   max_slots: int, seed: str,
                   phase_labels: Mapping[str, str] | None = None) -> dict:
    """Turn a section outline into a complete schema-2 plan with no long repeats."""
    sections = _sections(outline, len(schedule))
    titles = [title for title, pages in sections for _ in range(pages)]
    usage: Counter[str] = Counter()
    previous_recipe, previous_ids, previous_layout, run = None, set(), None, 0
    last_full = -10
    pages = []
    for index, phase in enumerate(schedule):
        by_size: dict[int, list[PlannerBlock]] = {3: [], 5: [], 15: []}
        for block in phase_blocks[phase]:
            by_size[block.units].append(block)
        state = dict(max_slots=max_slots, usage=usage, previous_recipe=previous_recipe,
                     previous_ids=previous_ids, previous_layout=previous_layout,
                     last_full=last_full, seed=seed)
        options = _options(index, by_size, avoid_previous=False, **state)
        if not options:
            raise OutlineError(f"Page {index + 1} has no block sizes that can fill a page with "
                               f"at most {max_slots} slots.")
        _, _, name, chosen = min(options)
        if run >= MAX_IDENTICAL_RUN and _layout(chosen) == previous_layout:
            # A fourth identical page: take the best page that differs.
            options += _options(index, by_size, avoid_previous=True, **state)
            different = [option for option in sorted(options)
                         if _layout(option[3]) != previous_layout]
            if different:
                _, _, name, chosen = different[0]
            else:
                reordered = next((list(order) for order in permutations(chosen)
                                  if _layout(order) != previous_layout), None)
                if reordered is None:
                    label = (phase_labels or {}).get(phase, phase)
                    raise PhaseVarietyError(
                        f"This is not a problem with the outline, so do not change it. The Book "
                        f"Format's phase \"{label}\" has too few activities to make different "
                        f"pages (page {index + 1} would be the same as the {MAX_IDENTICAL_RUN} "
                        "pages before it). In Studio Library → Book Formats, make a new version "
                        "of this format and add more activities to that phase, ideally some of "
                        "another size, then continue this book on the new version.")
                chosen = reordered
        layout = _layout(chosen)
        run = run + 1 if layout == previous_layout else 1
        pages.append({
            "page": index + 1, "phase": phase, "title": titles[index],
            "slots": [{"slot": slot, "units": units,
                       "block": {"id": block.id, "version": block.version}}
                      for slot, (block, units) in enumerate(chosen, 1)],
        })
        usage.update({block.id for block, _ in chosen})
        previous_recipe, previous_ids, previous_layout = name, {block.id for block, _ in chosen}, layout
        if name == "full-page":
            last_full = index
    return {"schema_version": 2, "pages": pages}
