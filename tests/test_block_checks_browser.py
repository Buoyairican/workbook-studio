"""Fields Studio works out in the page editor: hidden, named, and worked out again on save."""
from __future__ import annotations

import json

from playwright.sync_api import sync_playwright

from test_block_checks import use_add_up
from test_workbook_webapp import running_app


def _field(pi: int, si: int, *path) -> str:
    return f"[data-edit-path='{json.dumps(['pages', pi, 'slots', si, 'content', *path], separators=(',', ':'))}']"


def test_the_page_editor_hides_studios_fields_and_works_them_out_on_save(tmp_path, monkeypatch):
    kit = use_add_up(monkeypatch)
    root = tmp_path / "books"
    service, book = kit.written_book(root, monkeypatch)
    number, pi, si = next(
        (number, pi, si) for number in (1, 2, 3)
        for pi, page in enumerate(service.open_page_batch(book.project_id, number)["batch"]["pages"])
        for si, slot in enumerate(page["slots"]) if slot["block"]["id"] == "add-up")

    with running_app(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(f"{base}/?project={book.project_id}", wait_until="networkidle")
            page.locator("#edit-pages").wait_for()
            page.locator(f"[data-edit-batch='{number}']").click()
            page.locator("#page-editor").wait_for()
            page.locator("#edit-toggle-all").click()
            first = page.locator(_field(pi, si, "problems", 0, "a"))
            assert first.count() == 1
            assert page.locator(_field(pi, si, "problems", 0, "answer")).count() == 0
            assert page.locator(_field(pi, si, "total")).count() == 0
            assert page.locator(".edit-note:visible", has_text="Studio works out the answer of every "
                                "item in problems and the total itself").count() >= 1
            first.fill("11")
            page.locator("#edit-save").click()
            page.locator(".edit-card .notice-info").wait_for()
        finally:
            browser.close()

    saved = json.loads((book.path / "content" / f"batch-{number:02d}.json").read_text(encoding="utf-8"))
    content = saved["pages"][pi]["slots"][si]["content"]
    problems = content["problems"]
    assert problems[0]["a"] == 11 and problems[0]["answer"] == 11 + problems[0]["b"]
    assert content["total"] == sum(item["answer"] for item in problems)


def test_block_lab_preview_lists_what_studio_checks_and_what_it_cannot(tmp_path):
    import os

    from test_block_checks import add_up_package

    package = add_up_package()
    package["rules"]["assertions"].append({"type": "review", "message": "The sums suit a 6-year-old."})
    with running_app(tmp_path / "books") as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1200, "height": 900})
            page.goto(base)
            page.locator("#open-library").click()
            page.locator('[data-library-tab="blocks"]').click()
            page.locator("#block-lab-package").fill(json.dumps(package))
            page.locator("#block-lab-import").click()
            rules = page.locator(".block-rules")
            rules.wait_for(timeout=120_000)
            text = rules.inner_text()
            assert "Checked by Studio" in text and "Keep every sum to 20 or less." in text
            assert "Worked out by Studio" in text and "answer in every item of problems" in text
            assert "Not checked by Studio" in text and "The sums suit a 6-year-old." in text
            if os.environ.get("STUDIO_SHOTS"):
                rules.screenshot(path=os.path.join(os.environ["STUDIO_SHOTS"], "block-rules.png"))
        finally:
            browser.close()
