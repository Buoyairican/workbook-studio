"""The Library page is exactly as tall as its content: no empty space to scroll into."""
from __future__ import annotations

from playwright.sync_api import sync_playwright

from test_workbook_webapp import running_app
from workbook_studio.definitions import default_registry
from workbook_studio.guided_manager import GuidedManager

import test_picture_assets as pictures


def test_a_long_picture_list_does_not_stretch_the_page(tmp_path):
    manager = GuidedManager(tmp_path / "books", default_registry())
    manager.publish_bulk_pictures(
        [{"filename": f"picture-{number}.png", "png": pictures._png()} for number in range(14)],
        license="LicenseRef-UserOwned")
    with running_app(tmp_path / "books") as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1900, "height": 740})
            page.goto(base, wait_until="networkidle")
            page.locator("#open-library").click()
            page.locator('[data-image-tab="pictures"]').click()
            page.locator("[data-select-item]").first.wait_for()
            height, content = page.evaluate("""() => [document.documentElement.scrollHeight,
                Math.ceil(document.querySelector('#main').getBoundingClientRect().bottom + scrollY)]""")
            assert height <= content + 2
        finally:
            browser.close()
