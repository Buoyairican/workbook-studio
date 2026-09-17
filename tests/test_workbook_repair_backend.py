"""A failed fit can be repaired without losing accepted content or old PDFs."""
from __future__ import annotations

import json
from contextlib import contextmanager

import pytest

from kidsbook import export as export_stage
from kidsbook import fit as fit_stage
from kidsbook import mock
from kidsbook.fill import FillReport
from kidsbook.workspace import Workspace
from workbook_studio import BookSpec, Stage, StudioError, WorkbookService


@pytest.fixture
def long_book(tmp_path, monkeypatch):
    service = WorkbookService(tmp_path / "books")
    created = service.create_project(BookSpec(
        niche="number sense", title="Repair Book", author="A. Author",
        audience="ages 7-9", pages=64, year=2026,
    ))
    plan = mock.make_plan(
        "number sense", "7-9", 64, seed=1,
        blocks=Workspace(created.path).selection(),
    )
    service.accept_response(created.path, Stage.PLAN, plan)
    service.accept_response(
        created.path, Stage.INTRO,
        mock.write_intro("number sense", "Repair Book"),
    )
    pages = mock.write_pages(plan, "number sense", seed=41)
    for number in range(1, 9):
        service.accept_response(
            created.path, Stage.CONTENT,
            {"pages": pages[(number - 1) * 8:number * 8]},
            batch_number=number,
        )

    @contextmanager
    def fake_browser():
        yield object()

    unfitted = []

    def fake_fit(book, page):
        return "<html></html>", fit_stage.FitReport(
            unfitted=list(unfitted),
        ), FillReport()

    monkeypatch.setattr(fit_stage, "browser", fake_browser)
    monkeypatch.setattr(fit_stage, "fit", fake_fit)
    monkeypatch.setattr(
        export_stage, "export_pdf",
        lambda page, html, path, trim: path.write_bytes(b"%PDF-test-output"),
    )
    monkeypatch.setattr(
        export_stage, "preflight",
        lambda path, expected_pages, trim: export_stage.Preflight(
            pages=expected_pages, trim_ok=True, page_count_even=True,
            fonts_embedded=True,
        ),
    )
    return service, created, unfitted


def test_overflow_maps_logical_pages_and_revises_exact_batch(long_book):
    service, created, unfitted = long_book
    first = service.build_pdf(created.path)
    original_pdf = first.pdf_path.read_bytes()
    unfitted[:] = [57, 63, 67]
    with pytest.raises(StudioError) as failed:
        service.build_pdf(created.path)
    assert failed.value.code == "pages_do_not_fit"
    assert "batch 7 (content/batch-07.json)" in " ".join(failed.value.details)
    assert "batch 8 (content/batch-08.json)" in " ".join(failed.value.details)
    assert first.pdf_path.read_bytes() == original_pdf
    assert service.latest_pdf(created.path) == first.pdf_path
    assert len(list((created.path / "out" / "builds").glob("build-*"))) == 1

    reopened = WorkbookService(service.projects_root)
    report = reopened.overflow_repair(created.project_id)
    assert report["schema_version"] == 1
    assert report["pages"] == [57, 63, 67]
    assert report["front_pages"] == []
    assert report["batches"] == [
        {"number": 7, "path": "content/batch-07.json", "pages": [57],
         "revised": False},
        {"number": 8, "path": "content/batch-08.json", "pages": [63, 67],
         "revised": False},
    ]
    batch = reopened.repair_batch(created.project_id, 7)
    assert batch["pages"] == [57]
    assert batch["text"] == (created.path / batch["path"]).read_text(
        encoding="utf-8"
    )
    assert len(json.loads(batch["text"])["pages"]) == 8
    with pytest.raises(StudioError) as not_listed:
        reopened.repair_batch(created.project_id, 1)
    assert not_listed.value.code == "batch_not_overflowing"

    changed = json.loads(batch["text"])
    changed["pages"][0]["blocks"][0]["heading"] += "!"
    original_batch = (created.path / batch["path"]).read_bytes()
    with pytest.raises(StudioError) as invalid:
        reopened.revise_overflow_batch(
            created.project_id, 7, json.dumps({"pages": []}), batch["sha256"],
        )
    assert invalid.value.code == "invalid_response"
    with pytest.raises(StudioError) as stale:
        reopened.revise_overflow_batch(
            created.project_id, 7, json.dumps(changed), "0" * 64,
        )
    assert stale.value.code == "stale_repair"
    assert (created.path / batch["path"]).read_bytes() == original_batch
    assert not list((created.path / ".studio" / "revisions").glob("*.json")) if (
        created.path / ".studio" / "revisions"
    ).exists() else True

    revised = reopened.revise_overflow_batch(
        created.project_id, 7, json.dumps(changed), batch["sha256"],
    )
    assert revised["batches"][0]["revised"] is True
    backups = list((created.path / ".studio" / "revisions").glob("batch-07-*.json"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == original_batch
    assert reopened.overflow_repair(created.project_id)["batches"][0]["revised"]
    assert reopened.latest_pdf(created.project_id) is None
    assert first.pdf_path.read_bytes() == original_pdf

    again = reopened.repair_batch(created.project_id, 7)
    second_change = json.loads(again["text"])
    second_change["pages"][0]["blocks"][0]["heading"] += "!"
    reopened.revise_overflow_batch(
        created.project_id, 7, json.dumps(second_change), again["sha256"],
    )
    backups = list((created.path / ".studio" / "revisions").glob("batch-07-*.json"))
    assert len(backups) == 2
    assert sorted(path.read_bytes() for path in backups) == sorted([
        original_batch, again["text"].encode("utf-8"),
    ])

    unfitted.clear()
    second = reopened.build_pdf(created.project_id)
    assert second.pdf_path != first.pdf_path
    assert first.pdf_path.read_bytes() == original_pdf
    assert reopened.latest_pdf(created.project_id) == second.pdf_path
    assert reopened.overflow_repair(created.project_id) is None


def test_front_matter_is_reported_but_not_editable(long_book):
    service, created, unfitted = long_book
    unfitted[:] = [-2, 57]
    with pytest.raises(StudioError) as failed:
        service.build_pdf(created.path)
    assert "front-matter" in " ".join(failed.value.details).lower()
    report = service.overflow_repair(created.path)
    assert report["front_pages"] == [-2]
    assert report["batches"][0]["pages"] == [57]
    with pytest.raises(StudioError) as not_listed:
        service.repair_batch(created.path, 2)
    assert not_listed.value.code == "batch_not_overflowing"


def test_pending_report_recovers_after_interrupted_status_write(long_book, monkeypatch):
    service, created, unfitted = long_book
    unfitted[:] = [57]
    with pytest.raises(StudioError):
        service.build_pdf(created.path)
    batch = service.repair_batch(created.path, 7)
    changed = json.loads(batch["text"])
    changed["pages"][0]["blocks"][0]["heading"] += "!"

    import workbook_studio.repair as repair

    original_writer = repair.atomic_write_json
    writes = 0

    def fail_final_report(path, data, **kwargs):
        nonlocal writes
        writes += 1
        if writes == 3:
            raise OSError("simulated interruption after active file replacement")
        return original_writer(path, data, **kwargs)

    monkeypatch.setattr(repair, "atomic_write_json", fail_final_report)
    with pytest.raises(StudioError) as failed:
        service.revise_overflow_batch(
            created.path, 7, json.dumps(changed), batch["sha256"],
        )
    assert failed.value.code == "saved_followup_failed"
    reopened = WorkbookService(service.projects_root)
    report = reopened.overflow_repair(created.project_id)
    assert report["batches"][0]["revised"] is True
    assert reopened.repair_batch(created.project_id, 7)["sha256"] != batch["sha256"]


def test_exact_backup_copy_when_hard_links_are_unavailable(long_book, monkeypatch):
    service, created, unfitted = long_book
    unfitted[:] = [57]
    with pytest.raises(StudioError):
        service.build_pdf(created.path)
    batch = service.repair_batch(created.path, 7)
    changed = json.loads(batch["text"])
    changed["pages"][0]["blocks"][0]["heading"] += "!"
    original = (created.path / batch["path"]).read_bytes()

    import workbook_studio.repair as repair

    def no_hard_links(source, target):
        raise OSError("hard links unavailable")

    monkeypatch.setattr(repair.os, "link", no_hard_links)
    service.revise_overflow_batch(
        created.path, 7, json.dumps(changed), batch["sha256"],
    )
    backups = list((created.path / ".studio" / "revisions").glob("batch-07-*.json"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == original
