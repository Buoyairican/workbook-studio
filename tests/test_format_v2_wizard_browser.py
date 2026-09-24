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


def test_v2_wizard_selects_block_resources_then_posts_closed_dynamic_format(tmp_path):
    posts = []
    with running_app(tmp_path / "books") as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            _route_library(page, _catalog(), posts)
            page.goto(base)
            page.locator("#open-library").click()
            page.locator('[data-library-tab="categories"]').click()

            assert "Existing books stay pinned" in page.locator(".format-wizard").inner_text()
            page.locator("#format-id").fill("cvc-practice")
            page.locator("#format-label").fill("CVC Practice")
            page.locator("#format-description").fill("A varied CVC workbook.")
            page.locator("#format-v2-next").click()

            # Blocks come first; the error appears next to the Continue button.
            page.locator("#format-v2-next").click()
            page.locator(".inline-message").wait_for()
            assert "at least one block" in page.locator(".inline-message").inner_text()
            page.locator('[data-format-block=""]').check()
            assert "5 of 15 page units" in page.locator(".format-wizard").inner_text()
            page.locator("#format-v2-next").click()

            # Resources arrive with everything the block needs already ticked.
            assert page.locator('[data-format-icon=""]').is_checked()
            assert page.locator('[data-format-picture=""]').is_checked()
            assert "needed by Picture Sound" in page.locator(".format-wizard").inner_text()
            assert page.locator("#format-body-font").input_value() == "atkinson@1"
            page.locator("#format-v2-next").click()
            page.locator("#format-v2-next").click()  # trusted dynamic title
            page.locator('[name="format-progression-mode"][value="easy-to-hard"]').check()
            page.locator("#format-v2-next").click()
            page.locator("#format-v2-activate").click()
            page.locator("#library-notice").wait_for()

            assert len(posts) == 1
            payload = posts[0]
            assert set(payload) == {"id", "label", "spec"}
            assert set(payload["spec"]) == {
                "schema_version", "description", "supported_trims", "assets", "icons", "pictures",
                "fonts", "title_page", "page_model", "blocks", "progression", "theme",
            }
            assert payload["spec"]["blocks"] == [{
                "ref": {"id": "picture-sound", "version": 3}, "allowed_units": [5],
            }]
            assert payload["spec"]["pictures"] == [{"id": "cvc-cat", "version": 1}]
            # Every new version is built with the current page design.
            assert payload["spec"]["page_model"]["layout_revision"] == 2
            assert payload["spec"]["page_model"]["age_band"] == "7-9"
            assert payload["spec"]["theme"]["block_style"] == "card"
            assert [phase["difficulty"] for phase in payload["spec"]["progression"]["phases"]] == [1, 3, 5]
        finally:
            browser.close()


def test_v2_wizard_uploads_raw_font_and_exact_trim_pdf(tmp_path):
    posts, uploads = [], []
    catalog = _catalog(fonts=False)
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
            page.locator("#format-id").fill("cvc-pdf-title")
            page.locator("#format-label").fill("CVC PDF Title")
            page.locator("#format-description").fill("CVC pages with my own first page.")
            page.locator('[data-format-trim][value="8.5x11"]').uncheck()
            page.locator("#format-v2-next").click()
            page.locator('[data-format-block=""]').check()
            page.locator("#format-v2-next").click()

            assert page.locator('[data-format-icon=""]').is_checked()
            page.locator("#format-font-id").fill("friendly-font")
            page.locator("#format-font-label").fill("Friendly Font")
            page.locator("#format-font-file").set_input_files({
                "name": "friendly.ttf", "mimeType": "font/ttf", "buffer": b"font-bytes",
            })
            page.locator("#format-upload-font").click()
            page.locator("#format-body-font").select_option("friendly-font@1")
            page.locator("#format-heading-font").select_option("friendly-font@1")
            page.locator("#format-v2-next").click()

            page.locator('[name="format-title-mode"][value="pdf"]').check()
            page.locator('[data-format-pdf-file="6x9"]').set_input_files({
                "name": "my-cover.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-test",
            })
            page.locator('[data-format-upload-pdf="6x9"]').click()
            page.get_by_text("My cover title (6x9)", exact=False).wait_for()
            page.locator("#format-v2-next").click()
            page.locator("#format-v2-next").click()
            page.locator("#format-v2-activate").click()
            page.locator("#library-notice").wait_for()

            assert [item[0] for item in uploads] == ["font", "pdf"]
            assert uploads[0][2] == b"font-bytes"
            assert uploads[1][2] == b"%PDF-test"
            spec = posts[0]["spec"]
            assert spec["supported_trims"] == ["6x9"]
            assert spec["title_page"] == {
                "mode": "pdf", "pages": {"6x9": {"id": "my-cover-title-6x9", "version": 1}},
            }
            assert spec["assets"] == [{
                "key": "title-small", "ref": {"id": "my-cover-title-6x9", "version": 1},
            }]
        finally:
            browser.close()


def test_resources_step_names_each_missing_exact_resource(tmp_path):
    posts = []
    with running_app(tmp_path / "books") as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            _route_library(page, _catalog(), posts)
            page.goto(base)
            page.locator("#open-library").click()
            page.locator('[data-library-tab="categories"]').click()
            page.locator("#format-id").fill("missing-resource-proof")
            page.locator("#format-label").fill("Missing Resource Proof")
            page.locator("#format-description").fill(
                "Browser fixture for exact block dependency guidance.",
            )
            page.locator("#format-v2-next").click()
            # Searching (and pressing Enter) never loses a tick or reloads Studio.
            search = page.locator("#format-block-search")
            search.fill("picture")
            search.press("Enter")
            page.locator('[data-format-block=""]').check()
            search.fill("nothing matches this")
            search.fill("")
            assert page.locator('[data-format-block=""]').is_checked()
            assert "Selected (1): Picture Sound" in page.locator("[data-choice-summary]").inner_text()
            page.locator("#format-v2-next").click()

            # Deliberately untick what Picture Sound needs.
            page.locator('[data-format-icon=""]').uncheck()
            page.locator('[data-format-picture=""]').uncheck()
            page.locator("#format-v2-next").click()
            message = page.locator(".inline-message")
            message.wait_for()
            text = message.inner_text()
            assert "Picture Sound" in text
            assert "icon Apple (apple@2)" in text
            assert "picture CVC Cat (cvc-cat@1)" in text
        finally:
            browser.close()
