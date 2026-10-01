"""The dot grid: classic blocks whose parts can be moved by JSON."""
from __future__ import annotations

import json

import pytest

from workbook_studio import block_grid
from workbook_studio.block_packages import (BlockPackageValidationError,
                                            validate_block_package)
from workbook_studio.classic_blocks import classic_package, fixtures
from workbook_studio.definitions import default_registry
from workbook_studio.guided_manager import GuidedManager

block_grid.install()

SAMPLE = fixtures("venn-sort")["maximum"]


def _package(grid=None, version=2):
    package = classic_package("venn-sort")
    package["version"] = version
    if grid is not None:
        package["layout"]["grid"] = grid
    return package


def test_the_default_layout_keeps_labels_off_the_circles():
    for sample in fixtures("venn-sort").values():
        assert block_grid.check("venn-sort", sample, {}) == []
    long_label = {**SAMPLE, "left_label": "Animals that live on farms"}
    assert block_grid.check("venn-sort", long_label, {}) == []


def test_parts_that_touch_are_refused_in_plain_words():
    on_the_line = {"parts": {"left_label": {"at": [3.5, 2]}}}
    assert block_grid.check("venn-sort", SAMPLE, on_the_line) == [
        "The left label touches the line of the left circle. Move it fully outside the circle."]
    apart = {"parts": {"left_circle": {"at": [2, 5.5], "radius": 1.5}}}
    assert any("must overlap" in problem for problem in block_grid.check("venn-sort", SAMPLE, apart))
    across = {"lines": [{"from": [0.5, 1], "to": [12.5, 1]}]}
    assert any("dividing line" in problem for problem in block_grid.check("venn-sort", SAMPLE, across))
    outside = {"parts": {"word_bank": {"at": [6.5, 12.75]}}}
    assert any("goes outside" in problem for problem in block_grid.check("venn-sort", SAMPLE, outside))
    assert block_grid.shape_problems("venn-sort", {"parts": {"title": {}}})


def test_without_a_grid_the_block_prints_exactly_as_before():
    plain = validate_block_package(_package(version=1))
    before = plain.render(SAMPLE)
    assert '<div class="venn-tray">' in before and "wbp-grid-svg" not in before
    moved = validate_block_package(_package({"parts": {"left_label": {"at": [3, 0.75]}}}))
    after = moved.render(SAMPLE)
    assert "wbp-grid-svg" in after and "venn-tray" not in after and "Where Does It Go" in after
    assert 'x="30"' in after and SAMPLE["left_label"] in after


def test_a_package_with_a_bad_grid_is_refused():
    with pytest.raises(BlockPackageValidationError) as caught:
        validate_block_package(_package({"parts": {"left_label": {"at": [3.5, 2]}}}))
    assert any("touches the line" in item.message for item in caught.value.diagnostics)
    with pytest.raises(BlockPackageValidationError):
        validate_block_package({**classic_package("logic-grid"), "version": 2,
                                "layout": {"type": "classic_block", "block": "logic-grid",
                                           "grid": {}}})


def test_page_content_that_would_touch_is_refused():
    package = validate_block_package(_package({}))
    crowded = {**SAMPLE, "items": [{"text": "W" * 18, "region": region}
                                   for region in ["left", "right", "both"] * 2 + ["left", "right"]]}
    with pytest.raises(BlockPackageValidationError) as caught:
        package.validate_content(crowded)
    assert "word bank" in caught.value.diagnostics[0].message


def test_grid_preview_makes_the_next_version(tmp_path, monkeypatch):
    monkeypatch.setattr(GuidedManager, "_proof_block_package", staticmethod(
        lambda package, **_: {"trims": {}, "fixture": "maximum", "age_bands": ["7-9"]}))
    manager = GuidedManager(tmp_path, default_registry())
    manager.publish_block_package(classic_package("venn-sort"))
    assert "classic-venn-sort" in manager.catalog()["grid_blocks"]

    bad = manager.grid_preview("classic-venn-sort", {"parts": {"left_label": {"at": [3.5, 2]}}})
    assert bad["examples"][0]["problems"]
    preview = manager.grid_preview("classic-venn-sort", {"parts": {"left_label": {"at": [3, 1]}}})
    assert all(not example["problems"] for example in preview["examples"])
    assert 'fill="#e8175d"' in preview["examples"][0]["svg"]          # the dots, for the preview
    package = json.loads(preview["package"])
    assert package["version"] == preview["version"] == 2
    record = manager.publish_block_package(preview["package"])
    assert record["version"] == 2
    saved = manager.store.get("block", "classic-venn-sort", 2)["spec"]
    assert saved["layout"]["grid"] == {"parts": {"left_label": {"at": [3, 1]}}}
    assert "e8175d" not in validate_block_package(saved).render(SAMPLE)   # dots never print


def test_library_dot_grid_panel_shows_the_dots_and_refuses_touching_parts(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright

    from test_workbook_webapp import running_app

    good = {"fill": 0.9, "failures": []}
    monkeypatch.setattr(GuidedManager, "_proof_block_package", staticmethod(
        lambda package, **_: {"trims": {}, "fixture": "maximum", "age_bands": ["7-9"],
                              "quality": {"7-9": {"6x9": good, "8.5x11": good}},
                              "previews": []}))
    root = tmp_path / "books"
    GuidedManager(root, default_registry()).publish_block_package(classic_package("venn-sort"))
    with running_app(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.goto(base, wait_until="networkidle")
            page.evaluate("openBlockInLibrary('classic-venn-sort', 1)")
            page.locator("#grid-panel .grid-svg svg").first.wait_for()
            assert page.locator("#grid-panel .grid-svg svg circle[fill='#e8175d']").count() > 50
            assert page.locator("#grid-test").is_enabled()

            grid = {"parts": {"left_label": {"at": [3.5, 2]}}}
            page.locator("#grid-json").fill(json.dumps(grid))
            page.locator("#grid-show").click()
            page.locator("#grid-problems:not(.hidden)").wait_for()
            assert "touches the line of the left circle" in page.locator("#grid-problems").inner_text()
            assert page.locator("#grid-test").is_disabled()

            page.locator("#grid-reset").click()
            page.wait_for_function("!document.querySelector('#grid-test')?.disabled")
            page.screenshot(path=str(tmp_path / "grid.png"), full_page=True)
            page.locator("#grid-test").click()
            page.locator("#block-lab-approve").wait_for(timeout=60_000)
            assert '"grid"' in page.locator("#block-lab-package").input_value()
        finally:
            browser.close()
