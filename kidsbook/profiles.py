"""Age band profiles.

A profile is a CSS variable set plus a block whitelist. Loaded by code,
never chosen by a model: a 5-year-old book cannot be given an `explain`
block because the planner is never offered one.

The 1-3 band is deliberately absent (see README).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

ALL_BLOCKS = [
    "explain",
    "example",
    "count-objects",
    "problem-grid",
    "match-columns",
    "sequence-fill",
    "trace",
    "sort-boxes",
    "read-passage",
    "draw-frame",
    "mini-review",
    "tip-callout",
    "maze-path",
    "spot-the-difference",
    "code-breaker",
    "build-a-story",
    "spinner-choice",
    # coding, ages 5-6
    "sequence-cards",
    "follow-the-arrows",
    "debug-the-path",
    "pattern-repeat",
    "same-or-different-path",
    "maze-arrows",
    "sort-by-rule",
    "count-the-steps",
    "what-comes-next",
    "match-action-result",
    "odd-one-out",
    "build-the-order",
    "loop-count",
    "path-choice",
    "celebrate-done",
    # coding, ages 7-8
    "command-sequence",
    "loop-block",
    "bug-hunt",
    "if-then-rule",
    "flowchart-fill",
    "predict-output",
    "algorithm-order",
    "variable-box",
    "compare-paths",
    "nested-loop",
    "debug-the-loop",
    "condition-sort",
    "write-the-code",
    "trace-the-flowchart",
    "code-review",
    # reasoning + puzzles -- subject-independent, usable in any workbook
    "matrix-reasoning",
    "analogy-pairs",
    "true-or-false",
    "venn-sort",
    "logic-grid",
    "logic-story",
    "number-pyramid",
    "magic-square",
    "mini-sudoku",
    "symbol-equation",
    "balance-scale",
    "function-machine",
    "count-and-compare",
    "word-search",
    "mirror-draw",
]

# Blocks that should stretch to absorb leftover vertical space so the page
# reads as a worksheet rather than a paragraph with white space under it.
EXPANDABLE = {
    "count-objects",
    "problem-grid",
    "match-columns",
    "trace",
    "sort-boxes",
    "read-passage",
    "draw-frame",
    "maze-path",
    "spot-the-difference",
    "build-a-story",
    "spinner-choice",
    # coding, ages 5-6 -- grid/diagram or multi-row blocks that can grow
    "follow-the-arrows",
    "debug-the-path",
    "maze-arrows",
    "sort-by-rule",
    "odd-one-out",
    "match-action-result",
    # coding, ages 7-8
    "command-sequence",
    "predict-output",
    "flowchart-fill",
    "trace-the-flowchart",
    "if-then-rule",
    "condition-sort",
    "compare-paths",
    # Reasoning + puzzles. Only the ones built from ROWS are here: a row
    # list with `justify-content: space-evenly` genuinely absorbs extra
    # height, and a graphic in a capped `grid-wrap` grows with its wrapper.
    "analogy-pairs",
    "true-or-false",
    "logic-story",
    "balance-scale",
    "function-machine",
    "count-and-compare",
    "mirror-draw",
}
# Deliberately NOT here: matrix-reasoning, mini-sudoku, magic-square,
# number-pyramid, word-search, venn-sort, logic-grid. Every one of them draws
# a grid of cells sized in `em`, so handing it `flex: 1 0 auto` makes the
# CONTAINER taller and leaves the puzzle sitting in a strip at the top. The
# block then reports 100% fill while the page prints with a hole in it, which
# is the one failure the fill ladder cannot see (see TrimSpec.max_air). They
# pair with a block that really does stretch instead.
# `same-or-different-path` was listed here and should never have been. It
# renders `grid-with-row--compact` (flex: 0 1 auto) exactly like path-choice,
# so `block--grow` could not grow it -- it claimed to be a space-filler,
# satisfied the one-grower-per-page rule on its own, and then printed pages
# at 81% fill with its partner unable to help. Same failure, same cause, one
# release later.
#
# `symbol-equation` is not expandable: three short equation lines cannot fill
# a page however much room they are given, and marking it so would hand it a
# whole sheet of white space.
#
# path-choice and write-the-code are deliberately NOT expandable even though
# they look like grid blocks. Both render a compact graphic with rows beneath
# it (grid-with-row--compact sets flex: 0 1 auto), so marking them expandable
# put wrap()'s .block--grow -- flex: 1 0 auto -- in direct conflict with that:
# they grew anyway, path-choice to 5.67in against a 5.2in budget entry, and
# every path-choice + count-objects page overflowed. They are both in
# budget.NEVER_SOLO, so they always share a page and their partner does the
# space filling.

# Blocks that must render blank answer space.
POSES_QUESTION = {
    "count-objects",
    "problem-grid",
    "match-columns",
    "sequence-fill",
    "trace",
    "sort-boxes",
    "read-passage",
    "draw-frame",
    "mini-review",
    "maze-path",
    "spot-the-difference",
    "code-breaker",
    "build-a-story",
    "spinner-choice",
    # coding, ages 5-6
    "sequence-cards",
    "follow-the-arrows",
    "debug-the-path",
    "pattern-repeat",
    "same-or-different-path",
    "maze-arrows",
    "sort-by-rule",
    "count-the-steps",
    "what-comes-next",
    "match-action-result",
    "odd-one-out",
    "build-the-order",
    "loop-count",
    "path-choice",
    # coding, ages 7-8
    "command-sequence",
    "loop-block",
    "bug-hunt",
    "if-then-rule",
    "flowchart-fill",
    "predict-output",
    "algorithm-order",
    "variable-box",
    "compare-paths",
    "nested-loop",
    "debug-the-loop",
    "condition-sort",
    "write-the-code",
    "trace-the-flowchart",
    "code-review",
    "matrix-reasoning",
    "analogy-pairs",
    "true-or-false",
    "venn-sort",
    "logic-grid",
    "logic-story",
    "number-pyramid",
    "magic-square",
    "mini-sudoku",
    "symbol-equation",
    "balance-scale",
    "function-machine",
    "count-and-compare",
    "word-search",
}


# Band exclusions, stated once. A whitelist built by subtraction says what
# was *decided*; `list(ALL_BLOCKS)` said only "whatever exists today", which
# is how the 7-9 band silently acquired thirty coding blocks the day they
# were written, grammar books included.
_TOO_HARD_FOR_7_9 = {"logic-grid"}

_TOO_YOUNG_FOR_10_12 = {
    "celebrate-done",       # a sticker page for a twelve-year-old
    "trace",                # pencil-control practice
    "count-objects",
    "count-and-compare",
    "mirror-draw",
    "sequence-cards",       # absolute arrows; this band gets the robot
    "loop-count",
}


@dataclass(frozen=True)
class AgeProfile:
    band: str
    root_in: float          # anchors the em scale in absolute print units
    line_height: float
    icon_in: float          # step 0
    icon_in_small: float    # step 1, used by the density ladder
    block_gap_in: float
    frame_radius_em: float
    frame_stroke_em: float
    answer_line_gap_in: float
    trace_chars: int         # characters that fit on one dashed trace line
    decoration: str         # playful | moderate | clean
    blocks: list[str] = field(default_factory=list)
    words_per_page: str = ""

    # Filled in by scaled_for(). Block renderers need the page geometry to
    # size anything that has to fill space — without it a renderer can only
    # guess, and its guess is always the 6x9 one.
    trim_label: str = "6x9"
    content_w_in: float = 5.0
    content_h_in: float = 8.2
    slot_h_in: float = 4.1   # height one block can expect on this trim
    tray_rows: float = 2.7   # icon-tray height cap, in icon heights

    def scaled_for(self, trim) -> "AgeProfile":
        """Return a copy tuned for the given TrimSpec.

        This used to multiply by the raw geometry ratios (width_ratio 1.46,
        height_ratio 1.22 at 8.5x11). That is where the "6x9 blown up" look
        came from: icons grew 46% while the type stayed at 100%, so a page of
        stars read as clip art next to 13pt text. The scales now live on the
        TrimSpec and are chosen, not computed.

        `icon_in_large` is the top rung of the fill ladder, not a size any
        page starts at.
        """
        if self.trim_label == trim.label:
            return self                      # already scaled; never twice
        return replace(
            self,
            trim_label=trim.label,
            content_w_in=round(trim.content_w, 3),
            content_h_in=round(trim.content_h, 3),
            slot_h_in=round(trim.content_h / max(1, trim.blocks_min), 3),
            tray_rows=trim.tray_rows,
            root_in=round(self.root_in * trim.root_scale, 4),
            icon_in=round(self.icon_in * trim.icon_scale, 3),
            icon_in_small=round(self.icon_in_small * trim.icon_scale, 3),
            block_gap_in=round(self.block_gap_in * trim.gap_scale, 3),
            answer_line_gap_in=round(self.answer_line_gap_in * trim.gap_scale, 3),
            trace_chars=max(8, int(round(self.trace_chars * trim.trace_char_scale))),
        )

    @property
    def icon_in_large(self) -> float:
        """One step UP from the base icon, used by the fill ladder."""
        return round(self.icon_in * 1.3, 3)

    @property
    def css_vars(self) -> dict[str, str]:
        return {
            "--root-size": f"{self.root_in}in",
            "--lh": f"{self.line_height}",
            "--icon": f"{self.icon_in}in",
            "--icon-small": f"{self.icon_in_small}in",
            "--icon-large": f"{self.icon_in_large}in",
            "--icon-stroke": "",  # filled in by css.py from config
            "--block-gap": f"{self.block_gap_in}in",
            "--frame-radius": f"{self.frame_radius_em}em",
            "--frame-stroke": f"{self.frame_stroke_em}em",
            "--answer-gap": f"{self.answer_line_gap_in}in",
        }


PROFILES: dict[str, AgeProfile] = {
    "4-6": AgeProfile(
        band="4-6",
        root_in=0.235,          # ~16.9pt
        line_height=1.55,
        icon_in=0.55,
        icon_in_small=0.44,
        block_gap_in=0.26,
        frame_radius_em=0.9,
        frame_stroke_em=0.13,
        answer_line_gap_in=0.42,
        trace_chars=15,
        decoration="playful",
        words_per_page="very few",
        blocks=[
            "trace",
            "count-objects",
            "draw-frame",
            "match-columns",
            "sort-boxes",
            "sequence-fill",
            "maze-path",
            "spot-the-difference",
            "spinner-choice",
            "sequence-cards",
            "follow-the-arrows",
            "debug-the-path",
            "pattern-repeat",
            "same-or-different-path",
            "maze-arrows",
            "sort-by-rule",
            "count-the-steps",
            "what-comes-next",
            "match-action-result",
            "odd-one-out",
            "build-the-order",
            "loop-count",
            "path-choice",
            "celebrate-done",
            # Reasoning a five-year-old can actually do: no reading, no
            # two-step rules. `what-comes-next` and `odd-one-out` are already
            # in this list above. The rest of the puzzle set is deliberately
            # withheld from this band rather than trusted to the prompt.
            "count-and-compare",
            "mirror-draw",
        ],
    ),
    "7-9": AgeProfile(
        band="7-9",
        root_in=0.180,          # ~13.0pt
        line_height=1.5,
        icon_in=0.42,
        icon_in_small=0.34,
        block_gap_in=0.22,
        frame_radius_em=0.7,
        frame_stroke_em=0.1,
        answer_line_gap_in=0.34,
        trace_chars=21,
        decoration="moderate",
        words_per_page="short sentences",
        # Everything except the deduction grid, which needs a child who can
        # hold three negatives in their head at once.
        blocks=[b for b in ALL_BLOCKS if b not in _TOO_HARD_FOR_7_9],
    ),
    "10-12": AgeProfile(
        band="10-12",
        root_in=0.155,          # ~11.2pt
        line_height=1.45,
        icon_in=0.34,
        icon_in_small=0.28,
        block_gap_in=0.20,
        frame_radius_em=0.5,
        frame_stroke_em=0.09,
        answer_line_gap_in=0.30,
        trace_chars=27,
        decoration="clean",
        words_per_page="paragraphs allowed",
        blocks=[b for b in ALL_BLOCKS if b not in _TOO_YOUNG_FOR_10_12],
    ),
}


for _band, _p in PROFILES.items():
    if len(set(_p.blocks)) != len(_p.blocks):
        raise RuntimeError(f"band {_band} lists a block twice: "
                           f"{sorted({b for b in _p.blocks if _p.blocks.count(b) > 1})}")


def get_profile(band: str) -> AgeProfile:
    try:
        return PROFILES[band]
    except KeyError:
        raise ValueError(
            f"unknown age band {band!r}; built bands are {sorted(PROFILES)}"
        ) from None


def band_for_age(age: str | int) -> str:
    """Map a loose age or grade input onto a built band."""
    s = str(age).lower().strip()
    digits = [int(t) for t in "".join(c if c.isdigit() else " " for c in s).split()]
    if "grade" in s or "st" in s or "nd" in s or "rd" in s or "th" in s:
        # grade N -> roughly age N+5
        if digits:
            digits = [d + 5 for d in digits]
    if not digits:
        raise ValueError(f"cannot read an age out of {age!r}")
    lo = min(digits)
    if lo <= 6:
        return "4-6"
    if lo <= 9:
        return "7-9"
    return "10-12"
