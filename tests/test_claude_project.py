"""The Claude Project kit: instructions, a Studio guide, and the user's library."""
from __future__ import annotations


from workbook_studio import project_export
from workbook_studio.classic_blocks import sizes as classic_sizes
from workbook_studio.definitions import default_registry
from workbook_studio.guided_manager import GuidedManager
from workbook_studio.starter_blocks import starter_blocks

import test_picture_assets as pictures


def test_instructions_ask_for_a_short_paste_ready_plan_and_kdp_safety():
    text = project_export.INSTRUCTIONS.read_text(encoding="utf-8")
    for phrase in ("Fill from Claude", "## Fill codes",
                   "Upload transparent PNG pictures", "Pictures over icons",
                   "Series without repetition", "tmsearch.uspto.gov",
                   "Check before publishing", "never write them", "no introduction",
                   "Give every new block its page rules", "studio_works_out"):
        assert phrase in text, phrase


def test_guide_is_generated_from_studio_itself():
    guide = project_export.studio_guide()
    assert "| 1/3 page (Medium) | 4.67 × 2.36 | 6.77 × 2.90 |" in guide
    assert "| 4-6 | Pre-K to kindergarten | 16pt |" in guide
    assert "3 lg, 4 md or 5 sm pictures" in guide and "grid with 2 columns" in guide
    assert all(f"`{package['id']}`" in guide for package in starter_blocks())
    assert all(f"`classic-{name}`" in guide for name in classic_sizes())
    assert "## Page rules: what Studio checks on every page" in guide


def test_library_export_lists_blocks_pictures_and_missing_ready_made_blocks(tmp_path, monkeypatch):
    monkeypatch.setattr(GuidedManager, "_proof_block_package", staticmethod(
        lambda package, **_: {"trims": {}, "fixture": "maximum", "age_bands": ["4-6", "7-9"]}))
    manager = GuidedManager(tmp_path / "books", default_registry())
    manager.publish_bulk_pictures([{"filename": "cat.png", "png": pictures._png()}],
                                  license="LicenseRef-UserOwned")
    own = next(item for item in starter_blocks() if item["id"] == "sound-boxes")
    own = {**own, "id": "cat-sounds", "label": "Cat Sounds",
           "content_prompt": "Say the picture's name and write its sounds."}
    manager.publish_block_package(own)

    text = project_export.library_markdown(manager)
    assert "## Your own blocks (made with AI) (1)" in text
    # A print-tested block is ready for formats, so Claude must not be told to retest it.
    assert "`cat-sounds` v1 — Cat Sounds · 1/3 page (Medium) · ages 4-6, 7-9 · active ·" in text
    assert "Say the picture's name and write its sounds." in text
    assert "- `cat` v1 — Cat" in text
    assert "## Not added yet" in text and "classic-maze-path" in text

    folder = project_export.export(tmp_path / "books", tmp_path / "kit")
    names = sorted(path.name for path in folder.iterdir())
    assert names == ["README.txt", "my-studio-library.txt", "paste-into-instructions.md",
                     "studio-guide.txt"]
    assert (folder / "paste-into-instructions.md").read_text(encoding="utf-8") == \
        project_export.INSTRUCTIONS.read_text(encoding="utf-8")


def test_studio_library_button_exports_next_to_the_books_folder(tmp_path):
    from playwright.sync_api import sync_playwright

    from test_workbook_webapp import request, running_app

    books = tmp_path / "books"
    with running_app(books) as base:
        status, _ = request(base, "/api/claude-project/export", method="POST")
        assert status == 403                              # needs the Studio window's token
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page()
                page.goto(base, wait_until="networkidle")
                page.locator("#open-library").click()
                page.locator("#claude-export").click()
                result = page.locator("#claude-export-result")
                result.locator("strong").wait_for()
                assert "Claude Project files saved" in result.inner_text()
                assert "paste-into-instructions.md" in result.inner_text()
                assert str(tmp_path / "Claude Project Files") in result.inner_text()
            finally:
                browser.close()
    folder = tmp_path / "Claude Project Files"
    assert sorted(path.name for path in folder.iterdir()) == [
        "README.txt", "my-studio-library.txt", "paste-into-instructions.md", "studio-guide.txt"]


def test_planner_fill_code_templates_are_valid_json_for_every_form():
    import json
    import re

    from workbook_studio.project_export import INSTRUCTIONS, studio_guide

    codes = [json.loads(block) for block in
             re.findall(r"```json\n(.*?)\n```", INSTRUCTIONS.read_text(encoding="utf-8"), re.S)]
    assert [code["studio"] for code in codes] == ["block", "format", "book", "pages"]
    assert "## Fill codes" in studio_guide()


def test_library_export_lists_each_blocks_page_rules(tmp_path, monkeypatch):
    from test_block_checks import add_up_package

    monkeypatch.setattr(GuidedManager, "_proof_block_package", staticmethod(
        lambda package, **_: {"trims": {}, "fixture": "maximum", "age_bands": ["7-9"]}))
    manager = GuidedManager(tmp_path / "books", default_registry())
    package = add_up_package()
    package["rules"]["assertions"].append({"type": "review", "message": "The sums suit a 6-year-old."})
    manager.publish_block_package(package)
    text = project_export.library_markdown(manager)
    assert "  Studio checks: Keep every sum to 20 or less." in text
    assert "  Studio works out: answer in every item of problems, total" in text
    assert "  A person checks: The sums suit a 6-year-old." in text
