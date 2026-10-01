"""Deterministic import helpers for Studio's external asset library.

The browser supplies file bytes and the original filename.  Identity is
derived here as well as in the preview UI so the validation boundary never
trusts a browser-generated slug or label.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import PurePath
from typing import Any, Mapping

from .models import StudioError


_SEPARATOR = re.compile(r"[^a-z0-9]+")
_SPACE = re.compile(r"[-_\s]+")
_RESERVED_NAMES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                   *(f"lpt{i}" for i in range(1, 10))}


def _identity_from_filename(filename: str, kind: str, extension: str,
                            wrong_type: str) -> tuple[str, str, tuple[str, ...]]:
    """Return a safe ``(id, label, keywords)`` derived only from an upload's leaf name.

    ``kind`` ("icon" or "picture") names the errors (``invalid_<kind>_filename``,
    ``unsupported_<kind>_file``), prefixes an ID that would start with a digit
    or be a reserved name, and is the fallback keyword.  ``wrong_type`` follows
    the quoted leaf name when the extension is not ``extension``.
    """
    if not isinstance(filename, str) or not filename.strip() or len(filename) > 260:
        raise StudioError(f"invalid_{kind}_filename", f"One {kind} has an invalid filename.")
    # PurePath is deliberately used only for naming.  Uploaded names can never
    # become filesystem paths.
    leaf = PurePath(filename.replace("\\", "/")).name
    if not leaf.lower().endswith(extension):
        raise StudioError(f"unsupported_{kind}_file", f"'{leaf}' {wrong_type}")
    stem = leaf[:-len(extension)].strip(" .-_\t\r\n")
    if not stem:
        raise StudioError(f"invalid_{kind}_filename", f"Give every {kind} file a descriptive name.")
    ascii_stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    slug = _SEPARATOR.sub("-", ascii_stem.lower()).strip("-")
    if not slug:
        raise StudioError(
            f"invalid_{kind}_filename",
            f"'{leaf}' needs at least one English letter or number in its filename.",
        )
    if slug[0].isdigit():
        slug = f"{kind}-{slug}"
    slug = slug[:64].rstrip("-")
    if slug in _RESERVED_NAMES:
        slug = f"{kind}-{slug}"
    if not slug or not slug[0].isalpha():
        raise StudioError(f"invalid_{kind}_filename", f"Studio could not name '{leaf}'.")
    words = [part for part in _SPACE.split(stem) if part]
    label = " ".join(word[:1].upper() + word[1:].lower() for word in words).strip()
    if not label:
        label = " ".join(piece.capitalize() for piece in slug.split("-"))
    label = label[:80].rstrip()
    keywords = tuple(dict.fromkeys(
        piece[:40] for piece in slug.split("-") if piece and piece[0].isalpha()
    ))[:16] or (kind,)
    return slug, label, keywords


def icon_identity_from_filename(filename: str) -> tuple[str, str, tuple[str, ...]]:
    """Return a safe ``(id, label, keywords)`` derived from an SVG filename."""
    return _identity_from_filename(filename, "icon", ".svg",
                                   "is not an SVG icon. Export it as SVG and try again.")


def picture_identity_from_filename(filename: str) -> tuple[str, str, tuple[str, ...]]:
    """Return a safe picture identity derived only from a PNG leaf name."""
    return _identity_from_filename(
        filename, "picture", ".png",
        "is not a PNG picture. Export it as a transparent PNG and try again.")


def bulk_icon_spec(file: Mapping[str, Any], *, license: str, attribution: str = "",
                   source: str = "") -> tuple[str, str, dict[str, Any]]:
    """Create one ordinary guided icon definition from an upload record."""
    if not isinstance(file, Mapping) or set(file) != {"filename", "svg"}:
        raise StudioError(
            "invalid_bulk_icon",
            "Each uploaded icon must include its original filename and SVG content.",
        )
    filename, svg = file["filename"], file["svg"]
    if not isinstance(svg, str):
        raise StudioError("invalid_bulk_icon", "One uploaded SVG could not be read as text.")
    icon_id, label, keywords = icon_identity_from_filename(filename)
    return icon_id, label, {
        "id": icon_id,
        "label": label,
        "keywords": list(keywords),
        "license": license,
        "attribution": attribution,
        "source": source,
        "svg": svg,
    }
