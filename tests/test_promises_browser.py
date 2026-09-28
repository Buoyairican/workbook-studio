"""The book page lists what a book promises and which pages deliver it."""
from __future__ import annotations

import json

from playwright.sync_api import sync_playwright

from workbook_studio import Stage
from test_workbook_webapp import running_app

import fill4_book as book_kit


def test_promises_are_saved_on_the_book_page_and_show_reserved_pages(tmp_path, monkeypatch):
    root = tmp_path / "books"
    service, category = book_kit.install(root, monkeypatch)
    book = book_kit.new_book(service, category)
    service.accept_response(book.project_id, Stage.PLAN, json.dumps({
        "schema_version": 2, "sections": [{"title": "Short A Words", "pages": 18}]}))
    with running_app(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(f"{base}/?project={book.project_id}", wait_until="networkidle")
            card = page.locator(".promises-card")
            card.wait_for()
            assert "Choice Question" in card.inner_text()
            page.locator("#promises-text").fill(
                "2 x Choice Question: one real word and two made-up words\n"
                "30 x Rhyme Match: word families")
            page.locator("#promises-save").click()
            page.locator(".promise-ok").wait_for()
            assert "2 slots reserved" in page.locator(".promise-ok").inner_text()
            assert "only" in page.locator(".promise-short").inner_text()
            page.locator("#promises-text").fill("2 x Painting Time: anything")
            page.locator("#promises-save").click()
            page.locator(".inline-message").wait_for()
            assert "not an activity" in page.locator(".inline-message").inner_text()
        finally:
            browser.close()
    saved = json.loads((book.path / "promises.json").read_text(encoding="utf-8"))
    assert [item["block"] for item in saved["promises"]] == ["choice-question", "rhyme-match"]
