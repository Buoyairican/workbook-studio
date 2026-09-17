"""Immutable, versioned extension registry for Studio book definitions.

An extension is one Python module in ``workbook_studio/extensions`` exporting
``CATEGORIES`` and/or ``STYLES`` tuples. It cannot mutate the v1 legacy
definition. New category versions own their complete workflow adapter; new
styles may reuse an existing category's accepted JSON contract.
"""
from __future__ import annotations

import importlib
import hashlib
import inspect
import json
import pkgutil
from dataclasses import dataclass
from types import ModuleType
from typing import Callable, Protocol

from kidsbook.render import Book

from .models import BookSpec, ProjectSnapshot, Stage, StudioError


LEGACY_CATEGORY_ID = "legacy-workbook"
LEGACY_CATEGORY_VERSION = 1
LEGACY_STYLE_ID = "legacy-monochrome-comic-neue"
LEGACY_STYLE_VERSION = 1


class CategoryRuntime(Protocol):
    """Complete workflow for a nonlegacy category, kept in its own module."""

    def validate_spec(self, spec: BookSpec) -> None: ...
    def create_project(self, service, spec: BookSpec) -> ProjectSnapshot: ...
    def snapshot(self, service, path, meta: dict) -> ProjectSnapshot: ...
    def get_prompt(self, service, project, stage: Stage | str,
                   *, batch_number: int | None = None) -> str: ...
    def accept_response(self, service, project, stage: Stage | str, payload,
                        *, batch_number: int | None = None) -> ProjectSnapshot: ...
    def validate_build(self, service, project): ...
    def build_pdf(self, service, project, progress=None): ...
    def generation_settings(self, stage: Stage) -> tuple[str, int, float]: ...
    def fingerprint(self) -> str: ...


@dataclass(frozen=True)
class FieldDefinition:
    name: str
    label: str
    kind: str = "text"  # text, number, or select
    required: bool = False
    placeholder: str = ""
    options: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class CategoryDefinition:
    id: str
    version: int
    label: str
    engine_id: str
    engine_version: int
    compatible_styles: tuple[tuple[str, int], ...]
    runtime: CategoryRuntime | None = None
    description: str = ""
    fields: tuple[FieldDefinition, ...] = ()

    @property
    def key(self) -> tuple[str, int]:
        return self.id, self.version


@dataclass(frozen=True)
class StyleDefinition:
    id: str
    version: int
    label: str
    compatible_categories: tuple[tuple[str, int], ...]
    book_factory: Callable = Book
    description: str = ""

    @property
    def key(self) -> tuple[str, int]:
        return self.id, self.version


LEGACY_CATEGORY = CategoryDefinition(
    id=LEGACY_CATEGORY_ID,
    version=LEGACY_CATEGORY_VERSION,
    label="Classic activity workbook",
    engine_id=LEGACY_CATEGORY_ID,
    engine_version=LEGACY_CATEGORY_VERSION,
    compatible_styles=((LEGACY_STYLE_ID, LEGACY_STYLE_VERSION),),
    description="The original workbook format; its prompts and renderer are frozen.",
)
LEGACY_STYLE = StyleDefinition(
    id=LEGACY_STYLE_ID,
    version=LEGACY_STYLE_VERSION,
    label="Classic monochrome · Comic Neue",
    compatible_categories=((LEGACY_CATEGORY_ID, LEGACY_CATEGORY_VERSION),),
    description="The original print layout, unchanged.",
)


def _valid_identifier(value: str) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and all(char.isascii() and (char.isalnum() or char in "-_")
                for char in value)
    )


class DefinitionRegistry:
    def __init__(self, categories=(), styles=()):
        self.categories: dict[tuple[str, int], CategoryDefinition] = {}
        self.styles: dict[tuple[str, int], StyleDefinition] = {}
        for category in (LEGACY_CATEGORY, *categories):
            if not isinstance(category, CategoryDefinition):
                raise ValueError("category extensions must be CategoryDefinition objects")
            if (not _valid_identifier(category.id)
                    or type(category.version) is not int or category.version < 1
                    or not _valid_identifier(category.engine_id)
                    or type(category.engine_version) is not int
                    or category.engine_version < 1):
                raise ValueError("invalid category identifier or version")
            if category.key in self.categories:
                raise ValueError(f"duplicate category version: {category.key}")
            if category.key != LEGACY_CATEGORY.key:
                required = (
                    "validate_spec", "create_project", "snapshot", "get_prompt", "accept_response",
                    "validate_build", "build_pdf", "generation_settings",
                    "fingerprint",
                )
                if category.runtime is None or any(
                    not callable(getattr(category.runtime, name, None))
                    for name in required
                ):
                    raise ValueError(
                        f"category {category.key} needs a complete workflow adapter"
                    )
            names = set()
            for field in category.fields:
                if (not isinstance(field, FieldDefinition)
                        or not _valid_identifier(field.name)
                        or not isinstance(field.label, str) or not field.label
                        or field.kind not in ("text", "number", "select")
                        or (field.kind == "select" and not field.options)
                        or field.name in names):
                    raise ValueError(f"invalid or duplicate field in {category.key}")
                if any(
                    not isinstance(option, tuple) or len(option) != 2
                    or not all(isinstance(value, str) and value for value in option)
                    for option in field.options
                ):
                    raise ValueError(f"invalid options for {field.name}")
                names.add(field.name)
            self.categories[category.key] = category
        for style in (LEGACY_STYLE, *styles):
            if not isinstance(style, StyleDefinition):
                raise ValueError("style extensions must be StyleDefinition objects")
            if (not _valid_identifier(style.id)
                    or type(style.version) is not int or style.version < 1
                    or not callable(style.book_factory)):
                raise ValueError("invalid style identifier, version, or book factory")
            if style.key in self.styles:
                raise ValueError(f"duplicate style version: {style.key}")
            self.styles[style.key] = style
        for category in self.categories.values():
            for style_key in category.compatible_styles:
                if style_key not in self.styles:
                    raise ValueError(
                        f"category {category.key} references missing style {style_key}"
                    )
        for style in self.styles.values():
            for category_key in style.compatible_categories:
                if category_key not in self.categories:
                    raise ValueError(
                        f"style {style.key} references missing category {category_key}"
                    )
        for category in self.categories.values():
            if not any(self.compatible(category, style)
                       for style in self.styles.values()):
                raise ValueError(f"category {category.key} has no compatible style")
        for style in self.styles.values():
            if not any(self.compatible(category, style)
                       for category in self.categories.values()):
                raise ValueError(f"style {style.key} has no compatible category")

    @staticmethod
    def compatible(category: CategoryDefinition, style: StyleDefinition) -> bool:
        # One new definition may opt into an existing pinned definition without
        # editing that existing definition's declared compatibility set.
        return (style.key in category.compatible_styles
                or category.key in style.compatible_categories)

    def category(self, id: str, version: int) -> CategoryDefinition:
        if type(version) is not int:
            raise StudioError(
                "unsupported_category_version",
                "This book's category version is not installed. Its files remain untouched.",
            )
        try:
            return self.categories[id, version]
        except (KeyError, TypeError):
            raise StudioError(
                "unsupported_category_version",
                "This book's category version is not installed. Its files remain untouched.",
            ) from None

    def style(self, id: str, version: int) -> StyleDefinition:
        if type(version) is not int:
            raise StudioError(
                "unsupported_style_version",
                "This book's visual style version is not installed. Its files remain untouched.",
            )
        try:
            return self.styles[id, version]
        except (KeyError, TypeError):
            raise StudioError(
                "unsupported_style_version",
                "This book's visual style version is not installed. Its files remain untouched.",
            ) from None

    def pair(self, category_id: str, category_version: int,
             style_id: str, style_version: int
             ) -> tuple[CategoryDefinition, StyleDefinition]:
        category = self.category(category_id, category_version)
        style = self.style(style_id, style_version)
        if not self.compatible(category, style):
            raise StudioError(
                "incompatible_definition",
                "That book category and visual style cannot be used together.",
            )
        return category, style

    @staticmethod
    def _fingerprint(manifest: dict, implementation) -> str:
        source = inspect.getsourcefile(implementation)
        if not source:
            raise ValueError("extension implementation must have a source file")
        digest = hashlib.sha256()
        digest.update(json.dumps(manifest, sort_keys=True).encode("utf-8"))
        with open(source, "rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def fingerprints(self, category: CategoryDefinition,
                     style: StyleDefinition) -> dict[str, str]:
        category_manifest = {
            "id": category.id, "version": category.version,
            "engine_id": category.engine_id,
            "engine_version": category.engine_version,
            "compatible_styles": category.compatible_styles,
            "fields": [field.__dict__ for field in category.fields],
            "runtime_fingerprint": (
                category.runtime.fingerprint()
                if category.runtime is not None else None
            ),
        }
        style_manifest = {
            "id": style.id, "version": style.version,
            "compatible_categories": style.compatible_categories,
        }
        return {
            "category": (
                "legacy-workbook@1"
                if category.key == LEGACY_CATEGORY.key else
                self._fingerprint(category_manifest, type(category.runtime))
            ),
            "style": (
                "legacy-monochrome-comic-neue@1"
                if style.key == LEGACY_STYLE.key else
                self._fingerprint(style_manifest, style.book_factory)
            ),
        }

    def public_catalog(self) -> dict:
        return {
            "categories": [
                {"id": item.id, "version": item.version, "label": item.label,
                 "description": item.description,
                 "fields": [
                     {"name": field.name, "label": field.label,
                      "kind": field.kind, "required": field.required,
                      "placeholder": field.placeholder,
                      "options": [{"value": value, "label": label}
                                  for value, label in field.options]}
                     for field in item.fields
                 ],
                 "styles": [{"id": style.id, "version": style.version}
                            for style in self.styles.values()
                            if self.compatible(item, style)]}
                for item in self.categories.values()
            ],
            "styles": [
                {"id": item.id, "version": item.version, "label": item.label,
                 "description": item.description}
                for item in self.styles.values()
            ],
        }


def _extension_modules() -> tuple[ModuleType, ...]:
    from . import extensions

    return tuple(
        importlib.import_module(f"{extensions.__name__}.{entry.name}")
        for entry in sorted(pkgutil.iter_modules(extensions.__path__),
                            key=lambda value: value.name)
        if not entry.name.startswith("_")
    )


def default_registry() -> DefinitionRegistry:
    modules = _extension_modules()
    return DefinitionRegistry(
        categories=tuple(item for module in modules
                         for item in getattr(module, "CATEGORIES", ())),
        styles=tuple(item for module in modules
                     for item in getattr(module, "STYLES", ())),
    )
