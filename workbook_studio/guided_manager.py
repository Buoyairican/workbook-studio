"""Application-facing management of the opt-in Guided Library.

The filesystem store is deliberately generic. This layer validates each
definition's domain contract, resolves exact versioned dependencies, runs the
private print proof before a category becomes selectable, and refuses removal
of definitions still needed by a book or another definition.
"""
from __future__ import annotations

import json
import hashlib
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .definitions import CategoryDefinition, DefinitionRegistry, StyleDefinition
from .extension_blocks import BlockRegistry
from .guided_blocks import compile_block
from .guided_icons import GuidedIconPack
from .guided_runtime import GuidedBook, GuidedRuntime
from .guided_store import GuidedStore
from .models import StudioError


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
    "workbook_studio/guided_manager.py",
    "workbook_studio/guided_runtime.py",
    "workbook_studio/extension_blocks.py",
    "workbook_studio/structured_runtime.py",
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
    return digest.hexdigest()


class GuidedManager:
    """Compile, prove, and expose external definitions without touching v1."""

    def __init__(self, projects_root: Path, base_registry: DefinitionRegistry):
        self.projects_root = projects_root.resolve()
        self.store = GuidedStore(self.projects_root / ".studio-library")
        self.base_registry = base_registry
        self._lock = threading.RLock()
        self.diagnostics: dict[str, str] = {}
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

    def catalog(self) -> dict:
        try:
            records = self.store.list()
        except StudioError as exc:
            self.diagnostics["library"] = exc.message
            records = []
        return {
            "icons": [self._with_activity(record) for record in records if record["kind"] == "icon"],
            "blocks": [self._with_activity(record) for record in records if record["kind"] == "block"],
            "categories": [self._with_activity(record) for record in records if record["kind"] == "category"],
            "templates": list(TEMPLATES),
            "diagnostics": dict(self.diagnostics),
        }

    def _enabled_icons(self, icon_id: str | None = None) -> GuidedIconPack:
        latest: dict[str, dict] = {}
        for record in self.store.list("icon"):
            if (self._active(record) and (icon_id is None or record["id"] == icon_id)
                    and record["version"] > latest.get(record["id"], {}).get("version", 0)):
                latest[record["id"]] = record
        return GuidedIconPack(record["spec"] for record in latest.values())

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

    def publish(self, kind: str, definition_id: str, label: str, spec: dict) -> dict:
        from .guided_catalog import compile_category, proof_category

        with self.lifecycle():
            self._matching_identity(kind, definition_id, label, spec)
            if kind == "icon":
                pack = GuidedIconPack((spec,))
                proof_spec = {
                    "id": "icon-proof", "order": 1, "template": "icon-count",
                    "settings": {"icon": definition_id, "max_icons": 12,
                                 "layout": "grid", "max_question_chars": 100},
                }
                definition = compile_block(proof_spec, pack)
                self._proof_components(
                    (definition,), [proof_spec], pack,
                    [{"id": definition_id, "label": label,
                      "license": spec["license"],
                      "attribution": spec.get("attribution", ""),
                      "source": spec.get("source", "")}],
                )
            elif kind == "block":
                icon_id = spec.get("settings", {}).get("icon") if isinstance(spec.get("settings"), dict) else None
                pack = self._enabled_icons(icon_id) if icon_id is not None else None
                effective_pack = pack or GuidedIconPack(())
                definition = compile_block(spec, pack)
                self._proof_components((definition,), [spec], effective_pack, [])
            elif kind == "category":
                if (definition_id, 1) in self.base_registry.categories or any(
                    key[0] == definition_id for key in self.base_registry.categories
                ):
                    raise _error("library_name_reserved", "Choose a category ID different from built-in formats.")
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
                    pack = GuidedIconPack((record["spec"],))
                    proof_spec = {
                        "id": "icon-proof", "order": 1, "template": "icon-count",
                        "settings": {"icon": definition_id, "max_icons": 12,
                                     "layout": "grid", "max_question_chars": 100},
                    }
                    self._proof_components(
                        (compile_block(proof_spec, pack),), [proof_spec], pack,
                        [{"id": definition_id, "label": record["label"],
                          "license": record["spec"]["license"],
                          "attribution": record["spec"].get("attribution", ""),
                          "source": record["spec"].get("source", "")}],
                    )
                elif kind == "block":
                    spec = record["spec"]
                    icon_id = spec.get("settings", {}).get("icon") if isinstance(spec.get("settings"), dict) else None
                    pack = self._enabled_icons(icon_id) if icon_id is not None else None
                    effective_pack = pack or GuidedIconPack(())
                    definition = compile_block(spec, pack)
                    self._proof_components((definition,), [spec], effective_pack, [])
                else:
                    self._check_enabled_references(record["spec"])
                    category, style = compile_category(record, self.store)
                    proof_category(category, style)
            if enabled:
                record = self._activate(record)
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
            return self.store.delete(kind, definition_id, version, approved=True)

    def registry(self) -> DefinitionRegistry:
        from .guided_catalog import compile_category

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
        self.diagnostics = diagnostics
        return DefinitionRegistry(categories=categories, styles=styles)

    def public_catalog(self, registry: DefinitionRegistry) -> dict:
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
        raise _error("unsupported_category_version",
                     "This category version is not installed. Choose an available book format.")
