"""Application-facing management of the opt-in Guided Library.

The filesystem store is deliberately generic. This layer validates each
definition's domain contract, resolves exact versioned dependencies, runs the
private print proof before a category becomes selectable, and refuses removal
of definitions still needed by a book or another definition.
"""
from __future__ import annotations

import json
import base64
import hashlib
import inspect
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .definitions import CategoryDefinition, DefinitionRegistry, StyleDefinition
from .extension_blocks import BlockRegistry
from .guided_blocks import compile_block
from .guided_icons import GuidedIconPack
from .guided_imports import bulk_icon_spec, picture_identity_from_filename
from .guided_runtime import GuidedBook, GuidedRuntime
from .guided_store import GuidedStore
from .format_v2_store import FormatV2Store
from .models import StudioError
from .store_cache import folder_identity
from .block_grid import grid_blocks, install as install_grid


TEMPLATES = (
    {"id": "writing-lines", "label": "Writing practice",
     "description": "A prompt followed by ruled writing lines."},
    {"id": "multiple-choice", "label": "Multiple choice",
     "description": "A question with two to five answer choices."},
    {"id": "icon-count", "label": "Count icons",
     "description": "A question and repeated printable SVG icons."},
)

_PROOF_IMPLEMENTATION_FILES = (
    "workbook_studio/guided_blocks.py",
    "workbook_studio/guided_catalog.py",
    "workbook_studio/guided_icons.py",
    "workbook_studio/guided_runtime.py",
    "workbook_studio/extension_blocks.py",
    "workbook_studio/structured_runtime.py",
    "workbook_studio/block_packages.py",
    "workbook_studio/format_v2_layout.py",
    "workbook_studio/block_components.py",
    "workbook_studio/block_quality.py",
    "workbook_studio/format_v2_design.py",
    "workbook_studio/classic_blocks.py",
    "kidsbook/config.py",
    "kidsbook/export.py",
    "kidsbook/fit.py",
    "assets/fonts/ComicNeue-Regular.ttf",
    "assets/fonts/ComicNeue-Bold.ttf",
    "requirements-lock.txt",
)


def _error(code: str, message: str, *details: str) -> StudioError:
    return StudioError(code, message, details=tuple(details))


def proof_implementation_fingerprint() -> str:
    """Identity of code/assets whose change requires a fresh private proof."""
    root = Path(__file__).resolve().parent.parent
    digest = hashlib.sha256(b"workbook-studio-guided-proof-v1\0")
    for relative in _PROOF_IMPLEMENTATION_FILES:
        path = root / relative
        digest.update(relative.encode("utf-8") + b"\0")
        try:
            digest.update(path.read_bytes())
        except OSError as exc:
            raise _error("library_proof_unavailable",
                         "The Guided Library proof files cannot be verified.", str(exc)) from None
    # Bind the exact block measurement routine without invalidating every
    # package when an unrelated manager/UI method changes.
    try:
        digest.update(inspect.getsource(GuidedManager._proof_block_package).encode("utf-8"))
    except (OSError, TypeError) as exc:
        raise _error("library_proof_unavailable",
                     "The block proof implementation cannot be verified.", str(exc)) from None
    return digest.hexdigest()


class GuidedManager:
    """Compile, prove, and expose external definitions without touching v1."""

    def __init__(self, projects_root: Path, base_registry: DefinitionRegistry):
        self.projects_root = projects_root.resolve()
        install_grid()       # classic blocks may carry a dot-grid layout
        self.store = GuidedStore(self.projects_root / ".studio-library")
        # Book Format V2 binaries and manifests are deliberately isolated from
        # the established Guided V1 definition store.  This prevents a new
        # storage/schema feature from changing how published V1 books resolve.
        self.format_store = FormatV2Store(self.projects_root / ".studio-library-v2")
        self.base_registry = base_registry
        self._lock = threading.RLock()
        self.diagnostics: dict[str, str] = {}
        # Validated packages by their exact saved bytes and asset inventory;
        # validation is deterministic, and the Library asks for every block
        # each time it opens.
        self._package_cache: dict[tuple, Any] = {}
        # Whether a Book Format's proof is current, by the exact library on
        # disk: checking it rebuilds the whole format (about a second each).
        self._format_active_cache: dict[tuple, tuple[tuple, bool]] = {}
        self._format_active_lock = threading.Lock()
        # While one Library page is assembled, its reads share one snapshot.
        self._reading = threading.local()
        self.implementation_sha256 = proof_implementation_fingerprint()

    def _expected_proof_identity(self, record: dict) -> str | None:
        """Bind category proofs to the exact proved dependency bytes as well."""
        if record.get("kind") != "category":
            return self.implementation_sha256
        spec = record.get("spec")
        if not isinstance(spec, dict):
            return None
        digest = hashlib.sha256((self.implementation_sha256 + "\0category-dependencies-v1").encode())
        for kind, field in (("block", "blocks"), ("icon", "icons")):
            refs = spec.get(field)
            if not isinstance(refs, list):
                return None
            for ref in refs:
                if (not isinstance(ref, dict) or set(ref) != {"id", "version"}
                        or not isinstance(ref["id"], str)
                        or type(ref["version"]) is not int):
                    return None
                try:
                    dependency = self.store.get(kind, ref["id"], ref["version"])
                except StudioError:
                    return None
                if not self._active(dependency):
                    return None
                digest.update(
                    f"{kind}\0{ref['id']}\0{ref['version']}\0{dependency['sha256']}\0".encode()
                )
        return digest.hexdigest()

    def _active(self, record: dict) -> bool:
        activation = record.get("activation")
        expected = self._expected_proof_identity(record)
        return bool(
            record.get("enabled") is True
            and isinstance(activation, dict)
            and activation.get("definition_sha256") == record.get("sha256")
            and expected is not None
            and activation.get("implementation_sha256") == expected
        )

    def _with_activity(self, record: dict) -> dict:
        return {**record, "active": self._active(record)}

    def _format_active(self, record: dict) -> bool:
        """A V2 format is active only while its exact whole-book proof is current.

        The answer depends only on the record and the two library folders, so
        it is reused until any file in either folder changes.
        """
        try:
            key = (record["id"], record["version"], record.get("sha256"),
                   record.get("format_fingerprint"))
        except (KeyError, TypeError):
            return False
        library = folder_identity(self.store.root, self.format_store.root)
        with self._format_active_lock:
            cached = self._format_active_cache.get(key)
        if library is not None and cached is not None and cached[0] == library:
            return cached[1]
        active, settled = self._format_active_now(record)
        if library is not None and settled:
            with self._format_active_lock:
                if len(self._format_active_cache) > 500:
                    self._format_active_cache.clear()
                self._format_active_cache[key] = (library, active)
        return active

    def _format_active_now(self, record: dict) -> tuple[bool, bool]:
        """(active, settled); an answer reached through any error is not settled."""
        try:
            from .format_v2_catalog import (
                compile_format_record,
                format_v2_proof_implementation_fingerprint,
            )

            activation = self.format_store.activation(record["id"], record["version"])
            if (not isinstance(activation, dict) or activation.get("enabled") is not True
                    or activation.get("definition_sha256") != record.get("sha256")
                    or activation.get("format_fingerprint") != record.get("format_fingerprint")):
                return False, True
            category, _ = compile_format_record(record, self, self.format_store)
            runtime_fingerprint = category.runtime.fingerprint()
            proof_implementation = format_v2_proof_implementation_fingerprint()
            report = activation.get("report")
            return bool(
                activation.get("implementation_sha256") == proof_implementation
                and isinstance(report, dict)
                and report.get("runtime_fingerprint") == runtime_fingerprint
                and report.get("proof_implementation_sha256") == proof_implementation
                and report.get("format_fingerprint") == record.get("format_fingerprint")
            ), True
        except (StudioError, OSError, ValueError, TypeError, KeyError):
            return False, False

    def _with_format_activity(self, record: dict) -> dict:
        activation = self.format_store.activation(record["id"], record["version"])
        return {
            **record,
            "enabled": bool(activation and activation.get("enabled") is True),
            "active": self._format_active(record),
        }

    def _with_picture_activity(self, record: dict) -> dict:
        enabled = self.picture_enabled(record["id"], record["version"])
        return {**record, "enabled": enabled, "active": enabled}

    def picture_enabled(self, definition_id: str, version: int) -> bool:
        memo = getattr(self._reading, "memo", None)
        if memo is None:
            return self.format_store.picture_enabled(definition_id, version)
        if "pictures" not in memo:
            memo["pictures"] = self.format_store.picture_states()
        if (definition_id, version) not in memo["pictures"]:
            return self.format_store.picture_enabled(definition_id, version)
        return memo["pictures"][(definition_id, version)]

    @staticmethod
    def _ensure_custom_icon_id(icon_id: str) -> None:
        """Keep uploaded icon identities disjoint from the built-in catalogue."""
        try:
            from kidsbook.icons import library as built_in_icon_library

            built_in = built_in_icon_library().get("icons", {})
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            raise _error(
                "library_proof_unavailable",
                "Studio could not verify the built-in icon names.",
                str(exc),
            ) from None
        if icon_id in built_in:
            raise _error(
                "library_name_reserved",
                f"'{icon_id}' is already a built-in Lucide icon.",
                "Rename the SVG file so the uploaded icon has its own name.",
            )

    def _activate(self, record: dict) -> dict:
        expected = self._expected_proof_identity(record)
        if expected is None:
            raise _error("library_dependency_disabled",
                         "Every referenced block and icon must be active before this category.")
        activated = self.store.write_activation(
            record["kind"], record["id"], record["version"],
            definition_sha256=record["sha256"],
            implementation_sha256=expected,
        )
        return self._with_activity(activated)

    @contextmanager
    def lifecycle(self) -> Iterator[None]:
        """Protect definition dependencies and durable project pins together."""
        with self._lock:
            with self.store.lifecycle_lock():
                yield

    @contextmanager
    def _one_snapshot(self) -> Iterator[None]:
        outer = getattr(self._reading, "memo", None)
        if outer is None:
            self._reading.memo = {}
        try:
            yield
        finally:
            if outer is None:
                self._reading.memo = None

    def catalog(self) -> dict:
        with self._one_snapshot():
            return self._catalog()

    def _catalog(self) -> dict:
        try:
            records = self.store.list()
            self.diagnostics.pop("library", None)
        except StudioError as exc:
            self.diagnostics["library"] = exc.message
            records = []
        try:
            from kidsbook.icons import library as built_in_icon_library
            built_in = built_in_icon_library().get("icons", {})
            built_in_icons = [
                {
                    "id": icon_id,
                    "label": " ".join(word.capitalize() for word in icon_id.split("-")),
                    "keywords": list(details.get("keywords", [])),
                    "source": "Lucide (built in)",
                    "read_only": True,
                }
                for icon_id, details in sorted(built_in.items())
            ]
            self.diagnostics.pop("built_in_icons", None)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            self.diagnostics["built_in_icons"] = f"Built-in icons could not be listed: {exc}"
            built_in_icons = []
        try:
            picture_records = [
                self._with_picture_activity(record)
                for record in self.format_store.list("asset")
                if record.get("spec", {}).get("purpose") == "workbook-picture"
            ]
            self.diagnostics.pop("pictures", None)
        except (StudioError, OSError, ValueError, TypeError, KeyError) as exc:
            self.diagnostics["pictures"] = f"Pictures could not be listed: {exc}"
            picture_records = []
        result = {
            "icons": [self._with_activity(record) for record in records if record["kind"] == "icon"],
            "pictures": picture_records,
            "blocks": [self._with_activity(record) for record in records if record["kind"] == "block"],
            "categories": [self._with_activity(record) for record in records if record["kind"] == "category"],
            "templates": list(TEMPLATES),
            "built_in_icons": built_in_icons,
            "grid_blocks": grid_blocks(),
            "diagnostics": dict(self.diagnostics),
        }
        try:
            from .format_v2_catalog import format_v2_inventories
            from .format_v2_schema import format_v2_capabilities

            inventory = format_v2_inventories(self, self.format_store)
            available_block_refs = set(inventory["block_packages"])
            for item in result["blocks"]:
                if item.get("spec", {}).get("schema_version") == 2:
                    item["available_for_formats"] = (
                        item["id"], item["version"]
                    ) in available_block_refs
                    item["age_bands"] = self.block_age_bands(item)
            formats = [self._with_format_activity(record)
                       for record in self.format_store.list("format")]
            result["format_v2"] = {
                "capabilities": format_v2_capabilities(),
                "icons": [
                    {
                        "id": key[0], "version": key[1],
                        "label": item.get("label", key[0]),
                        "source": item.get("source", "uploaded"),
                        "keywords": list(item.get("spec", {}).get("keywords", [])),
                    }
                    for key, item in sorted(inventory["available_icons"].items())
                ],
                "fonts": [
                    {
                        "id": key[0], "version": key[1],
                        "label": item.get("label", key[0]),
                        "source": item.get("source", "uploaded"),
                    }
                    for key, item in sorted(inventory["available_fonts"].items())
                ],
                "assets": [
                    {
                        "id": key[0], "version": key[1],
                        "label": item.get("label", key[0]),
                        "spec": item.get("spec", {}),
                    }
                    for key, item in sorted(inventory["available_assets"].items())
                ],
                "pictures": [
                    {
                        "id": key[0], "version": key[1],
                        "label": item.get("label", key[0]),
                        "source": item.get("spec", {}).get("license", {}).get("source", "uploaded"),
                        "spec": item.get("spec", {}),
                        "enabled": True, "active": True,
                    }
                    for key, item in sorted(inventory["available_pictures"].items())
                ],
                "blocks": [
                    {
                        "id": key[0], "version": key[1],
                        "label": package.label, "size": package.size,
                        "units": package.units,
                        "assets": package.manifest()["assets"],
                        "age_bands": self.block_age_bands(
                            inventory["available_blocks"][key]["record"]),
                    }
                    for key, package in sorted(inventory["block_packages"].items())
                ],
                "formats": formats,
            }
            self.diagnostics.pop("book_formats_v2", None)
        except (StudioError, OSError, ValueError, TypeError, KeyError) as exc:
            self.diagnostics["book_formats_v2"] = str(exc)
            result["format_v2"] = {
                "capabilities": {}, "icons": [], "fonts": [],
                "assets": [], "pictures": [], "blocks": [], "formats": [],
            }
            result["diagnostics"] = dict(self.diagnostics)
        return result

    def publish_format_v2(self, definition_id: str, label: str,
                          spec: dict) -> dict:
        """Validate, scratch-prove, and atomically activate a V2 Book Format."""
        from .format_v2_catalog import (
            compile_format_record, format_v2_inventories,
            format_v2_proof_implementation_fingerprint, proof_format,
        )

        with self.lifecycle():
            if (any(key[0] == definition_id for key in self.base_registry.categories)
                    or any(record["id"] == definition_id
                           for record in self.store.list("category"))):
                raise _error("library_name_reserved",
                             "Choose a Book Format ID that is not already used.")
            style_id = f"format-{definition_id}"
            if any(key[0] == style_id for key in self.base_registry.styles):
                raise _error("library_name_reserved",
                             "Choose another Book Format ID; its print style name is reserved.")
            inventory = format_v2_inventories(self, self.format_store)
            self._check_format_age_band(spec, inventory)
            record = self.format_store.publish_format(
                definition_id, label, spec,
                available_icons=inventory["available_icons"],
                available_blocks=inventory["available_blocks"],
                available_pictures=inventory["available_pictures"],
                additional_fonts=inventory["available_fonts"],
                additional_assets=inventory["available_assets"],
            )
            category, style = compile_format_record(record, self, self.format_store)
            report = proof_format(category, style)
            self.format_store.write_activation(
                record["id"], record["version"],
                definition_sha256=record["sha256"],
                format_fingerprint=record["format_fingerprint"],
                implementation_sha256=format_v2_proof_implementation_fingerprint(),
                report=report,
            )
            return self._with_format_activity(record)

    def set_format_v2_enabled(self, definition_id: str, version: int,
                              enabled: bool) -> dict:
        from .format_v2_catalog import (
            compile_format_record,
            format_v2_proof_implementation_fingerprint,
            proof_format,
        )

        with self.lifecycle():
            record = self.format_store.get("format", definition_id, version)
            if not enabled:
                self.format_store.set_enabled(definition_id, version, False)
                return self._with_format_activity(record)
            if not self._format_active(record):
                category, style = compile_format_record(record, self, self.format_store)
                report = proof_format(category, style)
                self.format_store.write_activation(
                    definition_id, version,
                    definition_sha256=record["sha256"],
                    format_fingerprint=record["format_fingerprint"],
                    implementation_sha256=format_v2_proof_implementation_fingerprint(),
                    report=report,
                )
            else:
                self.format_store.set_enabled(definition_id, version, True)
            return self._with_format_activity(record)

    def delete_format_v2(self, definition_id: str, version: int) -> bool:
        """Remove only an unused V2 format; its version is never reused."""
        with self.lifecycle():
            # A durable tombstone proves that this exact deletion already
            # passed the dependency check. Finish an interrupted unlink before
            # normal reads, which deliberately fail closed on the overlap.
            if self.format_store.deletion_interrupted(definition_id, version):
                return self.format_store.delete_format(
                    definition_id, version, approved=True,
                )
            try:
                record = self.format_store.get("format", definition_id, version)
            except StudioError as exc:
                if exc.code != "format_store_missing":
                    raise
                # A completed prior delete is an idempotent no-op. The store
                # still distinguishes its tombstone from a never-installed ID.
                return self.format_store.delete_format(
                    definition_id, version, approved=True,
                )
            if self._project_uses_category(definition_id, version):
                raise _error(
                    "library_definition_in_use",
                    "A book uses this Book Format version. Disable it instead of removing it.",
                )
            return self.format_store.delete_format(
                record["id"], record["version"], approved=True,
            )

    def publish_bulk_icons(self, files: list[dict], *, license: str,
                           attribution: str = "", source: str = "") -> dict:
        """Validate many SVGs, prove the valid set once, and publish each version.

        Bad files do not discard good files.  Nothing is published until every
        candidate reported as valid has also passed the shared private proof.
        Existing IDs deliberately create a new immutable version.
        """
        if not isinstance(files, list) or not 1 <= len(files) <= 50:
            raise _error("invalid_bulk_icon", "Choose between 1 and 50 SVG icons at a time.")
        if (not isinstance(license, str) or not isinstance(attribution, str)
                or not isinstance(source, str)):
            raise _error("invalid_bulk_icon", "Complete the shared icon details.")
        candidates: list[tuple[str, str, str, dict]] = []
        failures: list[dict] = []
        seen: set[str] = set()
        for position, uploaded in enumerate(files):
            filename = uploaded.get("filename", f"Icon {position + 1}") if isinstance(uploaded, dict) else f"Icon {position + 1}"
            try:
                icon_id, label, spec = bulk_icon_spec(
                    uploaded, license=license, attribution=attribution, source=source,
                )
                self._ensure_custom_icon_id(icon_id)
                if icon_id in seen:
                    raise _error(
                        "duplicate_bulk_icon",
                        f"'{filename}' has the same generated name as another selected icon.",
                    )
                seen.add(icon_id)
                GuidedIconPack((spec,))
                candidates.append((str(filename), icon_id, label, spec))
            except StudioError as exc:
                failures.append({"filename": str(filename), "code": exc.code,
                                 "message": exc.message, "details": list(exc.details)})
            except (ValueError, TypeError) as exc:
                failures.append({"filename": str(filename), "code": "invalid_bulk_icon",
                                 "message": f"'{filename}' could not be imported.",
                                 "details": [str(exc)]})
        if not candidates:
            return {"imported": [], "failed": failures}

        with self.lifecycle():
            pack = GuidedIconPack(spec for _, _, _, spec in candidates)
            proof_icon = candidates[0][1]
            proof_spec = {
                "id": "bulk-icon-proof", "order": 1, "template": "icon-count",
                "settings": {"icon": proof_icon, "max_icons": 12,
                             "layout": "grid", "max_question_chars": 100},
            }
            definition = compile_block(proof_spec, pack)
            self._proof_components(
                (definition,), [proof_spec], pack,
                [{"id": icon_id, "label": label, "license": spec["license"],
                  "attribution": spec.get("attribution", ""),
                  "source": spec.get("source", "")}
                 for _, icon_id, label, spec in candidates],
            )
            imported: list[dict] = []
            for filename, icon_id, label, spec in candidates:
                try:
                    record = self._activate(self.store.publish("icon", icon_id, label, spec))
                    imported.append({
                        "id": record["id"], "label": record["label"],
                        "version": record["version"], "active": record["active"],
                        "new_version": record["version"] > 1,
                    })
                except StudioError as exc:
                    failures.append({"filename": filename, "code": exc.code,
                                     "message": exc.message, "details": list(exc.details)})
            return {"imported": imported, "failed": failures}

    def publish_bulk_pictures(self, files: list[dict], *, license: str,
                              attribution: str = "", source: str = "") -> dict:
        """Normalize and publish up to 50 transparent PNG pictures.

        Invalid uploads are reported per file without discarding valid files.
        Reusing a filename-derived ID creates a new immutable version.
        """
        from .picture_assets import PictureValidationError, picture_license

        if not isinstance(files, list) or not 1 <= len(files) <= 50:
            raise _error("invalid_bulk_picture", "Choose between 1 and 50 PNG pictures at a time.")
        try:
            picture_license(license, attribution, source)
        except PictureValidationError as exc:
            raise _error(exc.code, str(exc)) from None

        candidates: list[tuple[str, str, str, object]] = []
        failures: list[dict] = []
        seen: set[str] = set()
        for position, uploaded in enumerate(files):
            filename = (uploaded.get("filename", f"Picture {position + 1}")
                        if isinstance(uploaded, dict) else f"Picture {position + 1}")
            try:
                if not isinstance(uploaded, dict) or set(uploaded) != {"filename", "png"}:
                    raise _error(
                        "invalid_bulk_picture",
                        "Each picture must include its original filename and PNG content.",
                    )
                picture_id, label, _ = picture_identity_from_filename(uploaded["filename"])
                if picture_id in seen:
                    raise _error(
                        "duplicate_bulk_picture",
                        f"'{filename}' has the same generated name as another selected picture.",
                    )
                seen.add(picture_id)
                candidates.append((str(filename), picture_id, label, uploaded["png"]))
            except StudioError as exc:
                failures.append({"filename": str(filename), "code": exc.code,
                                 "message": exc.message, "details": list(exc.details)})
            except (TypeError, ValueError) as exc:
                failures.append({"filename": str(filename), "code": "invalid_bulk_picture",
                                 "message": f"'{filename}' could not be imported.",
                                 "details": [str(exc)]})

        imported: list[dict] = []
        with self.lifecycle():
            for filename, picture_id, label, payload in candidates:
                try:
                    record = self.format_store.import_picture(
                        picture_id, label, payload, license=license,
                        attribution=attribution, source=source,
                    )
                    imported.append({
                        "id": record["id"], "label": record["label"],
                        "version": record["version"],
                        "new_version": record["version"] > 1,
                        "warnings": list(record["spec"]["quality"]["warnings"]),
                        "spec": record["spec"],
                    })
                except PictureValidationError as exc:
                    failures.append({"filename": filename, "code": exc.code,
                                     "message": str(exc), "details": []})
                except StudioError as exc:
                    failures.append({"filename": filename, "code": exc.code,
                                     "message": exc.message, "details": list(exc.details)})
                except (OSError, ValueError, TypeError) as exc:
                    failures.append({"filename": filename, "code": "invalid_bulk_picture",
                                     "message": f"'{filename}' could not be imported.",
                                     "details": [str(exc)]})
        return {"imported": imported, "failed": failures}

    def _enabled_icons(self, icon_id: str | None = None) -> GuidedIconPack:
        latest: dict[str, dict] = {}
        for record in self.store.list("icon"):
            if (self._active(record) and (icon_id is None or record["id"] == icon_id)
                    and record["version"] > latest.get(record["id"], {}).get("version", 0)):
                latest[record["id"]] = record
        return GuidedIconPack(record["spec"] for record in latest.values())

    def block_lab_assets(self, *, include_disabled: bool = False) -> dict:
        """Exact, prompt-safe asset inventory available to V2 block packages.

        New prompts see only active uploaded icons.  Existing pinned packages
        may resolve disabled (but still immutable and installed) icon versions
        so hiding an icon from future work never damages a published book.
        """
        from kidsbook.icons import library as built_in_icon_library

        built_in = [
            {"id": icon_id, "version": 1,
             "label": " ".join(part.capitalize() for part in icon_id.split("-")),
             "source": "built-in", "keywords": list(details.get("keywords", []))}
            for icon_id, details in sorted(built_in_icon_library().get("icons", {}).items())
        ]
        uploaded = [
            {"id": record["id"], "version": record["version"],
             "label": record["label"], "source": "uploaded",
             "keywords": list(record["spec"].get("keywords", []))}
            for record in self.store.list("icon")
            if include_disabled or self._active(record)
        ]
        combined = {item["id"]: item for item in built_in}
        for item in uploaded:
            previous = combined.get(item["id"])
            # A library created by an older Studio may contain a collision.
            # Built-ins remain authoritative even for those pre-fix records.
            if previous is None or (previous.get("source") != "built-in"
                                    and item["version"] > previous["version"]):
                combined[item["id"]] = item
        pictures = [
            {
                "id": record["id"], "version": record["version"],
                "label": record["label"], "source": "uploaded",
                "media_type": "image/png",
                "width_px": record["spec"]["intrinsic"]["canvas_width_pixels"],
                "height_px": record["spec"]["intrinsic"]["canvas_height_pixels"],
            }
            for record in self.format_store.list("asset")
            if (record.get("spec", {}).get("purpose") == "workbook-picture"
                and (include_disabled or self.picture_enabled(
                    record["id"], record["version"])))
        ]
        return {
            "icons": sorted(combined.values(), key=lambda item: (item["label"], item["version"])),
            "fonts": [{"id": "comic-neue", "version": 1,
                       "label": "Comic Neue", "source": "built-in"}],
            "pictures": sorted(pictures, key=lambda item: (item["label"], item["version"])),
        }

    def _block_package_inventory(self, *, include_disabled: bool = False
                                 ) -> tuple[
                                     set[tuple[str, int]],
                                     set[tuple[str, int]],
                                     set[tuple[str, int]],
                                 ]:
        memo = getattr(self._reading, "memo", None)
        if memo is not None and ("inventory", include_disabled) in memo:
            return memo[("inventory", include_disabled)]
        result = self._block_package_inventory_uncached(include_disabled=include_disabled)
        if memo is not None:
            memo[("inventory", include_disabled)] = result
        return result

    def _block_package_inventory_uncached(self, *, include_disabled: bool
                                          ) -> tuple[set, set, set]:
        assets = self.block_lab_assets(include_disabled=include_disabled)
        icons = {(item["id"], item["version"]) for item in assets["icons"]}
        # ``block_lab_assets`` deliberately presents only one uploaded version
        # per icon name so an AI prompt never has an ambiguous choice.  Package
        # validation is different: immutable blocks pin an exact icon version,
        # and every still-installed eligible version must remain resolvable.
        # Keep built-ins authoritative for libraries created before uploaded
        # icon-name collision prevention was added.
        built_in_ids = {
            item["id"] for item in assets["icons"]
            if item.get("source") == "built-in"
        }
        icons.update(
            (record["id"], record["version"])
            for record in self.store.list("icon")
            if record["id"] not in built_in_ids
            and (include_disabled or self._active(record))
        )
        pictures = {(item["id"], item["version"]) for item in assets["pictures"]}
        fonts = {(item["id"], item["version"]) for item in assets["fonts"]}
        return icons, pictures, fonts

    @staticmethod
    def _proof_block_package(package, *, previews: bool = False,
                             require_fit: bool = True, new_block: bool = False) -> dict:
        """Print-test a package in its exact slot at every age band and trim.

        The longest allowed content (maximum fixture) must fit, and both it and
        typical content (normal fixture) must pass the print-quality checks in
        ``block_quality``: not too empty, no text below the band's smallest
        size, no squeezed pictures, no overlapping marks, even answer boxes,
        and, for a block being added (``new_block``), no row broken onto a
        second line and no character the book font (Comic Neue, the default
        every format can use) cannot print.  A retest of a block already in
        the library skips those two, so it keeps the reader ages it had.
        The report lists the bands the block passes on both trims; a block
        that passes none is refused.  With ``previews`` the report also holds a
        PNG of typical content for every band and trim, for Block Lab's preview.
        """
        from fontTools.ttLib import TTFont

        from kidsbook import config as C
        from kidsbook.fit import browser

        from .block_quality import MEASURE_JS, assess
        from .format_v2_design import AGE_BANDS, DEFAULT_AGE_BAND, tokens as design_tokens
        from .format_v2_layout import CURRENT_LAYOUT_REVISION, block_box_in

        # New Book Formats use the current layout revision, so a block is
        # measured in the exact box and with the fill rules it will print with.
        revision = CURRENT_LAYOUT_REVISION
        # Picture geometry is fixed by trusted CSS; a small trusted PNG exercises
        # the same <img>/object-fit path without allowing uploaded bytes or file
        # paths to enter the proof document as markup.
        transparent_png = (
            '<img alt="" aria-hidden="true" '
            'src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ'
            'AAAADUlEQVR42mNk+M/wHwAF/gL+3MxZ5wAAAABJRU5ErkJggg==">'
        )
        icon = (lambda icon_id: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9" '
                'fill="none" stroke="currentColor" stroke-width="2"/></svg>')
        definition = package.to_block_definition(
            icon, lambda _picture_id: transparent_png, layout_revision=revision,
        )
        fixtures = package.manifest()["fixtures"]
        rendered = {
            name: package.render(fixtures[name], icon,
                                 picture_renderer=lambda _picture_id: transparent_png,
                                 layout_revision=revision)
            for name in ("maximum", "normal")
        }
        # Measure with the embedded Studio font a Book Format prints with by
        # default, never with whatever font the computer happens to have.
        faces = "".join(
            f"@font-face{{font-family:ProofFont;font-weight:{weight};"
            f"src:url(data:font/ttf;base64,{base64.b64encode((C.FONT_DIR / name).read_bytes()).decode('ascii')})"
            f" format('truetype')}}"
            for weight, name in ((400, "ComicNeue-Regular.ttf"), (700, "ComicNeue-Bold.ttf")))
        font_characters: set[int] = set()
        for name in ("ComicNeue-Regular.ttf", "ComicNeue-Bold.ttf"):
            with TTFont(C.FONT_DIR / name, lazy=True) as face:
                font_characters.update(face.getBestCmap() or {})
        trims = ("6x9", "8.5x11")
        measured: dict[str, dict] = {}
        quality: dict[str, dict] = {}
        images: list[dict] = []
        with browser() as page:
            for band in AGE_BANDS:
                quality[band] = {}
                for trim_name in trims:
                    width, height = block_box_in(trim_name, package.units,
                                                 revision=revision, band=band)
                    sizes = design_tokens(band, trim_name)
                    results = {}
                    for name, markup in rendered.items():
                        # The card style has the largest frame, so it is measured.
                        document = f"""<!doctype html><html><head><style>
                        {faces}
                        * {{ box-sizing:border-box; }} html,body {{ margin:0; padding:0; background:#fff; }}
                        body {{ font-family:ProofFont,sans-serif; font-size:13pt; color:#111;
                                --fv2-heading-font:ProofFont,sans-serif; }}
                        #proof-slot {{ width:{width}in; height:{height}in; overflow:hidden; }}
                        #proof-slot > .wbp-root {{ width:100%; height:100%; overflow:hidden; }}
                        {definition.css}
                        </style></head><body class="fv2-r2 fv2-style-card" style="{sizes.css_variables()}">
                        <div id="proof-slot" class="format-units-{package.units}">{markup}</div></body></html>"""
                        page.set_content(document, wait_until="load")
                        page.evaluate("() => document.fonts.ready")
                        result = page.evaluate(MEASURE_JS, "#proof-slot")
                        root = page.evaluate("""() => { const r = document.querySelector(
                            '#proof-slot > .wbp-root'); return [r.scrollWidth, r.scrollHeight]; }""")
                        result["scrollWidth"] = max(result["scrollWidth"], root[0])
                        result["scrollHeight"] = max(result["scrollHeight"], root[1])
                        results[name] = result
                        if previews and name == "normal":
                            png = page.locator("#proof-slot").screenshot(type="png")
                            images.append({"band": band, "trim": trim_name,
                                           "png": base64.b64encode(png).decode("ascii")})
                    verdict = assess(results["maximum"], results["normal"],
                                     caption_pt=sizes.fonts["caption"],
                                     check_rows=new_block,
                                     font_characters=font_characters if new_block else None)
                    quality[band][trim_name] = {"fill": verdict.fill,
                                                "failures": verdict.failures}
                    if band == DEFAULT_AGE_BAND:
                        measured[trim_name] = {"width_in": round(width, 3),
                                               "height_in": round(height, 3)}
        supported = [band for band in AGE_BANDS
                     if all(not quality[band][trim]["failures"] for trim in trims)]
        if not supported and require_fit:
            details = [f"Ages {band} on {trim}: {'; '.join(quality[band][trim]['failures'])}."
                       for band in AGE_BANDS for trim in trims if quality[band][trim]["failures"]]
            raise _error(
                "block_package_overflow" if any(
                    "does not fit" in failure for band in quality.values()
                    for trim in band.values() for failure in trim["failures"])
                else "block_package_quality",
                f"The {package.size.replace('_', ' ')} block does not print well at any "
                "reader age. The longest content must fit and typical content must pass "
                "Studio's print-quality checks.",
                *details,
            )
        report = {"trims": measured, "fixture": "maximum", "age_bands": supported,
                  "quality": quality}
        if previews:
            report["previews"] = images
        return report

    def _new_block_package(self, payload: str | dict):
        """Validate a pasted package and its version before any print test."""
        from .block_packages import BlockPackageValidationError, validate_block_package

        icons, pictures, fonts = self._block_package_inventory()
        try:
            package = validate_block_package(
                payload, available_icons=icons, available_pictures=pictures,
                available_fonts=fonts,
            )
        except BlockPackageValidationError as exc:
            details = tuple(
                f"{item.path}: {item.message}" + (f" Hint: {item.hint}" if item.hint else "")
                for item in exc.diagnostics
            )
            raise _error("invalid_block_package", "This block package needs correction.", *details) from None
        self._check_next_version(package)
        return package

    def _check_next_version(self, package) -> None:
        """Refuse a package that is not the next version of its block."""
        expected = self.store.next_version("block", package.id)
        if package.version != expected:
            raise _error(
                "block_package_version",
                f"This package says version {package.version}, but {package.id} must be version {expected}.",
                "Generate a fresh prompt so the model receives the correct version.",
            )

    def grid_preview(self, block_id: str, grid: Any) -> dict:
        """A block's parts on the dot grid, and the package for its next version.

        ``grid`` is a classic block's ``grid`` (parts to move) or an AI
        block's whole ``dot_grid`` piece.  Nothing is saved: the returned
        package goes through the ordinary Block Lab preview, print test and
        approval.
        """
        from .block_grid import (check, dot_grid_nodes, package_preview, shape_problems,
                                 supports, svg)
        from .block_packages import BlockPackageValidationError, validate_block_package
        from .classic_blocks import CLASSIC_PREFIX, classic_package, fixtures

        records = [record for record in self.store.list("block") if record["id"] == block_id]
        classic = block_id.removeprefix(CLASSIC_PREFIX)
        is_classic = block_id.startswith(CLASSIC_PREFIX) and supports(classic)
        if records:
            base = max(records, key=lambda record: record["version"])["spec"]
        elif is_classic:
            base = classic_package(classic)
        else:
            raise _error("grid_unsupported", "This block cannot use the dot grid.")
        package = json.loads(json.dumps(base))
        package["version"] = self.store.next_version("block", block_id)
        result = {"id": block_id, "label": base.get("label", block_id), "problems": [],
                  "examples": [], "version": package["version"]}
        if is_classic:
            problems = shape_problems(classic, grid)
            if problems:
                return {**result, "problems": problems}
            samples = fixtures(classic)
            result["examples"] = [{"name": name, "problems": check(classic, samples[name], grid),
                                   "svg": svg(classic, samples[name], grid, dots=True)}
                                  for name in ("normal", "maximum")]
            package["layout"] = {**package["layout"], "grid": grid}
        else:
            nodes = list(dot_grid_nodes(package.get("layout")))
            if not nodes:
                raise _error("grid_unsupported", "This block does not use the dot grid.")
            if not isinstance(grid, dict) or grid.get("type") != "dot_grid":
                return {**result, "problems": ['The grid must be a dot_grid piece: '
                                               '{"type": "dot_grid", "columns", "rows", "items"}.']}
            nodes[0].clear()
            nodes[0].update(grid)
            icons, pictures, fonts = self._block_package_inventory()
            try:
                validate_block_package(package, available_icons=icons,
                                       available_pictures=pictures, available_fonts=fonts)
            except BlockPackageValidationError as exc:
                layout_problems = [item.message for item in exc.diagnostics
                                   if item.path.startswith("$.layout")]
                if layout_problems or not package_preview(package):
                    return {**result, "problems": layout_problems or
                            [item.message for item in exc.diagnostics][:5]}
            result["examples"] = package_preview(package)
        result["package"] = json.dumps(package, ensure_ascii=False, indent=2)
        return result

    def preview_block_package(self, payload: str | dict) -> dict:
        """Print-test a pasted package and return pictures of it; nothing is saved.

        Unlike saving, a block that fails every age still returns its preview
        and the reasons, so the problem can be seen and sent back to the AI.
        """
        from .block_checks import rules_summary

        package = self._new_block_package(payload)
        proof = self._proof_block_package(package, previews=True, require_fit=False,
                                          new_block=True)
        return {
            "rules": rules_summary(package.manifest()),
            "id": package.id, "version": package.version, "label": package.label,
            "size": package.size, "units": package.units, "fingerprint": package.fingerprint,
            "age_bands": proof["age_bands"], "quality": proof["quality"],
            "previews": proof["previews"], "can_save": bool(proof["age_bands"]),
        }

    def publish_block_package(self, payload: str | dict, *,
                              approved_fingerprint: str | None = None) -> dict:
        """Validate, measure, and save an immutable V2 package for format use.

        ``approved_fingerprint`` is the package the user approved in the
        preview; a different package is refused rather than saved.
        """
        package = self._new_block_package(payload)
        if approved_fingerprint is not None and approved_fingerprint != package.fingerprint:
            raise _error("block_package_not_approved",
                         "This package changed after its preview was approved.",
                         "Test and preview it again before saving.")
        with self.lifecycle():
            self._check_next_version(package)
            proof = self._proof_block_package(package, new_block=True)
            proof_evidence = {
                "schema": 1,
                "kind": "workbook-block-private-proof",
                "package_fingerprint": package.fingerprint,
                "implementation_sha256": self.implementation_sha256,
                "report": proof,
            }
            record = self.store.publish(
                "block", package.id, package.label, package.manifest(),
                proof=proof_evidence,
            )
            record = self.store.set_enabled("block", package.id, record["version"], False)
            return {**self._with_activity(record), "package": {
                "size": package.size, "units": package.units,
                "fingerprint": package.fingerprint, "proof": record["proof"]["report"],
            }}

    def verified_block_package(self, definition_id: str, version: int, *,
                               for_existing: bool = False):
        """Load a V2 package only when its immutable private proof is current.

        Book Format selection should use this boundary rather than trusting a
        catalogue flag or the transient response returned when the package was
        first imported.
        """
        from .block_packages import BlockPackageValidationError, validate_block_package

        memo = getattr(self._reading, "memo", None)
        if memo is not None:
            if "blocks" not in memo:
                memo["blocks"] = {(item["id"], item["version"]): item
                                  for item in self.store.list("block")}
            record = memo["blocks"].get((definition_id, version))
            if record is None:
                record = self.store.get("block", definition_id, version)
        else:
            record = self.store.get("block", definition_id, version)
        icons, pictures, fonts = self._block_package_inventory(include_disabled=for_existing)
        cache_key = (definition_id, version, record.get("sha256"),
                     frozenset(icons), frozenset(pictures), frozenset(fonts))
        package = self._package_cache.get(cache_key)
        if package is None:
            try:
                package = validate_block_package(
                    record["spec"], available_icons=icons, available_pictures=pictures,
                    available_fonts=fonts,
                )
            except BlockPackageValidationError as exc:
                raise _error(
                    "block_package_needs_retest",
                    "This block package is no longer valid for the available assets.",
                    *(f"{item.path}: {item.message}" for item in exc.diagnostics),
                ) from None
            if len(self._package_cache) > 2000:
                self._package_cache.clear()
            self._package_cache[cache_key] = package
        proof = record.get("proof")
        expected_fields = {
            "schema", "kind", "package_fingerprint",
            "implementation_sha256", "report",
        }
        if (not isinstance(proof, dict) or set(proof) != expected_fields
                or proof.get("schema") != 1
                or proof.get("kind") != "workbook-block-private-proof"
                or proof.get("package_fingerprint") != package.fingerprint
                or not isinstance(proof.get("report"), dict)):
            raise _error(
                "block_package_needs_retest",
                "This block package needs a new private print test before it can be used.",
            )
        activation = record.get("activation")
        current_retest = bool(
            record.get("enabled") is True
            and isinstance(activation, dict)
            and activation.get("definition_sha256") == record.get("sha256")
            and activation.get("implementation_sha256") == self.implementation_sha256
        )
        if (not for_existing
                and proof.get("implementation_sha256") != self.implementation_sha256
                and not current_retest):
            raise _error(
                "block_package_needs_retest",
                "This block package needs a new private print test before it can be used in a new format.",
            )
        return package

    def install_classic_blocks(self) -> dict:
        """Add the original engine's classic blocks that fit the current design."""
        from .classic_blocks import classic_package, sizes

        return self._install_packages(classic_package(block_id) for block_id in sorted(sizes()))

    def install_starter_blocks(self) -> dict:
        """Add every Studio starter block not already in the library."""
        from .starter_blocks import starter_blocks

        return self._install_packages(starter_blocks())

    def _install_packages(self, packages) -> dict:
        """Publish ready-made packages whose IDs the library does not have yet.

        Each one goes through ``publish_block_package``: the same validation
        and every-age print proof as a pasted Block Lab package.  An ID the
        library already has is left alone, so user versions win.
        """
        existing = {record["id"] for record in self.store.list("block")}
        installed, skipped = [], []
        for package in packages:
            if package["id"] in existing:
                skipped.append(package["id"])
                continue
            # A removed block keeps its old version numbers reserved, so a
            # reinstall takes the next free version instead of version 1.
            package = {**package, "version": self.store.next_version("block", package["id"])}
            self.publish_block_package(package)
            installed.append(package["id"])
        return {"installed": installed, "skipped": skipped}

    def block_age_bands(self, record: dict) -> list[str] | None:
        """Reader age bands a block's current print proof fits, if recorded."""
        activation = record.get("activation")
        if (isinstance(activation, dict)
                and activation.get("definition_sha256") == record.get("sha256")
                and activation.get("implementation_sha256") == self.implementation_sha256
                and isinstance(activation.get("age_bands"), list)):
            return list(activation["age_bands"])
        proof = record.get("proof")
        report = proof.get("report") if isinstance(proof, dict) else None
        if (isinstance(proof, dict)
                and proof.get("implementation_sha256") == self.implementation_sha256
                and isinstance(report, dict) and isinstance(report.get("age_bands"), list)):
            return list(report["age_bands"])
        return None

    def _check_format_age_band(self, spec: dict, inventory: dict) -> None:
        """Refuse a format whose blocks were proved not to fit its readers."""
        from .format_v2_design import DEFAULT_AGE_BAND

        page_model = spec.get("page_model") if isinstance(spec, dict) else None
        if not isinstance(page_model, dict) or page_model.get("layout_revision", 1) == 1:
            return
        band = page_model.get("age_band", DEFAULT_AGE_BAND)
        problems = []
        for entry in spec.get("blocks", []) if isinstance(spec.get("blocks"), list) else []:
            try:
                key = (entry["ref"]["id"], entry["ref"]["version"])
                record = inventory["available_blocks"][key]["record"]
            except (KeyError, TypeError):
                continue    # schema validation reports unknown blocks
            bands = self.block_age_bands(record)
            if bands is not None and band not in bands:
                fits = ", ".join(bands) if bands else "no reader age"
                problems.append(f"{record.get('label', key[0])} fits ages {fits}.")
        if problems:
            raise _error(
                "format_block_age_band",
                f"Some blocks are too full for readers aged {band}.",
                *problems,
                "Choose an older reader age, or make a new version of those blocks with "
                "less content for this age.",
            )

    def retest_block_package(self, definition_id: str, version: int) -> dict:
        """Re-prove one immutable Block Lab package after the renderer changes.

        The saved definition and version never change.  A sidecar receipt binds
        the successful proof to those exact bytes and the current proof code.
        """
        from .block_packages import BlockPackageValidationError, validate_block_package

        with self.lifecycle():
            record = self.store.get("block", definition_id, version)
            if record.get("spec", {}).get("schema_version") != 2:
                raise _error(
                    "block_package_not_retestable",
                    "Only blocks created in Block Lab can use this print test.",
                )
            icons, pictures, fonts = self._block_package_inventory()
            try:
                package = validate_block_package(
                    record["spec"], available_icons=icons,
                    available_pictures=pictures, available_fonts=fonts,
                )
            except BlockPackageValidationError as exc:
                raise _error(
                    "block_package_needs_retest",
                    "This block cannot be retested until its required resources are available.",
                    *(f"{item.path}: {item.message}" for item in exc.diagnostics),
                ) from None
            proof = self._proof_block_package(package)
            self.store.write_activation(
                "block", definition_id, version,
                definition_sha256=record["sha256"],
                implementation_sha256=self.implementation_sha256,
                age_bands=proof.get("age_bands"),
            )
            activated = self.store.set_enabled(
                "block", definition_id, version, True,
            )
            return {
                **self._with_activity(activated),
                "available_for_formats": True,
                "package": {
                    "size": package.size, "units": package.units,
                    "fingerprint": package.fingerprint, "proof": proof,
                },
            }

    @staticmethod
    def _matching_identity(kind: str, definition_id: str, label: str, spec: dict) -> None:
        if not isinstance(spec, dict):
            raise _error("invalid_library_definition", "The definition must be an object.")
        if kind in ("icon", "block") and spec.get("id") != definition_id:
            raise _error("invalid_library_definition", "The definition ID does not match its settings.")
        if kind == "icon" and spec.get("label") != label:
            raise _error("invalid_library_definition", "The icon label does not match its settings.")

    def _check_enabled_references(self, spec: dict) -> None:
        for kind, field in (("block", "blocks"), ("icon", "icons")):
            values = spec.get(field)
            if not isinstance(values, list):
                raise _error("invalid_library_definition", f"Choose {field} for this category.")
            for ref in values:
                if not isinstance(ref, dict) or set(ref) != {"id", "version"}:
                    raise _error("invalid_library_definition", f"A {kind} reference is incomplete.")
                record = self.store.get(kind, ref["id"], ref["version"])
                if not self._active(record):
                    raise _error("library_dependency_disabled",
                                 f"Test and activate {kind} {ref['id']} version {ref['version']} first.")

    @staticmethod
    def _proof_components(definitions, specs: list[dict], icon_pack: GuidedIconPack,
                          icon_credits: list[dict]) -> None:
        from .guided_catalog import proof_category

        blocks = BlockRegistry(tuple(definitions))
        manifest = {
            "id": "guided-library-proof", "version": 1,
            "sha256": "0" * 64, "description": "Private definition proof",
            "theme": {"heading_color": "#111111", "rule_color": "#333333"},
            "blocks": [{"id": spec["id"], "version": 1,
                        "sha256": "0" * 64, "spec": spec} for spec in specs],
            "icons": [{"id": icon_id, "version": 1, "sha256": "0" * 64}
                      for icon_id in icon_pack.ids],
            "icon_credits": icon_credits,
        }
        runtime = GuidedRuntime(blocks, icon_pack, manifest)
        category = CategoryDefinition(
            id="guided-library-proof", version=1, label="Private definition proof",
            engine_id="guided-structured", engine_version=1,
            compatible_styles=(("guided-library-proof-style", 1),), runtime=runtime,
            description="Private definition proof",
        )
        style = StyleDefinition(
            id="guided-library-proof-style", version=1, label="Private definition proof",
            compatible_categories=(category.key,), book_factory=GuidedBook,
        )
        proof_category(category, style)

    def _proof_icon(self, icon_id: str, label: str, spec: dict) -> None:
        """Print-test one icon in a private icon-count block."""
        pack = GuidedIconPack((spec,))
        proof_spec = {
            "id": "icon-proof", "order": 1, "template": "icon-count",
            "settings": {"icon": icon_id, "max_icons": 12,
                         "layout": "grid", "max_question_chars": 100},
        }
        self._proof_components(
            (compile_block(proof_spec, pack),), [proof_spec], pack,
            [{"id": icon_id, "label": label, "license": spec["license"],
              "attribution": spec.get("attribution", ""),
              "source": spec.get("source", "")}],
        )

    def _proof_guided_block(self, spec: dict) -> None:
        """Print-test one guided block with the active icon its settings name, if any."""
        icon_id = spec.get("settings", {}).get("icon") if isinstance(spec.get("settings"), dict) else None
        pack = self._enabled_icons(icon_id) if icon_id is not None else None
        effective_pack = pack or GuidedIconPack(())
        definition = compile_block(spec, pack)
        self._proof_components((definition,), [spec], effective_pack, [])

    def publish(self, kind: str, definition_id: str, label: str, spec: dict) -> dict:
        from .guided_catalog import compile_category, proof_category

        with self.lifecycle():
            self._matching_identity(kind, definition_id, label, spec)
            if kind == "icon":
                self._ensure_custom_icon_id(definition_id)
                self._proof_icon(definition_id, label, spec)
            elif kind == "block":
                self._proof_guided_block(spec)
            elif kind == "category":
                if any(key[0] == definition_id for key in self.base_registry.categories):
                    raise _error("library_name_reserved", "Choose a category ID different from built-in formats.")
                if any(record["id"] == definition_id
                       for record in self.format_store.list("format")):
                    raise _error(
                        "library_name_reserved",
                        "Choose a category ID different from installed Book Formats.",
                    )
                style_id = f"guided-{definition_id}"
                if any(key[0] == style_id for key in self.base_registry.styles):
                    raise _error("library_name_reserved", "Choose another category ID; its print style name is reserved.")
                self._check_enabled_references(spec)
                upcoming = 1 + max((record["version"] for record in self.store.list("category")
                                    if record["id"] == definition_id), default=0)
                candidate = {"id": definition_id, "version": upcoming,
                             "label": label, "spec": spec, "sha256": "0" * 64}
                category, style = compile_category(candidate, self.store)
                proof_category(category, style)
            else:
                raise _error("invalid_library_kind", "Choose icons, blocks, or categories.")
            return self._activate(self.store.publish(kind, definition_id, label, spec))

    def set_enabled(self, kind: str, definition_id: str, version: int,
                    enabled: bool) -> dict:
        from .guided_catalog import compile_category, proof_category

        with self.lifecycle():
            record = self.store.get(kind, definition_id, version)
            if not enabled and kind in ("block", "icon"):
                field = "blocks" if kind == "block" else "icons"
                for category_record in self.store.list("category"):
                    if (category_record["enabled"] and any(
                        ref == {"id": definition_id, "version": version}
                        for ref in category_record["spec"].get(field, [])
                    )):
                        raise _error(
                            "library_definition_in_use",
                            f"Disable category {category_record['label']} first; it uses this {kind} version.",
                        )
            if enabled:
                if kind == "icon":
                    self._proof_icon(definition_id, record["label"], record["spec"])
                elif kind == "block":
                    self._proof_guided_block(record["spec"])
                else:
                    self._check_enabled_references(record["spec"])
                    category, style = compile_category(record, self.store)
                    proof_category(category, style)
                self._activate(record)
            return self._with_activity(
                self.store.set_enabled(kind, definition_id, version, enabled)
            )

    def _project_uses_category(self, definition_id: str, version: int) -> bool:
        if not self.projects_root.is_dir():
            return False
        for child in self.projects_root.iterdir():
            if child.name.startswith(".") or not child.is_dir():
                continue
            path = child / "meta.json"
            if not path.is_file():
                continue
            try:
                meta = json.loads(path.read_text(encoding="utf-8"))
                category = meta.get("studio", {}).get("category", {})
            except (OSError, ValueError, AttributeError):
                raise _error("library_dependency_unknown",
                             "A book's details cannot be checked; no definition was removed.") from None
            if (isinstance(category, dict)
                    and category.get("id") == definition_id
                    and category.get("version") == version):
                return True
        return False

    def set_picture_enabled(self, definition_id: str, version: int,
                            enabled: bool) -> dict:
        """Change future-design visibility without changing a picture version."""
        with self.lifecycle():
            record = self.format_store.get("asset", definition_id, version)
            if record.get("spec", {}).get("purpose") != "workbook-picture":
                raise _error("picture_not_found", "That workbook picture is not installed.")
            # Reading the blob verifies its immutable fingerprint before a
            # previously hidden version can be offered to new designs again.
            if enabled:
                self.format_store.read_blob("asset", definition_id, version)
            return self.format_store.set_picture_enabled(
                definition_id, version, enabled,
            )

    def delete_picture(self, definition_id: str, version: int) -> bool:
        """Remove only a picture with no immutable block/format dependency."""
        target = {"id": definition_id, "version": version}
        with self.lifecycle():
            if self.format_store.picture_deletion_interrupted(definition_id, version):
                return self.format_store.delete_picture(
                    definition_id, version, approved=True,
                )
            try:
                record = self.format_store.get("asset", definition_id, version)
            except StudioError as exc:
                if exc.code == "format_store_missing":
                    # The store distinguishes a completed tombstoned delete
                    # (idempotent False) from an identity that never existed.
                    return self.format_store.delete_picture(
                        definition_id, version, approved=True,
                    )
                raise
            if record.get("spec", {}).get("purpose") != "workbook-picture":
                raise _error("picture_not_found", "That asset is not a workbook picture.")

            for block in self.store.list("block"):
                spec = block.get("spec")
                assets = spec.get("assets", {}) if isinstance(spec, dict) else None
                # Blocks made before pictures existed (and icon-only blocks)
                # have no picture list: they use no pictures.
                refs = assets.get("pictures", []) if isinstance(assets, dict) else None
                if not isinstance(refs, list):
                    raise _error(
                        "library_dependency_unknown",
                        "A block's picture dependencies cannot be checked; no picture was removed.",
                    )
                if target in refs:
                    raise _error(
                        "library_definition_in_use",
                        f"Block {block['label']} v{block['version']} uses this picture version. "
                        "Disable the picture or remove the block first.",
                    )

            for format_record in self.format_store.list("format"):
                spec = format_record.get("spec")
                refs = spec.get("pictures") if isinstance(spec, dict) else None
                if not isinstance(refs, list):
                    raise _error(
                        "library_dependency_unknown",
                        "A Book Format's picture dependencies cannot be checked; no picture was removed.",
                    )
                if target in refs:
                    raise _error(
                        "library_definition_in_use",
                        f"Book Format {format_record['label']} v{format_record['version']} uses "
                        "this picture version. Disable it instead of removing it.",
                    )
            return self.format_store.delete_picture(
                definition_id, version, approved=True,
            )

    def delete(self, kind: str, definition_id: str, version: int) -> bool:
        with self.lifecycle():
            # A prior checked deletion may have crashed after its tombstone was
            # made durable but before unlink. No cooperative mutation can pass
            # that fail-closed overlap, so finish that exact operation first.
            if self.store.deletion_interrupted(kind, definition_id, version):
                return self.store.delete(kind, definition_id, version, approved=True)
            self.store.get(kind, definition_id, version)
            if kind == "category":
                if self._project_uses_category(definition_id, version):
                    raise _error("library_definition_in_use",
                                 "A book uses this category version. Disable it instead of removing it.")
            else:
                field = "blocks" if kind == "block" else "icons"
                for category in self.store.list("category"):
                    refs = category["spec"].get(field)
                    if not isinstance(refs, list):
                        raise _error("library_dependency_unknown",
                                     "A category's dependencies cannot be checked; no definition was removed.")
                    if any(ref == {"id": definition_id, "version": version} for ref in refs):
                        raise _error("library_definition_in_use",
                                     f"A category uses this {kind} version. Disable it instead of removing it.")
                # V2 manifests pin exact dependencies for both active and
                # hidden formats.  A hidden format may still belong to an
                # existing book, so removal is never allowed while any
                # immutable format version references it.
                for format_record in self.format_store.list("format"):
                    format_spec = format_record.get("spec")
                    entries = format_spec.get(field) if isinstance(format_spec, dict) else None
                    if not isinstance(entries, list):
                        raise _error(
                            "library_dependency_unknown",
                            "A Book Format's dependencies cannot be checked; no definition was removed.",
                        )
                    if kind == "block":
                        used = any(
                            isinstance(entry, dict)
                            and entry.get("ref") == {
                                "id": definition_id, "version": version,
                            }
                            for entry in entries
                        )
                    else:
                        used = any(entry == {"id": definition_id, "version": version}
                                   for entry in entries)
                    if used:
                        raise _error(
                            "library_definition_in_use",
                            f"Book Format {format_record['label']} v{format_record['version']} "
                            f"uses this {kind} version. Hide it instead of removing it.",
                        )
            return self.store.delete(kind, definition_id, version, approved=True)

    def registry(self) -> DefinitionRegistry:
        with self._one_snapshot():
            return self._registry()

    def _registry(self) -> DefinitionRegistry:
        from .guided_catalog import compile_category
        from .format_v2_catalog import compile_format_record

        categories = [category for key, category in self.base_registry.categories.items()
                      if key != ("legacy-workbook", 1)]
        styles = [style for key, style in self.base_registry.styles.items()
                  if key != ("legacy-monochrome-comic-neue", 1)]
        diagnostics: dict[str, str] = {}
        try:
            records = self.store.list("category")
        except StudioError as exc:
            diagnostics["library"] = exc.message
            self.diagnostics = diagnostics
            return DefinitionRegistry(categories=categories, styles=styles)
        for record in records:
            try:
                category, style = compile_category(record, self.store)
                categories.append(category)
                styles.append(style)
            except (StudioError, ValueError, TypeError, KeyError) as exc:
                diagnostics[f"{record['id']}@{record['version']}"] = str(exc)
        try:
            format_records = self.format_store.list("format")
        except StudioError as exc:
            diagnostics["book_formats_v2"] = exc.message
            format_records = []
        for record in format_records:
            try:
                category, style = compile_format_record(
                    record, self, self.format_store,
                )
                if any(item.id == category.id and item.version == category.version
                       for item in categories):
                    raise ValueError("a category with this ID and version is already installed")
                if any(item.id == style.id and item.version == style.version
                       for item in styles):
                    raise ValueError("a print style with this ID and version is already installed")
                categories.append(category)
                styles.append(style)
            except (StudioError, OSError, ValueError, TypeError, KeyError) as exc:
                diagnostics[f"format:{record['id']}@{record['version']}"] = str(exc)
        self.diagnostics = diagnostics
        return DefinitionRegistry(categories=categories, styles=styles)

    def public_catalog(self, registry: DefinitionRegistry) -> dict:
        with self._one_snapshot():
            return self._public_catalog(registry)

    def _public_catalog(self, registry: DefinitionRegistry) -> dict:
        catalog = registry.public_catalog()
        try:
            records = self.store.list("category")
        except StudioError as exc:
            self.diagnostics["library"] = exc.message
            return catalog
        enabled = {(record["id"], record["version"])
                   for record in records if self._active(record)}
        guided_ids = {record["id"] for record in records}
        catalog["categories"] = [category for category in catalog["categories"]
                                 if category["id"] not in guided_ids
                                 or (category["id"], category["version"]) in enabled]
        try:
            format_records = self.format_store.list("format")
        except StudioError as exc:
            self.diagnostics["book_formats_v2"] = exc.message
            format_records = []
        format_ids = {record["id"] for record in format_records}
        active_formats = {
            (record["id"], record["version"])
            for record in format_records if self._format_active(record)
        }
        catalog["categories"] = [
            category for category in catalog["categories"]
            if category["id"] not in format_ids
            or (category["id"], category["version"]) in active_formats
        ]
        visible_styles = {(style["id"], style["version"])
                          for category in catalog["categories"]
                          for style in category["styles"]}
        catalog["styles"] = [style for style in catalog["styles"]
                             if (style["id"], style["version"]) in visible_styles]
        return catalog

    def ensure_available(self, category_id: str, version: int) -> None:
        if (category_id, version) in self.base_registry.categories:
            return
        for record in self.store.list("category"):
            if (record["id"], record["version"]) == (category_id, version):
                if not record["enabled"]:
                    raise _error("category_disabled",
                                 "This category is hidden from new books. Enable it in Library first.")
                if not self._active(record):
                    raise _error("category_needs_retest",
                                 "This category must pass its private print test again before a new book can use it.")
                return
        try:
            record = self.format_store.get("format", category_id, version)
        except StudioError as exc:
            if exc.code != "format_store_missing":
                raise
        else:
            activation = self.format_store.activation(category_id, version)
            if not activation or activation.get("enabled") is not True:
                raise _error("category_disabled",
                             "This Book Format is hidden from new books. Enable it in Library first.")
            if not self._format_active(record):
                raise _error("category_needs_retest",
                             "This Book Format must pass its private print test again before a new book can use it.")
            return
        raise _error("unsupported_category_version",
                     "This category version is not installed. Choose an available book format.")
