"""Small, fail-closed store for versioned Guided Library definitions.

This layer knows only identities and durable JSON.  The caller validates each
kind's domain rules, assets, dependencies, and permission to delete.  Published
definitions are never edited in place; enabled state is stored separately.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .models import StudioError
from .storage import atomic_write_json
from .store_cache import FileCache, file_identity, is_leftover_temp, tree_fingerprint


KINDS = frozenset({"icon", "block", "category"})
MAX_DOCUMENT_BYTES = 1024 * 1024
_SLUG = re.compile(r"[a-z][a-z0-9-]{0,63}\Z")
_VERSION_FILE = re.compile(r"v([0-9]{8})\.json\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_LOCK_TIMEOUT_SECONDS = 10.0
_RESERVED_NAMES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                   *(f"lpt{i}" for i in range(1, 10))}


def _error(code: str, message: str, detail: str | None = None) -> StudioError:
    return StudioError(code, message, details=(detail,) if detail else ())


def _identity(kind: str, definition_id: str, version: int | None = None) -> None:
    if kind not in KINDS:
        raise _error("invalid_library_kind", "Choose icons, blocks, or categories.")
    if (not isinstance(definition_id, str) or not _SLUG.fullmatch(definition_id)
            or definition_id in _RESERVED_NAMES):
        raise _error("invalid_library_id", "Use a short lowercase name with letters, numbers, or hyphens.")
    if version is not None and (type(version) is not int or not 1 <= version <= 99_999_999):
        raise _error("invalid_library_version", "Choose a valid definition version.")


def _version_name(version: int) -> str:
    return f"v{version:08d}.json"


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> Any:
    raise ValueError(f"non-finite JSON number: {value}")


def _check_json_value(value: Any) -> None:
    """Reject Python-only values instead of quietly coercing them to JSON."""
    pending = [(value, 0)]
    count = 0
    while pending:
        item, depth = pending.pop()
        count += 1
        if count > 100_000 or depth > 32:
            raise ValueError("definition is too complex")
        if item is None or type(item) in (str, bool, int):
            continue
        if type(item) is float:
            if math.isfinite(item):
                continue
            raise ValueError("non-finite number")
        if type(item) not in (dict, list):
            raise ValueError(f"not a JSON value: {type(item).__name__}")
        if type(item) is dict:
            if any(type(key) is not str for key in item):
                raise ValueError("JSON object field names must be strings")
            pending.extend((child, depth + 1) for child in item.values())
        else:
            pending.extend((child, depth + 1) for child in item)


class GuidedStore:
    """Manage immutable definitions and mutable availability on one local disk.

    ``delete`` deliberately requires an explicit caller approval flag.  The
    caller must first check saved-project dependencies; this generic store
    cannot know which books reference a definition.
    """

    def __init__(self, root: Path | str):
        source = Path(root).absolute()
        if source.is_symlink():
            raise _error("library_path_unsafe", "The definition library cannot be a linked folder.")
        self.root = source.resolve()
        # Reading the library is hot: the Studio Library page asks for every
        # record many times.  Files are re-read, and the validated index
        # rebuilt, only when something on disk changed (see store_cache).
        self._cache = FileCache()

    def _fingerprint(self) -> tuple | None:
        return tree_fingerprint(self.root, ("definitions", "tombstones", "state", "receipts"), 2)

    def _path(self, *parts: str) -> Path:
        path = self.root.joinpath(*parts)
        if path.resolve() != path:
            raise _error("library_path_unsafe", "A definition library path has been redirected.", str(path))
        try:
            path.relative_to(self.root)
        except ValueError:
            raise _error("library_path_unsafe", "A definition library path escapes its folder.") from None
        return path

    def _definition_path(self, kind: str, definition_id: str, version: int) -> Path:
        _identity(kind, definition_id, version)
        return self._path("definitions", kind, definition_id, _version_name(version))

    def _state_path(self, kind: str, definition_id: str, version: int) -> Path:
        _identity(kind, definition_id, version)
        return self._path("state", kind, definition_id, _version_name(version))

    def _tombstone_path(self, kind: str, definition_id: str, version: int) -> Path:
        _identity(kind, definition_id, version)
        return self._path("tombstones", kind, definition_id, _version_name(version))

    def _activation_path(self, kind: str, definition_id: str, version: int) -> Path:
        _identity(kind, definition_id, version)
        return self._path("receipts", kind, definition_id, _version_name(version))

    @contextmanager
    def _file_lock(self, name: str, *, create: bool) -> Iterator[bool]:
        if not self.root.exists():
            if not create:
                yield False
                return
            self.root.mkdir(parents=True, exist_ok=True)
        if not self.root.is_dir() or self.root.is_symlink():
            raise _error("library_path_unsafe", "The definition library folder is unsafe.")
        lock_path = self._path(name)
        try:
            with lock_path.open("a+b") as stream:
                stream.seek(0, os.SEEK_END)
                if stream.tell() == 0:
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
                            raise _error("library_busy", "The definition library is busy. Try again shortly.") from None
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
                        pass  # Closing the handle also releases the OS lock.
        except StudioError:
            raise
        except OSError as exc:
            raise _error("library_io_error", "The definition library could not be opened.", str(exc)) from None

    @contextmanager
    def _locked(self, *, create: bool) -> Iterator[bool]:
        with self._file_lock(".store.lock", create=create) as exists:
            yield exists

    @contextmanager
    def lifecycle_lock(self) -> Iterator[None]:
        """Serialize multi-step dependency and project-pin operations.

        This lock is separate from the short store transaction lock so callers
        can safely make several ordinary store calls while holding it.  It is
        process-wide on disk, not merely a Python thread lock.
        """
        with self._file_lock(".lifecycle.lock", create=True):
            yield

    def _read_json(self, path: Path) -> tuple[dict[str, Any], bytes]:
        cached = self._cache.read(path)
        if cached is not None:
            return self._parse(path, cached[1]), cached[1]
        identity = file_identity(path)
        data, raw = self._read_json_uncached(path)
        if identity is not None and identity == file_identity(path):
            self._cache.remember(path, identity, raw)
        return data, raw

    def _parse(self, path: Path, raw: bytes) -> dict[str, Any]:
        try:
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=_reject_duplicate_keys,
                              parse_constant=_reject_constant)
        except (UnicodeError, ValueError) as exc:
            raise _error("library_corrupt", "A definition library file is damaged.", f"{path}: {exc}") from None
        if not isinstance(data, dict):
            raise _error("library_corrupt", "A definition library file is damaged.",
                         f"{path}: expected a JSON object")
        return data

    def _read_json_uncached(self, path: Path) -> tuple[dict[str, Any], bytes]:
        path = self._path(*path.relative_to(self.root).parts)
        if not path.is_file() or path.is_symlink():
            raise _error("library_corrupt", "A definition library file is missing or redirected.", str(path))
        try:
            with path.open("rb") as stream:
                raw = stream.read(MAX_DOCUMENT_BYTES + 1)
            if len(raw) > MAX_DOCUMENT_BYTES:
                raise ValueError("file exceeds the size limit")
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=_reject_duplicate_keys,
                              parse_constant=_reject_constant)
            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
            return data, raw
        except (OSError, UnicodeError, ValueError) as exc:
            raise _error("library_corrupt", "A definition library file is damaged.", f"{path}: {exc}") from None

    def _scan(self, folder: str) -> dict[tuple[str, str, int], Path]:
        base = self._path(folder)
        if not base.exists():
            return {}
        if not base.is_dir() or base.is_symlink():
            raise _error("library_corrupt", "A definition library folder is damaged.", str(base))
        found: dict[tuple[str, str, int], Path] = {}
        for kind_dir in base.iterdir():
            if kind_dir.name not in KINDS or not kind_dir.is_dir() or kind_dir.is_symlink():
                raise _error("library_corrupt", "A definition library folder is damaged.", str(kind_dir))
            self._path(folder, kind_dir.name)
            for id_dir in kind_dir.iterdir():
                if (not _SLUG.fullmatch(id_dir.name) or id_dir.name in _RESERVED_NAMES
                        or not id_dir.is_dir() or id_dir.is_symlink()):
                    raise _error("library_corrupt", "A definition library folder is damaged.", str(id_dir))
                self._path(folder, kind_dir.name, id_dir.name)
                for path in id_dir.iterdir():
                    if is_leftover_temp(path.name):
                        continue
                    match = _VERSION_FILE.fullmatch(path.name)
                    if not match or not path.is_file() or path.is_symlink():
                        raise _error("library_corrupt", "A definition library file is damaged.", str(path))
                    self._path(folder, kind_dir.name, id_dir.name, path.name)
                    version = int(match.group(1))
                    if version < 1:
                        raise _error("library_corrupt", "A definition library version is invalid.", str(path))
                    found[(kind_dir.name, id_dir.name, version)] = path
        return found

    def _index(self, *, pending_delete: tuple[str, str, int] | None = None
               ) -> tuple[dict, dict, dict, dict]:
        fingerprint = self._fingerprint() if pending_delete is None else None
        cached = self._cache.result("index", fingerprint)
        if cached is not None:
            return tuple(dict(part) for part in cached)
        result = self._index_uncached(pending_delete=pending_delete)
        self._cache.store_result("index", fingerprint, tuple(dict(part) for part in result))
        return result

    def _index_uncached(self, *, pending_delete: tuple[str, str, int] | None = None
                        ) -> tuple[dict, dict, dict, dict]:
        definitions = self._scan("definitions")
        tombstones = self._scan("tombstones")
        states = self._scan("state")
        activations = self._scan("receipts")
        overlap = set(definitions) & set(tombstones)
        if overlap - ({pending_delete} if pending_delete else set()):
            raise _error("library_corrupt", "A definition deletion was interrupted.")
        if set(states) - (set(definitions) | set(tombstones)):
            raise _error("library_corrupt", "A definition's enabled state has no version.")
        if set(activations) - (set(definitions) | set(tombstones)):
            raise _error("library_corrupt", "A definition's activation proof has no version.")
        for key, path in definitions.items():
            data, _ = self._read_json(path)
            definition_fields = {"schema", "kind", "id", "version", "label", "spec"}
            schema_one = data.get("schema") == 1 and set(data) == definition_fields
            schema_two = (data.get("schema") == 2
                          and set(data) == definition_fields | {"proof"}
                          and isinstance(data.get("proof"), dict))
            if (not (schema_one or schema_two)
                    or type(data["schema"]) is not int
                    or data["kind"] != key[0]
                    or data["id"] != key[1] or type(data["version"]) is not int
                    or data["version"] != key[2] or not isinstance(data["label"], str)
                    or not data["label"].strip() or len(data["label"]) > 160
                    or not isinstance(data["spec"], dict)):
                raise _error("library_corrupt", "A published definition is damaged.", str(path))
        for key, path in tombstones.items():
            data, _ = self._read_json(path)
            if (set(data) != {"schema", "kind", "id", "version"}
                    or type(data["schema"]) is not int or type(data["version"]) is not int
                    or data != {"schema": 1, "kind": key[0], "id": key[1], "version": key[2]}):
                raise _error("library_corrupt", "A deleted-version marker is damaged.", str(path))
        for path in states.values():
            data, _ = self._read_json(path)
            if (set(data) != {"schema", "enabled"} or type(data["schema"]) is not int
                    or data["schema"] != 1 or type(data["enabled"]) is not bool):
                raise _error("library_corrupt", "A definition's enabled state is damaged.", str(path))
        for key, path in activations.items():
            data, _ = self._read_json(path)
            base = {"schema", "kind", "id", "version",
                    "definition_sha256", "implementation_sha256"}
            # ``age_bands`` is optional: block retests since reader age bands
            # record which bands the block fits.
            bands = data.get("age_bands", [])
            if (set(data) not in (base, base | {"age_bands"})
                    or not isinstance(bands, list)
                    or any(not isinstance(band, str) for band in bands)
                    or data.get("schema") != 1 or data.get("kind") != key[0]
                    or data.get("id") != key[1] or data.get("version") != key[2]
                    or not isinstance(data.get("definition_sha256"), str)
                    or not _SHA256.fullmatch(data["definition_sha256"])
                    or not isinstance(data.get("implementation_sha256"), str)
                    or not _SHA256.fullmatch(data["implementation_sha256"])):
                raise _error("library_corrupt", "A definition's activation proof is damaged.", str(path))
        return definitions, tombstones, states, activations

    def _record(self, key: tuple[str, str, int], definitions: dict, states: dict,
                activations: dict) -> dict:
        path = definitions.get(key)
        if path is None:
            raise _error("library_missing", "That definition version is not installed.")
        data, raw = self._read_json(path)
        state_path = states.get(key)
        enabled = self._read_json(state_path)[0]["enabled"] if state_path else True
        activation_path = activations.get(key)
        activation = self._read_json(activation_path)[0] if activation_path else None
        return {**data, "enabled": enabled, "sha256": hashlib.sha256(raw).hexdigest(),
                "activation": activation}

    def list(self, kind: str | None = None) -> list[dict]:
        if kind is not None and kind not in KINDS:
            raise _error("invalid_library_kind", "Choose icons, blocks, or categories.")
        with self._locked(create=False) as exists:
            if not exists:
                return []
            definitions, _, states, activations = self._index()
            return [self._record(key, definitions, states, activations) for key in sorted(definitions)
                    if kind is None or key[0] == kind]

    def get(self, kind: str, definition_id: str, version: int) -> dict:
        _identity(kind, definition_id, version)
        with self._locked(create=False) as exists:
            if not exists:
                raise _error("library_missing", "That definition version is not installed.")
            definitions, _, states, activations = self._index()
            return self._record((kind, definition_id, version), definitions, states, activations)

    def next_version(self, kind: str, definition_id: str) -> int:
        """Return the next immutable version, including deleted tombstones."""
        _identity(kind, definition_id)
        with self._locked(create=False) as exists:
            if not exists:
                return 1
            definitions, tombstones, _, _ = self._index()
            versions = [key[2] for key in set(definitions) | set(tombstones)
                        if key[:2] == (kind, definition_id)]
            return max(versions, default=0) + 1

    def publish(self, kind: str, definition_id: str, label: str, spec: dict, *,
                proof: dict | None = None) -> dict:
        """Publish one immutable version, optionally with immutable proof evidence.

        Enabled state and activation receipts remain separate and mutable.  Proof
        evidence belongs to the definition bytes because it describes the exact
        package that was tested before publication.
        """
        _identity(kind, definition_id)
        if not isinstance(label, str) or not label.strip() or len(label) > 160:
            raise _error("invalid_library_definition", "Give this definition a short label.")
        if not isinstance(spec, dict):
            raise _error("invalid_library_definition", "The definition must be a JSON object.")
        if proof is not None and not isinstance(proof, dict):
            raise _error("invalid_library_definition", "The definition proof must be a JSON object.")
        try:
            _check_json_value(spec)
            clean_spec = json.loads(json.dumps(spec, ensure_ascii=False, allow_nan=False))
            clean_proof = None
            if proof is not None:
                _check_json_value(proof)
                clean_proof = json.loads(json.dumps(proof, ensure_ascii=False, allow_nan=False))
            preview = {"schema": 2 if clean_proof is not None else 1,
                       "kind": kind, "id": definition_id, "version": 1,
                       "label": label.strip(), "spec": clean_spec}
            if clean_proof is not None:
                preview["proof"] = clean_proof
            encoded = json.dumps(preview,
                                 ensure_ascii=False, allow_nan=False).encode("utf-8")
            if len(encoded) > MAX_DOCUMENT_BYTES:
                raise ValueError("definition exceeds the size limit")
        except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
            raise _error("invalid_library_definition", "The definition must contain safe, reasonably sized JSON.",
                         str(exc)) from None
        with self._locked(create=True):
            definitions, tombstones, states, activations = self._index()
            old = [key[2] for key in set(definitions) | set(tombstones)
                   if key[:2] == (kind, definition_id)]
            version = max(old, default=0) + 1
            if version > 99_999_999:
                raise _error("invalid_library_version", "This definition has too many versions.")
            path = self._definition_path(kind, definition_id, version)
            self._path("definitions", kind, definition_id).mkdir(parents=True, exist_ok=True)
            value = {"schema": 2 if clean_proof is not None else 1,
                     "kind": kind, "id": definition_id,
                     "version": version, "label": label.strip(), "spec": clean_spec}
            if clean_proof is not None:
                value["proof"] = clean_proof
            try:
                atomic_write_json(path, value, replace=False)
            except FileExistsError:
                raise _error("library_busy", "A definition version was published at the same time.") from None
            return self._record((kind, definition_id, version), {**definitions,
                                                                  (kind, definition_id, version): path},
                                states, activations)

    def set_enabled(self, kind: str, definition_id: str, version: int, enabled: bool) -> dict:
        _identity(kind, definition_id, version)
        if type(enabled) is not bool:
            raise _error("invalid_library_state", "Enabled must be yes or no.")
        with self._locked(create=False) as exists:
            if not exists:
                raise _error("library_missing", "That definition version is not installed.")
            definitions, _, states, activations = self._index()
            key = (kind, definition_id, version)
            if key not in definitions:
                raise _error("library_missing", "That definition version is not installed.")
            path = self._state_path(kind, definition_id, version)
            self._path("state", kind, definition_id).mkdir(parents=True, exist_ok=True)
            atomic_write_json(path, {"schema": 1, "enabled": enabled})
            return self._record(key, definitions, {**states, key: path}, activations)

    def write_activation(self, kind: str, definition_id: str, version: int, *,
                         definition_sha256: str, implementation_sha256: str,
                         age_bands: list[str] | None = None) -> dict:
        """Persist proof identity only after the caller's private test passes."""
        _identity(kind, definition_id, version)
        if (not isinstance(definition_sha256, str) or not _SHA256.fullmatch(definition_sha256)
                or not isinstance(implementation_sha256, str)
                or not _SHA256.fullmatch(implementation_sha256)):
            raise _error("invalid_library_activation", "The activation proof identity is invalid.")
        if age_bands is not None and (not isinstance(age_bands, list)
                                      or any(not isinstance(band, str) for band in age_bands)):
            raise _error("invalid_library_activation", "The activation age bands are invalid.")
        with self._locked(create=False) as exists:
            if not exists:
                raise _error("library_missing", "That definition version is not installed.")
            definitions, _, states, activations = self._index()
            key = (kind, definition_id, version)
            record = self._record(key, definitions, states, activations)
            if record["sha256"] != definition_sha256:
                raise _error("library_definition_changed",
                             "The definition changed after its private test; it was not activated.")
            path = self._activation_path(kind, definition_id, version)
            self._path("receipts", kind, definition_id).mkdir(parents=True, exist_ok=True)
            value = {"schema": 1, "kind": kind, "id": definition_id, "version": version,
                     "definition_sha256": definition_sha256,
                     "implementation_sha256": implementation_sha256}
            if age_bands is not None:
                value["age_bands"] = list(age_bands)
            atomic_write_json(path, value)
            return self._record(key, definitions, states, {**activations, key: path})

    def deletion_interrupted(self, kind: str, definition_id: str, version: int) -> bool:
        """Return true only for this exact resumable definition/tombstone pair."""
        _identity(kind, definition_id, version)
        with self._locked(create=False) as exists:
            if not exists:
                return False
            key = (kind, definition_id, version)
            definitions, tombstones, _, _ = self._index(pending_delete=key)
            return key in definitions and key in tombstones

    def delete(self, kind: str, definition_id: str, version: int, *, approved: bool = False) -> bool:
        _identity(kind, definition_id, version)
        if approved is not True:
            raise _error("library_delete_not_approved", "Check books using this version before deleting it.")
        with self._locked(create=False) as exists:
            if not exists:
                raise _error("library_missing", "That definition version is not installed.")
            key = (kind, definition_id, version)
            definitions, tombstones, _, _ = self._index(pending_delete=key)
            path = definitions.get(key)
            if path is None:
                if key in tombstones:
                    return False
                raise _error("library_missing", "That definition version is not installed.")
            marker = self._tombstone_path(kind, definition_id, version)
            if key not in tombstones:
                self._path("tombstones", kind, definition_id).mkdir(parents=True, exist_ok=True)
                atomic_write_json(marker, {"schema": 1, "kind": kind,
                                           "id": definition_id, "version": version}, replace=False)
            path.unlink()
            return True
