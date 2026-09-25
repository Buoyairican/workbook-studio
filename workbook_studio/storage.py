"""Small, Windows-safe filesystem primitives used by the application layer."""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import unicodedata
from pathlib import Path


_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}
_SEPARATORS = re.compile(r"[_-]+")


def safe_project_id(title: str, *, limit: int = 80) -> str:
    """Return a readable filename that is valid on Windows.

    Unicode letters and numbers are retained. Punctuation, controls, path
    separators, trailing dots/spaces, and Windows device names are removed or
    neutralized.
    """
    normalized = unicodedata.normalize("NFKC", title).strip()
    pieces: list[str] = []
    for char in normalized:
        if char.isalnum():
            pieces.append(char)
        elif char in (" ", "-", "_"):
            pieces.append("_")
        else:
            pieces.append("_")
    value = _SEPARATORS.sub("_", "".join(pieces)).strip(" ._-")
    value = value[:limit].rstrip(" ._-") or "Untitled_Book"
    if value.upper() in _RESERVED:
        value = f"Book_{value}"
    return value


def contained_child(root: Path, child: str | Path) -> Path:
    root = root.resolve()
    candidate = (root / child).resolve() if not Path(child).is_absolute() else Path(child).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        raise ValueError(f"path escapes the projects directory: {candidate}") from None
    return candidate


def project_artifact(root: Path, relative: str | Path) -> Path:
    """Resolve a known project artifact without following redirected paths."""
    root = root.resolve()
    relative = Path(relative)
    if relative.is_absolute():
        raise ValueError("artifact path must be relative to its project")
    candidate = root / relative
    if candidate.resolve() != candidate:
        raise ValueError(f"artifact path is redirected or escapes the project: {candidate}")
    contained_child(root, candidate)
    return candidate


def available_project_path(root: Path, title: str) -> Path:
    base = safe_project_id(title)
    candidate = contained_child(root, base)
    number = 2
    while candidate.exists():
        suffix = f"_{number}"
        candidate = contained_child(root, base[: 80 - len(suffix)] + suffix)
        number += 1
    return candidate


def atomic_write_text(path: Path, text: str, *, replace: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not replace:
        raise FileExistsError(path)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(temporary, path)
        else:
            # Publishing a hard link is an atomic create-if-absent operation.
            # Unlike an exists() check followed by replace(), this cannot
            # overwrite a file created by another process in between.
            os.link(temporary, path)
            temporary.unlink()
    finally:
        if temporary.exists():
            temporary.unlink()


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Replace a file with ``data`` in one step, so a crash leaves old or new."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def atomic_write_json(path: Path, value: dict, *, replace: bool = True) -> None:
    atomic_write_text(
        path,
        json.dumps(value, indent=2, ensure_ascii=False) + "\n",
        replace=replace,
    )


def append_json_line(path: Path, value: dict) -> None:
    """Append one durable event without buffering user content in memory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = (json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n").encode(
        "utf-8"
    )
    descriptor = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
    try:
        offset = 0
        while offset < len(encoded):
            written = os.write(descriptor, encoded[offset:])
            if written <= 0:
                raise OSError("event journal write made no progress")
            offset += written
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def remove_creation_directory(path: Path, projects_root: Path) -> None:
    """Remove only a service-owned failed-creation directory."""
    resolved = path.resolve()
    root = projects_root.resolve()
    if resolved.parent != root or not resolved.name.startswith(".creating-"):
        raise ValueError(f"refusing to remove non-temporary project path: {resolved}")
    if resolved.exists():
        shutil.rmtree(resolved)
