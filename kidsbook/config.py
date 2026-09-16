"""Hard constants compiled out of ayoub0.docx.

Nothing in this module is ever chosen by a model. Changing a value here
changes every book the pipeline will ever produce.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------- paths
PKG_DIR = Path(__file__).resolve().parent
ROOT_DIR = PKG_DIR.parent
ASSETS_DIR = ROOT_DIR / "assets"
ICON_DIR = ASSETS_DIR / "icons"
FONT_DIR = ASSETS_DIR / "fonts"
PROMPT_DIR = PKG_DIR / "prompts"

# ------------------------------------------------------------- geometry

# KDP gutter (inside margin) minimums by page count.
# Source: KDP paperback content guidelines. These are rejection floors,
# not targets — books should keep headroom above them.
_KDP_GUTTER_TABLE: list[tuple[int, float]] = [
    (24,  0.375),
    (151, 0.500),
    (301, 0.625),
    (501, 0.750),
    (701, 0.875),
]


def kdp_min_gutter(page_count: int) -> float:
    """Return the KDP minimum inside margin for the given page count."""
    result = 0.375
    for threshold, gutter in _KDP_GUTTER_TABLE:
        if page_count >= threshold:
            result = gutter
    return result


@dataclass(frozen=True)
class TrimSpec:
    """All physical geometry AND layout policy for one KDP trim size.

    Geometry alone is not enough. A trim that is 78% larger in area is not
    the same book printed bigger: it holds more blocks, wants a longer
    writing line, and needs a shorter text measure than its own page width.
    Those are policy, not arithmetic, so they are set here per trim and
    never derived from a ratio.
    """
    label: str
    trim_w: float
    trim_h: float
    margin_top: float
    margin_bottom: float
    margin_inside: float
    margin_outside: float
    mirror: bool = True

    # ---------------------------------------------------------- layout policy
    blocks_min: int = 2
    blocks_max: int = 2
    """How many blocks a page carries at this trim. A range, not a number:
    four light blocks and three heavy ones both fill 8.5x11, and forcing one
    fixed count would either overflow the heavy pages or starve the light
    ones. `budget.py` decides which count a given mix is allowed.

    6x9 allows 1 because several blocks (mazes, grids, spinners, the
    command-sequence family) measure 6.1-6.8in on their own. Against a
    7.544in ceiling that leaves under 1in of headroom, which is less than
    the smallest block in the catalogue -- so at a hard minimum of 2 those
    blocks had zero valid partners and the planner could never place them.
    Nothing else is needed to stop a lone tip-callout getting a page to
    itself: the budget FLOOR already rejects any single block that cannot
    fill the page (see budget.limits), so only genuinely page-sized blocks
    pass the solo check."""

    measure_in: float | None = None
    """Max line length for prose. None = full content width. A 7.3in line of
    13pt Comic Neue is ~95 characters, roughly twice a readable measure, and
    is the single strongest 'stretched 6x9' signal on the page."""

    tray_rows: float = 2.7
    """Icon-tray height cap, in icon heights."""

    min_fill: float = 0.86
    """Below this fraction of the printable height, the fill ladder runs."""

    max_air: float = 0.16
    """Largest empty band allowed inside a single block, as a fraction of the
    printable height. A grown block always reports 100% fill even when its ink
    sits in a strip at the top, so fill alone cannot see the hole."""

    root_scale: float = 1.0
    icon_scale: float = 1.0
    gap_scale: float = 1.0
    trace_char_scale: float = 1.0
    """Explicit per-trim type/space tuning. Deliberately NOT width_ratio:
    scaling icons by 1.46 while the type stays at 1.0 is what makes a
    scaled-up page look like clip art."""

    @property
    def content_w(self) -> float:
        return self.trim_w - self.margin_inside - self.margin_outside

    @property
    def content_h(self) -> float:
        return self.trim_h - self.margin_top - self.margin_bottom

    @property
    def width_ratio(self) -> float:
        """Horizontal scale factor relative to the 6x9 reference trim."""
        return self.content_w / TRIMS["6x9"].content_w

    @property
    def height_ratio(self) -> float:
        """Vertical scale factor relative to the 6x9 reference trim."""
        return self.content_h / TRIMS["6x9"].content_h

    def summary(self) -> str:
        return (f"{self.trim_w}x{self.trim_h}in, "
                f"margins T{self.margin_top} B{self.margin_bottom} "
                f"I{self.margin_inside} O{self.margin_outside}, "
                f"content {self.content_w:.2f}x{self.content_h:.2f}in")


TRIMS: dict[str, TrimSpec] = {
    # Reference trim. Every value below is the one the book was designed at.
    "6x9": TrimSpec(
        label="6x9",
        trim_w=6.0, trim_h=9.0,
        margin_top=0.4, margin_bottom=0.4,
        margin_inside=0.5, margin_outside=0.5,
        blocks_min=1, blocks_max=2,
        measure_in=None,          # 5.0in content width is already a fine measure
        tray_rows=2.7,
        min_fill=0.86,
        max_air=0.18,
    ),
    # 8.5x11 is 73.0in^2 of printable area against 41.0in^2 at 6x9: +78%.
    # Three blocks, a capped measure, and taller writing space — not a 1.46x
    # photocopy of the small page.
    #
    # The minimum is 1 rather than 3 for the same reason 6x9 allows 1: the
    # graphic-heavy blocks (mazes, walkable grids, spinners, the
    # command-sequence family) genuinely measure 7.6-8.4in at this trim —
    # they scale with the PAGE, not with the type, so root_scale badly
    # understated them (see budget.BLOCK_MIN_IN_BY_TRIM). Against a 9.11in
    # ceiling not even the lightest second block fits beside one, so at a
    # hard minimum of 3, or even 2, those blocks had no legal page anywhere.
    # The budget FLOOR (6.14in here) still stops small blocks taking a page:
    # only a block that genuinely fills the sheet passes the solo check.
    "8.5x11": TrimSpec(
        label="8.5x11",
        trim_w=8.5, trim_h=11.0,
        margin_top=0.55, margin_bottom=0.55,
        margin_inside=0.75, margin_outside=0.65,
        blocks_min=1, blocks_max=4,
        measure_in=5.6,
        tray_rows=4.2,
        min_fill=0.90,
        max_air=0.14,
        root_scale=1.06,          # 13.0pt -> 13.8pt at band 7-9
        icon_scale=1.18,          # not 1.46
        gap_scale=1.22,
        trace_char_scale=1.45,    # the writing line really is 45% longer
    ),
}

DEFAULT_TRIM = "6x9"


def get_trim(label: str) -> TrimSpec:
    try:
        return TRIMS[label]
    except KeyError:
        raise ValueError(
            f"unknown trim {label!r}; available: {sorted(TRIMS)}"
        ) from None


# ------------------------------------------------------------- palette
# Grayscale only. Body text is pure black; nothing shaded sits behind it.
INK = "#000000"
INK_SOFT = "#3d3d3d"
RULE = "#111111"
RULE_SOFT = "#8a8a8a"
GUIDE = "#b9b9b9"        # dashed practice guides
FILL_LABEL = "#e8e8e8"   # section-label pills only
FILL_BADGE = "#d5d5d5"
PAPER = "#ffffff"

# ---------------------------------------------------------------- type
FONT_STACK = '"Comic Neue", "Trebuchet MS", "DejaVu Sans", Arial, sans-serif'

# Controlled hierarchy, defined once, never by a model.
# (The docx forces every element to 1em for an app font-size slider that
# does not exist in this pipeline. See README "Deviations".)
EM_BODY = 1.0
EM_LABEL = 1.15
EM_HEADING = 1.4

# ---------------------------------------------------------------- icons
# Lucide is drawn on a 24px grid with a 2px stroke, which prints thin at
# 0.4in on cream POD paper. Raise here after checking a printed test sheet
# (scripts/icon_test_sheet.py).
ICON_STROKE = 2.75
ICON_LICENSE_LINE = "Icons by Lucide (lucide.dev), used under the ISC License."

# ---------------------------------------------------------------- models
MODEL_PLAN = "claude-opus-5"      # stage 1, one call per book
MODEL_CONTENT = "claude-sonnet-5"  # stage 2, one call per 8 pages
CONTENT_BATCH = 8
MAX_BATCH_RETRIES = 2

# ---------------------------------------------------------------- fitter
FIT_MAX_ROUNDS = 5          # length of the density ladder
FIT_TOLERANCE_PX = 1.0      # sub-pixel slack in the height comparison
FILL_MAX_ROUNDS = 3         # length of the fill ladder (underflow)

BLOCKS_PER_PAGE = 2
"""Reference value for the 6x9 trim. Anything trim-aware must call
`blocks_per_page()` instead — a hard-coded 2 is what forced the 8.5x11 page
to carry a 6x9 payload."""


def blocks_per_page(trim_label: str | None = None) -> tuple[int, int]:
    """(min, max) blocks on one page at this trim."""
    if trim_label is None:
        return (BLOCKS_PER_PAGE, BLOCKS_PER_PAGE)
    t = get_trim(trim_label)
    return (t.blocks_min, t.blocks_max)


def blocks_label(trim_label: str | None = None) -> str:
    lo, hi = blocks_per_page(trim_label)
    return str(lo) if lo == hi else f"{lo} to {hi}"
