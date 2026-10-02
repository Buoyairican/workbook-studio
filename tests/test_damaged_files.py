"""A damaged file on disk gives a plain message, never a crash."""
from __future__ import annotations

import pytest

from workbook_studio import ai_providers
from workbook_studio.service import WorkbookService

from fill4_book import written_book
from test_workbook_webapp import ready_project, request, running_app

WRONG_KIND = ["null", "[1, 2, 3]", '"text"', "7"]


@pytest.mark.parametrize("text", WRONG_KIND)
def test_a_damaged_ai_settings_file_means_nothing_chosen_yet(tmp_path, text):
    path = tmp_path / ai_providers.SETTINGS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    assert ai_providers.load(tmp_path)["provider"] == "anthropic"


def test_a_book_whose_details_file_is_garbage_is_listed_with_the_problem(tmp_path):
    created = ready_project(tmp_path / "books", batches=1)
    (created.path / "meta.json").write_bytes(b"\x00\xff garbage {{{")
    with running_app(tmp_path / "books") as base:
        status, body = request(base, f"/api/projects/{created.path.name}")
        assert status == 400 and body["error"]["code"] == "invalid_project"
        status, body = request(base, "/api/projects")
        assert status == 200 and [item["id"] for item in body["projects"]] == [created.path.name]


@pytest.mark.parametrize("text", WRONG_KIND)
def test_a_damaged_build_record_does_not_stop_a_classic_book_opening(tmp_path, text):
    created = ready_project(tmp_path / "books")
    record = created.path / "out" / "builds" / "build-20260101T000000Z-damaged" / "manifest.json"
    record.parent.mkdir(parents=True)
    record.write_text(text, encoding="utf-8")
    snapshot = WorkbookService(tmp_path / "books").snapshot(created.path)
    assert snapshot.latest_pdf is None


@pytest.mark.parametrize("text", WRONG_KIND)
def test_a_damaged_build_record_does_not_stop_a_book_format_book_opening(tmp_path, monkeypatch, text):
    service, book = written_book(tmp_path, monkeypatch)
    path = service.resolve_project(book.project_id)
    (path / "title-page.pdf").write_bytes(b"%PDF-1.4 test")   # this format prints its own title
    record = path / "out" / "builds" / "build-20260101T000000Z-damaged" / "manifest.json"
    record.parent.mkdir(parents=True)
    record.write_text(text, encoding="utf-8")
    snapshot = WorkbookService(tmp_path).snapshot(path)
    assert snapshot.latest_pdf is None
