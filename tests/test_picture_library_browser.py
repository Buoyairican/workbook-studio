"""Studio presents icons and workbook pictures as separate image libraries."""
from __future__ import annotations

import json
from io import BytesIO

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

from test_workbook_webapp import running_app


FILENAME = "ChatGPT Image Sep 20, 2026, 05_17_08 PM.png"


def _transparent_png() -> bytes:
    stream = BytesIO()
    image = Image.new("RGBA", (1254, 1254), (0, 0, 0, 0))
    ImageDraw.Draw(image).ellipse((220, 180, 1034, 1080), fill=(0, 0, 0, 255))
    image.save(stream, format="PNG")
    return stream.getvalue()


def test_images_tab_bulk_uploads_png_without_showing_icons_at_same_time(tmp_path):
    catalog = {
        "icons": [], "pictures": [], "blocks": [], "categories": [],
        "built_in_icons": [{"id": "star", "label": "Star", "keywords": []}],
        "diagnostics": {},
        "format_v2": {"capabilities": {}, "icons": [], "pictures": [],
                      "fonts": [], "assets": [], "blocks": [], "formats": []},
    }
    uploads = []
    changes = []

    def route_library(route, request):
        if request.url.endswith("/api/library"):
            route.fulfill(status=200, content_type="application/json", body=json.dumps(catalog))
            return
        if request.url.endswith("/api/library/pictures/bulk"):
            body = request.post_data_json
            uploads.append(body)
            assert body["files"][0]["filename"] == FILENAME
            assert body["files"][0]["png"].startswith("data:image/png;base64,")
            record = {
                "id": "chatgpt-image-sep-20-2026-05-17-08-pm", "version": 1,
                "label": "Chatgpt Image Sep 20 2026 05 17 08 Pm",
                "spec": {"purpose": "workbook-picture", "media_type": "image/png",
                         "width_px": 1024, "height_px": 1024,
                         "license": "LicenseRef-UserOwned"},
            }
            catalog["pictures"] = [record]
            catalog["format_v2"]["pictures"] = [record]
            route.fulfill(status=200, content_type="application/json", body=json.dumps({
                "imported": [{**record, "new_version": False, "warnings": []}],
                "failed": [],
            }))
            return
        if request.url.endswith("/enabled") and "/api/library/pictures/" in request.url:
            enabled = request.post_data_json["enabled"]
            changes.append(("enabled", enabled))
            record = catalog["pictures"][0]
            record["enabled"] = enabled
            record["active"] = enabled
            catalog["format_v2"]["pictures"] = [record] if enabled else []
            route.fulfill(status=200, content_type="application/json", body=json.dumps(record))
            return
        if request.method == "DELETE" and "/api/library/pictures/" in request.url:
            changes.append(("remove", True))
            catalog["pictures"] = []
            catalog["format_v2"]["pictures"] = []
            route.fulfill(status=200, content_type="application/json", body='{"removed":true}')
            return
        if request.url.endswith("/preview") and "/api/library/pictures/" in request.url:
            route.fulfill(status=200, content_type="image/png", body=_transparent_png())
            return
        route.continue_()

    with running_app(tmp_path / "books") as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.route("**/api/library**", route_library)
            page.goto(base)
            page.locator("#open-library").click()
            assert page.locator('[data-library-tab="icons"]').inner_text() == "Images"
            assert page.locator('[data-image-tab="icons"]').get_attribute("aria-selected") == "true"
            assert page.locator("#library-bulk-files").count() == 1

            page.locator('[data-image-tab="pictures"]').click()
            assert page.locator('[data-image-tab="pictures"]').get_attribute("aria-selected") == "true"
            assert page.locator("#library-bulk-files").count() == 0
            assert page.locator("#library-picture-files").count() == 1
            assert page.get_by_text("Built-in Lucide icons", exact=False).count() == 0

            page.locator("#library-picture-files").set_input_files({
                "name": FILENAME, "mimeType": "image/png", "buffer": _transparent_png(),
            })
            assert "Chatgpt Image Sep 20" in page.locator("#library-picture-selection").inner_text()
            page.locator("#library-picture-import").click()
            page.get_by_text("Chatgpt Image Sep 20 2026 05 17 08 Pm v1", exact=False).wait_for()
            assert len(uploads) == 1
            assert "1024 × 1024 PNG" in page.locator(".library-item").inner_text()
            assert page.locator(".picture-thumb").count() == 1

            page.get_by_role("button", name="Disable for new designs").click()
            page.get_by_role("button", name="Enable for new designs").wait_for()
            assert ("enabled", False) in changes
            page.get_by_role("button", name="Enable for new designs").click()
            page.get_by_role("button", name="Disable for new designs").wait_for()
            assert ("enabled", True) in changes

            page.on("dialog", lambda dialog: dialog.accept())
            page.get_by_role("button", name="Remove", exact=True).click()
            page.get_by_text("No uploaded pictures yet", exact=False).wait_for()
            assert ("remove", True) in changes
        finally:
            browser.close()
