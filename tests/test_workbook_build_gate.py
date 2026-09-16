"""A PDF build cannot begin until the complete book passes every input gate."""
from __future__ import annotations

import json

import pytest

from kidsbook import export as export_stage
from kidsbook import fit as fit_stage
from kidsbook import mock
from kidsbook.workspace import Workspace
from workbook_studio import BookSpec, Stage, StageState, StudioError, WorkbookService


@pytest.fixture
def book_project(tmp_path):
    service = WorkbookService(tmp_path / "books")
    created = service.create_project(BookSpec(
        niche="number sense", title="Ready Book", author="A. Author",
        audience="ages 7-9", pages=16, year=2026,
    ))
    return service, created


def _populate(service, created):
    plan = mock.make_plan(
        "number sense", "7-9", 16, seed=37,
        blocks=Workspace(created.path).selection(),
    )
    service.accept_response(created.path, Stage.PLAN, plan)
    service.accept_response(
        created.path, Stage.INTRO, mock.write_intro("number sense", "Ready Book")
    )
    pages = mock.write_pages(plan, "number sense", seed=41)
    for number in (1, 2):
        service.accept_response(
            created.path, Stage.CONTENT,
            {"pages": pages[(number - 1) * 8:number * 8]},
            batch_number=number,
        )


def test_build_gate_requires_valid_plan_intro_and_all_batches(book_project):
    service, created = book_project
    with pytest.raises(StudioError) as caught:
        service.validate_build(created.path)
    assert caught.value.code == "invalid_plan"
    _populate(service, created)
    readiness = service.validate_build(created.project_id)
    assert readiness.content_pages == 16
    assert readiness.physical_pages == 22
    assert readiness.batches == 2
    assert readiness.trim == "6x9"
    assert not (created.path / "out").exists()


def test_build_gate_rechecks_mutated_content(book_project):
    service, created = book_project
    _populate(service, created)
    first = created.path / "content" / "batch-01.json"
    data = json.loads(first.read_text(encoding="utf-8"))
    data["pages"][0]["page"] = 99
    first.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(StudioError) as caught:
        service.validate_build(created.path)
    assert caught.value.code == "invalid_content"
    assert not (created.path / "out").exists()


def test_build_gate_rejects_missing_intro(book_project):
    service, created = book_project
    _populate(service, created)
    (created.path / "intro.json").unlink()
    with pytest.raises(StudioError) as caught:
        service.validate_build(created.path)
    assert caught.value.code == "invalid_intro"


def test_versioned_pdf_build_and_reopen(tmp_path):
    service = WorkbookService(tmp_path / "books")
    created = service.create_project(BookSpec(
        niche="number sense", title="Print Book", author="A. Author",
        audience="ages 7-9", pages=24, year=2026,
    ))
    plan = mock.make_plan(
        "number sense", "7-9", 24, seed=37,
        blocks=Workspace(created.path).selection(),
    )
    service.accept_response(created.path, Stage.PLAN, plan)
    service.accept_response(
        created.path, Stage.INTRO, mock.write_intro("number sense", "Print Book")
    )
    pages = mock.write_pages(plan, "number sense", seed=41)
    for number in range(1, 4):
        service.accept_response(
            created.path, Stage.CONTENT,
            {"pages": pages[(number - 1) * 8:number * 8]},
            batch_number=number,
        )

    events = []
    first = service.build_pdf(created.path, lambda step, text: events.append(step))
    assert first.pdf_path.is_file()
    assert first.html_path.is_file()
    assert first.answers_path.is_file()
    assert events == ["validation", "render", "pdf", "preflight", "complete"]
    reopened = WorkbookService(service.projects_root)
    status = reopened.snapshot(created.project_id)
    assert status.stages[-1].state is StageState.COMPLETE
    assert status.latest_pdf == first.pdf_path
    assert reopened.latest_pdf(created.project_id) == first.pdf_path

    second = reopened.build_pdf(created.project_id)
    assert second.pdf_path != first.pdf_path
    assert first.pdf_path.is_file()
    assert reopened.latest_pdf(created.project_id) == second.pdf_path
    assert not list((created.path / "out" / "builds").glob(".building-*"))

    second_pdf = second.pdf_path.read_bytes()
    second.pdf_path.write_bytes(b"damaged PDF")
    assert reopened.latest_pdf(created.project_id) == first.pdf_path
    second.pdf_path.write_bytes(second_pdf)
    first_manifest = first.output_dir / "manifest.json"
    original_manifest = first_manifest.read_text(encoding="utf-8")
    first_manifest.write_text("{broken", encoding="utf-8")
    assert reopened.latest_pdf(created.project_id) == second.pdf_path
    first_manifest.write_text(original_manifest, encoding="utf-8")

    intro_path = created.path / "intro.json"
    intro = json.loads(intro_path.read_text(encoding="utf-8"))
    intro["paragraphs"][0] += " This extra sentence changes the accepted input."
    intro_path.write_text(json.dumps(intro), encoding="utf-8")
    stale = reopened.snapshot(created.project_id)
    assert stale.stages[-1].state is StageState.ERROR
    assert stale.latest_pdf is None
    assert first.pdf_path.is_file() and second.pdf_path.is_file()


def test_progress_callback_cannot_break_a_published_pdf(tmp_path):
    service = WorkbookService(tmp_path / "books")
    created = service.create_project(BookSpec(
        niche="number sense", title="Progress Book", author="A. Author",
        audience="ages 7-9", pages=24, year=2026,
    ))
    plan = mock.make_plan(
        "number sense", "7-9", 24, seed=37,
        blocks=Workspace(created.path).selection(),
    )
    service.accept_response(created.path, Stage.PLAN, plan)
    service.accept_response(
        created.path, Stage.INTRO,
        mock.write_intro("number sense", "Progress Book"),
    )
    pages = mock.write_pages(plan, "number sense", seed=41)
    for number in range(1, 4):
        service.accept_response(
            created.path, Stage.CONTENT,
            {"pages": pages[(number - 1) * 8:number * 8]}, batch_number=number,
        )

    def broken_listener(step, message):
        if step == "complete":
            raise RuntimeError("UI disconnected")

    result = service.build_pdf(created.path, broken_listener)
    assert result.pdf_path.is_file()
    assert service.latest_pdf(created.path) == result.pdf_path


def test_build_folder_failure_is_plain_language(book_project):
    service, created = book_project
    _populate(service, created)
    out = created.path / "out"
    out.mkdir()
    (out / "builds").write_text("not a directory", encoding="utf-8")
    with pytest.raises(StudioError) as caught:
        service.build_pdf(created.path)
    assert caught.value.code == "build_failed"
    assert (out / "builds").read_text(encoding="utf-8") == "not a directory"


def test_failed_preflight_publishes_nothing(book_project, monkeypatch):
    service, created = book_project
    _populate(service, created)

    from contextlib import contextmanager
    from kidsbook.fill import FillReport

    @contextmanager
    def fake_browser():
        yield object()

    monkeypatch.setattr(fit_stage, "browser", fake_browser)
    monkeypatch.setattr(
        fit_stage, "fit", lambda book, page: ("<html></html>", fit_stage.FitReport(),
                                              FillReport()),
    )
    monkeypatch.setattr(
        export_stage, "export_pdf",
        lambda page, html, path, trim: path.write_bytes(b"unverified PDF"),
    )
    monkeypatch.setattr(
        export_stage, "preflight",
        lambda path, expected_pages, trim: export_stage.Preflight(pages=22),
    )
    with pytest.raises(StudioError) as caught:
        service.build_pdf(created.path)
    assert caught.value.code == "preflight_failed"
    assert service.latest_pdf(created.path) is None
    assert not list((created.path / "out" / "builds").iterdir())
