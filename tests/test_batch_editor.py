"""Changing a finished book's pages: find, edit, check, keep the old version, undo."""
from __future__ import annotations

import json

import pytest

import fill4_book as book_kit
from workbook_studio.content_quality import rhymes
from workbook_studio.models import StageState, StudioError


@pytest.fixture
def written_book(tmp_path, monkeypatch):
    return book_kit.written_book(tmp_path / "books", monkeypatch)


def _slots(batch, block_id):
    return [(page, slot) for page in batch["pages"] for slot in page["slots"]
            if slot["block"]["id"] == block_id]


def _saved(book, number=1):
    return json.loads((book.path / "content" / f"batch-{number:02d}.json").read_text("utf-8"))


def test_the_editor_shows_mixed_answers_back_in_the_writers_order(written_book):
    service, book = written_book
    view = service.open_page_batch(book.project_id, 1)
    assert view["mixed"] and len(view["pages"]) == 8 and view["changes"] == 0
    assert all("key" not in slot for page in view["batch"]["pages"] for slot in page["slots"])
    for _, slot in _slots(view["batch"], "rhyme-match"):
        content = slot["content"]
        assert all(rhymes(a, b) for a, b in zip(content["left"], content["right"]))
    for _, slot in _slots(view["batch"], "word-sort"):
        words = slot["content"]["words"]
        assert words[0][1:] == words[1][1:] and words[2][1:] == words[3][1:]
    choice = next(slot for page in view["pages"] for slot in page["slots"]
                  if slot["block"] == "choice-question")
    assert choice["choice"] == {"choices": "choices", "index": "answer"}
    code = next(slot for page in view["pages"] for slot in page["slots"]
                if slot["block"] == "classic-code-breaker")
    assert code["studio_fields"] == ["key"]
    notes = {slot["label"]: slot["note"] for page in view["pages"] for slot in page["slots"]}
    assert any("Studio mixes them again" in note for note in notes.values())
    # Saving what was opened changes nothing and keeps no copy.
    result = service.save_page_batch(book.project_id, 1, json.dumps(view["batch"]),
                                     view["sha256"])
    assert result == {"batch_number": 1, "changed": False, "pages": []}
    assert not (book.path / "content" / "history").exists()


def test_an_edit_is_checked_mixed_kept_and_can_be_undone(written_book):
    service, book = written_book
    before = _saved(book)
    view = service.open_page_batch(book.project_id, 1)
    page, slot = _slots(view["batch"], "rhyme-match")[0]
    slot["content"]["left"][0], slot["content"]["right"][0] = "bat", "rat"
    result = service.save_page_batch(book.project_id, 1, json.dumps(view["batch"]),
                                     view["sha256"])
    assert result["changed"] and len(result["pages"]) == 1

    after = _saved(book)
    saved_slot = next(s for p in after["pages"] for s in p["slots"]
                      if p["page"] == page["page"] and s["slot"] == slot["slot"])
    assert "bat - rat" in saved_slot["key"]
    assert saved_slot["content"]["right"] != slot["content"]["right"]    # mixed for print
    # Everything nobody touched is exactly as it was, answer keys included.
    untouched = [(a, b) for a, b in zip(before["pages"], after["pages"]) if a["page"] != page["page"]]
    assert untouched and all(a == b for a, b in untouched)
    history = list((book.path / "content" / "history").glob("batch-01-*.json"))
    assert len(history) == 1 and json.loads(history[0].read_text("utf-8")) == before

    reopened = service.open_page_batch(book.project_id, 1)
    assert reopened["changes"] == 1
    with pytest.raises(StudioError) as stale:
        service.save_page_batch(book.project_id, 1, json.dumps(view["batch"]), view["sha256"])
    assert stale.value.code == "batch_changed"

    undone = service.undo_page_batch(book.project_id, 1, reopened["sha256"])
    assert undone["changes"] == 0 and _saved(book) == before
    assert list((book.path / "content" / "history").glob("undone-batch-01-*.json"))
    with pytest.raises(StudioError) as nothing:
        service.undo_page_batch(book.project_id, 1,
                                service.open_page_batch(book.project_id, 1)["sha256"])
    assert nothing.value.code == "nothing_to_undo"


def test_a_bad_edit_is_refused_with_the_pdf_page_and_nothing_changes(written_book):
    service, book = written_book
    before = _saved(book)
    view = service.open_page_batch(book.project_id, 1)
    page, slot = _slots(view["batch"], "rhyme-match")[0]
    slot["content"]["right"][0] = "sock"
    with pytest.raises(StudioError) as error:
        service.save_page_batch(book.project_id, 1, json.dumps(view["batch"]), view["sha256"])
    printed = next(item["printed"] for item in view["pages"] if item["page"] == page["page"])
    assert any(line.startswith(f"PDF page {printed} (") and "rhyme" in line
               for line in error.value.details)
    # A copy of another page is refused too.
    view = service.open_page_batch(book.project_id, 1)
    other = service.open_page_batch(book.project_id, 2)
    (_, target), (_, source) = (_slots(view["batch"], "rhyme-match")[0],
                                _slots(other["batch"], "rhyme-match")[0])
    target["content"] = source["content"]
    with pytest.raises(StudioError) as copied:
        service.save_page_batch(book.project_id, 1, json.dumps(view["batch"]), view["sha256"])
    assert any("repeats PDF page" in line for line in copied.value.details)
    assert _saved(book) == before


def test_search_finds_words_and_pdf_page_numbers(written_book):
    service, book = written_book
    overview = service.page_overview(book.project_id)
    assert overview["supported"] and [item["saved"] for item in overview["batches"]] == [True] * 3
    first = overview["batches"][0]
    assert first["first"] > 1 and first["last"] - first["first"] == 7   # printed numbers

    word = _slots(service.open_page_batch(book.project_id, 2)["batch"],
                  "rhyme-match")[0][1]["content"]["left"][0]
    hits = service.page_overview(book.project_id, word)["hits"]
    assert hits and all(word in hit["text"].lower() for hit in hits)
    assert any(hit["batch"] == 2 for hit in hits)

    page = service.page_overview(book.project_id, f"page {first['first'] + 2}")["hits"]
    assert [(hit["batch"], hit["printed"]) for hit in page] == [(1, first["first"] + 2)]


def test_the_chatgpt_prompt_carries_the_request_and_the_batch_in_order(written_book):
    service, book = written_book
    prompt = service.page_batch_prompt(book.project_id, 1, "Use animals on the first page.")
    assert "CHANGE A SAVED BATCH" in prompt and "Use animals on the first page." in prompt
    assert "is PDF page" in prompt and "answers below are in order" in prompt
    batch = json.loads(prompt.rsplit("\n", 1)[1])
    assert batch == service.open_page_batch(book.project_id, 1)["batch"]
    with pytest.raises(StudioError):
        service.page_batch_prompt(book.project_id, 1, "   ")


def test_after_an_edit_the_book_asks_for_a_new_pdf_and_it_replaces_the_old(written_book):
    service, book = written_book
    builds = book.path / "out" / "builds"
    old = builds / "build-20260101T000000Z-aaaaaaaaaaaa"
    old.mkdir(parents=True)
    (old / "manifest.json").write_text("{}", encoding="utf-8")
    snapshot = service.snapshot(book.project_id)
    assert snapshot.stages[-1].state == StageState.ERROR          # an old PDF that no longer fits

    view = service.open_page_batch(book.project_id, 1)
    page, slot = _slots(view["batch"], "rhyme-match")[0]
    slot["content"]["left"][0], slot["content"]["right"][0] = "bat", "rat"
    service.save_page_batch(book.project_id, 1, json.dumps(view["batch"]), view["sha256"])
    build = service.snapshot(book.project_id).stages[-1]
    assert build.state == StageState.READY and "changed pages" in build.message

    new = builds / "build-20990101T000000Z-bbbbbbbbbbbb"
    new.mkdir()
    service._replace_older_builds(new)
    assert [item.name for item in builds.iterdir()] == [new.name]
