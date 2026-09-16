"""Regression tests for the trim-aware page rules.

    python3 -m pytest tests/ -q      (or: python3 tests/test_layout.py)

These cover the three failures that produced half-empty 8.5x11 pages: a page
count fixed at 2, a block mix that cannot fill the sheet, and a fitter that
only ever measured overflow.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kidsbook import budget, config as C, mock                     # noqa: E402
from kidsbook.blocks import icon_multiplier                        # noqa: E402
from kidsbook.profiles import EXPANDABLE, get_profile              # noqa: E402
from kidsbook.render import Book                                   # noqa: E402
from kidsbook.schema import SchemaError, check_plan, validate      # noqa: E402
from kidsbook import icons                                         # noqa: E402

SMALL, BIG = C.get_trim("6x9"), C.get_trim("8.5x11")


def test_block_counts_are_per_trim():
    assert C.blocks_per_page("6x9") == (1, 2)
    assert C.blocks_per_page("8.5x11") == (1, 4)


def test_solo_pages_are_gated_by_the_budget_floor():
    """6x9 allows a 1-block page so that page-sized blocks (mazes, grids,
    spinners) are placeable at all — at a hard minimum of 2 they had no valid
    partner under the 7.5in ceiling and the planner could never use them.
    Nothing but the budget floor stops a small block taking a page to itself,
    so pin both directions: page-sized blocks pass solo, ordinary ones do
    not."""
    from kidsbook.profiles import EXPANDABLE, PROFILES

    for name in ("maze-path", "follow-the-arrows", "command-sequence",
                 "spinner-choice"):
        assert budget.check([name], SMALL) is None, (
            f"{name} is page-sized and should be placeable alone")
        assert name in EXPANDABLE, (
            f"{name} can only fill a solo page if it is expandable")

    for name in ("tip-callout", "count-objects", "explain", "mini-review"):
        assert budget.check([name], SMALL) is not None, (
            f"{name} is not page-sized and must not get a page to itself")

    # These clear the floor on their table minimum but render a compact
    # graphic that cannot grow into a whole page, so they are rejected by
    # NEVER_SOLO rather than by the floor.
    for name in budget.NEVER_SOLO:
        assert budget.check([name], SMALL) is not None, (
            f"{name} must not be placed alone")

    # And the point of the whole change: nothing is left unplaceable.
    need = 1  # solo/paired pages at 6x9 need one grower
    lo, _ = C.blocks_per_page("6x9")
    for band, prof in PROFILES.items():
        for b in prof.blocks:
            solo = (lo <= 1 and budget.check([b], SMALL) is None
                    and (1 if b in EXPANDABLE else 0) >= need)
            paired = any(
                budget.check([b, x], SMALL) is None
                and sum(1 for y in (b, x) if y in EXPANDABLE) >= need
                for x in prof.blocks if x != b)
            assert solo or paired, f"{band}/{b} cannot be placed on any page"


def test_plan_schema_follows_the_trim():
    two = {"page": 5, "blocks": ["explain", "problem-grid"], "skill": "counting on",
           "difficulty": 1, "brief": "brief text"}
    plan = {"book_type": "teaching", "age_band": "7-9", "toc_title": "What's Inside",
            "sections": [{"title": "One", "first_page": 5},
                         {"title": "Two", "first_page": 6},
                         {"title": "Three", "first_page": 7}],
            "pages": [two]}
    validate("plan", plan, trim="6x9")                 # fine at 6x9
    validate("plan", plan, trim="8.5x11")              # and now fine at 8.5x11
    # ...but the schema still follows the trim's range: 8.5x11 caps at 4.
    five = dict(two, blocks=["explain", "problem-grid", "count-objects",
                             "tip-callout", "trace"])
    plan_five = dict(plan, pages=[five])
    try:
        validate("plan", plan_five, trim="8.5x11")
    except SchemaError:
        pass
    else:                                              # pragma: no cover
        raise AssertionError("five blocks should be rejected at 8.5x11")


def test_budget_rejects_overloaded_and_starved_pages():
    assert budget.check(["explain", "problem-grid", "count-objects"], BIG) is None
    assert "at least" in budget.check(
        ["mini-review", "read-passage", "problem-grid", "explain"], BIG)
    assert "only" in budget.check(["tip-callout", "count-objects"], BIG)


def _plan(blocks_per_page: list[list[str]]) -> dict:
    return {"book_type": "teaching", "age_band": "7-9", "toc_title": "What's Inside",
            "sections": [{"title": f"S{i}", "first_page": 5 + i} for i in range(3)],
            "pages": [{"page": 5 + i, "blocks": b, "skill": "counting on", "difficulty": 1,
                       "icons": ["star"], "brief": "brief text"}
                      for i, b in enumerate(blocks_per_page)]}


def test_check_plan_wants_two_growable_blocks_at_the_big_trim():
    whitelist = get_profile("7-9").blocks
    names = set(icons.names())
    one_grow = _plan([["draw-frame", "explain", "tip-callout"],
                      ["problem-grid", "read-passage", "example"]])
    problems = check_plan(one_grow, 2, names, whitelist, trim="8.5x11")
    assert any("space-filling" in p and "page 5" in p for p in problems)
    assert not any("page 6" in p for p in problems)


def test_slot_estimate_splits_slack_between_growable_blocks():
    book = Book(title="t", author="a", niche="n",
                plan={"age_band": "7-9", "pages": []}, pages=[], intro={},
                trim=BIG)
    names = ["explain", "problem-grid", "count-objects"]
    slots = book.slot_heights(names)
    assert abs(sum(slots) - (BIG.content_h - book.profile.block_gap_in * 2)) < 0.05
    # The fixed block gets its natural height; the two growable ones get their
    # own minimum plus an equal share of what is left.
    extra = [s - budget.block_min_in(n, BIG) for n, s in zip(names, slots)]
    assert extra[0] < 0.01
    assert abs(extra[1] - extra[2]) < 0.01
    assert extra[1] > 0.3


def test_icon_size_respects_the_space_the_block_will_get():
    p = get_profile("7-9").scaled_for(BIG)
    roomy = icon_multiplier([6], p.__class__(**{**p.__dict__, "slot_h_in": 6.0}))
    cramped = icon_multiplier([6], p.__class__(**{**p.__dict__, "slot_h_in": 1.8}))
    assert roomy > cramped >= 1.0


def test_mock_plans_obey_every_page_rule():
    for label in ("6x9", "8.5x11"):
        trim = C.get_trim(label)
        plan = mock.make_plan("counting", "7-9", 24, trim=label)
        for page in plan["pages"]:
            blocks = page["blocks"]
            need = 2 if len(blocks) >= 3 else 1
            assert trim.blocks_min <= len(blocks) <= trim.blocks_max, blocks
            assert sum(b in EXPANDABLE for b in blocks) >= need, blocks
            assert budget.check(blocks, trim) is None, blocks


def test_new_blocks_render_within_their_own_budget_entry():
    """maze-path and spinner-choice draw a near-square SVG that can grow with
    its flex container rather than sitting at a compact natural size. A wrap
    div without its own height cap let maze-path measure at 8.2in against a
    2.8in budget-table guess — passing every schema and lint check while
    still overflowing every page it appeared on. Pin the real relationship
    for every registered block, not a hand-picked subset: each block's solo
    rendered height must stay under its own BLOCK_MIN_IN entry, across every
    band that whitelists it. A new block with no real measurement (silently
    inheriting DEFAULT_MIN_IN) fails this the same way maze-path once did."""
    import random
    from kidsbook.fit import browser
    from kidsbook.profiles import ALL_BLOCKS, PROFILES

    trim = SMALL
    with browser() as page:
        for band, profile in PROFILES.items():
            # NEVER_SOLO blocks are measured on a shared page below, not here:
            # rendering them alone exercises a layout the planner will never
            # produce, and their solo height is not what BLOCK_MIN_IN records.
            names = [b for b in ALL_BLOCKS
                     if b in profile.blocks and b not in budget.NEVER_SOLO]
            if not names:
                continue
            rng = random.Random(3)
            plan = {"book_type": "teaching", "age_band": band, "toc_title": "X",
                    "sections": [{"title": "a", "first_page": 5}],
                    "pages": [{"page": 5 + i, "blocks": [n], "skill": "s",
                              "difficulty": 1, "icons": ["star"], "brief": "b"}
                             for i, n in enumerate(names)]}
            pages = [{"page": 5 + i,
                      "blocks": [mock._block(n, i, rng, "counting")]}
                     for i, n in enumerate(names)]
            book = Book(title="M", author="-", niche="counting", plan=plan,
                       pages=pages, intro=mock.write_intro("counting", "T"),
                       trim=trim)
            page.set_content(book.to_html(), wait_until="load")
            rows = page.evaluate(
                "() => Array.from(document.querySelectorAll('.page[data-page]'))"
                ".map(p => { const b = p.querySelector('.page-inner')"
                ".firstElementChild; b.style.flex = '0 0 auto';"
                "return {block: b.dataset.block, h: b.getBoundingClientRect().height/96}; })"
            )
            for row in rows:
                cap = budget.block_min_in(row["block"], trim)
                assert row["h"] <= cap, (
                    f"{band}/{row['block']}: measured {row['h']:.2f}in "
                    f"exceeds its own budget entry {cap:.2f}in")


def test_pattern_check_catches_non_adjacent_repetition():
    """A model can dodge the adjacent-repeat rule (never the same pair
    twice in a row) while still leaning on 1-2 favourite pairs for most of
    a book — the actual failure mode of a templated-feeling book, since no
    two consecutive pages are literally identical. Confirm the frequency
    check catches this where the adjacent check does not, and stays quiet
    on a plan with genuine variety."""
    from kidsbook.schema import _pattern_findings

    repetitive = []
    for i in range(60):
        pair = (["tip-callout", "count-objects"] if i % 3 != 2
                else ["match-columns", "sort-boxes"])
        repetitive.append({"page": 5 + i, "blocks": pair})
    findings = _pattern_findings(repetitive)
    assert findings, "expected the dominant pair to be flagged"
    assert any("tip-callout" in f and "count-objects" in f for f in findings)

    varied = []
    pool = [["explain", "problem-grid"], ["count-objects", "tip-callout"],
            ["match-columns", "trace"], ["sort-boxes", "sequence-fill"],
            ["read-passage", "draw-frame"], ["mini-review", "example"]]
    for i in range(60):
        varied.append({"page": 5 + i, "blocks": pool[i % len(pool)]})
    assert not _pattern_findings(varied), "evenly rotated pairs should not fire"


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"  ok   {name}")
            except AssertionError as exc:
                failures += 1
                print(f"  FAIL {name}: {exc}")
    print("all passed" if not failures else f"{failures} failure(s)")
    raise SystemExit(1 if failures else 0)
