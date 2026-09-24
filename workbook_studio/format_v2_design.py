"""Design tokens for Book Format V2 layout revision 2.

A Book Format names its reader age band; the book's trim is chosen per
project.  Together they select one fixed token set: text sizes by role,
writing-line and answer-box sizes, picture/icon sizes and spacing.  Block
packages only ever name a token (``body``, ``md`` ...); Studio decides what
the token measures, so one block prints at a size suited to a 5-year-old in
one format and to a 13-year-old in another.

Band 7-9 on 6x9 reproduces the fixed token sizes published before age bands
existed, so a block proved then is measured identically in that band.
"""
from __future__ import annotations

from dataclasses import dataclass

from kidsbook import config as C


AGE_BANDS = ("4-6", "7-9", "10-11", "12-14")
DEFAULT_AGE_BAND = "7-9"
AGE_BAND_LABELS = {
    "4-6": "Ages 4-6 (preschool to kindergarten)",
    "7-9": "Ages 7-9 (grades 1-3)",
    "10-11": "Ages 10-11 (grades 4-5)",
    "12-14": "Ages 12-14 (grades 6-8)",
}
BLOCK_STYLES = ("card", "outline", "plain")
DEFAULT_BLOCK_STYLE = "card"

FONT_ROLES = ("caption", "body", "label", "heading")
SIZE_STEPS = ("xs", "sm", "md", "lg", "xl")
SPACE_STEPS = ("xs", "sm", "md", "lg")


@dataclass(frozen=True)
class BandScale:
    """Sizes in points on a 6x9 page."""

    caption: float
    body: float
    label: float
    heading: float
    instruction: float
    page_title: float
    line_height: float
    line_min: float          # height of one writing line
    line_pitch: float        # the most one line may spread to
    cell: float              # letter/answer cell minimum side
    area: float              # answer/drawing area minimum height


BAND_SCALES: dict[str, BandScale] = {
    "4-6": BandScale(caption=11, body=16, label=18, heading=22, instruction=16,
                     page_title=16, line_height=1.3, line_min=30, line_pitch=50,
                     cell=36, area=48),
    "7-9": BandScale(caption=9, body=13, label=15, heading=18, instruction=13,
                     page_title=14, line_height=1.25, line_min=22, line_pitch=40,
                     cell=28, area=36),
    "10-11": BandScale(caption=8.5, body=11.5, label=13, heading=16, instruction=12,
                       page_title=13, line_height=1.25, line_min=20, line_pitch=32,
                       cell=24, area=32),
    "12-14": BandScale(caption=8, body=11, label=12.5, heading=15, instruction=11.5,
                       page_title=12.5, line_height=1.25, line_min=18, line_pitch=28,
                       cell=22, area=30),
}

# How each trim scales the 6x9 sizes.  Chosen, not computed from the page
# ratio: a larger page gets somewhat larger type and noticeably more room.
TRIM_SCALES = {
    "6x9": {"text": 1.0, "title": 1.0, "line": 1.0, "art": 1.0, "space": 1.0},
    "8.5x11": {"text": 1.08, "title": 1.2, "line": 1.1, "art": 1.18, "space": 1.2},
}

ICON_POINTS = {"xs": 18, "sm": 28, "md": 42, "lg": 60, "xl": 90}
PICTURE_POINTS = {"xs": 36, "sm": 54, "md": 72, "lg": 96, "xl": 144}
SPACE_POINTS = {"xs": 3, "sm": 6, "md": 10, "lg": 16}
WRITING_GAP_POINTS = 12
FOLIO_RATIO = 1.7
HEADER_PAD_PT = 4
HEADER_GAP_IN = 0.08


def _half(value: float) -> float:
    """Round to the nearest half point so generated CSS stays readable."""
    return round(value * 2) / 2


def require_band(band: str) -> BandScale:
    if band not in BAND_SCALES:
        raise ValueError(f"unknown age band {band!r}; choose one of {', '.join(AGE_BANDS)}")
    return BAND_SCALES[band]


@dataclass(frozen=True)
class DesignTokens:
    """Every measured size for one age band on one trim, in points."""

    band: str
    trim: str
    fonts: dict[str, float]
    instruction: float
    page_title: float
    line_height: float
    line_min: float
    line_pitch: float
    cell: float
    area: float
    icons: dict[str, float]
    pictures: dict[str, float]
    space: dict[str, float]
    writing_gap: float

    @property
    def folio(self) -> float:
        return _half(self.page_title * FOLIO_RATIO)

    @property
    def header_in(self) -> float:
        """Height of the page-title band plus the gap below it, in inches."""
        return round((self.folio + HEADER_PAD_PT) / 72 + HEADER_GAP_IN, 3)

    def css_variables(self) -> str:
        values = {f"--fv2-font-{name}": size for name, size in self.fonts.items()}
        values.update({
            "--fv2-instruction": self.instruction,
            "--fv2-line-min": self.line_min,
            "--fv2-line-pitch": self.line_pitch,
            "--fv2-cell": self.cell,
            "--fv2-area": self.area,
            "--fv2-writing-gap": self.writing_gap,
        })
        values.update({f"--fv2-icon-{name}": size for name, size in self.icons.items()})
        values.update({f"--fv2-picture-{name}": size for name, size in self.pictures.items()})
        values.update({f"--fv2-space-{name}": size for name, size in self.space.items()})
        declarations = ";".join(f"{name}:{size:g}pt" for name, size in values.items())
        return f"{declarations};--fv2-line-height:{self.line_height:g}"

    def line_cap(self, count: int) -> float:
        """Most height a writing_lines node of ``count`` lines may take."""
        return count * self.line_pitch + (count - 1) * self.writing_gap

    def as_dict(self) -> dict[str, object]:
        return {
            "band": self.band, "trim": self.trim, "fonts_pt": dict(self.fonts),
            "instruction_pt": self.instruction, "page_title_pt": self.page_title,
            "writing_line_min_pt": self.line_min, "writing_line_max_pitch_pt": self.line_pitch,
            "writing_line_gap_pt": self.writing_gap, "answer_cell_min_pt": self.cell,
            "answer_area_min_pt": self.area, "icon_sizes_pt": dict(self.icons),
            "picture_sizes_pt": dict(self.pictures), "padding_and_gap_pt": dict(self.space),
        }


def tokens(band: str, trim: str) -> DesignTokens:
    scale = require_band(band)
    C.get_trim(trim)
    factor = TRIM_SCALES[trim]
    return DesignTokens(
        band=band, trim=trim,
        fonts={role: _half(getattr(scale, role) * factor["text"]) for role in FONT_ROLES},
        instruction=_half(scale.instruction * factor["text"]),
        page_title=_half(scale.page_title * factor["title"]),
        line_height=scale.line_height,
        line_min=_half(scale.line_min * factor["line"]),
        line_pitch=_half(scale.line_pitch * factor["line"]),
        cell=_half(scale.cell * factor["line"]),
        area=_half(scale.area * factor["line"]),
        icons={name: _half(size * factor["art"]) for name, size in ICON_POINTS.items()},
        pictures={name: _half(size * factor["art"]) for name, size in PICTURE_POINTS.items()},
        space={name: _half(size * factor["space"]) for name, size in SPACE_POINTS.items()},
        writing_gap=_half(WRITING_GAP_POINTS * factor["space"]),
    )

