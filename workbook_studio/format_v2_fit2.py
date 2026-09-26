"""Book Formats with ``page_model.block_fit: "fill-2"``.

Version 2 of "fill" (``format_v2_fit``).  Blocks still grow to fill their
space, and new Book Format versions also get:

- **centred part-filled rows**: when a block repeats items in columns and the
  last row has fewer items than columns (3 pictures in a row of 5), that row
  is centred instead of starting at the left and leaving the right empty.
  Item widths and gaps stay exactly as they were;
- **text the book font can print**: the plan's section titles, the
  introduction and every content page are refused, with a plain message the
  writing AI can act on, if they use a character the book's fonts have no
  glyph for (an arrow, an emoji).  Otherwise the browser would substitute
  another font and the book would fail its final print check.

This lives in its own file on purpose: a book is pinned to the source file of
its runtime class, so books made with "fill" formats keep printing as before.
"""
from __future__ import annotations

import html
import io
from html.parser import HTMLParser

from fontTools.ttLib import TTFont

from .format_v2_fit import FillBookTitleFormatV2Runtime, FillFormatV2Runtime
from .models import Stage, StudioError

BLOCK_FIT = "fill-2"
MAX_REPEAT_COLUMNS = 6


def centred_rows_css() -> str:
    """Centre the last row of a repeat that has fewer items than columns.

    Each column becomes two half-columns and every item spans two, so widths
    and gaps are unchanged; the first item of a short last row starts as many
    half-columns in as the row is short, which centres it exactly.  A picture
    or icon narrower than its cell sits in the middle of it (boxes and cards
    still fill their cells).
    """
    rules = [".fv2-r2 .wbp-repeat > :is(.wbp-icon, .wbp-picture, .wbp-clock-face)"
             "{justify-self:center}"]
    for columns in range(2, MAX_REPEAT_COLUMNS + 1):
        repeat = f'.fv2-r2 .wbp-repeat[data-columns="{columns}"]'
        rules.append(f"{repeat}{{grid-template-columns:repeat({columns * 2},minmax(0,1fr))}}")
        rules.append(f"{repeat} > *{{grid-column:span 2}}")
        for items in range(1, columns):
            rules.append(f"{repeat} > :nth-child({columns}n+1):nth-last-child({items})"
                         f"{{grid-column:{columns - items + 1} / span 2}}")
    return "\n".join(rules)


class _Text(HTMLParser):
    """Collects the printed text of rendered block markup."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script"):
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in ("style", "script") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def printed_text(markup: str) -> str:
    parser = _Text()
    parser.feed(markup)
    parser.close()
    return html.unescape("".join(parser.parts))


def missing_characters(text: str, font_characters: frozenset[int]) -> str:
    """The characters of ``text``, in order, the font has no glyph for."""
    return "".join(dict.fromkeys(
        character for character in text
        if not character.isspace() and ord(character) not in font_characters))


def _advice(missing: str) -> str:
    return (f"The book font cannot print these characters: {' '.join(missing)}. "
            "Use plain letters, numbers and everyday punctuation instead (write 'then' or "
            "'to' for an arrow, and leave out emoji and special symbols).")


class _Fill2:
    """Centred part-filled rows and font-safe text; mixed into a fill runtime."""

    block_fit = BLOCK_FIT

    def _font_characters(self, role: str) -> frozenset[int]:
        cache = self.__dict__.setdefault("_font_character_cache", {})
        if role not in cache:
            font = self.fonts[(str(self.manifest["fonts"][role]["id"]),
                               int(self.manifest["fonts"][role]["version"]))]
            characters: set[int] = set()
            for data in (font.regular, font.bold):
                if data:
                    with TTFont(io.BytesIO(data), lazy=True) as face:
                        characters.update(face.getBestCmap() or {})
            cache[role] = frozenset(characters)
        return cache[role]

    def _content_characters(self) -> frozenset[int]:
        # Block text prints in the body font, and block headings in the heading font.
        return self._font_characters("body") & self._font_characters("heading")

    def _shared_prompt(self, meta: dict) -> str:
        return super()._shared_prompt(meta) + (
            "Write only plain letters, numbers and everyday punctuation: no emoji, arrows or "
            "special symbols. The book font cannot print them.\n")

    def _validate_plan(self, data: dict, meta: dict) -> dict:
        data = super()._validate_plan(data, meta)
        heading = self._font_characters("heading")
        for entry in data["pages"]:
            missing = missing_characters(entry["title"], heading)
            if missing:
                raise StudioError(
                    "invalid_response",
                    f"Plan page {entry['page']} has a section title the book font cannot print.",
                    details=(_advice(missing),), stage=Stage.PLAN)
        return data

    def _validate_intro(self, data: dict) -> dict:
        data = super()._validate_intro(data)
        missing = (missing_characters(data["heading"], self._font_characters("heading"))
                   + missing_characters("".join(data["paragraphs"]),
                                        self._font_characters("body")))
        if missing:
            raise StudioError("invalid_response",
                              "The introduction uses characters the book font cannot print.",
                              details=(_advice("".join(dict.fromkeys(missing))),),
                              stage=Stage.INTRO)
        return data

    def _validate_batch(self, data: dict, expected: list[dict], trim: str) -> dict:
        data = super()._validate_batch(data, expected, trim)
        characters = self._content_characters()
        for entry in data["pages"]:
            for slot in entry["slots"]:
                markup = self.blocks.render(slot["block"]["id"], slot["content"])
                missing = missing_characters(printed_text(markup), characters)
                if missing:
                    raise StudioError(
                        "invalid_response",
                        f"Check content page {entry['page']}, slot {slot['slot']}.",
                        details=(_advice(missing),), stage=Stage.CONTENT)
        return data

    def _html_revision_2(self, meta: dict, plan: dict, intro: dict, pages: list[dict],
                         extra_css: str = "") -> str:
        css = centred_rows_css()
        return super()._html_revision_2(meta, plan, intro, pages,
                                        f"{extra_css}\n{css}" if extra_css else css)


class Fill2FormatV2Runtime(_Fill2, FillFormatV2Runtime):
    """Blocks fill their slots; short rows are centred; text is font-safe."""


class Fill2BookTitleFormatV2Runtime(_Fill2, FillBookTitleFormatV2Runtime):
    """As Fill2FormatV2Runtime, for books that upload their own title page."""
