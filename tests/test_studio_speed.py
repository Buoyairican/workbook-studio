"""Studio answers quickly without ever showing a stale Library."""
from __future__ import annotations

import workbook_studio.format_v2_catalog as catalog
from fill4_book import install


def _counted(monkeypatch):
    calls = []
    real = catalog.compile_format_record
    monkeypatch.setattr(catalog, "compile_format_record",
                        lambda *args, **kwargs: calls.append(1) or real(*args, **kwargs))
    return calls


def test_a_book_format_is_checked_once_until_the_library_changes(tmp_path, monkeypatch):
    service, _ = install(tmp_path, monkeypatch)
    manager = service.guided_manager
    calls = _counted(monkeypatch)
    record = manager.format_store.list("format")[0]
    assert manager._format_active(record) is True
    assert manager._format_active(record) is True
    assert service.public_definitions()["categories"]
    assert len(calls) == 1                                # the second and third were remembered

    manager.set_format_v2_enabled(record["id"], record["version"], False)
    assert manager._format_active(record) is False        # a switched-off format is seen at once
    manager.set_format_v2_enabled(record["id"], record["version"], True)
    assert manager._format_active(record) is True


def test_a_change_made_by_another_program_is_seen(tmp_path, monkeypatch):
    service, _ = install(tmp_path, monkeypatch)
    manager = service.guided_manager
    record = manager.format_store.list("format")[0]
    assert manager._format_active(record) is True
    calls = _counted(monkeypatch)
    (manager.format_store.root / "note.txt").write_text("touched", encoding="utf-8")
    assert manager._format_active(record) is True
    assert len(calls) == 1                                # checked again, not remembered


def test_an_error_while_checking_is_never_remembered(tmp_path, monkeypatch):
    service, _ = install(tmp_path, monkeypatch)
    manager = service.guided_manager
    record = manager.format_store.list("format")[0]
    real = catalog.compile_format_record

    def busy(*args, **kwargs):
        raise OSError("file in use")

    monkeypatch.setattr(catalog, "compile_format_record", busy)
    assert manager._format_active(record) is False
    monkeypatch.setattr(catalog, "compile_format_record", real)
    assert manager._format_active(record) is True         # the next look tries again


def test_an_unforeseen_error_is_explained_and_logged(tmp_path, monkeypatch):
    from test_workbook_webapp import request, running_app
    from workbook_studio import error_log
    from workbook_studio.service import WorkbookService

    def broken(self):
        raise RuntimeError("disk said no")

    monkeypatch.setattr(WorkbookService, "list_projects", broken)
    with running_app(tmp_path / "books") as base:
        status, body = request(base, "/api/projects")
    assert status == 500
    assert body["error"]["code"] == "unexpected_error"
    assert "Nothing you saved was lost" in body["error"]["message"]
    assert body["error"]["details"] == ["RuntimeError: disk said no"]
    log = (tmp_path / "books" / error_log.LOG_NAME).read_text(encoding="utf-8")
    assert "GET /api/projects" in log and "disk said no" in log


def test_the_error_log_stays_small(tmp_path, monkeypatch):
    from workbook_studio import error_log

    monkeypatch.setattr(error_log, "LIMIT", 4000)
    for number in range(60):
        try:
            raise ValueError(f"problem {number}")
        except ValueError as exc:
            error_log.record(tmp_path, exc, "test")
    log = (tmp_path / error_log.LOG_NAME).read_text(encoding="utf-8")
    assert len(log) <= 4000 and log.startswith("=== ") and "problem 59" in log


def test_one_unreadable_book_never_hides_the_others(tmp_path, monkeypatch):
    from workbook_studio.service import WorkbookService

    root = tmp_path / "books"
    for name in ("Good", "Broken"):
        (root / name).mkdir(parents=True)
        (root / name / "meta.json").write_text("{}", encoding="utf-8")
    service = WorkbookService(root)
    real = WorkbookService.snapshot

    def snapshot(self, project):
        if str(project).endswith("Broken"):
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad byte")
        return real(self, project)

    monkeypatch.setattr(WorkbookService, "snapshot", snapshot)
    listed = {item.project_id: item for item in service.list_projects()}
    assert set(listed) == {"Good", "Broken"}
    assert "could not read this book" in listed["Broken"].stages[0].message


def test_pdf_margin_checks_run_one_at_a_time(monkeypatch):
    import threading
    import time

    from kidsbook import export
    from workbook_studio import format_v2_runtime, pdf_safety, pdf_slim, structured_runtime

    pdf_slim.install()
    for module in (export, structured_runtime.pdf_export, format_v2_runtime.pdf_export):
        assert module._margin_scan._studio_one_at_a_time

    running, overlaps = [], []

    def slow_scan(*args, **kwargs):
        running.append(1)
        overlaps.append(len(running))
        time.sleep(0.05)
        running.pop()
        return [], []

    monkeypatch.setattr(export, "_margin_scan", slow_scan)
    pdf_safety.install()
    threads = [threading.Thread(target=export._margin_scan) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert overlaps == [1, 1, 1, 1]       # pdfium crashes Studio when two run together


def _saved_check_book(tmp_path, monkeypatch):
    from fill4_book import install, new_book

    service, category = install(tmp_path, monkeypatch)
    book = new_book(service, category)
    return book.project_id


def _fresh(root):
    from workbook_studio.service import WorkbookService

    service = WorkbookService(root)
    checked = []
    real = service._snapshot
    service._snapshot = lambda path: checked.append(path.name) or real(path)
    return service, checked


def test_a_book_check_is_saved_and_reused_after_restarting(tmp_path, monkeypatch):
    import shutil
    from workbook_studio import snapshot_disk

    book = _saved_check_book(tmp_path, monkeypatch)
    shutil.rmtree(tmp_path / snapshot_disk.FOLDER, ignore_errors=True)
    first, checked = _fresh(tmp_path)
    before = first.snapshot(book)
    assert checked == [book]
    second, checked = _fresh(tmp_path)
    assert second.snapshot(book) == before and checked == []     # nothing re-checked

    (tmp_path / book / "notes.txt").write_text("changed", encoding="utf-8")
    third, checked = _fresh(tmp_path)
    third.snapshot(book)
    assert checked == [book]                                     # a changed book is checked


def test_a_changed_library_or_program_means_checking_again(tmp_path, monkeypatch):
    from workbook_studio import snapshot_disk

    book = _saved_check_book(tmp_path, monkeypatch)
    _fresh(tmp_path)[0].snapshot(book)
    (tmp_path / ".studio-library-v2" / "extra.txt").write_text("new", encoding="utf-8")
    service, checked = _fresh(tmp_path)
    service.snapshot(book)
    assert checked == [book]

    monkeypatch.setattr(snapshot_disk, "program_identity", lambda: "a newer Studio")
    service, checked = _fresh(tmp_path)
    service.snapshot(book)
    assert checked == [book]


def test_a_damaged_saved_check_file_only_costs_time(tmp_path, monkeypatch):
    from workbook_studio import snapshot_disk

    book = _saved_check_book(tmp_path, monkeypatch)
    expected = _fresh(tmp_path)[0].snapshot(book)
    saved = tmp_path / snapshot_disk.FOLDER / snapshot_disk.NAME
    for damage in (b"", b"\xff garbage", b'{"version": 1, "books": []}',
                   b'{"version": 1, "books": {"%s": {"key": 1, "snapshot": null}}}' % book.encode()):
        saved.write_bytes(damage)
        service, checked = _fresh(tmp_path)
        assert service.snapshot(book) == expected and checked == [book]


def test_block_rules_are_checked_once_and_bad_rules_are_always_refused():
    import pytest
    from jsonschema import Draft202012Validator, SchemaError

    import workbook_studio  # noqa: F401  (installs the remembered check)

    good = {"type": "object", "properties": {"speed-test-unique": {"type": "string"}}}
    Draft202012Validator.check_schema(good)
    Draft202012Validator.check_schema(dict(good))          # same rules: remembered
    bad = {"type": "not-a-type"}
    for _ in range(2):
        with pytest.raises(SchemaError):
            Draft202012Validator.check_schema(bad)
