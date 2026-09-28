"""The Book Format V2 wizard: blocks first, their resources ticked for you, one closed manifest."""
from __future__ import annotations

import json

from playwright.sync_api import sync_playwright

from test_workbook_webapp import running_app


def _catalog(*, fonts=True):
    font_rows = [{
        "id": "atkinson", "version": 1, "label": "Atkinson Hyperlegible",
        "spec": {"faces": [{"embedding_allowed": True}]},
    }] if fonts else []
    return {
        "icons": [], "pictures": [], "blocks": [], "categories": [], "built_in_icons": [],
        "diagnostics": {},
        "format_v2": {
            "capabilities": {
                "schema_version": 2,
                "supported_trims": ["6x9", "8.5x11"],
                "block_sizes": {"one_fifth": 3, "one_third": 5, "full": 15},
                "trusted_title_templates": ["centered", "centered-hero", "playful-grid"],
            },
            "icons": [{"id": "apple", "version": 2, "label": "Apple"}],
            "pictures": [{"id": "cvc-cat", "version": 1, "label": "CVC Cat"}],
            "fonts": font_rows,
            "assets": [],
            "blocks": [{
                "id": "picture-sound", "version": 3, "label": "Picture Sound",
                "spec": {
                    "schema_version": 2, "size": "one_third",
                    "assets": {"icons": [{"id": "apple", "version": 2}],
                               "pictures": [{"id": "cvc-cat", "version": 1}],
                               "fonts": [{"id": "atkinson", "version": 1}]},
                },
            }],
            "formats": [],
        },
    }


def _two_blocks(catalog):
    """Pages vary only with at least two blocks, so the wizard asks for two."""
    catalog["format_v2"]["blocks"].append({
        "id": "word-trace", "version": 1, "label": "Word Trace",
        "spec": {"schema_version": 2, "size": "one_fifth",
                 "assets": {"icons": [], "pictures": [], "fonts": []}},
    })
    return catalog


def _route_library(page, catalog, posts, uploads=None):
    uploads = uploads if uploads is not None else []

    def handler(route, request):
        if request.url.endswith("/api/library"):
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps(catalog))
        elif request.url.endswith("/api/library/v2/formats"):
            posts.append(request.post_data_json)
            payload = posts[-1]
            route.fulfill(status=200, content_type="application/json", body=json.dumps({
                "id": payload["id"], "version": 1, "label": payload["label"],
                "spec": payload["spec"], "active": True,
            }))
        elif "/api/library/v2/fonts?" in request.url:
            uploads.append(("font", request.url, request.post_data_buffer))
            route.fulfill(status=200, content_type="application/json", body=json.dumps({
                "id": "friendly-font", "version": 1, "label": "Friendly Font",
                "spec": {"faces": [{"embedding_allowed": True}]},
            }))
        elif "/api/library/v2/title-pdfs?" in request.url:
            uploads.append(("pdf", request.url, request.post_data_buffer))
            route.fulfill(status=200, content_type="application/json", body=json.dumps({
                "id": "my-cover-title-6x9", "version": 1,
                "label": "My cover title (6x9)",
                "spec": {"purpose": "title-page-pdf", "media_type": "application/pdf",
                         "intrinsic": {"pages": 1, "trim": "6x9", "fonts": []}},
            }))
        else:
            route.continue_()

    page.route("**/api/library**", handler)


def test_v2_wizard_takes_resources_from_blocks_then_posts_closed_dynamic_format(tmp_path):
    posts = []
    with running_app(tmp_path / "books") as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            _route_library(page, _two_blocks(_catalog()), posts)
            page.goto(base)
            page.locator("#open-library").click()
            page.locator('[data-library-tab="categories"]').click()

            assert "Existing books stay pinned" in page.locator(".format-wizard").inner_text()
            steps = page.locator(".format-steps li").all_inner_texts()
            assert [" ".join(step.split()[1:]) for step in steps] == [
                "Basics", "Blocks", "Progression", "Review"]
            page.locator("#format-id").fill("cvc-practice")
            page.locator("#format-label").fill("CVC Practice")
            page.locator("#format-description").fill("A varied CVC workbook.")
            page.locator("#format-v2-next").click()

            # Blocks come first; the error appears next to the Continue button.
            page.locator("#format-v2-next").click()
            page.locator(".inline-message").wait_for()
            assert "at least one block" in page.locator(".inline-message").inner_text()
            page.locator('[data-format-block][value="picture-sound@3"]').check()
            assert "5 of 15 page units" in page.locator(".format-wizard").inner_text()
            page.locator("#format-v2-next").click()
            # One block can only print the same page again and again.
            page.locator("#format-v2-next").click()
            page.locator(".inline-message").wait_for()
            assert "at least two blocks" in page.locator(".inline-message").inner_text()
            page.locator("#format-v2-back").click()
            page.locator('[data-format-block][value="word-trace@1"]').check()
            page.locator("#format-v2-next").click()

            # No resources or title-page step: each book uploads its own title page.
            assert "Progression" in page.locator(".format-steps li.current").inner_text()
            page.locator('[name="format-progression-mode"][value="easy-to-hard"]').check()
            page.locator("#format-v2-next").click()
            # Review: the font the block needs is already chosen.
            assert page.locator("#format-body-font").input_value() == "atkinson@1"
            page.locator("#format-v2-activate").click()
            page.locator("#library-notice").wait_for()

            assert len(posts) == 1
            payload = posts[0]
            assert set(payload) == {"id", "label", "spec"}
            assert set(payload["spec"]) == {
                "schema_version", "description", "supported_trims", "assets", "icons", "pictures",
                "fonts", "title_page", "page_model", "blocks", "progression", "theme",
            }
            assert payload["spec"]["blocks"] == [
                {"ref": {"id": "picture-sound", "version": 3}, "allowed_units": [5]},
                {"ref": {"id": "word-trace", "version": 1}, "allowed_units": [3]},
            ]
            # Exactly the resources the chosen block pins, added automatically.
            assert payload["spec"]["icons"] == [{"id": "apple", "version": 2}]
            assert payload["spec"]["pictures"] == [{"id": "cvc-cat", "version": 1}]
            assert payload["spec"]["fonts"]["body"] == {"id": "atkinson", "version": 1}
            assert payload["spec"]["title_page"] == {"mode": "book-pdf"}
            assert payload["spec"]["assets"] == []
            # Every new version is built with the current page design.
            assert payload["spec"]["page_model"]["layout_revision"] == 2
            assert payload["spec"]["page_model"]["age_band"] == "7-9"
            # ...and blocks that grow to fill their space on the page.
            assert payload["spec"]["page_model"]["block_fit"] == "fill-4"
            assert payload["spec"]["theme"]["block_style"] == "card"
            assert [phase["difficulty"] for phase in payload["spec"]["progression"]["phases"]] == [1, 3, 5]
        finally:
            browser.close()


def test_v2_wizard_uploads_a_raw_font_on_review(tmp_path):
    posts, uploads = [], []
    catalog = _two_blocks(_catalog(fonts=False))
    # This package deliberately has no font dependency, so the freshly uploaded font is enough.
    catalog["format_v2"]["blocks"][0]["spec"]["assets"]["fonts"] = []
    with running_app(tmp_path / "books") as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            _route_library(page, catalog, posts, uploads)
            page.goto(base)
            page.locator("#open-library").click()
            page.locator('[data-library-tab="categories"]').click()
            page.locator("#format-id").fill("cvc-own-font")
            page.locator("#format-label").fill("CVC Own Font")
            page.locator("#format-description").fill("CVC pages in my own font.")
            page.locator('[data-format-trim][value="8.5x11"]').uncheck()
            page.locator("#format-v2-next").click()
            page.locator('[data-format-block][value="picture-sound@3"]').check()
            page.locator('[data-format-block][value="word-trace@1"]').check()
            page.locator("#format-v2-next").click()
            page.locator("#format-v2-next").click()

            # Review says every book brings its own title page, and holds the fonts.
            assert "Each book uploads its own PDF" in page.locator(".format-summary").inner_text()
            page.get_by_text("Upload another font").click()
            page.locator("#format-font-id").fill("friendly-font")
            page.locator("#format-font-label").fill("Friendly Font")
            page.locator("#format-font-file").set_input_files({
                "name": "friendly.ttf", "mimeType": "font/ttf", "buffer": b"font-bytes",
            })
            page.locator("#format-upload-font").click()
            page.locator("#format-body-font").select_option("friendly-font@1")
            page.locator("#format-heading-font").select_option("friendly-font@1")
            page.locator("#format-v2-activate").click()
            page.locator("#library-notice").wait_for()

            assert [item[0] for item in uploads] == ["font"]
            assert uploads[0][2] == b"font-bytes"
            spec = posts[0]["spec"]
            assert spec["supported_trims"] == ["6x9"]
            assert spec["fonts"]["heading"] == {"id": "friendly-font", "version": 1}
            assert spec["title_page"] == {"mode": "book-pdf"} and spec["assets"] == []
        finally:
            browser.close()


def test_blocks_with_missing_resources_are_hidden_and_explained(tmp_path):
    posts = []
    catalog = _catalog()
    catalog["format_v2"]["pictures"] = []          # the picture was removed or switched off
    catalog["format_v2"]["blocks"].append({
        "id": "quick-write", "version": 1, "label": "Quick Write",
        "spec": {"schema_version": 2, "size": "one_fifth",
                 "assets": {"icons": [], "pictures": [], "fonts": []}},
    })
    with running_app(tmp_path / "books") as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            _route_library(page, catalog, posts)
            page.goto(base)
            page.locator("#open-library").click()
            page.locator('[data-library-tab="categories"]').click()
            page.locator("#format-id").fill("missing-resource-proof")
            page.locator("#format-label").fill("Missing Resource Proof")
            page.locator("#format-description").fill("Browser fixture for hidden blocks.")
            page.locator("#format-v2-next").click()

            # Picture Sound cannot be offered, and the page says why.
            assert page.locator('[data-format-block][value="picture-sound@3"]').count() == 0
            hidden = page.locator(".format-unavailable")
            assert "1 block is hidden" in hidden.inner_text()
            hidden.locator("summary").click()
            assert "Picture Sound" in hidden.inner_text()
            assert "picture cvc-cat v1" in hidden.inner_text()

            # Searching (and pressing Enter) never loses a tick or reloads Studio.
            search = page.locator("#format-block-search")
            search.fill("quick")
            search.press("Enter")
            page.locator('[data-format-block][value="quick-write@1"]').check()
            search.fill("nothing matches this")
            search.fill("")
            assert page.locator('[data-format-block][value="quick-write@1"]').is_checked()
            assert "Selected (1): Quick Write" in page.locator("[data-choice-summary]").inner_text()
        finally:
            browser.close()
