"""Project safety and lifecycle tests for the future graphical application."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from workbook_studio import (
    BookSpec,
    GenerationMode,
    Stage,
    StageState,
    StudioError,
    WorkbookService,
)
from workbook_studio.storage import atomic_write_text, safe_project_id
from kidsbook.workspace import Workspace


def _spec(title: str = "My First: Workbook?") -> BookSpec:
    return BookSpec(
        niche="number sense",
        title=title,
        author="A. Author",
        audience="ages 7-9",
        pages=16,
        year=2026,
        trim="6x9",
        generation_mode=GenerationMode.MANUAL,
    )


def test_project_ids_are_windows_safe():
    assert safe_project_id("  My First: Workbook?  ") == "My_First_Workbook"
    assert safe_project_id("CON") == "Book_CON"
    assert safe_project_id("...***") == "Untitled_Book"
    assert "/" not in safe_project_id("Math / Reading")


def test_create_project_is_atomic_versioned_and_collision_safe(tmp_path):
    root = tmp_path / "books"
    service = WorkbookService(root)

    first = service.create_project(_spec())
    second = service.create_project(_spec())

    assert first.project_id == "My_First_Workbook"
    assert second.project_id == "My_First_Workbook_2"
    assert first.path.is_dir() and second.path.is_dir()
    assert not list(root.glob(".creating-*"))

    meta = json.loads((first.path / "meta.json").read_text(encoding="utf-8"))
    assert meta["studio"]["schema_version"] == 1
    assert meta["studio"]["generation_mode"] == "manual"
    assert meta["studio"]["engine"] == {"id": "legacy-workbook", "version": 1}
    assert (first.path / "00-blocks-brief.md").is_file()
    assert (first.path / "01-plan-brief.md").is_file()
    assert (first.path / "02-intro-brief.md").is_file()
    for name in ("00-blocks-brief.md", "01-plan-brief.md", "02-intro-brief.md"):
        brief = (first.path / name).read_text(encoding="utf-8")
        assert str(first.path) in brief
        assert ".creating-" not in brief

    events = (first.path / ".studio" / "events.jsonl").read_text(
        encoding="utf-8"
    ).splitlines()
    assert len(events) == 1
    event = json.loads(events[0])
    assert event["kind"] == "project_created"
    assert event["schema_version"] == 1


def test_snapshot_exposes_resumable_stage_progress(tmp_path):
    service = WorkbookService(tmp_path / "books")
    created = service.create_project(_spec())
    stages = {stage.stage: stage for stage in created.stages}

    assert stages[Stage.DETAILS].state is StageState.COMPLETE
    assert stages[Stage.BLOCKS].state is StageState.READY
    assert stages[Stage.PLAN].state is StageState.READY
    assert stages[Stage.INTRO].state is StageState.LOCKED
    assert stages[Stage.CONTENT].state is StageState.LOCKED
    assert stages[Stage.CONTENT].total == 2
    assert stages[Stage.BUILD].state is StageState.LOCKED


def test_existing_legacy_projects_are_discovered_as_read_only(tmp_path):
    root = tmp_path / "books"
    legacy = root / "Published_Legacy"
    legacy.mkdir(parents=True)
    (legacy / "meta.json").write_text(
        json.dumps({
            "title": "Published Legacy",
            "author": "A. Author",
            "pages": 80,
        }),
        encoding="utf-8",
    )
    service = WorkbookService(root)

    project = service.list_projects()[0]
    assert project.title == "Published Legacy"
    assert project.managed is False
    assert project.generation_mode is None


def test_corrupt_metadata_remains_visible_in_project_list(tmp_path):
    root = tmp_path / "books"
    broken = root / "Broken"
    broken.mkdir(parents=True)
    (broken / "meta.json").write_text("[]", encoding="utf-8")
    service = WorkbookService(root)

    with pytest.raises(StudioError) as caught:
        service.snapshot(broken)
    assert caught.value.code == "invalid_project"
    project = service.list_projects()[0]
    assert project.project_id == "Broken"
    assert project.stages[0].state is StageState.ERROR
    assert project.stages[0].message


def test_incomplete_legacy_metadata_with_artifacts_reports_stage_error(tmp_path):
    root = tmp_path / "books"
    broken = root / "Incomplete"
    broken.mkdir(parents=True)
    (broken / "meta.json").write_text(
        json.dumps({"title": "Incomplete", "pages": 80}), encoding="utf-8"
    )
    (broken / "blocks.json").write_text("[]", encoding="utf-8")
    project = WorkbookService(root).list_projects()[0]
    stages = {stage.stage: stage for stage in project.stages}
    assert stages[Stage.BLOCKS].state is StageState.ERROR


def test_corrupt_artifact_is_reported_as_error_not_complete(tmp_path):
    service = WorkbookService(tmp_path / "books")
    created = service.create_project(_spec())
    (created.path / "plan.json").write_text("{truncated", encoding="utf-8")

    stages = {stage.stage: stage for stage in service.snapshot(created.path).stages}
    assert stages[Stage.PLAN].state is StageState.ERROR
    assert stages[Stage.PLAN].message
    assert stages[Stage.CONTENT].state is StageState.LOCKED
    assert stages[Stage.BUILD].state is StageState.LOCKED


def test_managed_block_selection_requires_the_full_schema(tmp_path):
    service = WorkbookService(tmp_path / "books")
    created = service.create_project(_spec())
    selected = Workspace(created.path).selection()
    (created.path / "blocks.json").write_text(
        json.dumps({"blocks": selected}), encoding="utf-8"
    )

    stages = {stage.stage: stage for stage in service.snapshot(created.path).stages}
    assert stages[Stage.BLOCKS].state is StageState.ERROR
    assert stages[Stage.BLOCKS].message


def test_existing_unverified_pdf_is_not_reported_as_completed_build(tmp_path):
    service = WorkbookService(tmp_path / "books")
    created = service.create_project(_spec())
    out = created.path / "out"
    out.mkdir()
    (out / "book.pdf").write_bytes(b"")

    build = {stage.stage: stage for stage in service.snapshot(created.path).stages}[
        Stage.BUILD
    ]
    assert build.state is not StageState.COMPLETE
    assert "not verified" in build.message


def test_failed_creation_removes_only_its_private_temporary_directory(
    tmp_path, monkeypatch
):
    root = tmp_path / "books"
    service = WorkbookService(root)

    def fail_after_partial_write(self, *args, **kwargs):
        (self.root / "partial.txt").write_text("partial", encoding="utf-8")
        raise RuntimeError("simulated creation failure")

    monkeypatch.setattr(Workspace, "init", fail_after_partial_write)
    with pytest.raises(RuntimeError, match="simulated"):
        service.create_project(_spec())

    assert root.is_dir()
    assert list(root.iterdir()) == []


def test_project_path_cannot_escape_the_projects_root(tmp_path):
    service = WorkbookService(tmp_path / "books")
    with pytest.raises(StudioError) as caught:
        service.snapshot(Path("..") / "outside")
    assert caught.value.code == "invalid_project_path"


def test_atomic_no_replace_preserves_existing_file(tmp_path):
    destination = tmp_path / "accepted.json"
    destination.write_text("original", encoding="utf-8")

    with pytest.raises(FileExistsError):
        atomic_write_text(destination, "replacement", replace=False)

    assert destination.read_text(encoding="utf-8") == "original"


def test_atomic_no_replace_publishes_new_file(tmp_path):
    destination = tmp_path / "accepted.json"
    atomic_write_text(destination, "accepted", replace=False)
    assert destination.read_text(encoding="utf-8") == "accepted"


@pytest.mark.parametrize(
    ("spec", "code"),
    [
        (BookSpec("", "Title", "Author", "7-9"), "missing_book_details"),
        (BookSpec("math", "Title", "Author", "unknown"), "invalid_book_details"),
        (BookSpec("math", "Title", "Author", "7-9", pages=0), "invalid_page_count"),
        (BookSpec("math", "Title", "Author", "7-9", pages=True),
         "invalid_page_count"),
        (BookSpec("math", "Title", "Author", "7-9", year=True),
         "invalid_year"),
        (BookSpec("math", None, "Author", "7-9"),
         "missing_book_details"),
        (BookSpec("math", "Title\x00", "Author", "7-9"), "invalid_text"),
        (BookSpec("math", "Title", "Author", "7-9", trim="A4"),
         "invalid_book_details"),
    ],
)
def test_invalid_book_details_return_plain_language_errors(tmp_path, spec, code):
    service = WorkbookService(tmp_path / "books")
    with pytest.raises(StudioError) as caught:
        service.create_project(spec)
    assert caught.value.code == code
    assert caught.value.message
