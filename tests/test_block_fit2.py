"""Book Formats with block_fit "fill-2": centred part-filled rows and font-safe text.

"fill-2" formats keep everything "fill" does, and also centre a repeat's
short last row and refuse plan, introduction or content text that the book's
fonts cannot print.  Books made with "fill" formats keep their runtime file.
"""
from __future__ import annotations

import copy
import inspect

import pytest

from kidsbook.fit import browser
from workbook_studio.format_v2_fit import FillBookTitleFormatV2Runtime, FillFormatV2Runtime
from workbook_studio.format_v2_fit2 import (
    Fill2BookTitleFormatV2Runtime, Fill2FormatV2Runtime, missing_characters, printed_text,
)
from workbook_studio.models import StudioError

import test_block_fit as fit
import test_format_v2_runtime as base
from test_format_v2_layout_revision import INTRO, titled_plan


def _repeat_row():
    """Up to five framed icons in a five-column repeat."""
    icons = {"type": "array", "minItems": 1, "maxItems": 5, "items": {
        "type": "string", "minLength": 1, "maxLength": 10, "enum": ["apple"]}}
    return fit._package("icon-count", "one_third", {
        "type": "repeat", "source": "icons", "columns": 5, "style": {"gap": "sm"},
        "template": {"type": "icon", "source": "$item", "style": {"icon_size": "md"}}},
        {"icons": icons}, {"icons": ["apple"] * 3}, icons=[fit.APPLE])


def _runtime(packages, cls=Fill2FormatV2Runtime):
    runtime = fit._fill_runtime(packages, cls)
    return runtime


def test_fill_2_runtimes_live_in_their_own_file():
    fill2 = inspect.getsourcefile(Fill2FormatV2Runtime)
    assert inspect.getsourcefile(Fill2BookTitleFormatV2Runtime) == fill2
    assert fill2 != inspect.getsourcefile(FillFormatV2Runtime)
    assert issubclass(Fill2BookTitleFormatV2Runtime, FillBookTitleFormatV2Runtime)


_ROWS = r"""() => [...document.querySelectorAll('.format-slot')].map(slot => {
  const body = slot.querySelector('.wbp-repeat').getBoundingClientRect();
  const items = [...slot.querySelectorAll('.wbp-repeat > *')].map(node => node.getBoundingClientRect());
  return {left: items[0].left - body.left, right: body.right - items[items.length - 1].right,
          width: items[0].width, count: items.length};
})"""


@pytest.mark.parametrize("trim", ["6x9", "8.5x11"])
def test_a_short_last_row_is_centred_with_unchanged_item_widths(trim):
    package = _repeat_row()
    packages = {(package.id, 1): package}
    centred = fit._document(_runtime(packages), trim)
    plain = fit._document(_runtime(packages, FillFormatV2Runtime), trim)
    with browser() as page:
        rows = {}
        for name, document in (("centred", centred), ("plain", plain)):
            page.set_content(document, wait_until="load")
            page.evaluate("() => document.fonts.ready")
            rows[name] = page.evaluate(_ROWS)
    for new, old in zip(rows["centred"], rows["plain"]):
        assert new["count"] == old["count"] == 3
        assert old["right"] > old["left"] + 50                 # "fill" leaves the right empty
        assert new["left"] == pytest.approx(new["right"], abs=1.5)   # "fill-2" centres it
        # The same fill size applies to both, so only the placement differs.
        assert new["width"] == pytest.approx(old["width"], abs=0.5)


def test_text_the_book_font_cannot_print_is_refused_at_every_stage():
    book = _runtime(base.packages())
    assert printed_text('<p class="x">a &amp; b<style>.x{}</style></p>') == "a & b"
    assert missing_characters("Go → now ★", book._content_characters()) == "→★"
    assert "no emoji, arrows or special symbols" in book._shared_prompt(base.meta())

    plan = titled_plan()
    book._validate_plan(copy.deepcopy(plan), base.meta())
    starred = copy.deepcopy(plan)
    starred["pages"][0]["title"] = "Short A Words ★"
    with pytest.raises(StudioError) as error:
        book._validate_plan(starred, base.meta())
    assert error.value.stage.value == "plan" and "★" in error.value.details[0]

    book._validate_intro(copy.deepcopy(INTRO))
    with pytest.raises(StudioError) as error:
        book._validate_intro({**INTRO, "paragraphs": ["Have fun \U0001F600"]})
    assert "\U0001F600" in error.value.details[0]

    batch = base.content_for(plan["pages"][:8])
    book._validate_batch(copy.deepcopy(batch), plan["pages"][:8], "6x9")
    batch["pages"][2]["slots"][0]["content"]["instruction"] = "Cat → hat"
    with pytest.raises(StudioError) as error:
        book._validate_batch(batch, plan["pages"][:8], "6x9")
    assert error.value.message == "Check content page 3, slot 1."
    assert "cannot print these characters: →" in error.value.details[0]


def test_compiled_fill_2_formats_use_the_fill_2_runtimes_and_pass_the_proof(tmp_path):
    category, style = fit._publish(tmp_path / "own-title", title_page={"mode": "book-pdf"},
                                   block_fit="fill-2")
    assert type(category.runtime) is Fill2BookTitleFormatV2Runtime
    category, style = fit._publish(tmp_path / "dynamic", block_fit="fill-2")
    assert type(category.runtime) is Fill2FormatV2Runtime
    result = fit.proof_format(category, style)
    assert {trim: value["pages"] for trim, value in result["trims"].items()} == {
        "6x9": 24, "8.5x11": 24}
