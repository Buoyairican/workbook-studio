"""Stage 4b — PDF export and preflight.

KDP rejects PDFs with unembedded fonts and PDFs whose trim does not match the
selected size, so both are checked here rather than discovered in the KDP
previewer. Margins are checked by rasterising and looking for ink in the
margin bands, which catches a geometry regression that a metadata check
cannot.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pikepdf

from . import config as C
from .config import TrimSpec

PT = 72.0
SIZE_TOL = 0.75  # pt


@dataclass
class Preflight:
    pages: int = 0
    trim_ok: bool = False
    page_count_even: bool = False
    fonts_embedded: bool = False
    fonts: dict[str, bool] = field(default_factory=dict)
    unexpected_fonts: list[str] = field(default_factory=list)
    margin_violations: list[int] = field(default_factory=list)
    trim_label: str = "6x9"
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return (self.trim_ok and self.page_count_even
                and self.fonts_embedded and not self.margin_violations)

    def summary(self) -> str:
        lines = [
            f"pages           : {self.pages}",
            f"trim {self.trim_label:12s}: {'OK' if self.trim_ok else 'FAIL'}",
            f"page count even : {'OK' if self.page_count_even else 'FAIL'}",
            f"fonts embedded  : {'OK' if self.fonts_embedded else 'FAIL'} "
            f"({', '.join(sorted(self.fonts)) or 'none found'})",
            f"one interior font: "
            + ("OK" if not self.unexpected_fonts else
               "WARNING " + ", ".join(sorted(self.unexpected_fonts))
               + " — a glyph fell outside Comic Neue and the browser "
                 "substituted a fallback for it; find it and replace it "
                 "with a sprite icon"),
            f"margins clear   : {'OK' if not self.margin_violations else
                                 'FAIL on pages ' + str(self.margin_violations)}",
        ]
        lines += [f"note            : {n}" for n in self.notes]
        return "\n".join(lines)


def export_pdf(page, html: str, out_path: Path,
               trim: TrimSpec | None = None) -> Path:
    """`prefer_css_page_size` makes @page authoritative; margin 0 because the
    margins live in the .page padding so that one .page is exactly one sheet."""
    t = trim or C.get_trim(C.DEFAULT_TRIM)
    page.set_content(html, wait_until="load")
    page.evaluate("() => document.fonts.ready")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    page.pdf(
        path=str(out_path),
        width=f"{t.trim_w}in",
        height=f"{t.trim_h}in",
        print_background=True,
        prefer_css_page_size=True,
        margin={"top": "0", "bottom": "0", "left": "0", "right": "0"},
    )
    return out_path


def _font_report(pdf: pikepdf.Pdf) -> dict[str, bool]:
    found: dict[str, bool] = {}
    for page in pdf.pages:
        fonts = page.get("/Resources", {}).get("/Font", {})
        for font in fonts.values():
            _walk_font(font, found)
    return found


def _walk_font(font, found: dict[str, bool]) -> None:
    subtype = str(font.get("/Subtype", ""))
    if subtype == "/Type0":
        for desc in font.get("/DescendantFonts", []):
            _walk_font(desc, found)
        return
    name = str(font.get("/BaseFont", "?")).lstrip("/")
    fd = font.get("/FontDescriptor")
    embedded = bool(fd) and any(k in fd for k in ("/FontFile", "/FontFile2", "/FontFile3"))
    if subtype == "/Type3":
        embedded = True  # glyphs are inline content streams
    found[name] = found.get(name, True) and embedded


def _margin_scan(path: Path, trim: TrimSpec,
                 sample_every: int = 1) -> tuple[list[int], list[str]]:
    """Rasterise and look for ink inside the margin bands."""
    notes: list[str] = []
    try:
        import numpy as np
        import pypdfium2 as pdfium
    except ImportError:
        return [], ["margin scan skipped (pypdfium2/numpy unavailable)"]

    dpi = 100
    bad: list[int] = []
    doc = pdfium.PdfDocument(str(path))
    try:
        for i in range(0, len(doc), sample_every):
            bitmap = doc[i].render(scale=dpi / 72.0, grayscale=True)
            arr = np.asarray(bitmap.to_pil())
            h, w = arr.shape[:2]
            top = int(trim.margin_top * dpi)
            bottom = int(trim.margin_bottom * dpi)
            recto = (i % 2 == 0)  # page 1 is a recto
            left_in = trim.margin_inside if recto else trim.margin_outside
            right_in = trim.margin_outside if recto else trim.margin_inside
            if not trim.mirror:
                left_in, right_in = trim.margin_inside, trim.margin_outside
            left = int(left_in * dpi)
            right = int(right_in * dpi)
            slack = 2  # anti-aliasing at the boundary
            bands = [
                arr[: max(0, top - slack), :],
                arr[h - max(0, bottom - slack):, :],
                arr[:, : max(0, left - slack)],
                arr[:, w - max(0, right - slack):],
            ]
            if any(b.size and b.min() < 200 for b in bands):
                bad.append(i + 1)
    finally:
        doc.close()
    if sample_every > 1:
        notes.append(f"margin scan sampled every {sample_every} pages")
    return bad, notes


def preflight(path: Path, expected_pages: int,
              trim: TrimSpec | None = None) -> Preflight:
    t = trim or C.get_trim(C.DEFAULT_TRIM)
    expected_w = t.trim_w * PT
    expected_h = t.trim_h * PT
    report = Preflight(trim_label=t.label)
    with pikepdf.open(path) as pdf:
        report.pages = len(pdf.pages)
        sizes_ok = True
        for page in pdf.pages:
            box = [float(v) for v in page.mediabox]
            w, h = box[2] - box[0], box[3] - box[1]
            if abs(w - expected_w) > SIZE_TOL or abs(h - expected_h) > SIZE_TOL:
                sizes_ok = False
                break
        report.trim_ok = sizes_ok
        report.fonts = _font_report(pdf)

    report.fonts_embedded = bool(report.fonts) and all(report.fonts.values())
    # Subset prefixes look like "AAAAAA+ComicNeue-Bold".
    report.unexpected_fonts = [
        n for n in report.fonts
        if "ComicNeue" not in n.split("+")[-1]
    ]
    report.page_count_even = (report.pages % 2 == 0)
    if not report.page_count_even:
        report.notes.append("KDP requires an even page count")
    if report.pages < 24:
        report.notes.append(f"KDP minimum is 24 pages, got {report.pages}")
    if report.pages > 828:
        report.notes.append(f"KDP maximum is 828 pages, got {report.pages}")
    if not report.fonts:
        report.notes.append("no font resources found — is the book empty?")
    if report.pages != expected_pages:
        report.notes.append(f"expected {expected_pages} pages, got {report.pages}")

    every = 1 if report.pages <= 120 else 3
    report.margin_violations, notes = _margin_scan(path, t, every)
    report.notes.extend(notes)
    return report
