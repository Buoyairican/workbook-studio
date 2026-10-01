"""The book page opens the step to work on, and moves to the next one after saving."""
from __future__ import annotations

import json

from playwright.sync_api import sync_playwright

from test_workbook_webapp import running_app

import fill4_book as book_kit


def test_the_current_step_opens_and_the_next_one_follows(tmp_path, monkeypatch):
    root = tmp_path / "books"
    service, category = book_kit.install(root, monkeypatch)
    book = book_kit.new_book(service, category, 18)
    plan = {"schema_version": 2, "sections": [{"title": "Short A Words", "pages": 6},
                                              {"title": "Short I Words", "pages": 6},
                                              {"title": "Short O Words", "pages": 6}]}
    with running_app(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1366, "height": 768})
            page.goto(f"{base}/?project={book.project_id}", wait_until="networkidle")
            page.locator("#stage-plan.open").wait_for()
            assert "Plan" in page.locator(".step-chip.current").inner_text()
            # Copy and paste sit side by side, both in the first screen.
            assert page.locator("[data-copy='plan']").bounding_box()["y"] < 768
            assert page.locator("[data-save='plan']").bounding_box()["y"] < 768

            page.locator("#answer-plan").fill(json.dumps(plan))
            page.locator("[data-save='plan']").click()
            page.locator("#stage-intro.open").wait_for()
            assert "Intro" in page.locator(".step-chip.current").inner_text()

            page.locator("[data-jump='plan']").click()
            page.locator("#stage-plan.open").wait_for()
            assert page.locator("#stage-intro.open").count() == 0
        finally:
            browser.close()
