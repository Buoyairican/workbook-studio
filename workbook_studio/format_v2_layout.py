"""Page geometry and front-matter rules for Book Format V2 layout revisions.

A Book Format pins its layout revision in ``page_model.layout_revision``.
Formats published before revisions existed have no field and use revision 1,
whose output is frozen.  Revision 2 is the current page design:

- every content page prints its section title and page number in a header
  band, and the fifteen slot units share the height left below it;
- the front matter is a title page, the full copyright text, a contents list
  that runs to as many pages as the sections need, and the introduction;
- block packages use the revision-2 fill rules in ``block_packages``.

Block Lab, the block print proof, the whole-format proof and the book build
all read slot sizes from this module, so a block is measured in exactly the
box it will print in.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from kidsbook import config as C

from .format_v2_design import DEFAULT_AGE_BAND, tokens


LEGACY_LAYOUT_REVISION = 1
CURRENT_LAYOUT_REVISION = 2
LAYOUT_REVISIONS = (LEGACY_LAYOUT_REVISION, CURRENT_LAYOUT_REVISION)

PAGE_UNITS = 15
# Inset inside the KDP content box so anti-aliased ink never touches a margin.
PAGE_INSET_IN = 0.08
# Studio's default "space between blocks"; Block Lab measures with it.
DEFAULT_SLOT_PADDING_PT = 6

MAX_PAGE_TITLE_CHARS = 40
MIN_PAGE_TITLE_CHARS = 3

# Contents rows that fit one page below the "Contents" heading.
CONTENTS_ROWS_PER_PAGE = {"6x9": 20, "8.5x11": 24}
# KDP rejects paperbacks shorter than this.
MINIMUM_PHYSICAL_PAGES = 24

_GENERIC_TITLE = re.compile(
    r"(?:activity|page|lesson|exercise|worksheet|section|practice|untitled|title|"
    r"part|unit|day|task)\s*(?:#|no\.?|number)?\s*\d*",
    re.IGNORECASE,
)


def layout_revision(manifest: Mapping[str, object]) -> int:
    """Return the pinned layout revision of a validated format manifest."""
    page_model = manifest.get("page_model")
    if isinstance(page_model, Mapping):
        value = page_model.get("layout_revision", LEGACY_LAYOUT_REVISION)
        if type(value) is int and value in LAYOUT_REVISIONS:
            return value
    raise ValueError("the Book Format has no valid layout revision")


def _require_revision(revision: int) -> None:
    if revision not in LAYOUT_REVISIONS:
        raise ValueError(f"unsupported layout revision: {revision!r}")


def header_band_in(trim: str, revision: int, band: str = DEFAULT_AGE_BAND) -> float:
    """Height of the page-title band (title, page number, rule and gap)."""
    _require_revision(revision)
    C.get_trim(trim)
    return tokens(band, trim).header_in if revision >= 2 else 0.0


def slot_grid_in(trim: str, revision: int,
                 band: str = DEFAULT_AGE_BAND) -> tuple[float, float]:
    """Width and height of the fifteen-unit slot grid on one content page."""
    box = C.get_trim(trim)
    width = box.content_w - 2 * PAGE_INSET_IN
    height = box.content_h - 2 * PAGE_INSET_IN - header_band_in(trim, revision, band)
    return width, height


def block_box_in(trim: str, units: int, *, revision: int, band: str = DEFAULT_AGE_BAND,
                 padding_pt: int = DEFAULT_SLOT_PADDING_PT) -> tuple[float, float]:
    """The box a block's content prints in: one slot minus its padding."""
    if units not in (3, 5, 15):
        raise ValueError(f"unsupported block size: {units!r} units")
    width, height = slot_grid_in(trim, revision, band)
    padding = padding_pt / 72
    return width - 2 * padding, height * units / PAGE_UNITS - 2 * padding


def page_title_problem(title: object) -> str | None:
    """Why a revision-2 page title cannot be printed, or None when it can."""
    if not isinstance(title, str):
        return "needs a section title"
    text = title.strip()
    if not MIN_PAGE_TITLE_CHARS <= len(text) <= MAX_PAGE_TITLE_CHARS:
        return (f"needs a section title of {MIN_PAGE_TITLE_CHARS} to "
                f"{MAX_PAGE_TITLE_CHARS} characters")
    if any(character in text for character in "\r\n\t<>{}[]"):
        return "needs a plain one-line section title"
    if _GENERIC_TITLE.fullmatch(text) or not any(character.isalpha() for character in text):
        return f"needs a real section title that names the skill, not '{text}'"
    return None


@dataclass(frozen=True)
class Section:
    """A run of consecutive content pages that share one title."""

    title: str
    first_content_page: int
    last_content_page: int


@dataclass(frozen=True)
class FrontMatter:
    """Page counts for a revision-2 book; physical numbers are 1-based."""

    sections: tuple[Section, ...]
    contents_pages: int
    blank_after_intro: int
    content_pages: int
    blank_at_end: int

    @property
    def front_pages(self) -> int:
        # title, copyright, contents..., introduction, optional blank
        return 2 + self.contents_pages + 1 + self.blank_after_intro

    @property
    def physical_pages(self) -> int:
        return self.front_pages + self.content_pages + self.blank_at_end

    def physical_page(self, content_page: int) -> int:
        if not 1 <= content_page <= self.content_pages:
            raise ValueError(f"content page {content_page} is outside the book")
        return self.front_pages + content_page


def sections(titles: Sequence[str]) -> tuple[Section, ...]:
    result: list[Section] = []
    for number, title in enumerate(titles, 1):
        text = title.strip()
        if result and result[-1].title.casefold() == text.casefold():
            last = result[-1]
            result[-1] = Section(last.title, last.first_content_page, number)
        else:
            result.append(Section(text, number, number))
    return tuple(result)


def front_matter(titles: Sequence[str], trim: str) -> FrontMatter:
    """Lay out a revision-2 book so its physical page count is even and legal."""
    C.get_trim(trim)
    runs = sections(titles)
    contents = max(1, math.ceil(len(runs) / CONTENTS_ROWS_PER_PAGE[trim]))
    front = 2 + contents + 1
    blank_after_intro = front % 2
    total = front + blank_after_intro + len(titles)
    blank_at_end = total % 2
    total += blank_at_end
    if total < MINIMUM_PHYSICAL_PAGES:
        blank_at_end += MINIMUM_PHYSICAL_PAGES - total
    return FrontMatter(runs, contents, blank_after_intro, len(titles), blank_at_end)
