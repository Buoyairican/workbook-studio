"""Smaller print PDFs: pictures keep 300 pixels per inch, nothing else changes."""
from __future__ import annotations

import shutil

import numpy
import pikepdf
import pypdfium2
from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright

from workbook_studio.pdf_slim import slim


def _picture(path, seed):
    yy, xx = numpy.mgrid[0:1024, 0:1024]
    noise = numpy.random.default_rng(seed).normal(0, 6, (1024, 1024))
    red = (numpy.sin(xx / (20 + seed)) * 60 + 128 + noise).clip(0, 255)
    green = (numpy.cos(yy / (25 + seed)) * 60 + 128).clip(0, 255)
    blue = (xx + yy) / 8 % 256
    alpha = (((xx - 512) ** 2 + (yy - 512) ** 2) < 450 ** 2) * 255
    Image.fromarray(numpy.dstack([red, green, blue, alpha]).astype("uint8"), "RGBA").save(path)


def _book(folder):
    for seed in range(3):
        _picture(folder / f"pic{seed}.png", seed)
    pages = "".join(
        f'<section style="height:8.9in;break-after:page"><h1>Page {page}</h1>'
        f'<img src="pic0.png" style="width:1.2in"><img src="pic1.png" style="width:1.2in">'
        f'{"<img src=pic2.png style=width:5in>" if page == 1 else ""}</section>'
        for page in range(1, 5))
    (folder / "book.html").write_text(f"<html><body>{pages}</body></html>", encoding="utf-8")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.goto((folder / "book.html").as_uri(), wait_until="load")
        page.pdf(path=str(folder / "book.pdf"), width="6in", height="9in")
        browser.close()
    return folder / "book.pdf"


def _render(path, index=0):
    return pypdfium2.PdfDocument(str(path))[index].render(scale=300 / 72).to_pil().convert("RGB")


def test_pictures_keep_300_per_inch_and_the_file_shrinks(tmp_path):
    original = _book(tmp_path)
    slim_copy = tmp_path / "slim.pdf"
    shutil.copy(original, slim_copy)
    report = slim(slim_copy)
    assert report["after"] < report["before"] * 0.6 and report["pictures"] == 2

    with pikepdf.open(original) as pdf:
        pages = len(pdf.pages)
    with pikepdf.open(slim_copy) as pdf:
        assert len(pdf.pages) == pages
        widths = sorted(int(obj.Width) for obj in pdf.objects
                        if isinstance(obj, pikepdf.Stream) and obj.get("/Subtype") == "/Image"
                        and "/SMask" in obj)
    # 1.2in pictures keep 1.2 x 300 = 360 pixels; the 5in picture keeps all 1024.
    assert 360 <= widths[0] <= widths[1] <= 370 and widths[2] == 1024

    before, after = _render(original), _render(slim_copy)
    histogram = ImageChops.difference(before, after).convert("L").histogram()
    assert sum(histogram[9:]) / sum(histogram) < 0.002     # the print looks the same


def test_a_file_it_cannot_read_is_left_alone(tmp_path):
    broken = tmp_path / "book.pdf"
    broken.write_bytes(b"%PDF-1.4 not really")
    report = slim(broken)
    assert "error" in report and broken.read_bytes() == b"%PDF-1.4 not really"
    assert not (tmp_path / "book.slim.pdf").exists()
