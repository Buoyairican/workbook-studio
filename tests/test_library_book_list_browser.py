"""Browser checks: one-click dot grid save, newest format version, book list."""
from __future__ import annotations

import time

from playwright.sync_api import sync_playwright

import fill4_book as kit
from test_workbook_webapp import running_app
from workbook_studio import BookSpec
from workbook_studio.classic_blocks import classic_package
from workbook_studio.definitions import default_registry
from workbook_studio.guided_manager import GuidedManager


def test_dot_grid_save_makes_the_new_version_in_one_click(tmp_path):
    root = tmp_path / "books"
    GuidedManager(root, default_registry()).publish_block_package(classic_package("venn-sort"))
    with running_app(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1366, "height": 900})
            page.goto(base, wait_until="networkidle")
            page.locator("#open-library").click()
            page.locator("[data-library-tab='blocks']").click()
            page.locator("#library-search").fill("classic-venn-sort")
            page.locator("article:visible button", has_text="Create new version").first.click()
            page.locator("#grid-show").wait_for()
            grid = page.locator("#grid-json")
            grid.fill(grid.input_value().replace('"at": [6.5, 15.5]', '"at": [6.5, 15.75]'))
            page.locator("#grid-show").click()
            page.locator("#grid-test").wait_for()
            page.locator("#grid-test").click()
            page.wait_for_function(
                "document.querySelector('#library-notice')?.innerText.includes('v2 is saved')",
                timeout=120_000)
        finally:
            browser.close()
    versions = sorted(item["version"] for item in GuidedManager(root, default_registry()).catalog()["blocks"]
                      if item["id"] == "classic-venn-sort")
    assert versions == [1, 2]


def test_new_book_picks_the_newest_format_and_lists_books_newest_first(tmp_path, monkeypatch):
    root = tmp_path / "books"
    service, category = kit.install(root, monkeypatch)
    manager = GuidedManager(root, default_registry())
    manager.publish_format_v2("quality-format", "Quality Format",
                              kit.format_spec(manager, {"heading_color": "#222222"}))
    for title in ("Zebra Book", "Apple Book"):
        service.create_project(BookSpec(
            niche="x", title=title, author="A", audience="grade 1", trim="6x9", pages=18, year=2026,
            category_id=category["id"], category_version=category["version"],
            style_id=category["styles"][0]["id"], style_version=category["styles"][0]["version"]))
        time.sleep(0.02)
    with running_app(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1366, "height": 900})
            page.goto(base, wait_until="networkidle")
            # Newest first, not alphabetical, and the search filters the list.
            assert page.locator(".project-link strong").all_inner_texts() == ["Apple Book", "Zebra Book"]
            page.locator("#project-search").fill("zeb")
            assert page.locator(".project-link strong").all_inner_texts() == ["Zebra Book"]

            page.locator("#new-book").click()
            options = page.locator("#category-select option").all_inner_texts()
            assert options.count("Quality Format · v2") == 1 and "Quality Format · v1" not in options
            page.locator("#category-select").select_option("quality-format@2")
            page.locator("#category-select").click(button="right")
            page.locator("[data-category-version='quality-format@1']").click()
            assert page.locator("#category-select").input_value() == "quality-format@1"
            assert "newest is v2" in page.locator("#category-version-note").inner_text()
        finally:
            browser.close()


def test_fork_titles_count_up_without_repeating():
    from workbook_studio.service import fork_title
    assert fork_title("CVC Words") == "CVC Words — V2"
    assert fork_title("CVC Words", {"CVC Words — V2"}) == "CVC Words — V3"
    assert fork_title("CVC Words — V2") == "CVC Words — V2.2"
    assert fork_title("CVC Words — V2.2") == "CVC Words — V2.3"
    assert fork_title("CVC Words — V2", {"CVC Words — V2.2"}) == "CVC Words — V2.3"
    assert fork_title("CVC Words — new version") == "CVC Words — V2.2"


def test_library_shows_one_card_per_format_with_a_version_menu(tmp_path, monkeypatch):
    root = tmp_path / "books"
    kit.install(root, monkeypatch)
    manager = GuidedManager(root, default_registry())
    for colour in ("#222222", "#333333"):
        manager.publish_format_v2("quality-format", "Quality Format",
                                  kit.format_spec(manager, {"heading_color": colour}))
    with running_app(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1366, "height": 900})
            page.on("dialog", lambda dialog: dialog.accept())
            page.goto(base, wait_until="networkidle")
            page.locator("#open-library").click()
            page.locator("[data-library-tab='categories']").click()
            cards = page.locator(".format-list-section article")
            assert cards.count() == 1 and "v3" in cards.first.locator("strong").inner_text()
            cards.first.click(button="right")
            page.locator("[data-pick-version='1']").click()
            assert "v1" in cards.first.locator("strong").inner_text()
            cards.first.click(button="right")
            page.locator("[data-delete-version='1']").click()
            page.wait_for_function("document.querySelector('#library-notice')?.innerText.includes('v1 was removed')")
            assert "2 versions" in cards.first.locator("strong").inner_text()
        finally:
            browser.close()
