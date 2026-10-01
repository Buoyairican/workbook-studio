"""A new Book Format version starts from the newest version of each block."""
from __future__ import annotations

import copy

import pytest
from playwright.sync_api import sync_playwright

import fill4_book as kit
from test_workbook_webapp import running_app
from workbook_studio.definitions import default_registry
from workbook_studio.guided_manager import GuidedManager
from workbook_studio.starter_blocks import starter_blocks


def test_new_format_version_switches_to_the_newest_blocks(tmp_path, monkeypatch):
    root = tmp_path / "books"
    kit.install(root, monkeypatch)
    manager = GuidedManager(root, default_registry())
    package = copy.deepcopy(next(item for item in starter_blocks() if item["id"] == "rhyme-match"))
    package["label"] = "Rhyme Match Plus"
    package["version"] = 2
    manager.publish_block_package(package)
    versions = sorted(item["version"] for item in manager.catalog()["format_v2"]["blocks"]
                      if item["id"] == "rhyme-match")
    assert versions == [1, 2]

    with running_app(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.goto(base, wait_until="networkidle")
            page.locator("#open-library").click()
            page.locator("[data-library-tab='categories']").click()
            page.locator("[data-format-v2-clone='quality-format@1']").click()
            blocks = page.evaluate("state.formatV2Wizard.draft.blocks")
            assert "rhyme-match@2" in blocks and "rhyme-match@1" not in blocks
            assert "fill-the-blank@1" in blocks and len(blocks) == len(kit.BLOCKS)
            assert "Rhyme Match Plus v1 → v2" in page.locator("#library-notice").inner_text()
        finally:
            browser.close()
