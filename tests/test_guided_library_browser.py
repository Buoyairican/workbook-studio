"""Legacy Guided definitions stay usable without exposing retired builders."""
from __future__ import annotations

from playwright.sync_api import sync_playwright

from test_workbook_webapp import running_app
from workbook_studio import BookSpec, WorkbookService
from workbook_studio.definitions import default_registry
from workbook_studio.guided_manager import GuidedManager


def _legacy_block() -> dict:
    return {
        "id": "write", "order": 1, "template": "writing-lines",
        "settings": {
            "lines": 4, "line_style": "solid", "spacing": "compact",
            "max_prompt_chars": 80,
        },
    }


def _legacy_category() -> dict:
    return {
        "description": "A protected legacy writing workbook.",
        "blocks": [{"id": "write", "version": 1}],
        "icons": [],
        "theme": {"heading_color": "#111111", "rule_color": "#333333"},
    }


def _legacy_spec(title: str) -> BookSpec:
    return BookSpec(
        niche="writing", title=title, author="A. Author",
        audience="ages 7-9", pages=24, year=2026,
        category_id="guided-writing", category_version=1,
        style_id="guided-guided-writing", style_version=1,
    )


def _seed_legacy_library(root, monkeypatch) -> None:
    """Publish old schema-one data without driving its retired browser UI."""
    manager = GuidedManager(root, default_registry())
    monkeypatch.setattr(manager, "_proof_components", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        "workbook_studio.guided_catalog.proof_category",
        lambda category, style: {"trims": {}},
    )
    manager.publish("block", "write", "Writing lines", _legacy_block())
    manager.publish(
        "category", "guided-writing", "Guided writing", _legacy_category(),
    )


def test_legacy_definitions_resolve_but_retired_authoring_ui_is_hidden(
        tmp_path, monkeypatch):
    root = tmp_path / "books"
    _seed_legacy_library(root, monkeypatch)

    # Existing books remain pinned to and resolvable through their protected
    # legacy definition. The active definition also remains a valid choice for
    # another book; only its retired authoring surface is removed.
    service = WorkbookService(root)
    existing = service.create_project(_legacy_spec("Existing guided book"))
    assert service.snapshot(existing.project_id).project_id == existing.project_id
    created = service.create_project(_legacy_spec("Another guided book"))
    assert service.snapshot(created.project_id).project_id == created.project_id

    with running_app(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(base)

            # The backend still offers the active legacy format when starting
            # a book, and resolves its paired protected print style.
            page.locator("#new-book").click()
            page.locator("#category-select").select_option("guided-writing@1")
            assert page.locator("#style-select").input_value() == (
                "guided-guided-writing@1"
            )
            page.locator("#cancel-dialog").click()

            page.locator("#open-library").click()
            page.locator('[data-library-tab="blocks"]').click()

            # Block Lab is the only block-authoring surface. Schema-one rows
            # and every control capable of cloning/editing them are absent.
            assert page.locator(".block-lab").count() == 1
            assert page.locator("#block-lab-generate").count() == 1
            assert page.locator(".legacy-block-editor").count() == 0
            assert page.locator("#library-template").count() == 0
            assert page.locator('[data-library-clone="write@1"]').count() == 0
            assert page.locator("#main").get_by_text(
                "Writing lines", exact=True,
            ).count() == 0

            page.locator('[data-library-tab="categories"]').click()

            # The current Book Format wizard remains, while the schema-one
            # category row and retired category editor are not rendered.
            assert page.locator(".format-wizard").count() == 1
            assert page.locator(".legacy-format-editor").count() == 0
            assert page.locator(
                '[data-library-clone="guided-writing@1"]'
            ).count() == 0
            assert page.locator("#main").get_by_text(
                "Guided writing", exact=True,
            ).count() == 0
        finally:
            browser.close()
