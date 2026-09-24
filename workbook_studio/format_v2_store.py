"""Immutable storage boundary for Book Format V2 definitions and uploads.

The Guided V1 store intentionally remains untouched.  V2 uploaded fonts and
title-page PDFs pass through the strict binary validators before any bytes are
published.  Their payloads are stored once by SHA-256 while small, immutable
version records retain the purpose-specific metadata required by the V2 schema.

Callers should give this class a dedicated directory, normally
``<data-root>/.studio-library/v2``.  No API accepts an input path or URL.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Mapping

from .format_v2_assets import (
    MAX_FONT_BYTES,
    MAX_TITLE_PDF_BYTES,
    FontMetadata,
    TitlePdfMetadata,
    validate_font,
    validate_title_pdf,
)
from .format_v2_schema import ValidatedFormatV2, validate_format_v2
from .models import StudioError
from .picture_assets import PictureMetadata, normalize_picture, picture_license
from .storage import atomic_write_json
from .store_cache import FileCache, file_identity, is_leftover_temp, tree_fingerprint


KINDS = frozenset({"asset", "font", "format"})
MAX_DEFINITION_BYTES = 1024 * 1024
_SLUG = re.compile(r"[a-z][a-z0-9-]{0,63}\Z", re.ASCII)
_SHA256 = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_VERSION_FILE = re.compile(r"v([0-9]{8})\.json\Z", re.ASCII)
_LOCK_TIMEOUT_SECONDS = 10.0
_RESERVED_NAMES = {
    "con", "prn", "aux", "nul",
    *(f"com{number}" for number in range(1, 10)),
    *(f"lpt{number}" for number in range(1, 10)),
}


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> Any:
    raise ValueError(f"non-finite JSON number: {value}")


def _error(code: str, message: str, detail: str | None = None) -> StudioError:
    return StudioError(code, message, details=(detail,) if detail else ())


def _identity(kind: str, definition_id: str, version: int | None = None) -> None:
    if kind not in KINDS:
        raise _error("invalid_format_store_kind", "Choose an asset, font, or Book Format.")
    if (not isinstance(definition_id, str) or not _SLUG.fullmatch(definition_id)
            or definition_id in _RESERVED_NAMES):
        raise _error(
            "invalid_format_store_id",
            "Use a short lowercase name with letters, numbers, or hyphens.",
        )
    if version is not None and (type(version) is not int or not 1 <= version <= 99_999_999):
        raise _error("invalid_format_store_version", "Choose a valid definition version.")


def _label(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 160:
        raise _error("invalid_format_store_definition", "Give this item a short label.")
    return value.strip()


def _decode_accepted_upload(value: bytes | bytearray | memoryview | str, *,
                            maximum: int, expected_sha256: str) -> bytes:
    """Recover exactly the bytes already accepted by a strict validator."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
    elif isinstance(value, str):
        encoded = value.partition(",")[2] if value.startswith("data:") else value
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:  # pragma: no cover - validator owns this path
            raise _error("validated_upload_changed", "The validated upload could not be stored.", str(exc)) from None
    else:  # pragma: no cover - validator owns this path
        raise _error("validated_upload_changed", "The validated upload could not be stored.")
    digest = hashlib.sha256(raw).hexdigest()
    if len(raw) > maximum or digest != expected_sha256:
        raise _error("validated_upload_changed", "The upload changed after validation.")
    return raw


def _font_weight(metadata: FontMetadata) -> int:
    name = metadata.subfamily_name.casefold()
    if "black" in name or "heavy" in name:
        return 900
    if "extra bold" in name or "extrabold" in name or "ultra bold" in name:
        return 800
    if "bold" in name:
        return 700
    if "semi bold" in name or "semibold" in name or "demi" in name:
        return 600
    if "medium" in name:
        return 500
    if "light" in name:
        return 300
    if "thin" in name:
        return 100
    return 400


def _font_spec(metadata: FontMetadata) -> dict[str, Any]:
    return {
        "purpose": "font",
        "media_type": metadata.media_type,
        "blob": {
            "sha256": metadata.sha256,
            "size_bytes": metadata.size_bytes,
        },
        "faces": [{
            "family_name": metadata.family_name,
            "subfamily_name": metadata.subfamily_name,
            "postscript_name": metadata.postscript_name,
            "weight": _font_weight(metadata),
            "style": (
                "italic" if any(token in metadata.subfamily_name.casefold()
                                for token in ("italic", "oblique")) else "normal"
            ),
            "embedding_allowed": True,
            "embedding_permission": metadata.embedding_permission,
            "no_subsetting": metadata.no_subsetting,
            "container": metadata.container,
            "units_per_em": metadata.units_per_em,
            "glyph_count": metadata.glyph_count,
        }],
    }


def _title_pdf_spec(metadata: TitlePdfMetadata) -> dict[str, Any]:
    return {
        "purpose": "title-page-pdf",
        "media_type": metadata.media_type,
        "blob": {
            "sha256": metadata.sha256,
            "size_bytes": metadata.size_bytes,
        },
        "intrinsic": {
            "pages": metadata.page_count,
            "trim": metadata.trim_label,
            "width_points": metadata.width_points,
            "height_points": metadata.height_points,
            "crop_box_explicit": metadata.crop_box_explicit,
            "fonts": [
                {"postscript_name": name, "embedded": True}
                for name in metadata.font_names
            ],
        },
    }


def _picture_spec(metadata: PictureMetadata, rights: dict[str, str]) -> dict[str, Any]:
    """Closed immutable manifest for one normalized workbook picture."""
    return {
        "purpose": "workbook-picture",
        "media_type": metadata.media_type,
        "blob": {
            "sha256": metadata.sha256,
            "size_bytes": metadata.size_bytes,
        },
        "source_fingerprint": {
            "sha256": metadata.original_sha256,
            "size_bytes": metadata.original_size_bytes,
        },
        "intrinsic": {
            "canvas_width_pixels": metadata.canvas_width_pixels,
            "canvas_height_pixels": metadata.canvas_height_pixels,
            "source_width_pixels": metadata.source_width_pixels,
            "source_height_pixels": metadata.source_height_pixels,
            "rendered_width_pixels": metadata.rendered_width_pixels,
            "rendered_height_pixels": metadata.rendered_height_pixels,
            "content_bbox_pixels": list(metadata.content_bbox_pixels),
            "color_mode": "RGBA",
            "has_transparency": True,
        },
        "quality": {
            "ink_coverage_percent": metadata.ink_coverage_percent,
            "visible_coverage_percent": metadata.visible_coverage_percent,
            "translucent_percent": metadata.translucent_percent,
            "warnings": list(metadata.warnings),
        },
        "license": rights,
    }


def _inventory(value: Any) -> dict[tuple[str, int], Any]:
    result: dict[tuple[str, int], Any] = {}
    if value is None:
        return result
    if isinstance(value, Mapping):
        for key, metadata in value.items():
            if (isinstance(key, tuple) and len(key) == 2 and isinstance(key[0], str)
                    and type(key[1]) is int):
                result[(key[0], key[1])] = metadata
            elif isinstance(metadata, Mapping):
                candidate = metadata.get("ref", metadata)
                if (isinstance(candidate, Mapping) and isinstance(candidate.get("id"), str)
                        and type(candidate.get("version")) is int):
                    result[(candidate["id"], candidate["version"])] = metadata
        return result
    try:
        entries = list(value)
    except TypeError:
        return result
    for entry in entries:
        if (isinstance(entry, tuple) and len(entry) == 2 and isinstance(entry[0], str)
                and type(entry[1]) is int):
            result[(entry[0], entry[1])] = None
        elif isinstance(entry, Mapping):
            candidate = entry.get("ref", entry)
            if (isinstance(candidate, Mapping) and isinstance(candidate.get("id"), str)
                    and type(candidate.get("version")) is int):
                result[(candidate["id"], candidate["version"])] = entry
    return result


class FormatV2Store:
    """Store validated V2 uploads and immutable Book Format versions."""

    def __init__(self, root: Path | str):
        source = Path(root).absolute()
        if source.is_symlink():
            raise _error("format_store_path_unsafe", "The V2 library cannot be a linked folder.")
        self.root = source.resolve()
        # Hot reads (one per picture on every Library load) reuse validated
        # scans and file bytes until something on disk changes (store_cache).
        self._cache = FileCache()

    def _path(self, *parts: str) -> Path:
        path = self.root.joinpath(*parts)
        if path.resolve() != path:
            raise _error("format_store_path_unsafe", "A V2 library path has been redirected.", str(path))
        try:
            path.relative_to(self.root)
        except ValueError:
            raise _error("format_store_path_unsafe", "A V2 library path escapes its folder.") from None
        return path

    @contextmanager
    def _locked(self, *, create: bool) -> Iterator[bool]:
        if not self.root.exists():
            if not create:
                yield False
                return
            self.root.mkdir(parents=True, exist_ok=True)
        if not self.root.is_dir() or self.root.is_symlink():
            raise _error("format_store_path_unsafe", "The V2 library folder is unsafe.")
        lock_path = self._path(".store.lock")
        try:
            with lock_path.open("a+b") as stream:
                if stream.seek(0, os.SEEK_END) == 0:
                    stream.write(b"\0")
                    stream.flush()
                deadline = time.monotonic() + _LOCK_TIMEOUT_SECONDS
                while True:
                    try:
                        stream.seek(0)
                        if os.name == "nt":
                            import msvcrt
                            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                        else:
                            import fcntl
                            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise _error("format_store_busy", "The V2 library is busy. Try again shortly.") from None
                        time.sleep(0.1)
                try:
                    yield True
                finally:
                    try:
                        stream.seek(0)
                        if os.name == "nt":
                            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                        else:
                            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
                    except OSError:
                        pass
        except StudioError:
            raise
        except OSError as exc:
            raise _error("format_store_io_error", "The V2 library could not be opened.", str(exc)) from None

    def _definition_path(self, kind: str, definition_id: str, version: int) -> Path:
        _identity(kind, definition_id, version)
        return self._path("definitions", kind, definition_id, f"v{version:08d}.json")

    def _activation_path(self, definition_id: str, version: int) -> Path:
        _identity("format", definition_id, version)
        return self._path("activations", "format", definition_id,
                          f"v{version:08d}.json")

    def _picture_state_path(self, definition_id: str, version: int) -> Path:
        _identity("asset", definition_id, version)
        return self._path("availability", "picture", definition_id,
                          f"v{version:08d}.json")

    def _tombstone_path(self, kind: str, definition_id: str, version: int) -> Path:
        _identity(kind, definition_id, version)
        return self._path("tombstones", kind, definition_id,
                          f"v{version:08d}.json")

    def _blob_path(self, sha256: str) -> Path:
        if not isinstance(sha256, str) or not _SHA256.fullmatch(sha256):
            raise _error("format_store_corrupt", "A stored upload fingerprint is invalid.")
        return self._path("blobs", sha256[:2], sha256)

    def _publish_blob(self, raw: bytes, sha256: str) -> Path:
        path = self._blob_path(sha256)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if path.is_symlink() or not path.is_file():
                raise _error("format_store_corrupt", "A stored upload is unsafe.", str(path))
            if path.stat().st_size != len(raw):
                raise _error("format_store_corrupt", "A stored upload does not match its fingerprint.", str(path))
            existing = path.read_bytes()
            if hashlib.sha256(existing).hexdigest() != sha256 or existing != raw:
                raise _error("format_store_corrupt", "A stored upload does not match its fingerprint.", str(path))
            return path
        descriptor, temporary_name = tempfile.mkstemp(
            dir=path.parent, prefix=f".{sha256}.", suffix=".tmp")
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                pass
            if temporary.exists():
                temporary.unlink()
            stored = path.read_bytes()
            if hashlib.sha256(stored).hexdigest() != sha256 or stored != raw:
                raise _error("format_store_corrupt", "A stored upload does not match its fingerprint.", str(path))
            return path
        finally:
            if temporary.exists():
                temporary.unlink()

    def _read_record(self, path: Path) -> tuple[dict[str, Any], bytes]:
        cached = self._cache.read(path)
        if cached is not None:
            return self._parse_record(path, cached[1]), cached[1]
        identity = file_identity(path)
        if not path.is_file() or path.is_symlink():
            raise _error("format_store_corrupt", "A V2 definition is missing or redirected.", str(path))
        try:
            if path.stat().st_size > MAX_DEFINITION_BYTES:
                raise ValueError("definition exceeds the size limit")
            raw = path.read_bytes()
        except (OSError, ValueError) as exc:
            raise _error("format_store_corrupt", "A V2 definition is damaged.", f"{path}: {exc}") from None
        data = self._parse_record(path, raw)
        if identity is not None and identity == file_identity(path):
            self._cache.remember(path, identity, raw)
        return data, raw

    @staticmethod
    def _parse_record(path: Path, raw: bytes) -> dict[str, Any]:
        try:
            data = json.loads(
                raw.decode("utf-8"),
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_constant,
            )
        except (UnicodeError, ValueError) as exc:
            raise _error("format_store_corrupt", "A V2 definition is damaged.", f"{path}: {exc}") from None
        if (not isinstance(data, dict) or set(data) != {
                "schema", "kind", "id", "version", "label", "spec"}
                or data.get("schema") != 1 or data.get("kind") not in KINDS
                or not isinstance(data.get("spec"), dict)):
            raise _error("format_store_corrupt", "A V2 definition is damaged.", str(path))
        _identity(data["kind"], data.get("id"), data.get("version"))
        if (not isinstance(data.get("label"), str) or not data["label"].strip()
                or len(data["label"]) > 160):
            raise _error("format_store_corrupt", "A V2 definition is damaged.", str(path))
        return data

    def _scan(self, kind: str | None = None) -> dict[tuple[str, str, int], Path]:
        if kind is not None and kind not in KINDS:
            raise _error("invalid_format_store_kind", "Choose an asset, font, or Book Format.")
        base = self._path("definitions")
        if not base.exists():
            return {}
        if not base.is_dir() or base.is_symlink():
            raise _error("format_store_corrupt", "The V2 definitions folder is unsafe.")
        result: dict[tuple[str, str, int], Path] = {}
        for kind_dir in base.iterdir():
            if (kind_dir.name not in KINDS or not kind_dir.is_dir()
                    or kind_dir.is_symlink()):
                raise _error("format_store_corrupt", "The V2 definitions folder is damaged.", str(kind_dir))
            for id_dir in kind_dir.iterdir():
                if (not _SLUG.fullmatch(id_dir.name) or id_dir.name in _RESERVED_NAMES
                        or not id_dir.is_dir() or id_dir.is_symlink()):
                    raise _error("format_store_corrupt", "The V2 definitions folder is damaged.", str(id_dir))
                for path in id_dir.iterdir():
                    if is_leftover_temp(path.name):
                        continue
                    match = _VERSION_FILE.fullmatch(path.name)
                    if not match or not path.is_file() or path.is_symlink():
                        raise _error("format_store_corrupt", "A V2 definition file is damaged.", str(path))
                    key = (kind_dir.name, id_dir.name, int(match.group(1)))
                    data, _ = self._read_record(path)
                    if (data["kind"], data["id"], data["version"]) != key:
                        raise _error("format_store_corrupt", "A V2 definition identity is damaged.", str(path))
                    if kind is None or kind == kind_dir.name:
                        result[key] = path
        return result

    def _tombstones(self, kind: str, definition_id: str) -> dict[int, str]:
        """Read permanent version reservations left by approved removals."""
        _identity(kind, definition_id)
        folder = self._path("tombstones", kind, definition_id)
        if not folder.exists():
            return {}
        if not folder.is_dir() or folder.is_symlink():
            raise _error("format_store_corrupt", "The V2 tombstone folder is unsafe.")
        result: dict[int, str] = {}
        for path in folder.iterdir():
            if is_leftover_temp(path.name):
                continue
            match = _VERSION_FILE.fullmatch(path.name)
            if not match or not path.is_file() or path.is_symlink():
                raise _error("format_store_corrupt", "A V2 tombstone is damaged.", str(path))
            try:
                value = json.loads(
                    path.read_text(encoding="utf-8"),
                    object_pairs_hook=_reject_duplicate_keys,
                    parse_constant=_reject_constant,
                )
            except (OSError, UnicodeError, ValueError) as exc:
                raise _error("format_store_corrupt", "A V2 tombstone is damaged.",
                             str(exc)) from None
            version = int(match.group(1))
            if (not isinstance(value, dict)
                    or set(value) != {"schema", "kind", "id", "version", "definition_sha256"}
                    or value.get("schema") != 1 or value.get("kind") != kind
                    or value.get("id") != definition_id or value.get("version") != version
                    or not isinstance(value.get("definition_sha256"), str)
                    or not _SHA256.fullmatch(value["definition_sha256"])):
                raise _error("format_store_corrupt", "A V2 tombstone is damaged.", str(path))
            result[version] = value["definition_sha256"]
        return result

    def _tombstone_versions(self, kind: str, definition_id: str) -> set[int]:
        return set(self._tombstones(kind, definition_id))

    def _checked_definitions(
            self, kind: str | None = None,
    ) -> dict[tuple[str, str, int], Path]:
        """Exclude definitions hidden by durable deletion markers.

        A tombstone is committed before unlinking its definition.  The brief
        overlap is therefore an interrupted deletion, never an installed
        definition.  Normal reads hide it while the explicit retry path uses
        the raw scan to finish cleanup. A mismatched marker still means the
        store is corrupt rather than authorizing deletion of changed bytes.
        """
        fingerprint = tree_fingerprint(self.root, ("definitions", "tombstones"), 2)
        cached = self._cache.result(("checked", kind), fingerprint)
        if cached is not None:
            return dict(cached)
        result = self._checked_definitions_uncached(kind)
        self._cache.store_result(("checked", kind), fingerprint, dict(result))
        return result

    def _checked_definitions_uncached(
            self, kind: str | None = None,
    ) -> dict[tuple[str, str, int], Path]:
        definitions = self._scan(kind)
        tombstone_cache: dict[tuple[str, str], dict[int, str]] = {}
        hidden: set[tuple[str, str, int]] = set()
        for key, path in definitions.items():
            identity = key[:2]
            tombstones = tombstone_cache.get(identity)
            if tombstones is None:
                tombstones = self._tombstones(identity[0], identity[1])
                tombstone_cache[identity] = tombstones
            expected_sha256 = tombstones.get(key[2])
            if expected_sha256 is None:
                continue
            hidden.add(key)
            _, raw = self._read_record(path)
            if hashlib.sha256(raw).hexdigest() != expected_sha256:
                raise _error(
                    "format_store_corrupt",
                    "A V2 deletion marker does not match its definition.",
                    str(path),
                )
        return {key: path for key, path in definitions.items() if key not in hidden}

    def _record(self, path: Path) -> dict[str, Any]:
        data, raw = self._read_record(path)
        record = {**data, "sha256": hashlib.sha256(raw).hexdigest()}
        if data["kind"] == "format":
            canonical = json.dumps(
                data["spec"], ensure_ascii=False, allow_nan=False,
                sort_keys=True, separators=(",", ":"),
            )
            record["format_fingerprint"] = hashlib.sha256(
                canonical.encode("utf-8")).hexdigest()
        return record

    def _publish_definition(self, kind: str, definition_id: str, label: str,
                            spec: dict[str, Any]) -> dict[str, Any]:
        _identity(kind, definition_id)
        clean_label = _label(label)
        try:
            clean_spec = json.loads(json.dumps(spec, ensure_ascii=False, allow_nan=False))
        except (TypeError, ValueError, RecursionError) as exc:
            raise _error("invalid_format_store_definition", "The definition is not safe JSON.", str(exc)) from None
        with self._locked(create=True):
            existing = self._checked_definitions()
            versions = [key[2] for key in existing if key[:2] == (kind, definition_id)]
            versions.extend(self._tombstone_versions(kind, definition_id))
            version = max(versions, default=0) + 1
            if version > 99_999_999:
                raise _error("invalid_format_store_version", "This definition has too many versions.")
            value = {
                "schema": 1,
                "kind": kind,
                "id": definition_id,
                "version": version,
                "label": clean_label,
                "spec": clean_spec,
            }
            encoded = (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
            if len(encoded) > MAX_DEFINITION_BYTES:
                raise _error("invalid_format_store_definition", "The definition is too large.")
            path = self._definition_path(kind, definition_id, version)
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                atomic_write_json(path, value, replace=False)
            except FileExistsError:
                raise _error("format_store_busy", "A definition version was published at the same time.") from None
            return self._record(path)

    def import_title_pdf(self, definition_id: str, label: str, trim: str,
                         payload: bytes | bytearray | memoryview | str) -> dict[str, Any]:
        """Strictly validate and immutably publish a one-page title PDF."""
        _identity("asset", definition_id)
        _label(label)
        metadata = validate_title_pdf(payload, trim)
        raw = _decode_accepted_upload(
            payload, maximum=MAX_TITLE_PDF_BYTES, expected_sha256=metadata.sha256)
        with self._locked(create=True):
            self._publish_blob(raw, metadata.sha256)
        return self._publish_definition("asset", definition_id, label, _title_pdf_spec(metadata))

    def import_font(self, definition_id: str, label: str,
                    payload: bytes | bytearray | memoryview | str) -> dict[str, Any]:
        """Strictly validate and immutably publish one static font face."""
        _identity("font", definition_id)
        _label(label)
        metadata = validate_font(payload)
        raw = _decode_accepted_upload(
            payload, maximum=MAX_FONT_BYTES, expected_sha256=metadata.sha256)
        with self._locked(create=True):
            self._publish_blob(raw, metadata.sha256)
        return self._publish_definition("font", definition_id, label, _font_spec(metadata))

    def import_picture(self, definition_id: str, label: str,
                       payload: bytes | bytearray | memoryview | str, *,
                       license: str, attribution: str = "",
                       source: str = "") -> dict[str, Any]:
        """Normalize and immutably publish one transparent PNG picture.

        Only the metadata-free normalized derivative is stored.  The source
        digest remains in the immutable record for audit/deduplication without
        retaining arbitrary uploader metadata.
        """
        _identity("asset", definition_id)
        _label(label)
        rights = picture_license(license, attribution, source)
        normalized = normalize_picture(payload)
        with self._locked(create=True):
            self._publish_blob(normalized.png, normalized.metadata.sha256)
        return self._publish_definition(
            "asset", definition_id, label,
            _picture_spec(normalized.metadata, rights),
        )

    def list(self, kind: str | None = None) -> list[dict[str, Any]]:
        with self._locked(create=False) as exists:
            if not exists:
                return []
            found = self._checked_definitions(kind)
            return [self._record(found[key]) for key in sorted(found)]

    def get(self, kind: str, definition_id: str, version: int) -> dict[str, Any]:
        _identity(kind, definition_id, version)
        with self._locked(create=False) as exists:
            if not exists:
                raise _error("format_store_missing", "That V2 definition is not installed.")
            found = self._checked_definitions(kind)
            path = found.get((kind, definition_id, version))
            if path is None:
                raise _error("format_store_missing", "That V2 definition is not installed.")
            return self._record(path)

    def next_version(self, kind: str, definition_id: str) -> int:
        """Return the version that the next immutable publish will receive."""
        _identity(kind, definition_id)
        with self._locked(create=False) as exists:
            if not exists:
                return 1
            versions = [
                key[2] for key in self._checked_definitions(kind)
                if key[:2] == (kind, definition_id)
            ]
            versions.extend(self._tombstone_versions(kind, definition_id))
            return max(versions, default=0) + 1

    def delete_format(self, definition_id: str, version: int, *,
                      approved: bool = False) -> bool:
        """Remove an unused format while permanently reserving its version.

        Uploaded blobs and dependency versions are deliberately retained.
        The manager must prove no project uses this exact format before it
        passes ``approved=True``.
        """
        _identity("format", definition_id, version)
        if approved is not True:
            raise _error("format_delete_not_approved",
                         "Check books using this version before removing it.")
        with self._locked(create=False) as exists:
            if not exists:
                raise _error("format_store_missing", "That Book Format is not installed.")
            key = ("format", definition_id, version)
            found = self._scan("format")
            path = found.get(key)
            tombstone = self._tombstone_path("format", definition_id, version)
            reservations = self._tombstones("format", definition_id)
            reserved = version in reservations
            if path is None:
                if reserved:
                    return False
                raise _error("format_store_missing", "That Book Format is not installed.")
            record = self._record(path)
            if reserved and reservations[version] != record["sha256"]:
                raise _error(
                    "format_store_corrupt",
                    "A V2 deletion marker does not match its definition.",
                    str(path),
                )
            if not reserved:
                value = {
                    "schema": 1, "kind": "format", "id": definition_id,
                    "version": version, "definition_sha256": record["sha256"],
                }
                atomic_write_json(tombstone, value, replace=False)
            activation = self._activation_path(definition_id, version)
            try:
                if activation.exists():
                    if not activation.is_file() or activation.is_symlink():
                        raise _error("format_store_corrupt", "A Book Format activation is unsafe.")
                    activation.unlink()
                path.unlink()
            except StudioError:
                raise
            except OSError as exc:
                raise _error("format_store_io_error",
                             "The Book Format could not be removed safely.", str(exc)) from None
            return True

    def deletion_interrupted(self, definition_id: str, version: int) -> bool:
        """Return true only for this exact resumable definition/tombstone pair."""
        _identity("format", definition_id, version)
        with self._locked(create=False) as exists:
            if not exists:
                return False
            key = ("format", definition_id, version)
            definitions = self._scan("format")
            path = definitions.get(key)
            expected_sha256 = self._tombstones(
                "format", definition_id,
            ).get(version)
            if path is None or expected_sha256 is None:
                return False
            _, raw = self._read_record(path)
            if hashlib.sha256(raw).hexdigest() != expected_sha256:
                raise _error(
                    "format_store_corrupt",
                    "A V2 deletion marker does not match its definition.",
                    str(path),
                )
            return True

    def inventory(self, kind: str) -> dict[tuple[str, int], dict[str, Any]]:
        """Return exact-version metadata in the shape accepted by V2 validation."""
        return {
            (record["id"], record["version"]): record
            for record in self.list(kind)
        }

    def _blob_record(self, kind: str, definition_id: str, version: int) -> dict[str, Any]:
        if kind not in {"asset", "font"}:
            raise _error("invalid_format_store_kind", "Only uploaded assets and fonts contain blobs.")
        record = self.get(kind, definition_id, version)
        blob = record["spec"].get("blob")
        if (not isinstance(blob, dict) or set(blob) != {"sha256", "size_bytes"}
                or not isinstance(blob.get("sha256"), str)
                or not _SHA256.fullmatch(blob["sha256"])
                or type(blob.get("size_bytes")) is not int or blob["size_bytes"] < 1):
            raise _error("format_store_corrupt", "The upload record is damaged.")
        return blob

    def blob_path(self, kind: str, definition_id: str, version: int) -> Path:
        """Return a verified, content-addressed file path for a renderer adapter."""
        blob = self._blob_record(kind, definition_id, version)
        path = self._blob_path(blob["sha256"])
        if not path.is_file() or path.is_symlink():
            raise _error("format_store_corrupt", "The stored upload is missing or redirected.")
        if path.stat().st_size != blob["size_bytes"]:
            raise _error("format_store_corrupt", "The stored upload does not match its record.")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != blob["sha256"]:
            raise _error("format_store_corrupt", "The stored upload does not match its record.")
        return path

    def read_blob(self, kind: str, definition_id: str, version: int) -> bytes:
        return self.blob_path(kind, definition_id, version).read_bytes()

    def picture_enabled(self, definition_id: str, version: int) -> bool:
        """Return future-design visibility for an immutable picture version.

        Versions created before availability receipts existed remain enabled
        by default. The definition and content-addressed blob stay untouched.
        """
        return self._picture_state(self.get("asset", definition_id, version))

    def picture_states(self) -> dict[tuple[str, int], bool]:
        """Every workbook picture's visibility, read in one pass."""
        return {
            (record["id"], record["version"]): self._picture_state(record)
            for record in self.list("asset")
            if record.get("spec", {}).get("purpose") == "workbook-picture"
        }

    def _picture_state(self, record: dict[str, Any]) -> bool:
        definition_id, version = record["id"], record["version"]
        if record.get("spec", {}).get("purpose") != "workbook-picture":
            raise _error("picture_not_found", "That workbook picture is not installed.")
        path = self._picture_state_path(definition_id, version)
        if not path.exists():
            return True
        if not path.is_file() or path.is_symlink():
            raise _error("format_store_corrupt", "A picture availability record is unsafe.")
        try:
            value = json.loads(
                path.read_text(encoding="utf-8"),
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_constant,
            )
        except (OSError, UnicodeError, ValueError) as exc:
            raise _error("format_store_corrupt", "A picture availability record is damaged.", str(exc)) from None
        if (not isinstance(value, dict) or set(value) != {
                "schema", "kind", "id", "version", "enabled", "definition_sha256"}
                or value.get("schema") != 1 or value.get("kind") != "workbook-picture"
                or value.get("id") != definition_id or value.get("version") != version
                or type(value.get("enabled")) is not bool
                or value.get("definition_sha256") != record.get("sha256")):
            raise _error("format_store_corrupt", "A picture availability record is damaged.")
        return value["enabled"]

    def set_picture_enabled(self, definition_id: str, version: int,
                            enabled: bool) -> dict[str, Any]:
        """Hide or reveal a picture to new designs without changing it."""
        if type(enabled) is not bool:
            raise _error("invalid_picture_state", "Choose enabled or disabled.")
        record = self.get("asset", definition_id, version)
        if record.get("spec", {}).get("purpose") != "workbook-picture":
            raise _error("picture_not_found", "That workbook picture is not installed.")
        value = {
            "schema": 1, "kind": "workbook-picture", "id": definition_id,
            "version": version, "enabled": enabled,
            "definition_sha256": record["sha256"],
        }
        with self._locked(create=False) as exists:
            if not exists:
                raise _error("format_store_missing", "That workbook picture is not installed.")
            atomic_write_json(self._picture_state_path(definition_id, version), value)
        return {**record, "enabled": enabled, "active": enabled}

    def picture_deletion_interrupted(self, definition_id: str, version: int) -> bool:
        """Return true only for an exact resumable picture deletion."""
        _identity("asset", definition_id, version)
        with self._locked(create=False) as exists:
            if not exists:
                return False
            path = self._scan("asset").get(("asset", definition_id, version))
            expected = self._tombstones("asset", definition_id).get(version)
            if path is None or expected is None:
                return False
            record = self._record(path)
            if (record.get("spec", {}).get("purpose") != "workbook-picture"
                    or record["sha256"] != expected):
                raise _error("format_store_corrupt", "A picture deletion marker is damaged.")
            return True

    def delete_picture(self, definition_id: str, version: int, *,
                       approved: bool = False) -> bool:
        """Remove an unused picture definition while retaining its blob/version."""
        _identity("asset", definition_id, version)
        if approved is not True:
            raise _error("picture_delete_not_approved",
                         "Check blocks, formats, and books before removing this picture.")
        with self._locked(create=False) as exists:
            if not exists:
                raise _error("format_store_missing", "That workbook picture is not installed.")
            key = ("asset", definition_id, version)
            path = self._scan("asset").get(key)
            reservations = self._tombstones("asset", definition_id)
            reserved = version in reservations
            if path is None:
                if reserved:
                    return False
                raise _error("format_store_missing", "That workbook picture is not installed.")
            record = self._record(path)
            if record.get("spec", {}).get("purpose") != "workbook-picture":
                raise _error("picture_not_found", "That asset is not a workbook picture.")
            if reserved and reservations[version] != record["sha256"]:
                raise _error("format_store_corrupt", "A picture deletion marker is damaged.")
            if not reserved:
                atomic_write_json(self._tombstone_path("asset", definition_id, version), {
                    "schema": 1, "kind": "asset", "id": definition_id,
                    "version": version, "definition_sha256": record["sha256"],
                }, replace=False)
            state = self._picture_state_path(definition_id, version)
            try:
                if state.exists():
                    if not state.is_file() or state.is_symlink():
                        raise _error("format_store_corrupt", "A picture availability record is unsafe.")
                    state.unlink()
                path.unlink()
            except StudioError:
                raise
            except OSError as exc:
                raise _error("format_store_io_error", "The picture could not be removed safely.", str(exc)) from None
            return True

    def activation(self, definition_id: str, version: int) -> dict[str, Any] | None:
        """Return the separate proof/availability receipt for one format.

        Format definitions remain immutable.  Enabling or disabling a format
        only replaces this small receipt, and callers still have to compare
        its implementation fingerprint with the current proof implementation.
        """
        _identity("format", definition_id, version)
        with self._locked(create=False) as exists:
            if not exists:
                return None
            definitions = self._checked_definitions("format")
            record_path = definitions.get(("format", definition_id, version))
            if record_path is None:
                raise _error("format_store_missing", "That Book Format is not installed.")
            path = self._activation_path(definition_id, version)
            if not path.exists():
                return None
            if not path.is_file() or path.is_symlink():
                raise _error("format_store_corrupt", "A Book Format activation is unsafe.")
            try:
                if path.stat().st_size > MAX_DEFINITION_BYTES:
                    raise ValueError("activation exceeds the size limit")
                value = json.loads(
                    path.read_text(encoding="utf-8"),
                    object_pairs_hook=_reject_duplicate_keys,
                    parse_constant=_reject_constant,
                )
            except (OSError, UnicodeError, ValueError) as exc:
                raise _error("format_store_corrupt", "A Book Format activation is damaged.",
                             str(exc)) from None
            required = {
                "schema", "id", "version", "enabled", "definition_sha256",
                "format_fingerprint", "implementation_sha256", "report",
            }
            if (not isinstance(value, dict) or set(value) != required
                    or value.get("schema") != 1 or value.get("id") != definition_id
                    or value.get("version") != version
                    or type(value.get("enabled")) is not bool
                    or any(not isinstance(value.get(field), str)
                           or not _SHA256.fullmatch(value[field])
                           for field in ("definition_sha256", "format_fingerprint",
                                         "implementation_sha256"))
                    or not isinstance(value.get("report"), dict)):
                raise _error("format_store_corrupt", "A Book Format activation is damaged.")
            return value

    def write_activation(self, definition_id: str, version: int, *,
                         definition_sha256: str, format_fingerprint: str,
                         implementation_sha256: str,
                         report: Mapping[str, Any]) -> dict[str, Any]:
        """Atomically activate a format after its complete private PDF proof."""
        _identity("format", definition_id, version)
        if (not isinstance(definition_sha256, str)
                or not _SHA256.fullmatch(definition_sha256)
                or not isinstance(format_fingerprint, str)
                or not _SHA256.fullmatch(format_fingerprint)
                or not isinstance(implementation_sha256, str)
                or not _SHA256.fullmatch(implementation_sha256)
                or not isinstance(report, Mapping)):
            raise _error("invalid_format_activation",
                         "The Book Format proof receipt is incomplete.")
        try:
            clean_report = json.loads(json.dumps(
                report, ensure_ascii=False, allow_nan=False,
            ))
        except (TypeError, ValueError, RecursionError) as exc:
            raise _error("invalid_format_activation",
                         "The Book Format proof report is invalid.", str(exc)) from None
        with self._locked(create=False) as exists:
            if not exists:
                raise _error("format_store_missing", "That Book Format is not installed.")
            definitions = self._checked_definitions("format")
            path = definitions.get(("format", definition_id, version))
            if path is None:
                raise _error("format_store_missing", "That Book Format is not installed.")
            record = self._record(path)
            if (record["sha256"] != definition_sha256
                    or record["format_fingerprint"] != format_fingerprint):
                raise _error("invalid_format_activation",
                             "The Book Format changed after its private proof.")
            value = {
                "schema": 1,
                "id": definition_id,
                "version": version,
                "enabled": True,
                "definition_sha256": definition_sha256,
                "format_fingerprint": format_fingerprint,
                "implementation_sha256": implementation_sha256,
                "report": clean_report,
            }
            target = self._activation_path(definition_id, version)
            atomic_write_json(target, value)
            return value

    def set_enabled(self, definition_id: str, version: int,
                    enabled: bool) -> dict[str, Any]:
        """Change new-book visibility without changing the immutable format."""
        if type(enabled) is not bool:
            raise _error("invalid_format_activation", "Choose enabled or disabled.")
        current = self.activation(definition_id, version)
        if current is None:
            raise _error(
                "format_needs_proof",
                "This Book Format needs a complete private print test before it can be enabled.",
            )
        if enabled == current["enabled"]:
            return current
        value = {**current, "enabled": enabled}
        with self._locked(create=False) as exists:
            if not exists:
                raise _error("format_store_missing", "That Book Format is not installed.")
            target = self._activation_path(definition_id, version)
            if not target.is_file() or target.is_symlink():
                raise _error("format_store_corrupt", "A Book Format activation is missing.")
            atomic_write_json(target, value)
        return value

    def validate_format(self, payload: str | Mapping[str, Any], *,
                        available_icons: Any = (), available_blocks: Any = (),
                        available_pictures: Any = (),
                        additional_fonts: Any = (), additional_assets: Any = ()) -> ValidatedFormatV2:
        """Validate a draft against installed uploads plus external exact inventories."""
        fonts = _inventory(additional_fonts)
        assets = _inventory(additional_assets)
        pictures = _inventory(available_pictures)
        fonts.update(self.inventory("font"))
        installed_assets = self.inventory("asset")
        assets.update(installed_assets)
        pictures.update({
            key: record for key, record in installed_assets.items()
            if record.get("spec", {}).get("purpose") == "workbook-picture"
        })
        return validate_format_v2(
            payload,
            available_icons=available_icons,
            available_pictures=pictures,
            available_blocks=available_blocks,
            available_fonts=fonts,
            available_assets=assets,
        )

    def publish_format(self, definition_id: str, label: str,
                       payload: str | Mapping[str, Any], *,
                       available_icons: Any = (), available_blocks: Any = (),
                       available_pictures: Any = (),
                       additional_fonts: Any = (), additional_assets: Any = ()) -> dict[str, Any]:
        """Validate, canonicalize, and publish one immutable Book Format version."""
        _identity("format", definition_id)
        _label(label)
        validated = self.validate_format(
            payload,
            available_icons=available_icons,
            available_blocks=available_blocks,
            available_pictures=available_pictures,
            additional_fonts=additional_fonts,
            additional_assets=additional_assets,
        )
        record = self._publish_definition(
            "format", definition_id, label, validated.manifest())
        # _record derives this value from the persisted canonical manifest.
        # Keeping it outside spec preserves the closed V2 schema unchanged.
        if record["format_fingerprint"] != validated.fingerprint:  # pragma: no cover - invariant
            raise _error("format_store_corrupt", "The stored Book Format fingerprint changed.")
        return record


__all__ = ["FormatV2Store", "KINDS", "MAX_DEFINITION_BYTES"]
