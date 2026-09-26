"""Book Formats whose books bring their own title page (title mode "book-pdf").

New Book Format versions ask every book for its own one-page title PDF when
the book is made, instead of drawing a title page.  Such a book prints:

- page 1: the book's uploaded title PDF, merged as a vector page;
- page 2: blank (the back of the title page);
- the copyright page, contents and introduction, then the activities;
- at least one blank page at the very end, keeping the count even and legal.

This lives apart from ``format_v2_runtime`` on purpose.  A book is pinned to
the source file of its runtime class, so leaving that file untouched keeps
every book made with an earlier format editable and printing as before.
"""
from __future__ import annotations

import copy
import hashlib
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from kidsbook import config as C
from kidsbook import export as pdf_export

from . import format_v2_layout as layout
from .build import BuildReadiness, BuildResult
from .format_v2_runtime import FormatV2Runtime, RuntimeAsset
from .models import Stage, StudioError
from .storage import atomic_write_bytes

BOOK_TITLE_PDF = "title-page.pdf"
# Stands for this book's own title page inside one build (never stored).
_TITLE_REF = {"id": "book-title-page", "version": 1}
_PAGE = re.compile(r'<div class="page (recto|verso) (fv2-[a-z-]+)">')
_BLANK_PAGE = '<div class="page verso fv2-blank-page"><div class="page-inner"></div></div>'


@dataclass(frozen=True)
class BookendFrontMatter(layout.FrontMatter):
    """Page counts when the title page is followed by a blank page."""

    blank_after_title: int = 1

    @property
    def front_pages(self) -> int:
        return 2 + self.blank_after_title + self.contents_pages + 1 + self.blank_after_intro


def bookend_front_matter(titles: Sequence[str], trim: str) -> BookendFrontMatter:
    base = layout.front_matter(titles, trim)
    front = 3 + base.contents_pages + 1               # title, blank, copyright, contents, intro
    blank_after_intro = front % 2                     # activities start on a right-hand page
    total = front + blank_after_intro + len(titles) + 1      # one blank page at the end
    blank_at_end = 1 + total % 2
    total += total % 2
    if total < layout.MINIMUM_PHYSICAL_PAGES:
        blank_at_end += layout.MINIMUM_PHYSICAL_PAGES - total
    return BookendFrontMatter(base.sections, base.contents_pages, blank_after_intro,
                              len(titles), blank_at_end, 1)


class _WithoutTitleBack:
    """The same page numbers, minus the blank title back, for the shared renderer."""

    def __init__(self, book: BookendFrontMatter):
        self._book = book

    def __getattr__(self, name):
        return getattr(self._book, name)

    @property
    def physical_pages(self) -> int:
        return self._book.physical_pages - self._book.blank_after_title


class _Renderer:
    """Lets the shared revision-2 renderer lay out a bookend book."""

    def __init__(self, runtime: FormatV2Runtime, book: BookendFrontMatter):
        self._runtime = runtime
        self._book = book

    def __getattr__(self, name):
        return getattr(self._runtime, name)

    def front_matter(self, _meta, _plan):
        return _WithoutTitleBack(self._book)


def _plain_title_problem(exc, size) -> str:
    plain = {
        "not_pdf": "This file is not a PDF. Export the title page as a PDF.",
        "wrong_trim": f"The title page must be exactly {size.trim_w:g} × {size.trim_h:g} "
                      "inches, this book's page size. Export it again at that size.",
        "wrong_crop_box": f"The title page must be exactly {size.trim_w:g} × {size.trim_h:g} "
                          "inches, with no crop marks or bleed.",
        "page_count": f"{exc} Upload only the first page.",
        "unembedded_fonts": f"{exc} Export the PDF with fonts embedded "
                            "(in Canva: Download → PDF Print).",
        "encrypted": "Remove the password from the PDF, then upload it again.",
    }
    return plain.get(exc.code, str(exc))


def title_problem(raw: bytes, trim: str) -> str | None:
    """Why a book's title PDF cannot print, in plain words, or None."""
    from .format_v2_assets import AssetValidationError, validate_title_pdf

    size = C.get_trim(trim)
    try:
        validate_title_pdf(raw, trim)
    except AssetValidationError as exc:
        # A title page exported as one picture has no text fonts; that is fine
        # (every earlier check passed), so only its margins remain to check.
        if exc.code != "no_fonts":
            return _plain_title_problem(exc, size)
    # KDP books without bleed keep ink out of the margins, and the finished
    # PDF is checked for it; say so at upload rather than at the very end.
    with tempfile.TemporaryDirectory(prefix="title-page-") as folder:
        scratch = Path(folder) / "title.pdf"
        scratch.write_bytes(raw)
        bad, notes = pdf_export._margin_scan(scratch, size, sample_every=1)
    if bad:
        return (f"Part of the title page is too close to the edge of the paper. Keep all text "
                f"and pictures at least {size.margin_inside:g} inch from the spine (left) edge "
                f"and {max(size.margin_outside, size.margin_top):g} inch from the other edges, "
                "then export it again.")
    if any("skipped" in note for note in notes):
        return "Studio could not check the title page margins on this computer."
    return None


class BookTitleFormatV2Runtime(FormatV2Runtime):
    """A Book Format runtime for books that upload their own title page."""

    book_title_pdf = True

    def front_matter(self, meta: dict, plan: dict) -> layout.FrontMatter:
        return bookend_front_matter([entry["title"] for entry in plan["pages"]], meta["trim"])

    def _title_markup(self, meta: dict) -> str:
        # The uploaded PDF replaces this sheet when the book is built.
        return '<div class="format-pdf-title-placeholder" aria-hidden="true"></div>'

    def _html_revision_2(self, meta: dict, plan: dict, intro: dict, pages: list[dict],
                         extra_css: str = "") -> str:
        book = self.front_matter(meta, plan)
        document = FormatV2Runtime._html_revision_2(
            _Renderer(self, book), meta, plan, intro, pages, extra_css)
        found = list(_PAGE.finditer(document))
        if (len(found) != book.physical_pages - book.blank_after_title
                or found[0].group(2) != "fv2-title-page"):
            raise ValueError("the title page layout does not match its page count")
        second = found[1].start()
        # Every page after the inserted blank moves one place: its side flips.
        tail = _PAGE.sub(
            lambda match: (f'<div class="page {"verso" if match.group(1) == "recto" else "recto"}'
                           f' {match.group(2)}">'),
            document[second:])
        return document[:second] + _BLANK_PAGE * book.blank_after_title + tail

    # --- the book's own title page -----------------------------------------------------

    def title_pdf_status(self, service, project) -> dict:
        path = service.resolve_project(project)
        meta = self._meta(path)
        status = {"required": True, "uploaded": False, "trim": meta["trim"]}
        file = self._path(path, BOOK_TITLE_PDF, Stage.BUILD)
        if file.is_file() and not file.is_symlink():
            details = file.stat()
            status.update(uploaded=True, size_bytes=details.st_size,
                          uploaded_at=datetime.fromtimestamp(
                              details.st_mtime, timezone.utc).isoformat())
        return status

    def save_title_pdf(self, service, project, raw: bytes) -> dict:
        path = service.resolve_project(project)
        meta = self._meta(path)
        problem = title_problem(bytes(raw), meta["trim"])
        if problem:
            raise StudioError("invalid_title_pdf", problem, stage=Stage.BUILD)
        atomic_write_bytes(self._path(path, BOOK_TITLE_PDF, Stage.BUILD), bytes(raw))
        return self.title_pdf_status(service, project)

    def _book_title_bytes(self, path: Path, meta: dict) -> bytes:
        file = self._path(path, BOOK_TITLE_PDF, Stage.BUILD)
        if not file.is_file() or file.is_symlink():
            raise StudioError(
                "title_pdf_required",
                "Upload this book's title page (a one-page PDF) before making the print PDF.",
                stage=Stage.BUILD,
            )
        raw = file.read_bytes()
        problem = title_problem(raw, meta["trim"])
        if problem:
            raise StudioError("invalid_title_pdf",
                              f"The saved title page can no longer be used. {problem}",
                              stage=Stage.BUILD)
        return raw

    def _inputs(self, project: Path, batch_count: int) -> dict[str, str]:
        inputs = super()._inputs(project, batch_count)
        # A new title page makes earlier PDFs out of date.
        inputs[BOOK_TITLE_PDF] = self._hash(self._path(project, BOOK_TITLE_PDF, Stage.BUILD))
        return inputs

    def validate_build(self, service, project) -> BuildReadiness:
        readiness = super().validate_build(service, project)
        path = service.resolve_project(project)
        self._book_title_bytes(path, self._meta(path))
        return readiness

    def build_pdf(self, service, project, progress=None) -> BuildResult:
        """Build exactly like an uploaded-title format, with this book's own page."""
        path = service.resolve_project(project)
        meta = self._meta(path)
        title = self._book_title_bytes(path, meta)
        # A private per-build view: the shared runtime is never modified, so
        # other books and proofs using this format are unaffected.
        view = copy.copy(self)
        view.manifest = {**self.manifest,
                         "title_page": {"mode": "pdf", "pages": {meta["trim"]: dict(_TITLE_REF)}}}
        view.assets = {**self.assets, (_TITLE_REF["id"], _TITLE_REF["version"]):
                       RuntimeAsset("application/pdf", title)}
        result = FormatV2Runtime.build_pdf(view, service, project, progress=progress)
        if self._hash(self._path(path, BOOK_TITLE_PDF, Stage.BUILD)) != hashlib.sha256(title).hexdigest():
            raise StudioError("inputs_changed",
                              "The title page changed during the build. Make the PDF again.",
                              stage=Stage.BUILD)
        return result
