"""A failed layout can be repaired in the browser without starting over."""
from __future__ import annotations

import json

from playwright.sync_api import sync_playwright

from kidsbook import fit as fit_stage
from kidsbook.fill import FillReport
from workbook_studio import WorkbookService

from test_workbook_webapp import ready_project, running_app


def test_overflow_repair_survives_reload_and_rebuilds_pdf(tmp_path, monkeypatch):
    root = tmp_path / "books"
    created = ready_project(root)
    original_fit = fit_stage.fit
    attempts = 0

    def overflow_once(book, browser_page):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return "<html></html>", fit_stage.FitReport(unfitted=[5, 13]), FillReport()
        return original_fit(book, browser_page)

    monkeypatch.setattr(fit_stage, "fit", overflow_once)
    with running_app(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(base)
            page.locator(f'[data-project="{created.project_id}"]').click()
            page.locator('[data-stage="build"]').click()
            page.locator("#start-build").click()
            panel = page.locator("#repair-panel")
            panel.wait_for(timeout=20000)
            assert "batch-01.json" in panel.inner_text()
            assert "batch-02.json" in panel.inner_text()
            assert "5" in panel.inner_text() and "13" in panel.inner_text()

            page.reload()
            page.locator(f'[data-project="{created.project_id}"]').click()
            panel.wait_for(timeout=10000)
            page.locator('[data-repair-batch="1"]').click()
            editor = page.locator("#repair-json")
            editor.wait_for()
            assert "pages[0]" in panel.inner_text()
            revised = json.loads(editor.input_value())
            assert revised["pages"][0]["page"] == 5
            revised["pages"][0]["blocks"][0]["heading"] = "Find the Way"
            revised["pages"][0]["blocks"][0]["goal"] = "Reach the prize!"
            editor.fill(json.dumps(revised))
            page.locator("#save-repair").click()
            page.wait_for_function(
                "document.querySelector('#repair-panel')?.textContent.includes('Revised')"
            )
            assert list((created.path / ".studio" / "revisions").rglob("*.json"))

            page.locator("#retry-pdf").click()
            page.locator(".download-card").wait_for(timeout=45000)
            assert WorkbookService(root).latest_pdf(created.project_id).is_file()
        finally:
            browser.close()
