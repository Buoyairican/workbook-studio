"""Problems found by using Studio end to end at its limits, kept fixed."""
from __future__ import annotations

import json

import pytest

from workbook_studio import ai_providers, webapp
from workbook_studio.models import StudioError
from workbook_studio.webapp import _unfenced

from test_workbook_webapp import ready_project, request, running_app

PACKAGE = '{"id": "spelling-bee", "layout": {"type": "stack"}}'


@pytest.mark.parametrize("pasted", [
    PACKAGE,
    f"```json\n{PACKAGE}\n```",
    f"Here is your block:\n```json\n{PACKAGE}\n```\nLet me know if you want changes.",
    f"Sure! {PACKAGE} Enjoy.",
])
def test_block_lab_reads_the_code_whatever_chatgpt_writes_around_it(pasted):
    assert json.loads(_unfenced(pasted)) == json.loads(PACKAGE)


def test_building_before_every_batch_is_written_names_the_missing_batches(tmp_path):
    book = ready_project(tmp_path / "books", batches=1)
    with running_app(tmp_path / "books") as base:
        token = request(base, "/api/session")[1]["token"]
        status, body = request(base, f"/api/projects/{book.project_id}/build",
                               method="POST", token=token, data={})
    assert status == 400 and body["error"]["code"] == "content_incomplete"
    assert body["error"]["details"] == ["Content batches still to write: 2, 3."]


def test_a_book_link_with_a_very_long_name_is_not_found_not_a_crash(tmp_path):
    ready_project(tmp_path / "books", batches=0)
    with running_app(tmp_path / "books") as base:
        status, body = request(base, "/api/projects/" + "a" * 300)
    assert status == 404 and body["error"]["code"] == "project_not_found"


def test_an_oversized_title_page_is_refused_before_it_is_read(tmp_path):
    book = ready_project(tmp_path / "books", batches=1)
    with running_app(tmp_path / "books") as base:
        token = request(base, "/api/session")[1]["token"]
        status, _ = request(base, f"/api/projects/{book.project_id}/title-pdf", method="POST",
                            token=token, data={}, content_length=21 * 1024 * 1024)
    assert status == 413


def test_books_made_with_a_book_format_have_nothing_to_repair(tmp_path, monkeypatch):
    import fill4_book

    service, category = fill4_book.install(tmp_path / "books", monkeypatch)
    book = fill4_book.new_book(service, category)
    with running_app(tmp_path / "books") as base:
        status, body = request(base, f"/api/projects/{book.project_id}/repair")
    assert (status, body) == (200, {"repair": None})


class _NoKeyStore:
    """A PC whose key store cannot be used at all."""

    def get(self, provider=None):
        raise StudioError("credential_store_unavailable", "No key store on this PC.")

    def set(self, value, provider=None):
        raise StudioError("credential_store_unavailable", "No key store on this PC.")


def test_ollama_needs_no_key_store(tmp_path, monkeypatch):
    import time

    ran = []
    monkeypatch.setattr(webapp, "run_generation",
                        lambda service, project, stage, provider, **_: ran.append(provider))
    book = ready_project(tmp_path / "books", batches=0)
    meta = json.loads((book.path / "meta.json").read_text(encoding="utf-8"))
    meta["studio"]["generation_mode"] = "api"
    (book.path / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    ai_providers.save(tmp_path / "books", "ollama", "llama3.1", "http://127.0.0.1:11434/v1")
    with running_app(tmp_path / "books", credential_store=_NoKeyStore()) as base:
        token = request(base, "/api/session")[1]["token"]
        status, body = request(base, f"/api/projects/{book.project_id}/generate", method="POST",
                               token=token, data={"stage": "plan"})
        assert status == 200, body
        for _ in range(100):
            job = request(base, f"/api/jobs/{body['job_id']}")[1]
            if job["state"] not in ("queued", "running"):
                break
            time.sleep(0.05)
    assert job["state"] == "complete", job
    assert len(ran) == 1


def _passage_lines(book) -> list[int]:
    lines = []
    for path in sorted((book.path / "content").glob("batch-*.json")):
        for page in json.loads(path.read_text(encoding="utf-8"))["pages"]:
            lines += [slot["content"]["answer_lines"] for slot in page["slots"]
                      if slot["block"]["id"] == "classic-read-passage"]
    return lines


def test_read_and_answer_pages_get_room_to_write(tmp_path, monkeypatch):
    # The writer asked for one line per question; a full page then printed one
    # line under a big empty frame.  Studio gives each question three.
    import fill4_book

    service, book = fill4_book.written_book(tmp_path / "books", monkeypatch)
    assert _passage_lines(book) and set(_passage_lines(book)) == {3}


def test_an_edited_page_gets_room_to_write_and_old_books_stay_as_saved(tmp_path, monkeypatch):
    import fill4_book

    service, book = fill4_book.written_book(tmp_path / "books", monkeypatch)
    path = sorted((book.path / "content").glob("batch-*.json"))[0]
    batch = json.loads(path.read_text(encoding="utf-8"))
    passages = [slot["content"] for page in batch["pages"] for slot in page["slots"]
                if slot["block"]["id"] == "classic-read-passage"]
    assert passages
    for content in passages:
        content["answer_lines"] = 1                      # as a book saved before this change
    path.write_text(json.dumps(batch), encoding="utf-8")
    assert 1 in _passage_lines(book)                     # nothing rewrites a saved book

    opened = service.open_page_batch(book.project_id, 1)
    edited = opened["batch"]
    passage = next(slot["content"] for page in edited["pages"] for slot in page["slots"]
                   if slot["block"]["id"] == "classic-read-passage")
    passage["questions"][-1] = "What did you like best?"
    service.save_page_batch(book.project_id, 1, json.dumps(edited), opened["sha256"])
    assert set(_passage_lines(book)) == {3}
