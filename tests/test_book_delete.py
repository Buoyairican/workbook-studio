"""Deleting a book never erases it, even when Windows keeps its folder locked."""
from __future__ import annotations

from pathlib import Path

import pytest

from workbook_studio import BookSpec, StudioError, WorkbookService



def _book(tmp_path, title="Short Vowel Words"):
    service = WorkbookService(tmp_path / "books")
    project = service.create_project(BookSpec(
        niche="CVC words", title=title, author="Author", audience="grade 1",
        trim="6x9", pages=80, year=2026))
    return service, project.path


def test_a_book_moves_to_the_deleted_folder(tmp_path):
    service, path = _book(tmp_path)
    moved = service.delete_project(path.name)
    assert moved.parent == service.projects_root / ".deleted"
    assert (moved / "meta.json").is_file() and not path.exists()
    assert [item.title for item in service.list_projects()] == []


def test_a_locked_folder_is_hidden_in_place_instead(tmp_path, monkeypatch):
    service, path = _book(tmp_path)
    real_rename = Path.rename

    def locked(self, target):
        if self == path:                      # Windows: a file inside is open
            raise PermissionError(5, "Access is denied")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", locked)
    import time
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    hidden = service.delete_project(path.name)
    assert hidden == path / "meta.deleted.json" and hidden.is_file()
    assert service.list_projects() == ()
    # A new book with the same title does not reuse the hidden folder.
    _, again = _book(tmp_path)
    assert again != path


def test_a_fully_locked_book_says_what_to_close(tmp_path, monkeypatch):
    service, path = _book(tmp_path)
    monkeypatch.setattr(Path, "rename", lambda self, target: (_ for _ in ()).throw(
        PermissionError(32, "The process cannot access the file")))
    import time
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    with pytest.raises(StudioError) as error:
        service.delete_project(path.name)
    assert error.value.code == "delete_failed"
    assert "Close its PDF" in error.value.message
