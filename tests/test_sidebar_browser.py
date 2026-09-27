"""The book list shows full titles on hover, and the sidebar can be dragged wider."""
from __future__ import annotations

from playwright.sync_api import sync_playwright

from test_workbook_webapp import request, running_app


def test_sidebar_shows_full_titles_and_remembers_its_dragged_width(tmp_path):
    title = "CVC Words One Vowel at a Time: Short Vowel Practice for Grade 1"
    with running_app(tmp_path / "books") as base, sync_playwright() as playwright:
        token = request(base, "/api/session")[1]["token"]
        status, _ = request(base, "/api/projects", method="POST", token=token, data={
            "category_id": "legacy-workbook", "category_version": 1,
            "style_id": "legacy-monochrome-comic-neue", "style_version": 1,
            "niche": "CVC words", "title": title, "author": "Author", "audience": "grade 1",
            "trim": "6x9", "pages": 80, "year": 2026, "generation_mode": "manual", "details": {}})
        assert status == 200
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1300, "height": 900})
            page.goto(base, wait_until="networkidle")
            book = page.locator(".project-link").first
            assert book.get_attribute("title") == title

            sidebar, handle = page.locator(".sidebar"), page.locator("#sidebar-resizer")
            assert round(sidebar.bounding_box()["width"]) == 280
            box = handle.bounding_box()
            page.mouse.move(box["x"] + 3, box["y"] + 300)
            page.mouse.down()
            page.mouse.move(box["x"] + 203, box["y"] + 300, steps=5)
            page.mouse.up()
            assert 470 <= sidebar.bounding_box()["width"] <= 490
            page.reload(wait_until="networkidle")
            assert 470 <= page.locator(".sidebar").bounding_box()["width"] <= 490
            page.locator("#sidebar-resizer").dblclick()
            assert round(page.locator(".sidebar").bounding_box()["width"]) == 280
        finally:
            browser.close()
