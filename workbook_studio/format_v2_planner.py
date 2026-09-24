"""Studio's page planner for Book Format V2 layout revision 2.

The writing model only supplies a section outline, a list of section titles
and how many pages each gets.  This module turns it into a complete plan:
for every page it chooses a page recipe (which block sizes share the page)
and the blocks that fill it, using only the blocks the page's progression
phase allows.  The choice is deterministic for a project: the same outline
always produces the same plan.

Mixed pages are possible because a revision-2 slot may be a little taller
than the block's own size (``SLOT_UNITS``); a block only gains room, and its
fill rules use the extra height.

Variety rules, applied as scores when choosing each page:

- use every allowed block about equally often across the book;
- avoid repeating one block within a page when another block of that size
  exists;
- avoid the same recipe, and the same blocks, as the previous page;
- at most one full-page activity in any four pages;
- give a taller slot to a block that can use it (writing space, drawing or
  answer areas), not to one that would only gain blank space.
"""
from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

# Slot heights (in fifteenths of the page) a block of each size may print in.
SLOT_UNITS: dict[int, tuple[int, ...]] = {3: (3, 4), 5: (5, 6, 7), 15: (15,)}

# name -> ((block size, slot units), ...); every recipe totals 15 units.
RECIPES: tuple[tuple[str, tuple[tuple[int, int], ...]], ...] = (
    ("three-thirds", ((5, 5), (5, 5), (5, 5))),
    ("five-fifths", ((3, 3),) * 5),
    ("full-page", ((15, 15),)),
    ("third-and-two-fifths", ((5, 7), (3, 4), (3, 4))),
    ("two-thirds-and-a-fifth", ((5, 6), (5, 6), (3, 3))),
    ("third-and-three-fifths", ((5, 5), (3, 4), (3, 3), (3, 3))),
)
assert all(sum(units for _, units in slots) == 15 for _, slots in RECIPES)
assert all(units in SLOT_UNITS[size] for _, slots in RECIPES for size, units in slots)

MAX_IDENTICAL_RUN = 3        # a full plan may repeat one page layout at most 3 times in a row


@dataclass(frozen=True)
class PlannerBlock:
    id: str
    version: int
    units: int
    grows: bool = False       # has writing space or areas that use a taller slot


class OutlineError(ValueError):
    """The outline cannot become a plan; the message is shown to the user."""


def is_outline(data: object) -> bool:
    return isinstance(data, dict) and "sections" in data and "pages" not in data


def _sections(outline: Mapping, page_count: int) -> list[tuple[str, int]]:
    if set(outline) != {"schema_version", "sections"} or outline.get("schema_version") != 2:
        raise OutlineError("The outline needs exactly schema_version 2 and sections.")
    sections = outline["sections"]
    if not isinstance(sections, list) or not 1 <= len(sections) <= page_count:
        raise OutlineError(f"The outline needs between 1 and {page_count} sections.")
    result = []
    for number, section in enumerate(sections, 1):
        if (not isinstance(section, dict) or set(section) != {"title", "pages"}
                or not isinstance(section["title"], str)
                or type(section["pages"]) is not int or section["pages"] < 1):
            raise OutlineError(f"Outline section {number} needs a title and a whole number of "
                               "pages (1 or more).")
        result.append((section["title"].strip(), section["pages"]))
    total = sum(pages for _, pages in result)
    if total != page_count:
        raise OutlineError(f"The outline's sections add up to {total} pages; this book has "
                           f"{page_count}.")
    return result


def _tiebreak(seed: str, *parts: object) -> int:
    text = ":".join(str(part) for part in (seed, *parts))
    return int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big")


def expand_outline(outline: Mapping, *, schedule: Sequence[str],
                   phase_blocks: Mapping[str, Sequence[PlannerBlock]],
                   max_slots: int, seed: str) -> dict:
    """Turn a section outline into a complete schema-2 plan."""
    sections = _sections(outline, len(schedule))
    titles = [title for title, pages in sections for _ in range(pages)]
    usage: Counter[str] = Counter()
    previous_recipe, previous_ids = None, set()
    last_full = -10
    pages = []
    for index, phase in enumerate(schedule):
        by_size: dict[int, list[PlannerBlock]] = {3: [], 5: [], 15: []}
        for block in phase_blocks[phase]:
            by_size[block.units].append(block)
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
                    on_page[item.id], stretched and not item.grows, usage[item.id],
                    item.id in previous_ids, _tiebreak(seed, index, position, item.id)))
                on_page[block.id] += 1
                chosen.append((block, units))
                if stretched and not block.grows:
                    # Extra height for a block with nowhere to write is blank paper.
                    stretch_penalty += 2.5 * (units - size)
            score = stretch_penalty + sum(usage[block_id] for block_id in on_page)
            score += 2 * sum(count - 1 for count in on_page.values())
            score += 1.5 * len(set(on_page) & previous_ids)
            if name == previous_recipe:
                score += 3
            if name == "full-page" and index - last_full < 4:
                score += 20
            options.append((score, _tiebreak(seed, index, name), name, chosen))
        if not options:
            raise OutlineError(f"Page {index + 1} has no block sizes that can fill a page with "
                               f"at most {max_slots} slots.")
        _, _, name, chosen = min(options)
        if index % 2 and name not in ("three-thirds", "five-fifths", "full-page"):
            chosen = list(reversed(chosen))      # alternate where the big block sits
        pages.append({
            "page": index + 1, "phase": phase, "title": titles[index],
            "slots": [{"slot": slot, "units": units,
                       "block": {"id": block.id, "version": block.version}}
                      for slot, (block, units) in enumerate(chosen, 1)],
        })
        usage.update({block.id for block, _ in chosen})
        previous_recipe, previous_ids = name, {block.id for block, _ in chosen}
        if name == "full-page":
            last_full = index
    return {"schema_version": 2, "pages": pages}


def repeated_layout_problem(pages: Sequence[Mapping]) -> str | None:
    """Name the first run of more than MAX_IDENTICAL_RUN identical pages, if any."""
    run, previous = 0, None
    for entry in pages:
        layout = [(slot["units"], slot["block"]["id"]) for slot in entry["slots"]]
        run = run + 1 if layout == previous else 1
        previous = layout
        if run > MAX_IDENTICAL_RUN:
            return (f"Pages {entry['page'] - run + 1} to {entry['page']} repeat the same "
                    f"blocks; vary the page after {MAX_IDENTICAL_RUN} identical pages.")
    return None
