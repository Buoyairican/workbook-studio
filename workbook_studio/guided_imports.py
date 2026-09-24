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


def icon_identity_from_filename(filename: str) -> tuple[str, str, tuple[str, ...]]:
    """Return a safe ``(id, label, keywords)`` derived from an SVG filename."""
    if not isinstance(filename, str) or not filename.strip() or len(filename) > 260:
        raise StudioError("invalid_icon_filename", "One icon has an invalid filename.")
    # PurePath is deliberately used only for naming.  Uploaded names can never
    # become filesystem paths.
    leaf = PurePath(filename.replace("\\", "/")).name
    if not leaf.lower().endswith(".svg"):
        raise StudioError(
            "unsupported_icon_file",
            f"'{leaf}' is not an SVG icon. Export it as SVG and try again.",
        )
    stem = leaf[:-4].strip(" .-_\t\r\n")
    if not stem:
        raise StudioError("invalid_icon_filename", "Give every icon file a descriptive name.")
    ascii_stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    slug = _SEPARATOR.sub("-", ascii_stem.lower()).strip("-")
    if not slug:
        raise StudioError(
            "invalid_icon_filename",
            f"'{leaf}' needs at least one English letter or number in its filename.",
        )
    if slug[0].isdigit():
        slug = f"icon-{slug}"
    slug = slug[:64].rstrip("-")
    if slug in _RESERVED_NAMES:
        slug = f"icon-{slug}"
    if not slug or not slug[0].isalpha():
        raise StudioError("invalid_icon_filename", f"Studio could not name '{leaf}'.")
    words = [part for part in _SPACE.split(stem) if part]
    label = " ".join(word[:1].upper() + word[1:].lower() for word in words).strip()
    if not label:
        label = " ".join(piece.capitalize() for piece in slug.split("-"))
    label = label[:80].rstrip()
    keywords = tuple(dict.fromkeys(
        piece[:40] for piece in slug.split("-") if piece and piece[0].isalpha()
    ))[:16]
    if not keywords:
        keywords = ("icon",)
    return slug, label, keywords


def picture_identity_from_filename(filename: str) -> tuple[str, str, tuple[str, ...]]:
    """Return a safe picture identity derived only from a PNG leaf name."""
    if not isinstance(filename, str) or not filename.strip() or len(filename) > 260:
        raise StudioError("invalid_picture_filename", "One picture has an invalid filename.")
    leaf = PurePath(filename.replace("\\", "/")).name
    if not leaf.lower().endswith(".png"):
        raise StudioError(
            "unsupported_picture_file",
            f"'{leaf}' is not a PNG picture. Export it as a transparent PNG and try again.",
        )
    stem = leaf[:-4].strip(" .-_\t\r\n")
    if not stem:
        raise StudioError("invalid_picture_filename", "Give every picture file a descriptive name.")
    ascii_stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    slug = _SEPARATOR.sub("-", ascii_stem.lower()).strip("-")
    if not slug:
        raise StudioError(
            "invalid_picture_filename",
            f"'{leaf}' needs at least one English letter or number in its filename.",
        )
    if slug[0].isdigit():
        slug = f"picture-{slug}"
    slug = slug[:64].rstrip("-")
    if slug in _RESERVED_NAMES:
        slug = f"picture-{slug}"
    if not slug or not slug[0].isalpha():
        raise StudioError("invalid_picture_filename", f"Studio could not name '{leaf}'.")
    words = [part for part in _SPACE.split(stem) if part]
    label = " ".join(word[:1].upper() + word[1:].lower() for word in words).strip()
    if not label:
        label = " ".join(piece.capitalize() for piece in slug.split("-"))
    label = label[:80].rstrip()
    keywords = tuple(dict.fromkeys(
        piece[:40] for piece in slug.split("-") if piece and piece[0].isalpha()
    ))[:16] or ("picture",)
    return slug, label, keywords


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
