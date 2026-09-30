"""Edit pages on the book page: search, change, check, and a new PDF that replaces the old."""
from __future__ import annotations

import json

from playwright.sync_api import sync_playwright

from test_book_title_pdf import title_pdf
from test_workbook_webapp import running_app

import fill4_book as book_kit


def _field(pi: int, si: int, *path) -> str:
    return f"[data-edit-path='{json.dumps(['pages', pi, 'slots', si, 'content', *path], separators=(',', ':'))}']"


def test_search_edit_and_a_new_pdf_that_replaces_the_old(tmp_path, monkeypatch):
    root = tmp_path / "books"
    service, book = book_kit.written_book(root, monkeypatch)
    service.save_title_pdf(book.project_id, title_pdf("6x9"))
    service.build_pdf(book.project_id)
    builds = book.path / "out" / "builds"
    old_build = [item.name for item in builds.iterdir()]

    view = service.open_page_batch(book.project_id, 2)
    pi, si, rhyme = next((pi, si, slot) for pi, page in enumerate(view["batch"]["pages"])
                         for si, slot in enumerate(page["slots"])
                         if slot["block"]["id"] == "rhyme-match")
    word = rhyme["content"]["left"][0]
    printed = view["pages"][pi]["printed"]

    with running_app(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.on("dialog", lambda dialog: dialog.accept())
            page.goto(f"{base}/?project={book.project_id}", wait_until="networkidle")
            page.locator("#edit-pages").wait_for()
            assert "Batch 3" in page.locator(".edit-batches").inner_text()

            page.locator("#page-search").fill(word)
            hit = page.locator(".page-hit", has_text=f"PDF page {printed}").first
            hit.wait_for()
            assert word in hit.locator("mark").inner_text().lower()
            hit.click()
            page.locator("#page-editor").wait_for()
            assert f"PDF page {printed}" in page.locator(f"#edit-page-{view['pages'][pi]['page']}").inner_text()
            assert page.locator("#page-editor select[data-choice-of]").count() > 0
            left = page.locator(_field(pi, si, "left", 0))
            assert left.input_value() == word

            # A change that breaks the rhyme is refused and names the PDF page.
            right = page.locator(_field(pi, si, "right", 0))
            right.fill("sock")
            page.locator("#edit-save").click()
            page.locator("#edit-error:not(.hidden)").wait_for()
            assert f"PDF page {printed}" in page.locator("#edit-error").inner_text()

            # ChatGPT's answer lands in the form for checking before it is saved.
            answer = json.loads(json.dumps(view["batch"]))
            answer["pages"][pi]["slots"][si]["content"]["left"][0] = "bat"
            answer["pages"][pi]["slots"][si]["content"]["right"][0] = "rat"
            page.locator(".edit-ai summary").click()
            page.locator("#edit-answer").fill("```json\n" + json.dumps(answer) + "\n```")
            page.locator("#edit-use-answer").click()
            assert page.locator(_field(pi, si, "left", 0)).input_value() == "bat"
            assert page.locator(".edit-field.edit-changed").count() == 2

            page.locator("#edit-save-build").click()
            page.locator(".edit-card .notice-info").wait_for()
            page.locator(".download-card").wait_for(timeout=180_000)
            assert "changed" in page.locator(".edit-card .notice-info").inner_text()
        finally:
            browser.close()

    remaining = [item.name for item in builds.iterdir()]
    assert len(remaining) == 1 and remaining != old_build
    assert "bat - rat" in (builds / remaining[0] / "answers.md").read_text(encoding="utf-8")
    assert service.snapshot(book.project_id).latest_pdf is not None


def test_fill_from_claude_opens_the_right_batch_and_fills_only_its_pages(tmp_path, monkeypatch):
    root = tmp_path / "books"
    service, book = book_kit.written_book(root, monkeypatch)
    view = service.open_page_batch(book.project_id, 2)
    pi, si, rhyme = next((pi, si, slot) for pi, page in enumerate(view["batch"]["pages"])
                         for si, slot in enumerate(page["slots"])
                         if slot["block"]["id"] == "rhyme-match")
    page_entry = json.loads(json.dumps(view["batch"]["pages"][pi]))
    page_entry["slots"][si]["content"]["left"][0] = "bat"
    page_entry["slots"][si]["content"]["right"][0] = "rat"
    code = "Here you go:\n```json\n" + json.dumps({"studio": "pages", "pages": [page_entry]}) + "\n```"

    with running_app(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(f"{base}/?project={book.project_id}", wait_until="networkidle")
            page.locator("#edit-pages").wait_for()
            page.locator(".edit-claude summary").click()
            page.locator("#edit-claude-text").fill(code)
            page.locator("#edit-claude-use").click()
            page.locator("#page-editor").wait_for()
            assert "Batch 2" in page.locator(".page-editor-head h4").inner_text()
            assert page.locator(_field(pi, si, "left", 0)).input_value() == "bat"
            assert page.locator(".edit-field.edit-changed").count() == 2
            assert "are in batch 2" in page.locator("#edit-claude-status").inner_text()
            page.locator("#edit-save").click()
            page.locator(".edit-card .notice-info").wait_for()
        finally:
            browser.close()
    saved = service.open_page_batch(book.project_id, 2)["batch"]["pages"][pi]["slots"][si]
    assert saved["content"]["left"][0] == "bat" and saved["content"]["right"][0] == "rat"


def test_compact_fields_and_fix_this_block_opens_a_new_version(tmp_path, monkeypatch):
    root = tmp_path / "books"
    service, book = book_kit.written_book(root, monkeypatch)
    with running_app(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1100, "height": 900})
            page.goto(f"{base}/?project={book.project_id}", wait_until="networkidle")
            page.locator("#edit-pages").wait_for()
            page.locator(".edit-batches [data-edit-batch='2']").click()
            page.locator("#page-editor").wait_for()
            page.locator("#edit-toggle-all").click()
            # Fields inside a group (e.g. one choice) are one line tall, not stretched.
            heights = page.evaluate("""() => {
                const schema = {properties:{choices:{items:{properties:{picture:{enum:['bus','bug']}}}}}};
                const value = {choices:[{label:'A', picture:'bus'}, {label:'B', picture:'bug'}]};
                const box = document.createElement('div');
                box.className = 'edit-fields';
                box.innerHTML = editFields(value, value, schema, ['x'], '');
                document.querySelector('#page-editor .edit-slot').appendChild(box);
                return [...box.querySelectorAll('.edit-group-fields > .edit-field')]
                  .map((item) => item.getBoundingClientRect().height);
            }""")
            assert heights and max(heights) < 80

            button = page.locator("#page-editor [data-fix-block]").first
            block = button.get_attribute("data-fix-block")
            button.click()
            page.locator("#library-form").wait_for()
            notice = page.locator("#library-notice").inner_text()
            assert "Editing a new version of" in notice and "Fork this book" in notice
            assert page.locator("[data-library-tab='blocks']").get_attribute("aria-selected") == "true"
            assert block
        finally:
            browser.close()
