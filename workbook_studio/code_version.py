"""Which version of Studio's program is on disk.

Studio keeps running in the background after its browser tab is closed, so
after an update the old program can still be the one answering.  The running
Studio remembers the version it started with; the launcher and the page
compare it with the files on disk and restart Studio when they differ.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent


def code_version() -> str:
    """A short fingerprint of every Python file of Studio as it is on disk now."""
    digest = hashlib.sha256()
    for path in sorted(PACKAGE.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        digest.update(path.relative_to(PACKAGE).as_posix().encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(data).digest())
    return digest.hexdigest()[:16]
