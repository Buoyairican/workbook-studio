"""Formats whose books bring their own title page ("book-pdf").

Every book made with such a format uploads a one-page title PDF of its exact
page size. The book prints it as page 1, leaves page 2 blank, and always ends
on a blank page. Older title modes print exactly as before.
"""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path

import pytest
from pypdf import PdfReader

from kidsbook import config as C
from kidsbook.fit import browser
from workbook_studio import format_v2_layout as layout
from workbook_studio.format_v2_book_title import (
    BOOK_TITLE_PDF, BookTitleFormatV2Runtime, bookend_front_matter,
)
from workbook_studio.format_v2_runtime import FormatV2Runtime, RuntimeFont
from workbook_studio.format_v2_schema import FormatV2ValidationError
from workbook_studio.models import StudioError

import test_format_v2_runtime as base
from test_format_v2_layout_revision import INTRO, _Service, titled_plan


def book_pdf_payload(trims=("6x9", "8.5x11"), revision=2) -> dict:
    payload = base.format_payload()
    payload["supported_trims"] = list(trims)
    if revision:
        payload["page_model"]["layout_revision"] = revision
    payload["title_page"] = {"mode": "book-pdf"}
    return payload


def title_pdf(trim: str, text: str = "My Own Title") -> bytes:
    """A real one-page title PDF with an embedded font, as a designer would export."""
    size = C.get_trim(trim)
    font = base64.b64encode((C.FONT_DIR / "ComicNeue-Bold.ttf").read_bytes()).decode("ascii")
    document = (
        "<!doctype html><html><head><style>"
        f"@font-face{{font-family:T;src:url(data:font/ttf;base64,{font}) format('truetype')}}"
        f"@page{{size:{size.trim_w}in {size.trim_h}in;margin:0}}html,body{{margin:0}}"
        f"h1{{font-family:T;font-size:40pt;margin:2in 0 0;text-align:center}}"
        f"</style></head><body><h1>{text}</h1></body></html>")
    with browser() as page:
        page.set_content(document, wait_until="load")
        page.evaluate("() => document.fonts.ready")
        return page.pdf(width=f"{size.trim_w}in", height=f"{size.trim_h}in",
                        print_background=True)


def picture_title_pdf(trim: str, *, edge_to_edge: bool = False) -> bytes:
    """A title page that is one picture, as some design tools export it."""
    from PIL import Image

    from PIL import ImageDraw

    size = C.get_trim(trim)
    image = Image.new("RGB", (int(size.trim_w * 50), int(size.trim_h * 50)), "white")
    if edge_to_edge:
        image.paste((40, 120, 90), (0, 0, image.width, image.height))
    else:
        ImageDraw.Draw(image).rectangle(
            (image.width // 4, image.height // 4, image.width * 3 // 4, image.height // 2),
            fill=(40, 120, 90))
    stream = io.BytesIO()
    image.save(stream, "PDF", resolution=50)
    return stream.getvalue()


def book_title_runtime() -> BookTitleFormatV2Runtime:
    font = RuntimeFont((C.FONT_DIR / "ComicNeue-Regular.ttf").read_bytes(),
                       (C.FONT_DIR / "ComicNeue-Bold.ttf").read_bytes())
    return BookTitleFormatV2Runtime(
        base.validated_format(book_pdf_payload()), base.packages(), icon_pack=base.icon_pack(),
        icon_versions={"apple": 4}, fonts={("comic-neue", 2): font})


# --- page arithmetic --------------------------------------------------------------------

def test_title_back_is_blank_and_the_book_ends_on_a_blank_page():
    # title, blank, copyright, contents, intro (+1 blank so activities start on the right)
    book = bookend_front_matter(["Short A Words"] * 18, "6x9")
    assert book.front_pages == 6 and book.physical_page(1) == 7
    assert book.blank_at_end == 2 and book.physical_pages == 26
    odd = bookend_front_matter(["Short A Words"] * 17, "6x9")
    assert odd.blank_at_end == 1 and odd.physical_pages == 24
    for count in range(1, 60):
        pages = bookend_front_matter([f"Skill {n}" for n in range(count)], "8.5x11")
        assert pages.physical_pages % 2 == 0 and pages.blank_at_end >= 1
        assert pages.physical_pages >= layout.MINIMUM_PHYSICAL_PAGES


def test_other_title_modes_keep_their_page_layout_and_their_runtime_file():
    unchanged = layout.front_matter(["Short A Words"] * 18, "6x9")
    assert unchanged.front_pages == 4 and unchanged.physical_pages == 24
    # Books are pinned to the source file of their runtime class, so the new
    # title mode must not live in (or change) the earlier runtime's file.
    import inspect

    assert (inspect.getsourcefile(BookTitleFormatV2Runtime)
            != inspect.getsourcefile(FormatV2Runtime))


# --- format rules -----------------------------------------------------------------------

def test_schema_accepts_book_pdf_only_with_the_current_page_design():
    assert base.validated_format(book_pdf_payload()).manifest()["title_page"] == {"mode": "book-pdf"}
    with pytest.raises(FormatV2ValidationError, match="layout_revision 2"):
        base.validated_format(book_pdf_payload(revision=None))


def test_a_format_may_use_blocks_that_need_no_icons():
    payload = book_pdf_payload()
    payload["icons"] = []
    assert base.validated_format(payload).manifest()["icons"] == []


# --- a whole book -----------------------------------------------------------------------

def _project(tmp_path: Path, trim: str) -> Path:
    project = tmp_path / "words"
    (project / "content").mkdir(parents=True)
    meta = {**base.meta(), "trim": trim, "studio": {
        "schema_version": 1, "project_id": "words", "generation_mode": "manual",
        "engine": {"id": "format-v2", "version": 2},
        "category": {"id": "cvc", "version": 1}, "style": {"id": "cvc", "version": 1},
        "definition_fingerprints": {"category": "a" * 64, "style": "b" * 64},
    }}
    plan = titled_plan()
    (project / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (project / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    (project / "intro.json").write_text(json.dumps(INTRO), encoding="utf-8")
    for number, start in enumerate((0, 8, 16), 1):
        batch = base.content_for(plan["pages"][start:start + 8])
        (project / "content" / f"batch-{number:02d}.json").write_text(
            json.dumps(batch), encoding="utf-8")
    return project


def _text(page) -> str:
    return (page.extract_text() or "").strip()


@pytest.mark.parametrize("trim", ["6x9", "8.5x11"])
def test_book_prints_its_own_title_then_a_blank_page_and_ends_blank(tmp_path, trim):
    book = book_title_runtime()
    project = _project(tmp_path, trim)
    service = _Service(project)

    status = book.title_pdf_status(service, project)
    assert status == {"required": True, "uploaded": False, "trim": trim}
    with pytest.raises(StudioError) as missing:
        book.validate_build(service, project)
    assert missing.value.code == "title_pdf_required"

    other = "8.5x11" if trim == "6x9" else "6x9"
    with pytest.raises(StudioError) as wrong:
        book.save_title_pdf(service, project, title_pdf(other))
    assert wrong.value.code == "invalid_title_pdf" and "page size" in wrong.value.message
    with pytest.raises(StudioError) as edge:
        book.save_title_pdf(service, project, picture_title_pdf(trim, edge_to_edge=True))
    assert "too close to the edge" in edge.value.message
    assert not (project / BOOK_TITLE_PDF).exists()

    assert book.save_title_pdf(service, project, title_pdf(trim))["uploaded"] is True
    readiness = book.validate_build(service, project)
    assert readiness.physical_pages == 26
    result = book.build_pdf(service, project)

    pages = PdfReader(str(result.pdf_path)).pages
    assert len(pages) == 26
    assert "My Own Title" in _text(pages[0])
    assert _text(pages[1]) == ""                         # back of the title page
    assert "Author" in _text(pages[2])                   # copyright page
    assert "Contents" in _text(pages[3])
    assert _text(pages[-1]) == "" and _text(pages[-2]) == ""
    manifest = json.loads((result.output_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["preflight"]["ok"] is True and manifest["preflight"]["unexpected_fonts"] == []
    assert BOOK_TITLE_PDF in manifest["inputs"]
    answers = result.answers_path.read_text(encoding="utf-8")
    assert "## Page 7 · Slot 1" in answers
    assert book.snapshot(service, project, {}).latest_pdf == result.pdf_path

    # A new title page makes the earlier PDF out of date.  A title page
    # exported as a single picture (no text fonts) is fine too.
    book.save_title_pdf(service, project, picture_title_pdf(trim))
    assert book.snapshot(service, project, {}).latest_pdf is None
    rebuilt = book.build_pdf(service, project)
    assert len(PdfReader(str(rebuilt.pdf_path)).pages) == 26
