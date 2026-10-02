"""Fill codes from the Claude Project fill the block, Book Format and new-book forms."""
from __future__ import annotations

import json

from playwright.sync_api import sync_playwright

from test_format_v2_wizard_browser import _catalog
from test_workbook_webapp import running_app

PLAN = """# Grade 2 Math — format plan
Some words the user reads first.

```json
{"studio": "block", "id": "cat-count", "name": "Cat Count", "size": "Medium · 1/3 page",
 "goal": "Count the cat pictures (cvc-cat) in a row of 3 to 8 and write the number.",
 "checks": ["there are 3 to 8 cats"], "studio_works_out": ["the number of cats"],
 "review": ["the row looks tidy"]}
```

```json
{"studio": "format", "id": "grade-2-math", "name": "Grade 2 Math",
 "description": "Varied grade 2 maths practice.", "age": "7-9", "print_sizes": ["6x9"],
 "blocks": ["picture-sound", "tens-frame", "made-up-block"],
 "progression": "Custom phases",
 "phases": [{"name": "Warm up", "percent": 30, "difficulty": 1, "blocks": ["picture-sound", "tens-frame"]},
            {"name": "Challenge", "percent": 60, "difficulty": 4, "blocks": ["tens-frame"]},
            {"name": "Extra", "percent": 10, "difficulty": 5, "blocks": ["tens-frame", "picture-sound"]}],
 "frame": "outline", "colors": {"heading": "#223344", "rule": "#556677", "accent": "#aa3300"},
 "space_between_blocks": 8}
```

```json
{"studio": "book", "format": "legacy-workbook", "topic": "Grade 2 maths",
 "title": "Math Quest Grade 2", "author": "Test Author", "age": "grade 2",
 "print_size": "8.5x11", "pages": 81}
```
"""


def _plan_catalog():
    catalog = _catalog()
    blocks = catalog["format_v2"]["blocks"]
    blocks.append({**blocks[0], "id": "tens-frame", "version": 2, "label": "Tens Frame"})
    blocks.append({**blocks[0], "id": "tens-frame", "version": 1, "label": "Tens Frame"})
    return catalog


def _route(page, catalog, posts, prompts):
    def handler(route, request):
        if request.url.endswith("/api/library"):
            route.fulfill(status=200, content_type="application/json", body=json.dumps(catalog))
        elif request.url.endswith("/api/library/v2/formats"):
            posts.append(request.post_data_json)
            route.fulfill(status=200, content_type="application/json", body=json.dumps({
                "id": posts[-1]["id"], "version": 1, "label": posts[-1]["label"],
                "spec": posts[-1]["spec"], "active": True}))
        elif request.url.endswith("/api/library/blocks/prompt"):
            prompts.append(request.post_data_json)
            route.fulfill(status=200, content_type="application/json", body=json.dumps({
                "prompt": "EXACT INSTRUCTIONS", "version": 1, "icon_count": 1, "picture_count": 1}))
        else:
            route.continue_()

    page.route("**/api/library**", handler)


def test_one_pasted_plan_fills_format_block_and_book_forms(tmp_path):
    posts, prompts = [], []
    with running_app(tmp_path / "books") as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            _route(page, _plan_catalog(), posts, prompts)
            page.goto(base, wait_until="networkidle")
            page.locator("#open-library").click()

            # Book Format: paste the whole answer; the format code fills every step.
            page.locator('[data-library-tab="categories"]').click()
            page.locator('[data-claude-fill-box="format"] summary').click()
            page.locator('[data-claude-fill-text="format"]').fill(PLAN)
            status = page.locator('[data-claude-fill-box="format"] .claude-fill-status')
            status.wait_for()
            assert "made-up-block" in status.inner_text()
            assert page.locator("#format-id").input_value() == "grade-2-math"
            assert page.locator("#format-label").input_value() == "Grade 2 Math"
            assert page.locator("#format-description").input_value() == "Varied grade 2 maths practice."
            assert page.locator('[data-format-trim][value="6x9"]').is_checked()
            assert not page.locator('[data-format-trim][value="8.5x11"]').is_checked()
            page.locator("#format-v2-next").click()
            assert page.locator('[data-format-block][value="picture-sound@3"]').is_checked()
            assert page.locator('[data-format-block][value="tens-frame@2"]').is_checked()
            assert not page.locator('[data-format-block][value="tens-frame@1"]').is_checked()
            page.locator("#format-v2-next").click()
            assert page.locator('[name="format-progression-mode"][value="custom"]').is_checked()
            assert page.locator('[data-phase-field="label"]').first.input_value() == "Warm up"
            # A phase with one block would repeat one page: Studio asks for two.
            page.locator("#format-v2-next").click()
            page.locator(".inline-message").wait_for()
            assert "Too few in: Challenge" in page.locator(".inline-message").inner_text()
            page.locator('[data-format-phase="1"] [data-phase-block][value="picture-sound"]').check()
            page.locator("#format-v2-next").click()
            assert page.locator("#format-heading-color").input_value() == "#223344"
            assert page.locator("#format-block-style").input_value() == "outline"
            assert page.locator("#format-slot-padding").input_value() == "8"
            page.locator("#format-v2-activate").click()
            page.locator("#library-notice").wait_for()
            spec = posts[0]["spec"]
            phases = spec["progression"]["phases"]
            assert [phase["weight"] for phase in phases] == [30, 60, 10]
            assert [phase["id"] for phase in phases] == ["warm-up", "challenge", "extra"]
            assert [phase["block_ids"] for phase in phases] == [
                ["picture-sound", "tens-frame"], ["picture-sound", "tens-frame"],
                ["picture-sound", "tens-frame"]]
            assert spec["theme"]["accent_color"] == "#aa3300"

            # Block Lab: the saved plan offers its block; one click fills it and
            # builds the instructions for ChatGPT.
            page.locator('[data-library-tab="blocks"]').click()
            page.locator('[data-claude-fill="block"]').click()
            page.locator("#block-lab-prompt-panel:not(.hidden)").wait_for()
            assert page.locator('#library-form input[name="id"]').input_value() == "cat-count"
            assert page.locator('#library-form input[name="label"]').input_value() == "Cat Count"
            assert page.locator("#block-lab-size").input_value() == "one_third"
            goal = page.locator("#block-lab-goal").input_value()
            assert "cvc-cat" in goal
            assert ("Page rules. Studio checks on every page: there are 3 to 8 cats. Studio works "
                    "out itself: the number of cats. A person checks (review): the row looks "
                    "tidy.") in goal
            assert prompts[0]["id"] == "cat-count" and prompts[0]["size"] == "one_third"
            assert page.locator("#block-lab-prompt").input_value() == "EXACT INSTRUCTIONS"

            # New workbook: the book code fills the dialog.
            page.locator("#new-book").click()
            page.locator('[data-claude-fill="book"]').click()
            form = page.locator("#book-form")
            assert form.locator('[name="title"]').input_value() == "Math Quest Grade 2"
            assert form.locator('[name="author"]').input_value() == "Test Author"
            assert form.locator('[name="audience"]').input_value() == "grade 2"
            assert form.locator('[name="niche"]').input_value() == "Grade 2 maths"
            assert form.locator('[name="trim"]').input_value() == "8.5x11"
            assert form.locator('[name="pages"]').input_value() == "82"
            assert page.locator("#category-select").input_value() == "legacy-workbook@1"

            # A code meant for another form says where it belongs.
            page.locator('[data-claude-fill-text="book"]').fill(
                '{"studio":"block","id":"x","name":"X","goal":"Draw."}')
            assert "Library → Blocks" in page.locator(
                '[data-claude-fill-box="book"] .claude-fill-status').inner_text()
        finally:
            browser.close()
