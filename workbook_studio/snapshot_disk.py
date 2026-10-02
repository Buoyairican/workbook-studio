"""Remember each book's check on disk, so opening Studio is instant.

Checking a book re-validates every saved page: seconds across a shelf of
books, every time Studio starts.  A saved check is reused only while all of
these are exactly as they were when it was made:

- every file in the book's folder (name, size, change time);
- Studio's own program, the original engine and its fonts and icons;
- every file of the Library that the books' formats come from.

Anything unreadable or unexpected in the saved file means "check again", so
a damaged or deleted cache only costs time.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path

from .models import GenerationMode, ProjectSnapshot, Stage, StageSnapshot, StageState
from .storage import atomic_write_text
from .store_cache import folder_identity

FOLDER = ".studio-cache"
NAME = "books.json"
VERSION = 1
_ROOT = Path(__file__).resolve().parent.parent


def program_identity() -> str:
    """Every file Studio's checks are made of, by content."""
    digest = hashlib.sha256(b"workbook-studio-book-checks-v1\0")
    folders = (_ROOT / "workbook_studio", _ROOT / "kidsbook", _ROOT / "assets")
    for folder in folders:
        for path in sorted(folder.rglob("*")):
            if (not path.is_file() or "__pycache__" in path.parts
                    or (folder.name == "workbook_studio" and "web" in path.parts)):
                continue
            digest.update(path.relative_to(_ROOT).as_posix().encode("utf-8") + b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def library_identity(projects_root: Path) -> str | None:
    found = folder_identity(projects_root / ".studio-library", projects_root / ".studio-library-v2")
    if found is None:
        return None
    return hashlib.sha256(repr(found).encode("utf-8")).hexdigest()


def _encode(snapshot: ProjectSnapshot) -> dict:
    return {
        "project_id": snapshot.project_id,
        "path": str(snapshot.path),
        "title": snapshot.title,
        "author": snapshot.author,
        "managed": snapshot.managed,
        "generation_mode": snapshot.generation_mode.value if snapshot.generation_mode else None,
        "stages": [[item.stage.value, item.state.value, item.completed, item.total, item.message]
                   for item in snapshot.stages],
        "latest_pdf": str(snapshot.latest_pdf) if snapshot.latest_pdf else None,
        "completed_batches": list(snapshot.completed_batches),
    }


def _decode(data: dict) -> ProjectSnapshot:
    return ProjectSnapshot(
        project_id=str(data["project_id"]),
        path=Path(data["path"]),
        title=str(data["title"]),
        author=str(data["author"]),
        managed=bool(data["managed"]),
        generation_mode=(GenerationMode(data["generation_mode"])
                         if data["generation_mode"] is not None else None),
        stages=tuple(StageSnapshot(Stage(stage), StageState(state), int(completed), int(total),
                                   str(message))
                     for stage, state, completed, total, message in data["stages"]),
        latest_pdf=Path(data["latest_pdf"]) if data["latest_pdf"] else None,
        completed_batches=tuple(int(number) for number in data["completed_batches"]),
    )


def _signature(signature: tuple) -> str:
    return hashlib.sha256(repr(signature).encode("utf-8")).hexdigest()


class SavedChecks:
    """Book checks kept in ``<books>/.studio-cache/books.json``."""

    def __init__(self, projects_root: Path):
        self.path = Path(projects_root) / FOLDER / NAME
        self._lock = threading.Lock()
        self._books: dict[str, dict] | None = None
        self._program: str | None = None

    def program(self) -> str | None:
        if self._program is None:
            try:
                self._program = program_identity()
            except OSError:
                return None
        return self._program

    def _load(self) -> dict[str, dict]:
        if self._books is None:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                books = data["books"] if data.get("version") == VERSION else {}
                self._books = books if isinstance(books, dict) else {}
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                self._books = {}
        return self._books

    def get(self, name: str, signature: tuple, key: str) -> ProjectSnapshot | None:
        with self._lock:
            entry = self._load().get(name)
        if (not isinstance(entry, dict) or entry.get("key") != key
                or entry.get("files") != _signature(signature)):
            return None
        try:
            return _decode(entry["snapshot"])
        except (ValueError, TypeError, KeyError):
            return None

    def put(self, name: str, signature: tuple, key: str, snapshot: ProjectSnapshot) -> None:
        with self._lock:
            books = self._load()
            books[name] = {"key": key, "files": _signature(signature), "snapshot": _encode(snapshot)}
            self._save(books)

    def forget(self, name: str) -> None:
        with self._lock:
            books = self._load()
            if books.pop(name, None) is not None:
                self._save(books)

    def _save(self, books: dict) -> None:
        try:
            if not self.path.parent.parent.is_dir():
                return                       # never create the books folder just for this
            atomic_write_text(self.path, json.dumps({"version": VERSION, "books": books}))
        except OSError:
            pass                             # a cache that cannot be written is only slower
