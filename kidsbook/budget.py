"""The page budget.

A trim does not want "N blocks". It wants a page's worth of blocks, and how
many that is depends on which blocks they are: `mini-review` needs three and a
half inches before it draws anything, `tip-callout` needs one. Fixing the
count at 2 is what made 8.5x11 print with a third of the sheet blank; fixing
it at 4 would make the heavy pages overflow instead. So the count is a range
and this module decides which mixes inside that range are allowed.

The numbers are measured, not guessed: `scripts/measure_blocks.py` renders one
block per page in Chromium and reports its natural height at the 6x9 trim.
Rounded up for headroom, because real content runs longer than the sample.

Two failures, both checked at plan time where they are cheap to fix:

    over budget   the blocks cannot fit even at their minimum height; the
                  density ladder will spend the whole page tightening and the
                  last block still gets clipped
    under floor   the blocks cannot reach the bottom of the sheet even fully
                  grown; this is the 8.5x11 hole, caught before it is written
"""
from __future__ import annotations

from . import config as C

# Natural height in inches at 6x9, with ~10% headroom over the measured value.
# Scaled to other trims by the trim's own type scale.
BLOCK_MIN_IN: dict[str, float] = {
    "spinner-choice": 6.6,        # measured 6.04in(7-9)/6.35in(4-6) @ 6x9
    "maze-path": 6.1,             # measured 5.33in(7-9)/5.57in(4-6) @ 6x9
    "mini-review": 3.6,
    "explain": 3.0,
    "problem-grid": 2.9,
    "read-passage": 2.9,
    "match-columns": 3.7,         # measured 3.34in(4-6)/2.52in(7-9); the 4-6
                                  # band was never measured when this table was
                                  # first written, so every original entry
                                  # below was calibrated at 7-9/10-12 only.
    "code-breaker": 2.7,          # measured 2.49in(7-9)/2.7in @ 6x9, +10% headroom
    "trace": 3.2,                 # measured 2.91in(4-6)/2.25in(7-9)
    "example": 2.4,
    "draw-frame": 2.6,            # measured 2.38in(4-6)/2.15in(7-9)
    "spot-the-difference": 3.5,   # measured 1.95in(7-9)/3.18in(4-6) @ 6x9
    "sort-boxes": 2.8,            # measured 2.50in(4-6)/1.86in(7-9)
    "build-a-story": 1.9,         # measured 1.74in @ 6x9/7-9, +10% headroom
    "sequence-fill": 2.5,         # measured 2.22in(4-6)/1.67in(7-9)
    "count-objects": 1.6,
    "tip-callout": 1.0,
    # coding, ages 5-6 -- measured @ 6x9/4-6, the larger of the two bands
    # that whitelist each shared block; +10% headroom throughout.
    "follow-the-arrows": 6.9,     # measured 6.24in (4-6); the step numbers
                                  # in the arrow tiles cost ~0.2in
    "debug-the-path": 6.9,        # measured 6.24in (4-6)
    "maze-arrows": 6.1,           # measured 5.54in
    "path-choice": 5.2,           # measured 4.75in(4-6)/4.02in(7-9). Both the
                                  # compact grid and the two arrow rows were
                                  # shrunk further (see css.py) because at full
                                  # size this had exactly one legal partner
                                  # under the 7.5in ceiling, and that pairing
                                  # then overflowed on real content.
    "match-action-result": 3.9,   # measured 3.55in
    "build-the-order": 3.3,       # measured 3.02in
    "same-or-different-path": 4.5, # measured 4.01in; the block no longer
                                  # shades both routes onto the grid
    "loop-count": 2.7,            # measured 2.45in
    "celebrate-done": 2.0,        # measured 1.83in
    "what-comes-next": 1.9,       # measured 1.70in
    # coding, ages 7-8 -- measured @ 6x9/7-9 (only band that whitelists these)
    "command-sequence": 6.8,      # measured 6.17in
    "predict-output": 6.8,        # measured 6.17in
    "write-the-code": 4.6,        # measured 4.12in(7-9)/3.77in(10-12); grid is
                                  # rendered compact here (grid-wrap--small)
                                  # because the wordbank and answer blanks sit
                                  # under it -- at full grid size it measured
                                  # 6.78in, which left it with zero valid page
                                  # partners under the 7.5in ceiling. Kept under
                                  # the page floor for the same reason as
                                  # path-choice: it is a shared-page block.
    "compare-paths": 3.9,         # measured 3.58in
    "algorithm-order": 3.2,       # measured 2.95in
    "nested-loop": 3.2,           # measured 2.92in
    "trace-the-flowchart": 2.8,   # measured 2.55in
    "variable-box": 2.7,          # measured 2.45in
    "loop-block": 2.7,            # measured 2.42in
    "code-review": 2.5,           # measured 2.26in
    "flowchart-fill": 2.3,        # measured 2.06in
    # ---- re-measured after this release's renderer changes
    # `scripts/measure_blocks.py`, largest band that whitelists each block,
    # +~10% headroom. Measured, not guessed -- a wrong number here does not
    # print wrong, it silently makes the planner reject good pages.
    "sequence-cards": 5.3,        # gained a grid: "put these cards in order"
                                  # had nowhere to order them TO
    "bug-hunt": 5.0,              # gained a grid, for the same reason
    "count-the-steps": 3.7,       # gained a per-direction tally
    "sort-by-rule": 3.6,          # tray items gained a number and a box
    "odd-one-out": 3.4,           # items gained boxes and row letters
    "debug-the-loop": 3.1,        # gained the answer space its question needs
    "condition-sort": 2.8,
    "if-then-rule": 2.3,
    "pattern-repeat": 2.7,        # lost its stray answer line, gained the
                                  # open slots that ask the actual question
    # ---------------------------------------------- reasoning + puzzles
    "mirror-draw": 6.5,
    "word-search": 4.9,
    "matrix-reasoning": 4.3,
    "venn-sort": 4.1,
    "function-machine": 3.8,
    "mini-sudoku": 3.7,
    "logic-story": 3.7,
    "logic-grid": 3.1,
    "magic-square": 3.0,
    "balance-scale": 2.9,
    "symbol-equation": 2.9,
    "number-pyramid": 2.8,
    "count-and-compare": 3.4,
    "analogy-pairs": 2.6,
    "true-or-false": 2.6,
}
# The coding-block numbers above come from `scripts/measure_blocks.py` at
# 6x9 (2 blocks/page); re-run and add real 8.5x11 entries before publishing
# an 8.5x11 coding book, same caveat the README already gives for the
# original 12 blocks and for maze-path/spinner-choice/spot-the-difference.
# spinner-choice and maze-path measure far taller than every existing block
# except mini-review — both draw a near-square SVG that grows with its flex
# container rather than sitting at a compact natural size, so a page that
# pairs either with a second EXPANDABLE block will usually overflow (the
# combined minimum exceeds the 7.5in ceiling on 6x9). Numbers above come from
# `scripts/measure_blocks.py --band 7-9`; re-run for the 4-6 and 10-12 bands
# and for 8.5x11 before publishing anything with these five in it — the 4-6
# and 8.5x11 numbers are not yet measured and still use scaled guesses via
# `trim.root_scale`, same caveat the README gives for ICON_STROKE.

DEFAULT_MIN_IN = 2.5

# Per-trim overrides, used instead of BLOCK_MIN_IN * root_scale.
#
# root_scale (1.06 at 8.5x11) describes how TYPE grows between trims, and for
# text blocks that is exactly right: explain, match-columns, sort-boxes and the
# rest measure 1.06x their 6x9 height on the big page. But blocks built around
# a square graphic grow with the PAGE, not the font — the seven below measure
# 1.27-1.39x, so the scaled estimate understated them by up to 1.8in and a real
# 8.5x11 book would have overflowed on every page that used one. Measured with
# `scripts/measure_blocks.py --trim 8.5x11`, largest band, +~8% headroom.
BLOCK_MIN_IN_BY_TRIM: dict[str, dict[str, float]] = {
    "8.5x11": {
        "command-sequence": 9.0,   # measured 8.38in(7-9)
        "predict-output": 9.0,     # measured 8.38in(7-9)
        "follow-the-arrows": 8.9,  # measured 8.24in(4-6)
        "debug-the-path": 8.9,     # measured 8.24in(4-6)
        "spinner-choice": 8.6,     # measured 8.00in(4-6)
        "maze-path": 8.2,          # measured 7.63in(4-6)
        "maze-arrows": 8.2,        # measured 7.60in(4-6)
    },
}
# A page may claim this much of the printable height at minimum height. Not
# 1.0: the table is a minimum for sample-length content, and real text runs
# longer, so a page planned to exactly 100% arrives at the bottom of the
# density ladder and still overflows.
CEILING = 0.92
# ...and must be able to claim at least this much, or it prints short.
FLOOR = 0.62


def block_min_in(name: str, trim: C.TrimSpec) -> float:
    override = BLOCK_MIN_IN_BY_TRIM.get(trim.label, {}).get(name)
    if override is not None:
        return override
    return BLOCK_MIN_IN.get(name, DEFAULT_MIN_IN) * trim.root_scale


def page_load(blocks: list[str], trim: C.TrimSpec) -> float:
    """Total minimum height of these blocks, in inches."""
    return sum(block_min_in(b, trim) for b in blocks)


def limits(trim: C.TrimSpec) -> tuple[float, float]:
    """(floor, ceiling) in inches for one page at this trim."""
    return (trim.content_h * FLOOR, trim.content_h * CEILING)


NEVER_SOLO: frozenset[str] = frozenset({
    "path-choice",
    "write-the-code",
    "sequence-cards",
    "bug-hunt",
    "symbol-equation",
    "same-or-different-path",
})
"""Blocks that must share a page even though their BLOCK_MIN_IN clears the
floor. Both draw a deliberately compact grid (`grid-wrap--small`) because a
wordbank or a second arrow row sits underneath, so the graphic does not grow
into a solo page the way a maze or a walkable grid does — they measure ~57-59%
fill alone. `sequence-cards` and `bug-hunt` joined them when they gained the
same compact grid; `symbol-equation` is here because three equation lines
cannot fill a sheet at any size. The floor cannot express this on its own: their minimum is above
it, and lowering the number to force a rejection would corrupt the arithmetic
every paired page depends on."""


def check(blocks: list[str], trim: C.TrimSpec) -> str | None:
    """Return a problem string, or None if this mix suits the page."""
    load = page_load(blocks, trim)
    floor, ceiling = limits(trim)
    if load > ceiling:
        return (f"blocks need at least {load:.1f}in but the page holds "
                f"{ceiling:.1f}in — drop one, or swap a heavy block "
                f"({', '.join(heaviest(blocks, trim))}) for a lighter one")
    if load < floor:
        return (f"blocks fill only {load:.1f}in of a {trim.content_h:.1f}in "
                f"page (need {floor:.1f}in) — add another block")
    if len(blocks) == 1 and blocks[0] in NEVER_SOLO:
        return (f"{blocks[0]} draws a compact graphic with rows under it and "
                f"fills barely half a page alone — pair it with another block")
    return None


def heaviest(blocks: list[str], trim: C.TrimSpec, n: int = 2) -> list[str]:
    return sorted(set(blocks), key=lambda b: -block_min_in(b, trim))[:n]


def table(trim: C.TrimSpec, whitelist: list[str] | None = None) -> str:
    """The cost table as prompt text, so the planner budgets with real
    numbers instead of a feeling about which blocks are big."""
    names = [b for b in BLOCK_MIN_IN if whitelist is None or b in whitelist]
    rows = "\n".join(
        f"| {b} | {block_min_in(b, trim):.1f} |"
        for b in sorted(names, key=lambda b: -block_min_in(b, trim))
    )
    floor, ceiling = limits(trim)
    return (
        "| block | least height it needs (in) |\n|---|---|\n" + rows
        + f"\n\nOne page holds **{ceiling:.1f}in** and must be filled to at "
        f"least **{floor:.1f}in**. Add up the blocks you chose before you "
        f"write the page down."
    )
