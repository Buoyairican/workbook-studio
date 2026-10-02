"""Book checks are remembered until a book's files or the loaded formats change."""
from __future__ import annotations

import json
import os

from workbook_studio import Stage

from test_workbook_webapp import ready_project, WorkbookService


def _counting(service, monkeypatch):
    service._saved_checks = None      # these tests are about the in-memory checks (see test_studio_speed)
    calls = []
    real = service._snapshot
    monkeypatch.setattr(service, "_snapshot", lambda path: calls.append(path.name) or real(path))
    return calls


def test_a_book_is_checked_again_only_when_its_files_change(tmp_path, monkeypatch):
    created = ready_project(tmp_path / "books")
    service = WorkbookService(tmp_path / "books")
    calls = _counting(service, monkeypatch)
    first = service.snapshot(created.path)
    assert service.snapshot(created.path) is first
    assert [item.title for item in service.list_projects()] == [first.title]
    assert len(calls) == 1

    # Rewriting the intro (new size and time) makes Studio check the book again.
    intro = created.path / "intro.json"
    data = json.loads(intro.read_text(encoding="utf-8"))
    intro.write_text(json.dumps(data, indent=2), encoding="utf-8")
    stamp = intro.stat().st_mtime_ns + 5_000_000
    os.utime(intro, ns=(stamp, stamp))
    service.snapshot(created.path)
    assert len(calls) == 2

    # A broken answer is seen at once, not hidden by the remembered check.
    batch = created.path / "content" / "batch-01.json"
    batch.write_text("{not json", encoding="utf-8")
    broken = service.snapshot(created.path)
    content = next(stage for stage in broken.stages if stage.stage == Stage.CONTENT)
    assert content.message and len(calls) == 3


def test_reloading_the_format_library_checks_books_again(tmp_path, monkeypatch):
    created = ready_project(tmp_path / "books")
    service = WorkbookService(tmp_path / "books")
    calls = _counting(service, monkeypatch)
    service.snapshot(created.path)
    service.reload_guided_registry()
    service.snapshot(created.path)
    assert len(calls) == 2


def test_warm_up_checks_every_book_in_the_background(tmp_path, monkeypatch):
    ready_project(tmp_path / "books", title="Warm Book")
    service = WorkbookService(tmp_path / "books")
    calls = _counting(service, monkeypatch)
    service.warm_up()
    for thread in __import__("threading").enumerate():
        if thread.name == "studio-warm-up":
            thread.join(30)
    assert len(calls) == 1
    service.list_projects()
    assert len(calls) == 1
