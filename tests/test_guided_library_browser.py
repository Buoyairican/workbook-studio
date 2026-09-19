"""A personal user can build and safely manage formats without editing Python."""
from __future__ import annotations

from playwright.sync_api import sync_playwright

from test_workbook_webapp import running_app
from workbook_studio import BookSpec, WorkbookService


SVG = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/></svg>'


def test_guided_library_full_browser_workflow(tmp_path, monkeypatch):
    root = tmp_path / "books"
    source = WorkbookService(root).create_project(BookSpec(
        niche="writing", title="Original workbook", author="A. Author",
        audience="ages 7-9", pages=24, year=2026,
    ))
    proofs = []
    monkeypatch.setattr(
        "workbook_studio.guided_catalog.proof_category",
        lambda category, style: proofs.append(category.key) or {"trims": {}},
    )
    with running_app(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(base)
            page.locator("#open-library").click()
            page.locator("#library-form").wait_for()

            page.locator('#library-form input[name="id"]').fill("dot")
            page.locator('#library-form input[name="label"]').fill("Dot")
            page.locator('#library-svg-file').set_input_files({
                "name": "dot.svg", "mimeType": "image/svg+xml", "buffer": SVG.encode(),
            })
            page.locator('#library-form input[name="keywords"]').fill("shape, count")
            page.locator('#library-form select[name="license"]').select_option("LicenseRef-UserOwned")
            page.locator('#library-form button[type="submit"]').click()
            page.get_by_text("Dot v1", exact=False).wait_for()

            page.locator('[data-library-tab="blocks"]').click()
            page.locator('#library-form input[name="id"]').fill("write")
            page.locator('#library-form input[name="label"]').fill("Writing lines")
            page.locator('#library-form button[type="submit"]').click()
            page.get_by_text("Writing lines v1", exact=False).wait_for()

            # Clone means version, not overwrite.
            page.locator('[data-library-clone="write@1"]').click()
            page.locator('[data-setting="lines"]').fill("6")
            page.locator('#library-form button[type="submit"]').click()
            page.locator('[data-library-clone="write@2"]').wait_for()
            assert page.locator('[data-library-clone="write@1"]').count() == 1

            page.locator('#library-clear').click()
            page.locator('#library-form input[name="id"]').fill("quiz")
            page.locator('#library-form input[name="label"]').fill("Quick quiz")
            page.locator('#library-template').select_option("multiple-choice")
            page.locator('#library-form button[type="submit"]').click()
            page.get_by_text("Quick quiz v1", exact=False).wait_for()

            page.locator('#library-clear').click()
            page.locator('#library-form input[name="id"]').fill("count-dots")
            page.locator('#library-form input[name="label"]').fill("Count dots")
            page.locator('#library-template').select_option("icon-count")
            page.locator('[data-setting="icon"]').select_option("dot")
            page.locator('#library-form button[type="submit"]').click()
            page.get_by_text("Count dots v1", exact=False).wait_for()

            page.locator('[data-library-tab="categories"]').click()
            page.locator('#library-form input[name="id"]').fill("guided-writing")
            page.locator('#library-form input[name="label"]').fill("Guided writing")
            page.locator('#library-form input[name="description"]').fill(
                "A guided writing workbook.",
            )
            page.locator('#library-form button[type="submit"]').click()
            page.get_by_text("Guided writing v1", exact=False).wait_for()
            assert proofs[-1] == ("guided-writing", 1)
            assert proofs.count(("guided-writing", 1)) == 1

            # Enabled category becomes a normal new-book choice.
            page.locator("#new-book").click()
            page.locator("#category-select").select_option("guided-writing@1")
            assert page.locator("#style-select").input_value() == "guided-guided-writing@1"
            page.locator("#cancel-dialog").click()

            # A category swap creates a copy and preserves the source.
            page.locator(f'[data-project="{source.project_id}"]').click()
            page.locator("#fork-book").click()
            page.locator("#fork-category").select_option("guided-writing@1")
            page.locator('#fork-form button[type="submit"]').click()
            page.locator("#fork-dialog").wait_for(state="hidden")
            page.locator(f'[data-project="{source.project_id}"]').wait_for()
            assert page.locator("[data-project]").count() == 2

            # Dependencies are disabled outside-in and enabled inside-out.
            page.locator("#open-library").click()
            page.locator('[data-library-tab="categories"]').click()
            page.locator('[data-library-enable="guided-writing@1"]').click()
            page.get_by_text("Guided writing v1 disabled", exact=False).wait_for()
            page.locator('[data-library-tab="blocks"]').click()
            page.locator('[data-library-enable="write@2"]').click()
            page.get_by_text("Writing lines v2 disabled", exact=False).wait_for()
            page.locator('[data-library-tab="categories"]').click()
            page.locator('[data-library-enable="guided-writing@1"]').click()
            page.locator("#library-error").wait_for()
            assert "Test and activate block write version 2 first" in page.locator("#library-error").inner_text()
            page.locator('[data-library-tab="blocks"]').click()
            page.locator('[data-library-enable="write@2"]').click()
            page.locator('[data-library-tab="categories"]').click()
            page.locator('[data-library-enable="guided-writing@1"]').click()
            page.get_by_text("Guided writing v1 tested and activated", exact=False).wait_for()

            # Removal is refused while a category references the version.
            page.locator('[data-library-tab="blocks"]').click()
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator('[data-library-remove="write@2"]').click()
            page.locator("#library-error").wait_for()
            assert "category uses this block version" in page.locator("#library-error").inner_text()
        finally:
            browser.close()
