"""Strict, deterministic normalization for printable workbook pictures.

Pictures are deliberately separate from the small, SVG-only icon system.  An
accepted upload is decoded as a real PNG and re-encoded as a metadata-free
RGBA PNG on a transparent 1024px square canvas.  Empty transparent space
around the drawing is trimmed first and the drawing is scaled, keeping its
shape, to fill the canvas less a thin margin, so it fills the square picture
box a block prints it in.  The original upload is never used by a renderer.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import math
import warnings
from dataclasses import dataclass

from PIL import Image, UnidentifiedImageError


MIB = 1024 * 1024
PICTURE_CANVAS_PIXELS = 1024
MAX_PICTURE_BYTES = 16 * MIB
MAX_PICTURE_DIMENSION = 8192
MAX_PICTURE_PIXELS = 25_000_000
MIN_PICTURE_DIMENSION = 256
# Transparent space kept around a trimmed drawing, so thick outlines are never
# cut and the drawing does not touch its picture box.
PICTURE_MARGIN_PIXELS = 16
# A drawing smaller than this (its longest side, in source pixels) is enlarged
# more than 2x to fill the canvas and may print soft.
LOW_RESOLUTION_PIXELS = 512
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_MIME_TYPES = frozenset({"image/png", "application/octet-stream"})
PICTURE_LICENSES = frozenset({
    "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "CC0-1.0",
    "CC-BY-3.0", "CC-BY-4.0", "CC-BY-SA-3.0", "CC-BY-SA-4.0",
    "ISC", "MIT", "OFL-1.1", "Unlicense", "LicenseRef-UserOwned",
})


class PictureValidationError(ValueError):
    """The upload is not a safe, useful transparent workbook picture."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class PictureMetadata:
    """Content-derived facts for one normalized PNG."""

    sha256: str
    original_sha256: str
    size_bytes: int
    original_size_bytes: int
    media_type: str
    source_width_pixels: int
    source_height_pixels: int
    rendered_width_pixels: int
    rendered_height_pixels: int
    canvas_width_pixels: int
    canvas_height_pixels: int
    content_bbox_pixels: tuple[int, int, int, int]
    ink_coverage_percent: float
    visible_coverage_percent: float
    translucent_percent: float
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class NormalizedPicture:
    png: bytes
    metadata: PictureMetadata


def _invalid(code: str, message: str) -> PictureValidationError:
    return PictureValidationError(code, message)


def _decode_png(value: bytes | bytearray | memoryview | str) -> bytes:
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
    elif isinstance(value, str):
        encoded = value
        if encoded.startswith("data:"):
            header, comma, encoded = encoded.partition(",")
            if not comma or not header.lower().endswith(";base64"):
                raise _invalid("invalid_base64", "Picture data must use a base64 data URL.")
            media_type = header[5:-7].split(";", 1)[0].lower()
            if media_type not in _PNG_MIME_TYPES:
                raise _invalid("wrong_media_type", "Upload a PNG picture.")
        if not encoded or any(character.isspace() for character in encoded):
            raise _invalid("invalid_base64", "Picture base64 must be non-empty and contain no whitespace.")
        if len(encoded) > 4 * math.ceil(MAX_PICTURE_BYTES / 3):
            raise _invalid("too_large", "A picture must be no larger than 16 MiB.")
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise _invalid("invalid_base64", "The picture is not valid base64.") from exc
    else:
        raise TypeError(f"Picture must be bytes or a base64 string, not {type(value).__name__}.")
    if not raw:
        raise _invalid("empty", "The picture is empty.")
    if len(raw) > MAX_PICTURE_BYTES:
        raise _invalid("too_large", "A picture must be no larger than 16 MiB.")
    if not raw.startswith(_PNG_SIGNATURE):
        raise _invalid("not_png", "The uploaded picture is not a PNG file.")
    return raw


def _open_png(raw: bytes) -> Image.Image:
    """Fully decode a single-frame PNG while treating bomb warnings as errors."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            probe = Image.open(io.BytesIO(raw))
            if probe.format != "PNG":
                raise _invalid("not_png", "The uploaded picture is not a PNG file.")
            width, height = probe.size
            frames = int(getattr(probe, "n_frames", 1))
            if frames != 1 or bool(getattr(probe, "is_animated", False)):
                raise _invalid("animated_png", "Animated PNG pictures are not supported.")
            if (width < MIN_PICTURE_DIMENSION or height < MIN_PICTURE_DIMENSION):
                raise _invalid(
                    "too_small",
                    "The PNG must be at least 256 by 256 pixels for reliable printing.",
                )
            if (width > MAX_PICTURE_DIMENSION or height > MAX_PICTURE_DIMENSION
                    or width * height > MAX_PICTURE_PIXELS):
                raise _invalid("pixel_limit", "The PNG dimensions are too large to process safely.")
            probe.verify()
            decoded = Image.open(io.BytesIO(raw))
            decoded.load()
    except PictureValidationError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise _invalid("pixel_limit", "The PNG dimensions are too large to process safely.") from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise _invalid("invalid_png", "The PNG is damaged or cannot be decoded safely.") from exc
    if decoded.size != (width, height) or decoded.format != "PNG":
        decoded.close()
        raise _invalid("invalid_png", "The PNG changed while it was being decoded.")
    return decoded


def _picture_metrics(image: Image.Image) -> tuple[tuple[int, int, int, int], float, float, float]:
    alpha = image.getchannel("A")
    bbox = alpha.point(lambda value: 255 if value >= 8 else 0).getbbox()
    if bbox is None:
        raise _invalid("invisible", "The PNG is fully transparent.")
    left, top, right, bottom = bbox
    if right - left < 16 or bottom - top < 16:
        raise _invalid("no_useful_subject", "The visible picture is too small to print reliably.")

    # Calculate quality signals on a bounded sample.  These are warnings in
    # metadata rather than subjective acceptance rules.
    sample = image.copy()
    sample.thumbnail((256, 256), Image.Resampling.BOX)
    rgba = sample.getdata()
    total = sample.width * sample.height
    visible = translucent = 0
    ink = 0.0
    contrasted = 0
    for red, green, blue, opacity in rgba:
        if opacity >= 8:
            visible += 1
            if opacity < 250:
                translucent += 1
        # Composite onto white, then estimate grayscale print ink.
        luminance = (red * 299 + green * 587 + blue * 114) / 1000.0
        printed_luminance = 255.0 - ((255.0 - luminance) * opacity / 255.0)
        darkness = max(0.0, 255.0 - printed_luminance) / 255.0
        ink += darkness
        if darkness >= 0.03:
            contrasted += 1
    if contrasted < max(16, total // 2000):
        raise _invalid(
            "no_printable_content",
            "The picture has no visible content after it is printed on white paper.",
        )
    return (
        bbox,
        round(100.0 * ink / total, 2),
        round(100.0 * visible / total, 2),
        round(100.0 * translucent / max(visible, 1), 2),
    )


def normalize_picture(value: bytes | bytearray | memoryview | str) -> NormalizedPicture:
    """Validate and normalize one transparent PNG: trimmed, centred, never distorted."""
    raw = _decode_png(value)
    source = _open_png(raw)
    try:
        # An alpha-capable mode is insufficient: require actual transparent
        # pixels so accidental opaque exports cannot masquerade as cut-outs.
        rgba = source.convert("RGBA")
    finally:
        source.close()
    alpha_minimum, alpha_maximum = rgba.getchannel("A").getextrema()
    if alpha_maximum == 0:
        rgba.close()
        raise _invalid("invisible", "The PNG is fully transparent.")
    if alpha_minimum == 255:
        rgba.close()
        raise _invalid("opaque_background", "Export the picture with a transparent background.")

    source_width, source_height = rgba.size
    # Trim the empty transparent space around the drawing.
    content = rgba.getchannel("A").point(lambda value: 255 if value >= 8 else 0).getbbox()
    if content is None:
        rgba.close()
        raise _invalid("invisible", "The PNG is fully transparent.")
    if content[2] - content[0] < 16 or content[3] - content[1] < 16:
        rgba.close()
        raise _invalid("no_useful_subject", "The visible picture is too small to print reliably.")
    if content != (0, 0, source_width, source_height):
        trimmed = rgba.crop(content)
        rgba.close()
        rgba = trimmed
    content_width, content_height = rgba.size
    room = PICTURE_CANVAS_PIXELS - 2 * PICTURE_MARGIN_PIXELS
    scale = min(room / content_width, room / content_height)
    rendered_width = max(1, round(content_width * scale))
    rendered_height = max(1, round(content_height * scale))
    if (rendered_width, rendered_height) != rgba.size:
        resized = rgba.resize((rendered_width, rendered_height), Image.Resampling.LANCZOS)
        rgba.close()
        rgba = resized
    canvas = Image.new("RGBA", (PICTURE_CANVAS_PIXELS, PICTURE_CANVAS_PIXELS), (0, 0, 0, 0))
    offset = ((PICTURE_CANVAS_PIXELS - rendered_width) // 2,
              (PICTURE_CANVAS_PIXELS - rendered_height) // 2)
    canvas.alpha_composite(rgba, dest=offset)
    rgba.close()

    bbox, ink, visible, translucent = _picture_metrics(canvas)
    warning_codes: list[str] = []
    if max(content_width, content_height) < LOW_RESOLUTION_PIXELS:
        warning_codes.append("low_resolution")
    if ink > 45.0:
        warning_codes.append("high_ink_coverage")
    if visible < 4.0:
        warning_codes.append("small_visible_subject")
    if translucent > 50.0:
        warning_codes.append("mostly_translucent")
    left, top, right, bottom = bbox
    if min(left, top, PICTURE_CANVAS_PIXELS - right,
           PICTURE_CANVAS_PIXELS - bottom) < 8:
        warning_codes.append("subject_near_edge")

    output = io.BytesIO()
    # No pnginfo, EXIF, ICC profile, comments, or uploader metadata survives.
    canvas.save(output, format="PNG", optimize=False, compress_level=9)
    canvas.close()
    normalized = output.getvalue()
    metadata = PictureMetadata(
        sha256=hashlib.sha256(normalized).hexdigest(),
        original_sha256=hashlib.sha256(raw).hexdigest(),
        size_bytes=len(normalized),
        original_size_bytes=len(raw),
        media_type="image/png",
        source_width_pixels=source_width,
        source_height_pixels=source_height,
        rendered_width_pixels=rendered_width,
        rendered_height_pixels=rendered_height,
        canvas_width_pixels=PICTURE_CANVAS_PIXELS,
        canvas_height_pixels=PICTURE_CANVAS_PIXELS,
        content_bbox_pixels=bbox,
        ink_coverage_percent=ink,
        visible_coverage_percent=visible,
        translucent_percent=translucent,
        warnings=tuple(warning_codes),
    )
    return NormalizedPicture(png=normalized, metadata=metadata)


def picture_license(license_id: str, attribution: str = "", source: str = "") -> dict[str, str]:
    """Validate user-supplied rights metadata without pretending to verify it."""
    if not isinstance(license_id, str) or license_id not in PICTURE_LICENSES:
        raise _invalid("invalid_license", "Choose a supported license or LicenseRef-UserOwned.")
    if (not isinstance(attribution, str) or len(attribution) > 500
            or not isinstance(source, str) or len(source) > 500):
        raise _invalid("invalid_license", "Attribution and source must be short text.")
    if license_id.startswith(("CC-BY-", "CC-BY-SA-")) and not attribution.strip():
        raise _invalid("attribution_required", "CC-BY pictures need attribution text.")
    return {"id": license_id, "attribution": attribution.strip(), "source": source.strip()}


__all__ = [
    "MAX_PICTURE_BYTES", "MAX_PICTURE_DIMENSION", "MAX_PICTURE_PIXELS",
    "MIN_PICTURE_DIMENSION", "NormalizedPicture", "PICTURE_CANVAS_PIXELS",
    "PICTURE_LICENSES", "PictureMetadata", "PictureValidationError",
    "normalize_picture", "picture_license",
]
