"""A personal user can bulk-import icons and use Block Lab without code."""
from __future__ import annotations

import json
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

from test_block_lab_api import simple_package
from test_workbook_webapp import running_app
from workbook_studio.format_v2_layout import CURRENT_LAYOUT_REVISION, block_box_in
from workbook_studio.guided_manager import GuidedManager


SVG = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/></svg>'


def _current_library_catalog(*, block_ready: bool = True) -> dict:
    """Browser fixture containing both hidden legacy and current records."""
    modern_block = {
        "id": "cvc-sound-boxes", "version": 1, "label": "CVC Sound Boxes",
        "enabled": False, "active": False,
        "available_for_formats": block_ready,
        "spec": {
            "schema_version": 2, "kind": "workbook-block",
            "id": "cvc-sound-boxes", "version": 1,
            "label": "CVC Sound Boxes", "size": "one_third",
            "assets": {"icons": [], "pictures": [], "fonts": []},
        },
    }
    selectable = [{
        "id": "cvc-sound-boxes", "version": 1, "label": "CVC Sound Boxes",
        "size": "one_third", "units": 5,
        "assets": {"icons": [], "pictures": [], "fonts": []},
    }] if block_ready else []
    return {
        "icons": [], "pictures": [],
        "blocks": [
            {
                "id": "old-writing-lines", "version": 1,
                "label": "Old Writing Lines", "enabled": True, "active": True,
                "spec": {"id": "old-writing-lines", "template": "writing-lines",
                         "order": 1, "settings": {"lines": 4}},
            },
            modern_block,
        ],
        "categories": [{
            "id": "old-guided-format", "version": 1,
            "label": "Old Guided Format", "enabled": True, "active": True,
            "spec": {"description": "Legacy fixture", "blocks": [], "icons": []},
        }],
        "built_in_icons": [], "diagnostics": {}, "templates": [],
        "format_v2": {
            "capabilities": {
                "schema_version": 2,
                "supported_trims": ["6x9", "8.5x11"],
                "block_sizes": {"one_fifth": 3, "one_third": 5, "full": 15},
                "trusted_title_templates": ["centered"],
            },
            "icons": [], "pictures": [],
            "fonts": [{"id": "comic-neue", "version": 1,
                       "label": "Comic Neue"}],
            "assets": [], "blocks": selectable,
            "formats": [{
                "id": "cvc-practice", "version": 1, "label": "CVC Practice",
                "enabled": True, "active": True,
                "spec": {"description": "Current protected format"},
            }],
        },
    }


def _route_library(page, catalog_getter, *, retests=None, library_gets=None):
    retests = retests if retests is not None else []
    library_gets = library_gets if library_gets is not None else []

    def handler(route, request):
        path = urlparse(request.url).path
        if path == "/api/library":
            library_gets.append(path)
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps(catalog_getter()))
        elif path == "/api/library/blocks/cvc-sound-boxes/1/retest":
            retests.append((request.method, path))
            route.fulfill(status=200, content_type="application/json", body=json.dumps({
                "id": "cvc-sound-boxes", "version": 1,
                "label": "CVC Sound Boxes", "available_for_formats": True,
            }))
        else:
            route.continue_()

    page.route("**/api/library**", handler)


def _fake_block_proof(package, *, previews=False, require_fit=True, new_block=False):
    report = {"trims": {"6x9": {}, "8.5x11": {}}, "fixture": "maximum", "age_bands": ["7-9"],
              "quality": {"7-9": {trim: {"fill": 0.8, "failures": []}
                                  for trim in ("6x9", "8.5x11")},
                          "4-6": {trim: {"fill": 0.9, "failures": ["the longest allowed "
                                                                   "content does not fit"]}
                                  for trim in ("6x9", "8.5x11")}}}
    if previews:
        report["previews"] = []
    return report


def test_bulk_icons_and_block_lab_browser_workflow(tmp_path, monkeypatch):
    monkeypatch.setattr(GuidedManager, "_proof_components", staticmethod(lambda *args: None))
    monkeypatch.setattr(GuidedManager, "_proof_block_package", staticmethod(_fake_block_proof))
    with running_app(tmp_path / "books") as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(base)
            page.locator("#open-library").click()
            page.locator("#library-bulk-files").set_input_files([
                {"name": "apple-something.svg", "mimeType": "image/svg+xml",
                 "buffer": SVG.encode()},
                {"name": "happy-face.svg", "mimeType": "image/svg+xml",
                 "buffer": SVG.encode()},
            ])
            assert "Apple Something" in page.locator("#library-bulk-selection").inner_text()
            page.locator("#library-bulk-import").click()
            page.get_by_text("Apple Something v1", exact=False).wait_for()
            page.get_by_text("Happy Face v1", exact=False).wait_for()

            page.locator('[data-library-tab="blocks"]').click()
            page.locator('#library-form input[name="id"]').fill("feeling-words")
            page.locator('#library-form input[name="label"]').fill("Feeling Words")
            page.locator("#block-lab-size").select_option("one_third")
            page.locator("#block-lab-goal").fill(
                "Show a face and ask the child to name the feeling.",
            )
            page.locator("#block-lab-generate").click()
            page.locator("#block-lab-prompt-panel").wait_for()
            prompt = page.locator("#block-lab-prompt").input_value()
            assert "apple-something@1" in prompt
            assert "happy-face@1" in prompt
            assert "one_third" in prompt
            width, height = block_box_in("6x9", 5, revision=CURRENT_LAYOUT_REVISION)
            assert f"{width:.3f} x {height:.3f} in" in prompt

            page.locator("#block-lab-package").fill(json.dumps(simple_package()))
            page.locator("#block-lab-import").click()
            # Nothing is saved until the preview is approved.
            page.locator(".block-preview").wait_for()
            assert "Prints well for ages 7-9" in page.locator(".block-preview").inner_text()
            assert "does not fit" in page.locator(".block-preview-cell.fails").first.inner_text()
            assert page.locator(".library-item strong", has_text="Feeling Words").count() == 0
            page.locator("#block-lab-approve").click()
            page.locator(".library-item strong", has_text="Feeling Words").wait_for()
            assert page.get_by_text("Ready for Book Formats", exact=False).count() == 1
        finally:
            browser.close()


def test_library_shows_only_current_creation_tools_and_rows(tmp_path):
    catalog = _current_library_catalog()
    with running_app(tmp_path / "books") as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            _route_library(page, lambda: catalog)
            page.goto(base)
            page.locator("#open-library").click()
            page.locator("#library-bulk-files").wait_for()

            # Icons keep the filename-based bulk workflow and remove the old
            # single-icon custom-details form.
            assert page.locator("#library-bulk-files").count() == 1
            assert page.locator("#library-svg-file").count() == 0
            assert page.locator(".library-or").count() == 0
            assert "add one icon with custom details" not in page.locator("#main").inner_text().lower()

            # Block Lab remains, while both the old editor and schema-one rows
            # are hidden from day-to-day use.
            page.locator('[data-library-tab="blocks"]').click()
            assert page.locator(".block-lab").count() == 1
            assert page.locator("#block-lab-generate").count() == 1
            assert page.locator(".legacy-block-editor").count() == 0
            assert page.locator("#library-template").count() == 0
            assert page.get_by_text("CVC Sound Boxes", exact=False).count() >= 1
            assert page.get_by_text("Old Writing Lines", exact=False).count() == 0

            # Book Formats expose only the current wizard and current format
            # rows. Version jargon from the retired builders is not shown.
            page.locator('[data-library-tab="categories"]').click()
            main = page.locator("#main")
            assert page.locator(".format-wizard").count() == 1
            assert page.locator(".legacy-format-editor").count() == 0
            assert page.get_by_text("CVC Practice", exact=False).count() >= 1
            assert page.get_by_text("Old Guided Format", exact=False).count() == 0
            text = main.inner_text()
            assert "Older" not in text
            assert "V1" not in text
            assert "V2" not in text
        finally:
            browser.close()


def test_stale_block_can_be_retested_and_library_reloads(tmp_path):
    state = {"ready": False}
    retests, library_gets = [], []

    def catalog():
        return _current_library_catalog(block_ready=state["ready"])

    with running_app(tmp_path / "books") as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()

            def handler(route, request):
                path = urlparse(request.url).path
                if path == "/api/library":
                    library_gets.append(path)
                    route.fulfill(status=200, content_type="application/json",
                                  body=json.dumps(catalog()))
                elif path == "/api/library/blocks/cvc-sound-boxes/1/retest":
                    retests.append((request.method, path))
                    state["ready"] = True
                    route.fulfill(status=200, content_type="application/json",
                                  body=json.dumps(catalog()["blocks"][1]))
                else:
                    route.continue_()

            page.route("**/api/library**", handler)
            page.goto(base)
            page.locator("#open-library").click()
            page.locator('[data-library-tab="blocks"]').click()

            row = page.locator(".library-item", has_text="CVC Sound Boxes")
            assert "Needs a new print test after Studio was updated" in row.inner_text()
            retest = row.locator('[data-block-retest="cvc-sound-boxes@1"]')
            assert retest.count() == 1
            retest.click()

            page.locator(".library-item", has_text="Ready for Book Formats").wait_for()
            assert retests == [
                ("POST", "/api/library/blocks/cvc-sound-boxes/1/retest"),
            ]
            assert len(library_gets) >= 2
            row = page.locator(".library-item", has_text="CVC Sound Boxes")
            assert "Ready for Book Formats" in row.inner_text()
            assert row.locator('[data-block-retest="cvc-sound-boxes@1"]').count() == 0
        finally:
            browser.close()
