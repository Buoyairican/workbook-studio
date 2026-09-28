"""Book Formats whose blocks fill their space (page_model.block_fit "fill").

Studio measures every block on its printed page and enlarges it as far as it
still fits: nothing may overflow, wrap, touch other text or change the page's
slot boxes, and writing space keeps its height.  Formats without the field
print exactly as before, from their own runtime file.
"""
from __future__ import annotations

import inspect
import json
import re

import pytest
from pypdf import PdfReader

from kidsbook.fit import browser
from workbook_studio.block_lab import build_block_ai_prompt
from workbook_studio.block_packages import validate_block_package
from workbook_studio.classic_blocks import classic_package
from workbook_studio.format_v2_book_title import BookTitleFormatV2Runtime
from workbook_studio.format_v2_catalog import (
    _proof_document, compile_format_record, format_v2_inventories, proof_format,
)
from workbook_studio.format_v2_fit import (
    SCALES, FillBookTitleFormatV2Runtime, FillFormatV2Runtime, apply_levels,
)
from workbook_studio.format_v2_runtime import FormatV2Runtime, RuntimeFont
from workbook_studio.format_v2_schema import (
    FormatV2ValidationError, format_v2_capabilities,
)
from workbook_studio.format_v2_store import FormatV2Store

import test_format_v2_catalog as catalog
import test_format_v2_runtime as base
from kidsbook import config as C
from test_book_title_pdf import _project, title_pdf
from test_format_v2_layout_revision import INTRO, _Service

APPLE = {"id": "apple", "version": 4}


def _package(identifier: str, size: str, layout: dict, properties: dict, fixture: dict,
             *, icons=(), shell=True) -> object:
    payload = base.package_payload(identifier, size, 10)
    payload["content_schema"]["properties"] = {
        "instruction": {"type": "string", "minLength": 1, "maxLength": 60}, **properties}
    payload["content_schema"]["required"] = ["instruction", *properties]
    payload["layout"] = layout
    payload["assets"]["icons"] = list(icons)
    payload["rules"]["assertions"] = []
    fixture = {"instruction": "Look carefully.", **fixture}
    payload["fixtures"] = {"minimum": fixture, "normal": fixture, "maximum": fixture}
    if shell:
        payload["shell"] = {"instruction": "instruction"}
    return validate_block_package(payload)


def _icon_rows():
    """Rows of framed icons, like a 'count and match' page."""
    icons = {"type": "array", "minItems": 4, "maxItems": 4, "items": {
        "type": "string", "minLength": 1, "maxLength": 10, "enum": ["apple"]}}
    return _package("icon-rows", "full", {
        "type": "stack", "style": {"gap": "md", "align": "center"}, "children": [
            {"type": "repeat", "source": "rows", "columns": 1, "style": {"gap": "lg"}, "template": {
                "type": "row", "style": {"gap": "sm", "align": "center", "justify": "center"},
                "children": [
                    {"type": "text", "source": "$item.label", "style": {"font_size": "label"}},
                    {"type": "repeat", "source": "$item.icons", "columns": 4, "style": {"gap": "xs"},
                     "template": {"type": "box", "style": {"border": "thin", "radius": "md",
                                                           "padding": "xs"},
                                  "children": [{"type": "icon", "source": "$item",
                                                "style": {"icon_size": "sm"}}]}}]}}]},
        {"rows": {"type": "array", "minItems": 1, "maxItems": 4, "items": {
            "type": "object", "additionalProperties": False, "required": ["label", "icons"],
            "properties": {"label": {"type": "string", "minLength": 1, "maxLength": 2},
                           "icons": icons}}}},
        {"rows": [{"label": letter, "icons": ["apple"] * 4} for letter in "ABCD"]},
        icons=[APPLE])


def _icon_and_lines():
    return _package("icon-and-lines", "one_third", {
        "type": "stack", "style": {"gap": "sm", "align": "center"}, "children": [
            {"type": "icon", "icon": "apple", "style": {"icon_size": "sm"}},
            {"type": "writing_lines", "count": 2, "line_style": "solid"}]},
        {}, {}, icons=[APPLE])


def _too_tall():
    return _package("too-tall", "one_fifth", {
        "type": "stack", "children": [{"type": "writing_lines", "count": 12,
                                       "line_style": "solid"}]}, {}, {})


def _classic():
    return validate_block_package(classic_package("odd-one-out", "full"))


def _fill_runtime(packages: dict, cls=FillFormatV2Runtime):
    payload = base.format_payload()
    payload["page_model"].update(layout_revision=2, block_fit="fill")
    payload["blocks"] = [{"ref": {"id": key[0], "version": 1}, "allowed_units": [package.units]}
                         for key, package in packages.items()]
    payload["progression"]["phases"][0]["block_ids"] = [key[0] for key in packages]
    font = RuntimeFont((C.FONT_DIR / "ComicNeue-Regular.ttf").read_bytes(),
                       (C.FONT_DIR / "ComicNeue-Bold.ttf").read_bytes())
    return cls(base.validated_format(payload, packages), packages, icon_pack=base.icon_pack(),
               icon_versions={"apple": 4}, fonts={("comic-neue", 2): font})


def _document(runtime, trim: str) -> str:
    plan, pages = [], []
    for package in runtime.packages.values():
        count = 15 // package.units
        block = {"id": package.id, "version": 1}
        number = len(plan) + 1
        plan.append({"page": number, "phase": "practice", "title": package.label,
                     "slots": [{"slot": slot, "units": package.units, "block": block}
                               for slot in range(1, count + 1)]})
        fixture = package.manifest()["fixtures"]["normal"]
        pages.append({"page": number, "slots": [
            {"slot": slot, "block": block, "content": fixture} for slot in range(1, count + 1)]})
    meta = {**base.meta(), "trim": trim, "title": "Fill test"}
    return runtime._html(meta, {"schema_version": 2, "pages": plan}, INTRO, pages)


def _levels(document: str) -> dict[str, set[tuple[str, int]]]:
    found: dict[str, set[tuple[str, int]]] = {}
    for tag in re.findall(r'<div class="format-slot [^>]*>', document):
        ref = re.search(r'data-block-ref="([^"@]+)@', tag)[1]
        level = re.search(r'data-fv2-(fit|zoom)="(\d+)"', tag)
        found.setdefault(ref, set()).add((level[1], int(level[2])) if level else ("none", 0))
    return found


_MEASURE = r"""() => {
  const box = node => { const rect = node.getBoundingClientRect(); return [rect.width, rect.height]; };
  const slots = [...document.querySelectorAll('.format-slot')].map(slot => ({
    ref: slot.dataset.blockRef, box: box(slot),
    icon: [...slot.querySelectorAll('.wbp-icon')].map(node => box(node)[0])[0] || 0,
    lines: [...slot.querySelectorAll('.wbp-writing-lines')].map(node => box(node)[1]),
    head: [...slot.querySelectorAll('.block-head')].map(node => box(node)[1]),
    rows: [...slot.querySelectorAll('.odd-item')].map(node => box(node)[0])[0] || 0,
  }));
  const pages = [...document.querySelectorAll('.page-inner')];
  const overflow = pages.filter(node => node.scrollHeight > node.clientHeight + 2
                                     || node.scrollWidth > node.clientWidth + 2).length;
  return {slots, overflow};
}"""


def _measure(document: str) -> dict:
    with browser() as page:
        page.set_content(document, wait_until="load")
        page.evaluate("() => document.fonts.ready")
        return page.evaluate(_MEASURE)


# --- format rules -----------------------------------------------------------------------

def test_schema_accepts_fill_only_with_the_current_page_design():
    payload = base.format_payload()
    payload["page_model"].update(layout_revision=2, block_fit="fill")
    assert base.validated_format(payload).manifest()["page_model"]["block_fit"] == "fill"
    for change, message in (({"block_fit": "stretch"}, "block_fit must be one of"),
                            ({"layout_revision": 1}, "needs layout_revision 2")):
        broken = base.format_payload()
        broken["page_model"].update({"layout_revision": 2, "block_fit": "fill", **change})
        with pytest.raises(FormatV2ValidationError, match=message):
            base.validated_format(broken)
    assert format_v2_capabilities()["block_fits"] == ["fill", "fill-2", "fill-3", "fill-4"]


def test_fill_runtimes_live_in_their_own_file():
    # Books are pinned to the source file of their runtime class, so earlier
    # formats' runtimes must not change when this one does.
    fill = inspect.getsourcefile(FillFormatV2Runtime)
    assert inspect.getsourcefile(FillBookTitleFormatV2Runtime) == fill
    assert fill not in {inspect.getsourcefile(FormatV2Runtime),
                        inspect.getsourcefile(BookTitleFormatV2Runtime)}
    assert issubclass(FillBookTitleFormatV2Runtime, BookTitleFormatV2Runtime)


def test_levels_are_written_only_into_slot_tags():
    document = ('<div class="format-slot format-units-15" data-slot="1">x</div>'
                '<div class="format-slot format-units-5" data-slot="2">y</div>')
    marked = apply_levels(document, [("fit", 3), ("zoom", 0)])
    assert marked == ('<div class="format-slot format-units-15" data-fv2-fit="3" data-slot="1">'
                      'x</div><div class="format-slot format-units-5" data-slot="2">y</div>')
    with pytest.raises(ValueError):
        apply_levels(document, [("fit", 3)])
    with pytest.raises(ValueError):
        apply_levels(document, [("fit", len(SCALES)), ("fit", 0)])


# --- measured pages ---------------------------------------------------------------------

@pytest.mark.parametrize("trim", ["6x9", "8.5x11"])
def test_blocks_grow_to_fill_their_space_without_changing_the_page(trim):
    packages = {(package.id, 1): package for package in
                (_icon_rows(), _icon_and_lines(), _too_tall(), _classic())}
    document = _document(_fill_runtime(packages), trim)
    levels = _levels(document)

    # One size per block on a page; icon rows and the classic puzzle grow.
    assert all(len(found) == 1 for found in levels.values())
    (kind, rows), = levels["icon-rows"]
    assert kind == "fit" and rows >= 10
    (kind, puzzle), = levels["classic-odd-one-out"]
    assert kind == "zoom" and puzzle >= 4
    # A block already too tall for its slot is never touched.
    assert levels["too-tall"] == {("none", 0)}

    plain = re.sub(r' data-fv2-(fit|zoom)="\d+"', "", document)
    before, after = _measure(plain), _measure(document)
    # Only the page of the deliberately too-tall block overflows, before and after.
    assert before["overflow"] == after["overflow"] == 1
    for old, new in zip(before["slots"], after["slots"]):
        assert old["ref"] == new["ref"]
        assert new["box"] == pytest.approx(old["box"], abs=0.5)   # the page layout is unchanged
        # Writing space keeps its height; classic headings keep their size.
        assert all(n >= o - 0.5 for o, n in zip(old["lines"], new["lines"]))
        assert new["head"] == pytest.approx(old["head"], abs=0.5)
        if new["ref"] == "icon-rows@1":
            assert new["icon"] == pytest.approx(old["icon"] * SCALES[rows], rel=0.02)
        if new["ref"] == "classic-odd-one-out@1":
            assert new["rows"] > old["rows"] * 1.15


def test_formats_without_fill_print_exactly_as_before():
    packages = {(package.id, 1): package for package in (_icon_rows(), _classic())}
    fill = _fill_runtime(packages)
    ordinary = FormatV2Runtime(fill.definition, packages, icon_pack=base.icon_pack(),
                               icon_versions={"apple": 4}, fonts=fill.fonts)
    document = _document(ordinary, "8.5x11")
    assert "data-fv2-" not in document and "--fv2-icon-md:" not in document.split("</style>")[1]


# --- whole books and the activation proof -----------------------------------------------

def test_a_fill_book_with_its_own_title_page_builds_and_passes_preflight(tmp_path):
    font = RuntimeFont((C.FONT_DIR / "ComicNeue-Regular.ttf").read_bytes(),
                       (C.FONT_DIR / "ComicNeue-Bold.ttf").read_bytes())
    payload = base.format_payload()
    payload["page_model"].update(layout_revision=2, block_fit="fill")
    payload["title_page"] = {"mode": "book-pdf"}
    book = FillBookTitleFormatV2Runtime(
        base.validated_format(payload), base.packages(), icon_pack=base.icon_pack(),
        icon_versions={"apple": 4}, fonts={("comic-neue", 2): font})
    project = _project(tmp_path, "8.5x11")
    service = _Service(project)
    book.save_title_pdf(service, project, title_pdf("8.5x11"))

    result = book.build_pdf(service, project)
    assert len(PdfReader(str(result.pdf_path)).pages) == 26
    manifest = json.loads((result.output_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["preflight"]["ok"] is True
    html = result.html_path.read_text(encoding="utf-8")
    assert "data-fv2-fit=" in html and 'class="page verso fv2-blank-page"' in html


def _publish(tmp_path, *, title_page=None, block_fit="fill"):
    block = catalog.block_payload()
    block["fixtures"]["maximum"] = {"instruction": ("Write the word " * 5).strip()}
    package = validate_block_package(block, available_icons=set(), available_fonts=set())
    manager = catalog.FakeGuidedManager(package)
    store = FormatV2Store(tmp_path / "v2")
    inventories = format_v2_inventories(manager, store)
    payload = catalog.format_payload()
    payload["page_model"].update(layout_revision=2, block_fit=block_fit)
    if title_page:
        payload["title_page"] = title_page
    record = store.publish_format(
        "cvc-format", "CVC Format", payload,
        available_icons=inventories["available_icons"],
        available_blocks=inventories["available_blocks"],
        additional_fonts=inventories["available_fonts"],
        additional_assets=inventories["available_assets"],
    )
    return compile_format_record(record, manager, store)


def test_compiled_fill_formats_use_the_fill_runtimes_and_pass_the_private_proof(tmp_path):
    category, style = _publish(tmp_path / "own-title", title_page={"mode": "book-pdf"})
    assert type(category.runtime) is FillBookTitleFormatV2Runtime

    category, style = _publish(tmp_path / "dynamic")
    assert type(category.runtime) is FillFormatV2Runtime
    document, pages = _proof_document(category, style, "8.5x11")
    assert pages == 24 and "data-fv2-fit=" in document
    result = proof_format(category, style)
    assert {trim: value["pages"] for trim, value in result["trims"].items()} == {
        "6x9": 24, "8.5x11": 24}


def test_the_ai_block_prompt_explains_that_blocks_grow_to_fill_the_page():
    prompt = build_block_ai_prompt(
        goal="Rows of pictures; circle the one that is different.", label="Odd Row",
        block_id="odd-row", size="full", trims=["6x9", "8.5x11"])
    assert "enlarge every block to fill its box" in prompt
    assert "SMALLEST box (6x9" in prompt
    # Pictures: square boxes, rows that must not break, and a grid beside text.
    assert "PICTURES AND ROWS" in prompt and "grid with 2 columns" in prompt
    assert "cannot print emoji, arrows" in prompt
