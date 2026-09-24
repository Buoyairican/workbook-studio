"""Fail-closed validation for Book Format V2 binary assets.

This module deliberately has no storage, API, or UI concerns.  Callers pass an
upload boundary value (bytes or strict base64) and receive immutable,
content-derived metadata.  No document metadata supplied by the uploader is
returned.

PDF inspection uses pikepdf, which is already part of the renderer baseline.
Font inspection requires FontTools; a missing parser is an explicit dependency
error, never a reason to trust a filename or a four-byte signature.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import math
import re
import struct
from dataclasses import dataclass
from typing import Any

import pikepdf

from kidsbook import config as C
from kidsbook.config import TrimSpec


MIB = 1024 * 1024
MAX_TITLE_PDF_BYTES = 20 * MIB
MAX_FONT_BYTES = 10 * MIB
BOX_TOLERANCE_PT = 0.25
POINTS_PER_INCH = 72.0

_PDF_MIME_TYPES = frozenset({"application/pdf", "application/octet-stream"})
_FONT_MIME_TYPES = frozenset({
    "application/font-sfnt",
    "application/octet-stream",
    "application/vnd.ms-fontobject",
    "application/vnd.ms-opentype",
    "application/x-font-otf",
    "application/x-font-ttf",
    "font/otf",
    "font/sfnt",
    "font/ttf",
    "font/woff2",
})
_FONT_SIGNATURES = {
    b"\x00\x01\x00\x00": "ttf",
    b"true": "ttf",
    b"OTTO": "otf",
    b"wOF2": "woff2",
}
_REQUIRED_FONT_TABLES = frozenset({"cmap", "head", "hhea", "hmtx", "maxp", "name", "OS/2"})
_ACTION_SUBTYPES = frozenset({
    "/GoTo", "/GoToE", "/GoToR", "/Hide", "/ImportData", "/JavaScript",
    "/Launch", "/Movie", "/Named", "/Rendition", "/ResetForm", "/SetOCGState",
    "/Sound", "/SubmitForm", "/Thread", "/Trans", "/URI",
})
_FORBIDDEN_DICTIONARY_KEYS = frozenset({
    "/AA", "/AcroForm", "/AF", "/Collection", "/EmbeddedFiles", "/JavaScript",
    "/JS", "/OpenAction", "/RichMedia", "/XFA",
})
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_POSTSCRIPT_NAME = re.compile(r"^[!-~]{1,127}$")


class AssetValidationError(ValueError):
    """The uploaded bytes are not a safe, usable Book Format asset."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class AssetDependencyError(RuntimeError):
    """Strict validation cannot run because a required parser is missing."""

    def __init__(self, dependency: str, message: str):
        super().__init__(message)
        self.dependency = dependency


@dataclass(frozen=True)
class TitlePdfMetadata:
    sha256: str
    size_bytes: int
    media_type: str
    page_count: int
    trim_label: str
    width_points: float
    height_points: float
    crop_box_explicit: bool
    font_names: tuple[str, ...]


@dataclass(frozen=True)
class FontMetadata:
    sha256: str
    size_bytes: int
    media_type: str
    container: str
    family_name: str
    subfamily_name: str
    postscript_name: str
    units_per_em: int
    glyph_count: int
    embedding_permission: str
    no_subsetting: bool


def _invalid(code: str, message: str) -> AssetValidationError:
    return AssetValidationError(code, message)


def _decode_upload(value: bytes | bytearray | memoryview | str, *, kind: str,
                   maximum: int, mime_types: frozenset[str]) -> bytes:
    """Decode an upload without accepting paths, URLs, or unbounded base64."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
    elif isinstance(value, str):
        encoded = value
        if encoded.startswith("data:"):
            header, comma, encoded = encoded.partition(",")
            if not comma or not header.lower().endswith(";base64"):
                raise _invalid("invalid_base64", f"{kind} data must use a base64 data URL.")
            media_type = header[5:-7].split(";", 1)[0].lower()
            if media_type not in mime_types:
                raise _invalid("wrong_media_type", f"{kind} has unsupported media type {media_type!r}.")
        if not encoded or any(ch.isspace() for ch in encoded):
            raise _invalid("invalid_base64", f"{kind} base64 must be non-empty and contain no whitespace.")
        # Four encoded characters represent at most three bytes.  Reject the
        # text before allocating a decoded object larger than the boundary.
        if len(encoded) > 4 * math.ceil(maximum / 3):
            raise _invalid("too_large", f"{kind} must be no larger than {maximum // MIB} MiB.")
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise _invalid("invalid_base64", f"{kind} is not valid base64.") from exc
    else:
        raise TypeError(f"{kind} must be bytes or a base64 string, not {type(value).__name__}.")
    if not raw:
        raise _invalid("empty", f"{kind} is empty.")
    if len(raw) > maximum:
        raise _invalid("too_large", f"{kind} must be no larger than {maximum // MIB} MiB.")
    return raw


def _trim(value: str | TrimSpec) -> TrimSpec:
    if isinstance(value, TrimSpec):
        return value
    if not isinstance(value, str):
        raise TypeError("trim must be a trim label or TrimSpec.")
    try:
        return C.get_trim(value)
    except ValueError as exc:
        raise _invalid("unknown_trim", str(exc)) from exc


def _box_values(value: Any, label: str) -> tuple[float, float, float, float]:
    try:
        values = tuple(float(item) for item in value)
    except (TypeError, ValueError, pikepdf.PdfError) as exc:
        raise _invalid("invalid_page_box", f"The PDF {label} is malformed.") from exc
    if len(values) != 4 or not all(math.isfinite(item) for item in values):
        raise _invalid("invalid_page_box", f"The PDF {label} must contain four finite numbers.")
    if values[2] <= values[0] or values[3] <= values[1]:
        raise _invalid("invalid_page_box", f"The PDF {label} has no usable area.")
    return values  # type: ignore[return-value]


def _same_box(actual: tuple[float, float, float, float], width: float, height: float) -> bool:
    expected = (0.0, 0.0, width, height)
    return all(abs(left - right) <= BOX_TOLERANCE_PT for left, right in zip(actual, expected))


def _safe_pdf_name(value: Any) -> str:
    text = str(value or "?").lstrip("/")
    text = _CONTROL_CHARS.sub("", text).strip()
    return text[:127] or "?"


def _stream_has_data(value: Any) -> bool:
    if not isinstance(value, pikepdf.Stream):
        return False
    try:
        return bool(value.read_raw_bytes())
    except pikepdf.PdfError:
        return False


def _walk_font(font: Any, found: dict[str, bool], seen: set[tuple[int, int]]) -> None:
    try:
        marker = tuple(font.objgen)
    except (AttributeError, TypeError):
        marker = (id(font), 0)
    if marker in seen:
        return
    seen.add(marker)
    subtype = str(font.get("/Subtype", ""))
    name = _safe_pdf_name(font.get("/BaseFont", font.get("/Name", "?")))
    if subtype == "/Type0":
        descendants = tuple(font.get("/DescendantFonts", ()))
        if not descendants:
            found[name] = False
        for descendant in descendants:
            _walk_font(descendant, found, seen)
        return
    if subtype == "/Type3":
        embedded = bool(font.get("/CharProcs"))
    else:
        descriptor = font.get("/FontDescriptor")
        embedded = bool(descriptor) and any(
            _stream_has_data(descriptor.get(key))
            for key in ("/FontFile", "/FontFile2", "/FontFile3")
        )
    found[name] = found.get(name, True) and embedded


def _collect_resource_fonts(resources: Any, found: dict[str, bool],
                            seen_resources: set[tuple[int, int]]) -> None:
    if not resources:
        return
    try:
        marker = tuple(resources.objgen)
    except (AttributeError, TypeError):
        marker = (id(resources), 0)
    if marker in seen_resources:
        return
    seen_resources.add(marker)
    font_seen: set[tuple[int, int]] = set()
    for font in resources.get("/Font", {}).values():
        _walk_font(font, found, font_seen)
    for xobject in resources.get("/XObject", {}).values():
        if str(xobject.get("/Subtype", "")) == "/Form":
            _collect_resource_fonts(xobject.get("/Resources"), found, seen_resources)


def _pdf_safety_violations(pdf: pikepdf.Pdf) -> tuple[str, ...]:
    problems: set[str] = set()
    for page in pdf.pages:
        if page.get("/Annots"):
            problems.add("annotations")
    seen_indirect: set[tuple[int, int]] = set()
    seen_direct: set[int] = set()

    def walk(obj: Any) -> None:
        if not isinstance(obj, (pikepdf.Dictionary, pikepdf.Array, pikepdf.Stream)):
            return
        try:
            marker = tuple(obj.objgen)
        except (AttributeError, TypeError):
            marker = (0, 0)
        if marker != (0, 0):
            if marker in seen_indirect:
                return
            seen_indirect.add(marker)
        else:
            direct_marker = id(obj)
            if direct_marker in seen_direct:
                return
            seen_direct.add(direct_marker)
        if isinstance(obj, pikepdf.Array):
            for value in obj:
                walk(value)
            return
        keys = {str(key) for key in obj.keys()}
        forbidden = keys & _FORBIDDEN_DICTIONARY_KEYS
        if forbidden:
            problems.update(key.lstrip("/") for key in forbidden)
        object_type = str(obj.get("/Type", ""))
        subtype = str(obj.get("/Subtype", ""))
        action = str(obj.get("/S", ""))
        if object_type == "/Action" or action in _ACTION_SUBTYPES:
            problems.add("actions")
        if object_type == "/Filespec" or "/EF" in keys:
            problems.add("file references")
        if isinstance(obj, pikepdf.Stream) and "/F" in keys:
            problems.add("external stream references")
        if subtype in {"/FileAttachment", "/RichMedia", "/Screen", "/Widget"}:
            problems.add("interactive content")
        for key, value in obj.items():
            # Parent links only point back up a page tree we have already
            # reached and make recursion unnecessarily expensive.
            if str(key) != "/Parent":
                walk(value)

    walk(pdf.Root)
    return tuple(sorted(problems))


def validate_title_pdf(value: bytes | bytearray | memoryview | str,
                       trim: str | TrimSpec) -> TitlePdfMetadata:
    """Validate and fingerprint a fixed, one-page Book Format title PDF.

    The PDF must be structurally readable without recovery, unencrypted,
    exactly the selected trim, non-rotated, static, and self-contained.  Every
    font resource, including fonts inside Form XObjects, must be embedded.
    """
    raw = _decode_upload(value, kind="Title PDF", maximum=MAX_TITLE_PDF_BYTES,
                         mime_types=_PDF_MIME_TYPES)
    if not raw.startswith(b"%PDF-"):
        raise _invalid("not_pdf", "The uploaded title page is not a PDF.")
    selected = _trim(trim)
    try:
        pdf = pikepdf.open(io.BytesIO(raw), attempt_recovery=False,
                           suppress_warnings=True, inherit_page_attributes=True)
    except pikepdf.PasswordError as exc:
        raise _invalid("encrypted", "The title PDF must not be password protected or encrypted.") from exc
    except pikepdf.PdfError as exc:
        raise _invalid("invalid_pdf", "The title PDF is damaged or not structurally valid.") from exc
    with pdf:
        if pdf.is_encrypted:
            raise _invalid("encrypted", "The title PDF must not be password protected or encrypted.")
        if len(pdf.pages) != 1:
            raise _invalid("page_count", f"The title PDF must contain exactly one page; found {len(pdf.pages)}.")
        page = pdf.pages[0]
        expected_width = selected.trim_w * POINTS_PER_INCH
        expected_height = selected.trim_h * POINTS_PER_INCH
        media = _box_values(page.get("/MediaBox"), "MediaBox")
        crop_explicit = "/CropBox" in page.obj
        crop = _box_values(page.get("/CropBox", page.get("/MediaBox")), "CropBox")
        if not _same_box(media, expected_width, expected_height):
            raise _invalid(
                "wrong_trim",
                f"The title PDF MediaBox must be exactly {selected.trim_w:g} x "
                f"{selected.trim_h:g} inches for trim {selected.label}.",
            )
        if not _same_box(crop, expected_width, expected_height):
            raise _invalid(
                "wrong_crop_box",
                f"The title PDF CropBox must be exactly {selected.trim_w:g} x "
                f"{selected.trim_h:g} inches for trim {selected.label}.",
            )
        try:
            rotation = int(page.get("/Rotate", 0))
        except (TypeError, ValueError) as exc:
            raise _invalid("rotation", "The title PDF has an invalid page rotation.") from exc
        if rotation != 0:
            raise _invalid("rotation", "The title PDF page rotation must be zero.")
        unsafe = _pdf_safety_violations(pdf)
        if unsafe:
            raise _invalid("active_content", "The title PDF contains forbidden " + ", ".join(unsafe) + ".")
        fonts: dict[str, bool] = {}
        _collect_resource_fonts(page.get("/Resources"), fonts, set())
        if not fonts:
            raise _invalid("no_fonts", "The title PDF does not declare any font resources.")
        missing = sorted(name for name, embedded in fonts.items() if not embedded)
        if missing:
            raise _invalid("unembedded_fonts", "The title PDF has unembedded fonts: " + ", ".join(missing) + ".")
    return TitlePdfMetadata(
        sha256=hashlib.sha256(raw).hexdigest(),
        size_bytes=len(raw),
        media_type="application/pdf",
        page_count=1,
        trim_label=selected.label,
        width_points=round(expected_width, 4),
        height_points=round(expected_height, 4),
        crop_box_explicit=crop_explicit,
        font_names=tuple(sorted(fonts)),
    )


def _load_fonttools():
    try:
        from fontTools.ttLib import TTFont, TTLibError
    except ImportError as exc:
        raise AssetDependencyError(
            "fonttools",
            "Strict font validation requires FontTools. Install the Studio font-validation "
            "dependency before importing TTF, OTF, or WOFF2 files.",
        ) from exc
    return TTFont, TTLibError


def _name_value(font: Any, name_id: int, label: str) -> str:
    candidates: list[tuple[int, int, str]] = []
    for record in font["name"].names:
        if record.nameID != name_id:
            continue
        try:
            value = record.toUnicode()
        except (UnicodeError, ValueError):
            continue
        value = _CONTROL_CHARS.sub("", value).strip()
        if value:
            # Prefer Windows English, then Unicode records, then everything else.
            rank = 0 if (record.platformID == 3 and record.langID in (0x0409, 0)) else (
                1 if record.platformID in (0, 3) else 2)
            candidates.append((rank, len(value), value))
    if not candidates:
        raise _invalid("font_metadata", f"The font is missing a readable {label} name.")
    return min(candidates)[2][:255]


def validate_font(value: bytes | bytearray | memoryview | str) -> FontMetadata:
    """Validate and fingerprint a static TTF, OTF, or WOFF2 font.

    Embedding is accepted for installable, preview-and-print, and editable
    licenses.  Restricted and bitmap-only embedding are rejected.  Variable
    fonts are intentionally unsupported in the first Book Format version.
    """
    raw = _decode_upload(value, kind="Font", maximum=MAX_FONT_BYTES,
                         mime_types=_FONT_MIME_TYPES)
    container = _FONT_SIGNATURES.get(raw[:4])
    if not container:
        if raw[:4] == b"ttcf":
            raise _invalid("font_collection", "Font collections are not supported; upload one font face at a time.")
        if raw[:4] == b"wOFF":
            raise _invalid("unsupported_font", "WOFF1 is not supported; use TTF, OTF, or WOFF2.")
        raise _invalid("unsupported_font", "The upload is not a supported TTF, OTF, or WOFF2 font.")
    TTFont, TTLibError = _load_fonttools()
    try:
        font = TTFont(io.BytesIO(raw), lazy=False, recalcBBoxes=False,
                      recalcTimestamp=False, fontNumber=-1)
    except ImportError as exc:
        dependency = "brotli" if container == "woff2" else "fonttools"
        raise AssetDependencyError(
            dependency,
            f"Strict {container.upper()} validation requires the {dependency} dependency.",
        ) from exc
    except (TTLibError, AssertionError, EOFError, KeyError, struct.error) as exc:
        raise _invalid("invalid_font", "The font is damaged or structurally invalid.") from exc
    try:
        tables = set(font.keys())
        missing = sorted(_REQUIRED_FONT_TABLES - tables)
        if missing:
            raise _invalid("font_tables", "The font is missing required tables: " + ", ".join(missing) + ".")
        if container == "ttf" and not {"glyf", "loca"}.issubset(tables):
            raise _invalid("font_tables", "The TrueType font is missing glyf or loca outline data.")
        if container == "otf" and not ({"CFF ", "CFF2"} & tables):
            raise _invalid("font_tables", "The OpenType font is missing CFF outline data.")
        if "fvar" in tables or "CFF2" in tables:
            raise _invalid("variable_font", "Variable fonts are not supported yet; upload a static font face.")
        family = _name_value(font, 1, "family")
        subfamily = _name_value(font, 2, "subfamily")
        postscript = _name_value(font, 6, "PostScript")
        if not _POSTSCRIPT_NAME.fullmatch(postscript) or any(ch in postscript for ch in "()<>[]{}/%"):
            raise _invalid("font_metadata", "The font has an invalid PostScript name.")
        fs_type = int(font["OS/2"].fsType)
        if fs_type & ~0x030E or fs_type & 0x000C == 0x000C:
            raise _invalid("embedding_restricted", "The font has contradictory or unknown embedding flags.")
        if fs_type & 0x0002:
            raise _invalid("embedding_restricted", "The font license flags prohibit embedding in a PDF.")
        if fs_type & 0x0200:
            raise _invalid("embedding_restricted", "The font permits bitmap embedding only, not printable outlines.")
        permission = "editable" if fs_type & 0x0008 else (
            "preview-and-print" if fs_type & 0x0004 else "installable")
        units_per_em = int(font["head"].unitsPerEm)
        glyph_count = int(font["maxp"].numGlyphs)
        if not 16 <= units_per_em <= 16384 or glyph_count <= 0:
            raise _invalid("invalid_font", "The font has invalid metrics or no glyphs.")
    finally:
        font.close()
    media_type = {"ttf": "font/ttf", "otf": "font/otf", "woff2": "font/woff2"}[container]
    return FontMetadata(
        sha256=hashlib.sha256(raw).hexdigest(),
        size_bytes=len(raw),
        media_type=media_type,
        container=container,
        family_name=family,
        subfamily_name=subfamily,
        postscript_name=postscript,
        units_per_em=units_per_em,
        glyph_count=glyph_count,
        embedding_permission=permission,
        no_subsetting=bool(fs_type & 0x0100),
    )
__all__ = [
    "AssetDependencyError",
    "AssetValidationError",
    "FontMetadata",
    "MAX_FONT_BYTES",
    "MAX_TITLE_PDF_BYTES",
    "TitlePdfMetadata",
    "validate_font",
    "validate_title_pdf",
]
