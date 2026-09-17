"""Versioned extension contracts leave the published legacy path pinned."""
from __future__ import annotations

import json

import pytest
from playwright.sync_api import sync_playwright

from kidsbook import mock
from kidsbook.render import Book
from kidsbook.workspace import Workspace
from workbook_studio import BookSpec, Stage, StudioError, WorkbookService
from workbook_studio.models import ProjectSnapshot, StageSnapshot, StageState
from workbook_studio.build import load_ready_book
from workbook_studio.definitions import (
    CategoryDefinition, DefinitionRegistry, LEGACY_CATEGORY, LEGACY_STYLE,
    FieldDefinition, StyleDefinition,
)
from workbook_studio.stages import ManagedStages
from test_workbook_webapp import running_app


class AlternateBook(Book):
    def to_html(self):
        return super().to_html().replace("</style>", "/* alternate-style */</style>", 1)


ALT_STYLE = StyleDefinition(
    id="alternate-test-style", version=1, label="Alternate test style",
    compatible_categories=(("legacy-workbook", 1),),
    book_factory=AlternateBook,
)


def test_new_style_is_contained_and_legacy_factory_remains_exact(tmp_path):
    registry = DefinitionRegistry(styles=(ALT_STYLE,))
    assert registry.style("legacy-monochrome-comic-neue", 1).book_factory is Book
    assert registry.pair("legacy-workbook", 1, "alternate-test-style", 1)
    service = WorkbookService(tmp_path / "books", registry=registry)
    created = service.create_project(BookSpec(
        niche="number sense", title="New Style", author="A. Author",
        audience="ages 7-9", pages=16, year=2026,
        style_id=ALT_STYLE.id, style_version=ALT_STYLE.version,
    ))
    plan = mock.make_plan(
        "number sense", "7-9", 16, seed=37,
        blocks=Workspace(created.path).selection(),
    )
    service.accept_response(created.path, Stage.PLAN, plan)
    service.accept_response(
        created.path, Stage.INTRO, mock.write_intro("number sense", "New Style"),
    )
    pages = mock.write_pages(plan, "number sense", seed=41)
    for n in (1, 2):
        service.accept_response(
            created.path, Stage.CONTENT,
            {"pages": pages[(n - 1) * 8:n * 8]}, batch_number=n,
        )
    book, _ = load_ready_book(ManagedStages(service, created.path))
    assert isinstance(book, AlternateBook)
    assert "alternate-style" in book.to_html()
    default_service = WorkbookService(tmp_path / "other")
    assert default_service.registry.style(
        "legacy-monochrome-comic-neue", 1,
    ).book_factory is Book


def test_missing_definition_is_read_only_not_migrated(tmp_path):
    service = WorkbookService(tmp_path / "books")
    created = service.create_project(BookSpec(
        niche="number sense", title="Pinned Book", author="A. Author",
        audience="ages 7-9", pages=16, year=2026,
    ))
    meta_path = created.path / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["studio"]["style"]["version"] = 99
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(StudioError) as caught:
        service.get_prompt(created.path, Stage.PLAN)
    assert caught.value.code == "unsupported_project_version"
    with pytest.raises(StudioError):
        service.snapshot(created.path)
    assert service.list_projects()[0].managed is False


def test_definition_fingerprint_mismatch_fails_closed_but_old_legacy_metadata_works(tmp_path):
    service = WorkbookService(tmp_path / "books")
    created = service.create_project(BookSpec(
        niche="number sense", title="Fingerprint Book", author="A. Author",
        audience="ages 7-9", pages=16, year=2026,
    ))
    meta_path = created.path / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["studio"]["definition_fingerprints"]["style"]
    meta["studio"]["definition_fingerprints"]["style"] = "changed"
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(StudioError) as caught:
        service.get_prompt(created.path, Stage.PLAN)
    assert caught.value.code == "definition_changed"
    assert not (created.path / "plan.json").exists()
    del meta["studio"]["definition_fingerprints"]
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    assert service.snapshot(created.path).managed


def test_registry_rejects_duplicates_and_incomplete_categories():
    with pytest.raises(ValueError, match="duplicate style"):
        DefinitionRegistry(styles=(LEGACY_STYLE,))
    with pytest.raises(ValueError, match="duplicate category"):
        DefinitionRegistry(categories=(LEGACY_CATEGORY,))
    category = CategoryDefinition(
        id="new-category", version=1, label="New category",
        engine_id="new-engine", engine_version=1,
        compatible_styles=(("new-style", 1),),
    )
    style = StyleDefinition(
        id="new-style", version=1, label="New style",
        compatible_categories=(("new-category", 1),),
    )
    with pytest.raises(ValueError, match="complete workflow adapter"):
        DefinitionRegistry(categories=(category,), styles=(style,))


def test_new_style_appears_in_form_without_editing_legacy_definition(tmp_path):
    registry = DefinitionRegistry(styles=(ALT_STYLE,))
    assert LEGACY_CATEGORY.compatible_styles == (
        ("legacy-monochrome-comic-neue", 1),
    )
    with running_app(tmp_path / "books", registry=registry) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(base)
            page.locator("#new-book").click()
            page.locator("#style-select").select_option("alternate-test-style@1")
            page.locator('input[name="niche"]').fill("number sense")
            page.locator('input[name="title"]').fill("Style Form Book")
            page.locator('input[name="author"]').fill("A. Author")
            page.locator('input[name="audience"]').fill("ages 7-9")
            page.locator('#book-form button[type="submit"]').click()
            page.locator("#stage-plan").wait_for()
            meta = json.loads((tmp_path / "books" / "Style_Form_Book" / "meta.json").read_text(
                encoding="utf-8"
            ))
            assert meta["studio"]["style"] == {"id": ALT_STYLE.id, "version": 1}
        finally:
            browser.close()


def test_custom_category_dispatches_all_workflow_operations(tmp_path):
    class TestRuntime:
        def __init__(self):
            self.calls = []

        def validate_spec(self, spec):
            assert spec.details == {"theme": "space"}

        def create_project(self, service, spec):
            path = service.projects_root / "Test_Custom"
            path.mkdir(parents=True)
            (path / "meta.json").write_text(json.dumps({
                "title": spec.title, "author": spec.author,
                "studio": service.studio_metadata(spec, path.name),
            }), encoding="utf-8")
            return service.snapshot(path)

        def snapshot(self, service, path, meta):
            self.calls.append("snapshot")
            return ProjectSnapshot(
                path.name, path, meta["title"], meta["author"], True, None,
                (StageSnapshot(Stage.DETAILS, StageState.COMPLETE),),
            )

        def get_prompt(self, service, project, stage, *, batch_number=None):
            self.calls.append("prompt")
            return "custom prompt"

        def accept_response(self, service, project, stage, payload, *, batch_number=None):
            self.calls.append("accept")
            return service.snapshot(project)

        def validate_build(self, service, project):
            self.calls.append("validate")
            return "ready"

        def build_pdf(self, service, project, progress=None):
            self.calls.append("build")
            return "custom PDF"

        def generation_settings(self, stage):
            return ("custom-model", 100, 0.3)

        def fingerprint(self):
            return "test-runtime-v1"

    runtime = TestRuntime()
    category = CategoryDefinition(
        id="test-category", version=1, label="Test category",
        engine_id="test-engine", engine_version=1,
        compatible_styles=(("test-style", 1),), runtime=runtime,
        fields=(FieldDefinition("theme", "Theme", required=True),),
    )
    style = StyleDefinition(
        id="test-style", version=1, label="Test style",
        compatible_categories=(("test-category", 1),),
    )
    service = WorkbookService(
        tmp_path / "books",
        registry=DefinitionRegistry(categories=(category,), styles=(style,)),
    )
    created = service.create_project(BookSpec(
        niche="topic", title="Test Custom", author="A. Author",
        audience="grade 9", pages=1, trim="custom",
        category_id=category.id, style_id=style.id, details={"theme": "space"},
    ))
    assert created.title == "Test Custom"
    assert service.get_prompt(created.project_id, Stage.PLAN) == "custom prompt"
    service.accept_response(created.project_id, Stage.PLAN, "answer")
    assert service.validate_build(created.project_id) == "ready"
    assert service.build_pdf(created.project_id) == "custom PDF"
    assert runtime.calls == [
        "snapshot", "prompt", "accept", "snapshot", "validate", "build",
    ]
