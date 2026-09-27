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


def test_right_click_deletes_a_book_by_moving_it_to_the_deleted_folder(tmp_path):
    root = tmp_path / "books"
    with running_app(root) as base, sync_playwright() as playwright:
        token = request(base, "/api/session")[1]["token"]
        for title in ("Keep This Book", "Remove This Book"):
            request(base, "/api/projects", method="POST", token=token, data={
                "category_id": "legacy-workbook", "category_version": 1,
                "style_id": "legacy-monochrome-comic-neue", "style_version": 1,
                "niche": "CVC words", "title": title, "author": "Author",
                "audience": "grade 1", "trim": "6x9", "pages": 80, "year": 2026,
                "generation_mode": "manual", "details": {}})
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(base, wait_until="networkidle")
            doomed = page.locator(".project-link", has_text="Remove This Book")
            doomed.click()                                   # open it first
            doomed.click(button="right")
            menu = page.locator("#book-menu")
            assert "Remove This Book" in menu.inner_text()
            page.once("dialog", lambda dialog: dialog.dismiss())   # Cancel keeps it
            menu.get_by_text("Delete book…").click()
            assert page.locator(".project-link", has_text="Remove This Book").count() == 1
            doomed.click(button="right")
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("#book-menu").get_by_text("Delete book…").click()
            page.locator(".project-link", has_text="Remove This Book").wait_for(state="detached")
            assert page.locator(".project-link").all_inner_texts()[0].startswith("Keep This Book")
            assert "Make the next book" in page.locator("#main").inner_text()
        finally:
            browser.close()
    moved = [path for path in (root / ".deleted").iterdir()]
    assert len(moved) == 1 and (moved[0] / "meta.json").is_file()
    assert "Remove This Book" in (moved[0] / "meta.json").read_text(encoding="utf-8")
