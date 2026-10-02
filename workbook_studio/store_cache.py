"""Read caches for the on-disk libraries, keyed by exact file identity.

The Studio Library page asks the stores for the same records many times.
Scanning and re-parsing every file on each request made the page take
minutes on a large library.  These helpers let a store reuse what it read
while guaranteeing that any change on disk, by any process, is seen:

- ``tree_fingerprint`` lists every file below some folders with its size,
  modification time and identity; a store reuses a validated scan only while
  the fingerprint is unchanged.  Anything unusual (a link, an unreadable
  folder) returns None so the store's full, fail-closed checks run instead.
- ``FileCache`` returns a file's bytes again only while its identity matches.
"""
from __future__ import annotations

import os
import re
import stat
import threading

# ``storage.atomic_write_text`` writes ``.<name>.<random>.tmp`` beside the
# file and renames it.  If Studio is stopped between those two steps the
# temporary file stays behind; it was never part of the library, so scans
# skip it instead of reporting the whole library as damaged.
_LEFTOVER_TEMP = re.compile(r"\.v[0-9]{8}\.json\.[A-Za-z0-9_-]+\.tmp\Z")


def is_leftover_temp(name: str) -> bool:
    return bool(_LEFTOVER_TEMP.fullmatch(name))


def tree_fingerprint(root: str | os.PathLike, folders: tuple[str, ...],
                     depth: int) -> tuple | None:
    """Every entry ``depth`` folders below each folder, or None if unusual."""
    found = []
    for folder in folders:
        stack = [(os.path.join(root, folder), 0)]
        while stack:
            directory, level = stack.pop()
            try:
                entries = list(os.scandir(directory))
            except FileNotFoundError:
                if level == 0:
                    continue
                return None
            except OSError:
                return None
            for entry in entries:
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    return None
                if stat.S_ISLNK(info.st_mode):
                    return None
                if level < depth:
                    if not stat.S_ISDIR(info.st_mode):
                        return None
                    stack.append((entry.path, level + 1))
                found.append((entry.path, info.st_mode, info.st_size,
                              info.st_mtime_ns, info.st_ino))
    return tuple(sorted(found))


def folder_identity(*roots: str | os.PathLike) -> tuple | None:
    """Every file and folder below ``roots`` with its identity, or None if unusual.

    Unlike ``tree_fingerprint`` this walks any depth, for results that depend
    on a whole library.  A missing root counts as empty.
    """
    found = []
    for root in roots:
        stack = [os.fspath(root)]
        while stack:
            directory = stack.pop()
            try:
                entries = list(os.scandir(directory))
            except FileNotFoundError:
                if directory == os.fspath(root):
                    continue
                return None
            except OSError:
                return None
            for entry in entries:
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    return None
                if stat.S_ISLNK(info.st_mode):
                    return None
                if stat.S_ISDIR(info.st_mode):
                    stack.append(entry.path)
                found.append((entry.path, info.st_mode, info.st_size,
                              info.st_mtime_ns, info.st_ino))
    return tuple(sorted(found))


def file_identity(path: str | os.PathLike) -> tuple | None:
    """A regular file's identity, or None for anything else."""
    try:
        info = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return (info.st_mode, info.st_size, info.st_mtime_ns, info.st_ino)


class FileCache:
    """Remember file bytes and fingerprinted results, never past a change."""

    def __init__(self, limit: int = 20_000):
        self._lock = threading.Lock()
        self._files: dict[str, tuple[tuple, bytes]] = {}
        self._results: dict[object, tuple[tuple, object]] = {}
        self._limit = limit

    def read(self, path: str | os.PathLike) -> tuple[tuple, bytes] | None:
        """Cached bytes of ``path`` if the file has not changed since."""
        identity = file_identity(path)
        if identity is None:
            return None
        with self._lock:
            cached = self._files.get(os.fspath(path))
        if cached and cached[0] == identity:
            return cached
        return None

    def remember(self, path: str | os.PathLike, identity: tuple | None, raw: bytes) -> None:
        if identity is None:
            return
        with self._lock:
            if len(self._files) >= self._limit:
                self._files.clear()
            self._files[os.fspath(path)] = (identity, raw)

    def result(self, key: object, fingerprint: tuple | None):
        if fingerprint is None:
            return None
        with self._lock:
            cached = self._results.get(key)
        if cached and cached[0] == fingerprint:
            return cached[1]
        return None

    def store_result(self, key: object, fingerprint: tuple | None, value: object) -> None:
        if fingerprint is None:
            return
        with self._lock:
            if len(self._results) >= 64:
                self._results.clear()
            self._results[key] = (fingerprint, value)
