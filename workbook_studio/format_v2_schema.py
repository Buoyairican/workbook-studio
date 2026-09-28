"""Closed, immutable schema boundary for version-2 Book Formats.

The module validates data only.  It deliberately does not dispatch to the
legacy renderer, touch the Guided V1 category schema, read files, or activate a
definition.  Catalog compilation and the private print proof can consume the
canonical manifest returned here after every exact dependency has resolved.

V2 pages have fifteen vertical units.  A block package owns exactly one of the
three public sizes (3, 5, or 15 units); runtime page validation can therefore
accept only five one-fifth blocks, three one-third blocks, or one full block.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .format_v2_design import AGE_BANDS, BLOCK_STYLES
from .format_v2_layout import CURRENT_LAYOUT_REVISION, LAYOUT_REVISIONS


SCHEMA_VERSION = 2
FORMAT_KIND = "workbook-format"
PAGE_UNITS = 15
BLOCK_SIZE_UNITS = {"one_fifth": 3, "one_third": 5, "full": 15}
LEGAL_BLOCK_UNITS = frozenset(BLOCK_SIZE_UNITS.values())
SUPPORTED_TRIMS = ("6x9", "8.5x11")
PROGRESSION_MODES = ("flat", "easy-to-hard", "custom")
TRUSTED_TITLE_TEMPLATES = ("centered", "centered-hero", "playful-grid")
BLOCK_FITS = ("fill", "fill-2", "fill-3", "fill-4")

_ID = re.compile(r"[a-z][a-z0-9-]{0,63}\Z", re.ASCII)
_ASSET_KEY = re.compile(r"[a-z][a-z0-9-]{0,63}\Z", re.ASCII)
_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}\Z", re.ASCII)
_MAX_DOCUMENT_BYTES = 512_000

_TOP_FIELDS = {
    "schema_version", "description", "supported_trims", "assets", "icons", "pictures",
    "fonts", "title_page", "page_model", "blocks", "progression", "theme",
}


@dataclass(frozen=True)
class FormatDiagnostic:
    """One stable problem suitable for display next to a Studio form field."""

    code: str
    path: str
    message: str
    hint: str = ""

    def as_dict(self) -> dict[str, str]:
        result = {"code": self.code, "path": self.path, "message": self.message}
        if self.hint:
            result["hint"] = self.hint
        return result


class FormatV2ValidationError(ValueError):
    """All deterministic schema/dependency diagnostics for one format."""

    def __init__(self, diagnostics: Iterable[FormatDiagnostic]):
        self.diagnostics = tuple(diagnostics)
        first = self.diagnostics[0] if self.diagnostics else FormatDiagnostic(
            "format.invalid", "$", "The Book Format is invalid.")
        super().__init__(f"{first.path}: {first.message}")

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": "invalid_book_format_v2",
            "message": "This Book Format cannot be activated.",
            "details": [item.as_dict() for item in self.diagnostics],
        }


@dataclass(frozen=True)
class ValidatedFormatV2:
    """A canonical V2 manifest whose exact dependencies have been checked."""

    _manifest: dict[str, Any]
    canonical_json: str
    fingerprint: str

    def manifest(self) -> dict[str, Any]:
        """Return a defensive copy suitable for the compiled catalog."""
        return copy.deepcopy(self._manifest)

    @property
    def trims(self) -> tuple[str, ...]:
        return tuple(self._manifest["supported_trims"])

    @property
    def block_units(self) -> dict[str, int]:
        return {
            entry["ref"]["id"]: entry["allowed_units"][0]
            for entry in self._manifest["blocks"]
        }


class _Problems:
    def __init__(self) -> None:
        self.items: list[FormatDiagnostic] = []

    def add(self, code: str, path: str, message: str, hint: str = "") -> None:
        if len(self.items) < 100:
            self.items.append(FormatDiagnostic(code, path, message, hint))

    def raise_if_any(self) -> None:
        if self.items:
            raise FormatV2ValidationError(self.items)


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"Duplicate JSON field: {key}")
        value[key] = item
    return value


def _plain_json(payload: str | Mapping[str, Any]) -> dict[str, Any]:
    try:
        if isinstance(payload, str):
            if len(payload.encode("utf-8")) > _MAX_DOCUMENT_BYTES:
                raise ValueError("The format is larger than 512 KB")
            result = json.loads(
                payload,
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=lambda token: (_ for _ in ()).throw(
                    ValueError(f"Invalid JSON constant: {token}")),
            )
        elif isinstance(payload, Mapping):
            result = json.loads(json.dumps(payload, allow_nan=False))
        else:
            raise ValueError("A JSON object is required")
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise FormatV2ValidationError((FormatDiagnostic(
            "format.json", "$", "The Book Format is not valid JSON.", str(exc)),)) from exc
    if not isinstance(result, dict):
        raise FormatV2ValidationError((FormatDiagnostic(
            "format.type", "$", "The Book Format must be a JSON object."),))
    return result


def _object(value: Any, *, fields: set[str], required: set[str], path: str,
            problems: _Problems) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        problems.add("object.required", path, "This value must be an object.")
        return None
    missing = sorted(required - value.keys())
    unknown = sorted(value.keys() - fields)
    if missing:
        problems.add("field.missing", path, f"Missing fields: {', '.join(missing)}.")
    if unknown:
        problems.add(
            "field.unknown", path, f"Unsupported fields: {', '.join(unknown)}.",
            "V2 definitions are closed; remove fields that are not in the contract.",
        )
    return value


def _valid_id(value: Any) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _ref(value: Any, path: str, problems: _Problems) -> dict[str, Any] | None:
    item = _object(value, fields={"id", "version"}, required={"id", "version"},
                   path=path, problems=problems)
    if item is None:
        return None
    if not _valid_id(item.get("id")):
        problems.add("ref.id", f"{path}.id", "Use a lowercase ID such as picture-choice.")
    version = item.get("version")
    if type(version) is not int or not 1 <= version <= 99_999_999:
        problems.add("ref.version", f"{path}.version", "Version must be a positive whole number.")
    if not _valid_id(item.get("id")) or type(version) is not int or not 1 <= version <= 99_999_999:
        return None
    return {"id": item["id"], "version": version}


def _ref_key(value: Mapping[str, Any]) -> tuple[str, int]:
    return str(value["id"]), int(value["version"])


def _inventory(value: Any) -> dict[tuple[str, int], Any]:
    """Normalize store records, manifest mappings, or simple ``(id, version)`` sets."""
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
        if isinstance(entry, tuple) and len(entry) == 2 and isinstance(entry[0], str) and type(entry[1]) is int:
            result[(entry[0], entry[1])] = None
        elif isinstance(entry, Mapping):
            candidate = entry.get("ref", entry)
            if (isinstance(candidate, Mapping) and isinstance(candidate.get("id"), str)
                    and type(candidate.get("version")) is int):
                result[(candidate["id"], candidate["version"])] = entry
    return result


def _metadata_spec(value: Any) -> Mapping[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    spec = value.get("spec")
    return spec if isinstance(spec, Mapping) else value


def _validate_description(data: dict[str, Any], problems: _Problems) -> None:
    if data.get("schema_version") != SCHEMA_VERSION:
        problems.add("format.schema_version", "$.schema_version",
                     f"schema_version must be {SCHEMA_VERSION}.")
    description = data.get("description")
    if not isinstance(description, str) or not description.strip() or len(description) > 1000:
        problems.add("format.description", "$.description",
                     "Provide a description from 1 to 1000 characters.")


def _validate_trims(value: Any, problems: _Problems) -> list[str]:
    path = "$.supported_trims"
    if (not isinstance(value, list) or not value
            or any(not isinstance(item, str) for item in value)):
        problems.add("trim.list", path, "Choose at least one supported trim.")
        return []
    if len(set(value)) != len(value):
        problems.add("trim.duplicate", path, "Each supported trim may appear only once.")
    unknown = [item for item in value if item not in SUPPORTED_TRIMS]
    if unknown:
        problems.add("trim.unsupported", path,
                     f"Unsupported trims: {', '.join(map(str, unknown))}.",
                     f"Choose from {', '.join(SUPPORTED_TRIMS)}.")
    return [item for item in value if item in SUPPORTED_TRIMS]


def _validate_assets(value: Any, inventory: dict[tuple[str, int], Any],
                     problems: _Problems) -> tuple[dict[str, tuple[str, int]], set[tuple[str, int]]]:
    path = "$.assets"
    if not isinstance(value, list) or len(value) > 100:
        problems.add("asset.list", path, "Assets must be a list containing at most 100 entries.")
        return {}, set()
    by_key: dict[str, tuple[str, int]] = {}
    refs: set[tuple[str, int]] = set()
    ids: set[str] = set()
    for index, raw in enumerate(value):
        item_path = f"{path}[{index}]"
        item = _object(raw, fields={"key", "ref"}, required={"key", "ref"},
                       path=item_path, problems=problems)
        if item is None:
            continue
        key = item.get("key")
        if not isinstance(key, str) or _ASSET_KEY.fullmatch(key) is None:
            problems.add("asset.key", f"{item_path}.key",
                         "Use a lowercase asset key such as title-hero.")
        elif key in by_key:
            problems.add("asset.key_duplicate", f"{item_path}.key",
                         f"Asset key '{key}' is repeated.")
        ref = _ref(item.get("ref"), f"{item_path}.ref", problems)
        if ref is None:
            continue
        ref_key = _ref_key(ref)
        if ref["id"] in ids:
            problems.add("asset.id_duplicate", f"{item_path}.ref.id",
                         f"Choose only one version of asset '{ref['id']}'.")
        ids.add(ref["id"])
        refs.add(ref_key)
        if isinstance(key, str) and _ASSET_KEY.fullmatch(key) and key not in by_key:
            by_key[key] = ref_key
        if ref_key not in inventory:
            problems.add("asset.missing", f"{item_path}.ref",
                         f"Asset {ref['id']} v{ref['version']} is not installed.",
                         "Import and validate the asset before creating the format.")
    return by_key, refs


def _validate_ref_list(value: Any, *, name: str, path: str, minimum: int, maximum: int,
                       inventory: dict[tuple[str, int], Any],
                       problems: _Problems) -> tuple[set[tuple[str, int]], dict[str, tuple[str, int]]]:
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        problems.add(f"{name}.list", path,
                     f"Choose between {minimum} and {maximum} versioned {name} references.")
        return set(), {}
    refs: set[tuple[str, int]] = set()
    by_id: dict[str, tuple[str, int]] = {}
    for index, raw in enumerate(value):
        item_path = f"{path}[{index}]"
        ref = _ref(raw, item_path, problems)
        if ref is None:
            continue
        key = _ref_key(ref)
        if ref["id"] in by_id:
            problems.add(f"{name}.id_duplicate", f"{item_path}.id",
                         f"Choose only one version of {name[:-1]} '{ref['id']}'.")
        by_id.setdefault(ref["id"], key)
        refs.add(key)
        if key not in inventory:
            problems.add(f"{name}.missing", item_path,
                         f"{name[:-1].title()} {ref['id']} v{ref['version']} is not installed.",
                         f"Choose and validate {name} before adding blocks.")
    return refs, by_id


def _validate_fonts(value: Any, inventory: dict[tuple[str, int], Any],
                    problems: _Problems) -> set[tuple[str, int]]:
    path = "$.fonts"
    item = _object(value, fields={"body", "heading"}, required={"body", "heading"},
                   path=path, problems=problems)
    if item is None:
        return set()
    result: set[tuple[str, int]] = set()
    for role in ("body", "heading"):
        ref = _ref(item.get(role), f"{path}.{role}", problems)
        if ref is None:
            continue
        key = _ref_key(ref)
        result.add(key)
        if key not in inventory:
            problems.add("font.missing", f"{path}.{role}",
                         f"Font {ref['id']} v{ref['version']} is not installed.",
                         "Import and validate the font before creating the format.")
            continue
        spec = _metadata_spec(inventory[key])
        faces = spec.get("faces") if isinstance(spec, Mapping) else None
        if isinstance(faces, list) and any(
                isinstance(face, Mapping) and face.get("embedding_allowed") is not True
                for face in faces):
            problems.add("font.embedding", f"{path}.{role}",
                         f"Font {ref['id']} v{ref['version']} cannot be embedded in the print PDF.")
    return result


def _validate_page_model(value: Any, problems: _Problems) -> int | None:
    path = "$.page_model"
    # ``layout_revision`` is optional so formats published before layout
    # revisions existed keep their exact definition and revision-1 pages.
    item = _object(value, fields={"kind", "units", "slot_padding_pt", "max_slots",
                                  "layout_revision", "age_band", "block_fit"},
                   required={"kind", "units", "slot_padding_pt", "max_slots"},
                   path=path, problems=problems)
    if item is None:
        return None
    if "layout_revision" in item and (type(item["layout_revision"]) is not int
                                      or item["layout_revision"] not in LAYOUT_REVISIONS):
        problems.add("page_model.layout_revision", f"{path}.layout_revision",
                     f"layout_revision must be one of: {', '.join(map(str, LAYOUT_REVISIONS))}.")
    # ``block_fit: "fill"`` enlarges each block's content to fill its space
    # (format_v2_fit); "fill-2" also centres part-filled rows and refuses text
    # the book font cannot print (format_v2_fit2); "fill-3" also plans pages
    # that never repeat four times in a row (format_v2_fit3); "fill-4" also checks
    # content for repeats and answerability and mixes answers itself (format_v2_fit4).  Formats without the field
    # print exactly as before.
    if "block_fit" in item:
        revision = item.get("layout_revision", 1)
        if item["block_fit"] not in BLOCK_FITS:
            problems.add("page_model.block_fit", f"{path}.block_fit",
                         f"block_fit must be one of: {', '.join(BLOCK_FITS)}.")
        elif type(revision) is not int or revision < 2:
            problems.add("page_model.block_fit", f"{path}.block_fit",
                         "block_fit needs layout_revision 2 or later.")
    # The reader age band sizes type and answer space from revision 2 on.
    if "age_band" in item:
        revision = item.get("layout_revision", 1)
        if type(revision) is not int or revision < 2:
            problems.add("page_model.age_band", f"{path}.age_band",
                         "age_band needs layout_revision 2 or later.")
        elif not isinstance(item["age_band"], str) or item["age_band"] not in AGE_BANDS:
            problems.add("page_model.age_band", f"{path}.age_band",
                         f"age_band must be one of: {', '.join(AGE_BANDS)}.")
    if item.get("kind") != "vertical-units":
        problems.add("page_model.kind", f"{path}.kind", "kind must be 'vertical-units'.")
    if item.get("units") != PAGE_UNITS or isinstance(item.get("units"), bool):
        problems.add("page_model.units", f"{path}.units", "V2 pages must contain exactly 15 units.")
    padding = item.get("slot_padding_pt")
    if type(padding) is not int or not 0 <= padding <= 18:
        problems.add("page_model.padding", f"{path}.slot_padding_pt",
                     "Slot padding must be a whole number from 0 to 18 points.")
    maximum = item.get("max_slots")
    if type(maximum) is not int or not 1 <= maximum <= 5:
        problems.add("page_model.max_slots", f"{path}.max_slots",
                     "max_slots must be a whole number from 1 to 5.")
        return None
    return maximum


def _block_package_units(metadata: Any) -> int | None:
    spec = _metadata_spec(metadata)
    if not isinstance(spec, Mapping):
        return None
    units = spec.get("units")
    if type(units) is int and units in LEGAL_BLOCK_UNITS:
        return units
    size = spec.get("size")
    return BLOCK_SIZE_UNITS.get(size) if isinstance(size, str) else None


def _declared_dependency_refs(metadata: Any, kind: str) -> set[tuple[str, int]]:
    spec = _metadata_spec(metadata)
    assets = spec.get("assets") if isinstance(spec, Mapping) else None
    entries = assets.get(kind) if isinstance(assets, Mapping) else None
    result: set[tuple[str, int]] = set()
    if isinstance(entries, list):
        for raw in entries:
            if (isinstance(raw, Mapping) and isinstance(raw.get("id"), str)
                    and type(raw.get("version")) is int):
                result.add((raw["id"], raw["version"]))
    return result


def _validate_blocks(value: Any, inventory: dict[tuple[str, int], Any],
                     selected_icons: set[tuple[str, int]],
                     selected_pictures: set[tuple[str, int]],
                     selected_fonts: set[tuple[str, int]], problems: _Problems
                     ) -> tuple[dict[str, tuple[str, int]], dict[str, int]]:
    path = "$.blocks"
    if not isinstance(value, list) or not 1 <= len(value) <= 100:
        problems.add("block.list", path, "Choose between 1 and 100 versioned blocks.")
        return {}, {}
    refs_by_id: dict[str, tuple[str, int]] = {}
    units_by_id: dict[str, int] = {}
    for index, raw in enumerate(value):
        item_path = f"{path}[{index}]"
        item = _object(raw, fields={"ref", "allowed_units"},
                       required={"ref", "allowed_units"}, path=item_path, problems=problems)
        if item is None:
            continue
        ref = _ref(item.get("ref"), f"{item_path}.ref", problems)
        units = item.get("allowed_units")
        declared_units: int | None = None
        if (not isinstance(units, list) or len(units) != 1
                or type(units[0]) is not int or units[0] not in LEGAL_BLOCK_UNITS):
            problems.add("block.units", f"{item_path}.allowed_units",
                         "A block must declare exactly one size: 3, 5, or 15 units.")
        else:
            declared_units = units[0]
        if ref is None:
            continue
        key = _ref_key(ref)
        if ref["id"] in refs_by_id:
            problems.add("block.id_duplicate", f"{item_path}.ref.id",
                         f"Choose only one version of block '{ref['id']}'.")
        refs_by_id.setdefault(ref["id"], key)
        if declared_units is not None:
            units_by_id.setdefault(ref["id"], declared_units)
        if key not in inventory:
            problems.add("block.missing", f"{item_path}.ref",
                         f"Block {ref['id']} v{ref['version']} is not installed.",
                         "Import and validate the block after choosing its assets.")
            continue
        package_units = _block_package_units(inventory[key])
        if package_units is not None and declared_units is not None and package_units != declared_units:
            problems.add("block.size_mismatch", f"{item_path}.allowed_units",
                         f"Block {ref['id']} is an immutable {package_units}-unit block, not {declared_units} units.")
        for dependency in sorted(_declared_dependency_refs(inventory[key], "icons")):
            if dependency not in selected_icons:
                problems.add("dependency.icon_not_selected", f"{item_path}.ref",
                             f"Block {ref['id']} requires icon {dependency[0]} v{dependency[1]}.",
                             "Choose required icons before adding the block.")
        for dependency in sorted(_declared_dependency_refs(inventory[key], "pictures")):
            if dependency not in selected_pictures:
                problems.add("dependency.picture_not_selected", f"{item_path}.ref",
                             f"Block {ref['id']} requires picture {dependency[0]} v{dependency[1]}.",
                             "Choose required pictures before adding the block.")
        for dependency in sorted(_declared_dependency_refs(inventory[key], "fonts")):
            if dependency not in selected_fonts:
                problems.add("dependency.font_not_selected", f"{item_path}.ref",
                             f"Block {ref['id']} requires font {dependency[0]} v{dependency[1]}.",
                             "Choose required fonts before adding the block.")
    return refs_by_id, units_by_id


def _validate_title_page(value: Any, trims: list[str], assets_by_key: dict[str, tuple[str, int]],
                         asset_refs: set[tuple[str, int]], asset_inventory: dict[tuple[str, int], Any],
                         problems: _Problems) -> set[tuple[str, int]]:
    path = "$.title_page"
    if not isinstance(value, dict):
        problems.add("object.required", path, "This value must be an object.")
        return set()
    mode = value.get("mode")
    used: set[tuple[str, int]] = set()
    if mode == "dynamic":
        item = _object(value, fields={"mode", "template", "hero_asset", "show_author"},
                       required={"mode", "template", "show_author"}, path=path, problems=problems)
        if item is None:
            return used
        template = item.get("template")
        if template not in TRUSTED_TITLE_TEMPLATES:
            problems.add("title.template", f"{path}.template",
                         f"Choose a trusted template: {', '.join(TRUSTED_TITLE_TEMPLATES)}.")
        if type(item.get("show_author")) is not bool:
            problems.add("title.show_author", f"{path}.show_author", "show_author must be true or false.")
        hero = item.get("hero_asset")
        if template == "centered-hero" and not isinstance(hero, str):
            problems.add("title.hero_required", f"{path}.hero_asset",
                         "The centered-hero template requires a selected asset key.")
        if hero is not None:
            if not isinstance(hero, str) or hero not in assets_by_key:
                problems.add("title.hero_unknown", f"{path}.hero_asset",
                             "Choose an asset key declared in $.assets.")
            else:
                used.add(assets_by_key[hero])
                spec = _metadata_spec(asset_inventory.get(assets_by_key[hero]))
                purpose = spec.get("purpose") if isinstance(spec, Mapping) else None
                if purpose is not None and purpose != "image":
                    problems.add("title.hero_type", f"{path}.hero_asset",
                                 "A dynamic title hero must be a validated image asset.")
        return used

    if mode == "pdf":
        item = _object(value, fields={"mode", "pages"}, required={"mode", "pages"},
                       path=path, problems=problems)
        if item is None:
            return used
        pages = item.get("pages")
        if not isinstance(pages, dict):
            problems.add("title.pdf_pages", f"{path}.pages",
                         "Provide one exact PDF asset reference for every supported trim.")
            return used
        expected = set(trims)
        actual = set(pages)
        if actual != expected:
            missing = sorted(expected - actual)
            extra = sorted(actual - expected)
            detail = []
            if missing:
                detail.append(f"missing {', '.join(missing)}")
            if extra:
                detail.append(f"unsupported {', '.join(extra)}")
            problems.add("title.pdf_trims", f"{path}.pages",
                         "PDF title pages must exactly match supported trims"
                         + (f" ({'; '.join(detail)})" if detail else "") + ".")
        for trim in sorted(actual & expected):
            ref = _ref(pages.get(trim), f"{path}.pages.{trim}", problems)
            if ref is None:
                continue
            key = _ref_key(ref)
            used.add(key)
            if key not in asset_refs:
                problems.add("title.pdf_not_selected", f"{path}.pages.{trim}",
                             f"Select asset {ref['id']} v{ref['version']} before assigning it to the title page.")
            metadata = asset_inventory.get(key)
            if key not in asset_inventory:
                problems.add("title.pdf_missing", f"{path}.pages.{trim}",
                             f"PDF asset {ref['id']} v{ref['version']} is not installed.")
                continue
            spec = _metadata_spec(metadata)
            if isinstance(spec, Mapping):
                if spec.get("purpose") not in (None, "title-page-pdf"):
                    problems.add("title.pdf_type", f"{path}.pages.{trim}",
                                 "A PDF title page must reference a validated title-page-pdf asset.")
                if spec.get("media_type") not in (None, "application/pdf"):
                    problems.add("title.pdf_media", f"{path}.pages.{trim}",
                                 "A PDF title page must use application/pdf.")
                intrinsic = spec.get("intrinsic")
                if isinstance(intrinsic, Mapping):
                    if intrinsic.get("pages") != 1:
                        problems.add("title.pdf_page_count", f"{path}.pages.{trim}",
                                     "A title-page PDF must contain exactly one page.")
                    if intrinsic.get("trim") != trim:
                        problems.add("title.pdf_trim", f"{path}.pages.{trim}",
                                     f"This PDF was not validated for trim {trim}.")
                    fonts = intrinsic.get("fonts")
                    if isinstance(fonts, list) and any(
                            not isinstance(font, Mapping) or font.get("embedded") is not True
                            for font in fonts):
                        problems.add("title.pdf_fonts", f"{path}.pages.{trim}",
                                     "Every font in a title-page PDF must be embedded.")
        return used

    if mode == "book-pdf":
        # Every book made with the format supplies its own one-page title PDF
        # when it is built; the format itself carries no title asset.
        _object(value, fields={"mode"}, required={"mode"}, path=path, problems=problems)
        return used

    problems.add("title.mode", f"{path}.mode", "mode must be 'dynamic', 'pdf' or 'book-pdf'.")
    _object(value, fields={"mode"}, required={"mode"}, path=path, problems=problems)
    return used


def _validate_progression(value: Any, block_refs: dict[str, tuple[str, int]],
                          problems: _Problems) -> set[str]:
    path = "$.progression"
    item = _object(value, fields={"mode", "allocation", "phases"},
                   required={"mode", "allocation", "phases"}, path=path, problems=problems)
    if item is None:
        return set()
    mode = item.get("mode")
    if mode not in PROGRESSION_MODES:
        problems.add("progression.mode", f"{path}.mode",
                     f"mode must be one of: {', '.join(PROGRESSION_MODES)}.")
    if item.get("allocation") != "largest-remainder":
        problems.add("progression.allocation", f"{path}.allocation",
                     "allocation must be 'largest-remainder'.")
    phases = item.get("phases")
    if not isinstance(phases, list) or not 1 <= len(phases) <= 25:
        problems.add("phase.list", f"{path}.phases", "Define between 1 and 25 phases.")
        return set()
    phase_ids: set[str] = set()
    used_blocks: set[str] = set()
    weights: list[int] = []
    difficulties: list[int] = []
    for index, raw in enumerate(phases):
        phase_path = f"{path}.phases[{index}]"
        phase = _object(raw, fields={"id", "label", "weight", "difficulty", "block_ids"},
                        required={"id", "label", "weight", "difficulty", "block_ids"},
                        path=phase_path, problems=problems)
        if phase is None:
            continue
        phase_id = phase.get("id")
        if not _valid_id(phase_id):
            problems.add("phase.id", f"{phase_path}.id",
                         "Use a lowercase phase ID such as guided-practice.")
        elif phase_id in phase_ids:
            problems.add("phase.id_duplicate", f"{phase_path}.id",
                         f"Phase ID '{phase_id}' is repeated.")
        else:
            phase_ids.add(phase_id)
        label = phase.get("label")
        if not isinstance(label, str) or not label.strip() or len(label) > 120:
            problems.add("phase.label", f"{phase_path}.label",
                         "Provide a phase label from 1 to 120 characters.")
        weight = phase.get("weight")
        if type(weight) is not int or not 1 <= weight <= 100:
            problems.add("phase.weight", f"{phase_path}.weight",
                         "Phase weight must be a positive whole-number percentage.")
        else:
            weights.append(weight)
        difficulty = phase.get("difficulty")
        if type(difficulty) is not int or not 1 <= difficulty <= 5:
            problems.add("phase.difficulty", f"{phase_path}.difficulty",
                         "Difficulty must be a whole number from 1 to 5.")
        else:
            difficulties.append(difficulty)
        block_ids = phase.get("block_ids")
        if (not isinstance(block_ids, list) or not block_ids
                or any(not isinstance(block_id, str) for block_id in block_ids)):
            problems.add("phase.blocks", f"{phase_path}.block_ids",
                         "Choose at least one block ID for every phase.")
            continue
        if len(set(block_ids)) != len(block_ids):
            problems.add("phase.block_duplicate", f"{phase_path}.block_ids",
                         "A block ID may appear only once within a phase.")
        for block_id in block_ids:
            if block_id not in block_refs:
                problems.add("phase.block_unknown", f"{phase_path}.block_ids",
                             f"Phase references unselected block '{block_id}'.")
            else:
                used_blocks.add(block_id)
    if weights and len(weights) == len(phases) and sum(weights) != 100:
        problems.add("phase.weight_total", f"{path}.phases",
                     f"Phase weights must total 100, not {sum(weights)}.")
    if difficulties and len(difficulties) == len(phases):
        if mode == "flat" and len(set(difficulties)) != 1:
            problems.add("progression.not_flat", f"{path}.phases",
                         "Flat progression requires the same difficulty in every phase.")
        if mode == "easy-to-hard":
            if any(current < previous for previous, current in zip(difficulties, difficulties[1:])):
                problems.add("progression.order", f"{path}.phases",
                             "Easy-to-hard phase difficulty must never decrease.")
            if len(difficulties) < 2 or len(set(difficulties)) < 2:
                problems.add("progression.no_increase", f"{path}.phases",
                             "Easy-to-hard progression needs at least two phases and one difficulty increase.")
    return used_blocks


def _validate_theme(value: Any, problems: _Problems) -> None:
    path = "$.theme"
    item = _object(value, fields={"heading_color", "rule_color", "accent_color", "block_style"},
                   required={"heading_color", "rule_color", "accent_color"},
                   path=path, problems=problems)
    if item is None:
        return
    if "block_style" in item and (not isinstance(item["block_style"], str)
                                  or item["block_style"] not in BLOCK_STYLES):
        problems.add("theme.block_style", f"{path}.block_style",
                     f"block_style must be one of: {', '.join(BLOCK_STYLES)}.")
    for field in ("heading_color", "rule_color", "accent_color"):
        if not isinstance(item.get(field), str) or _HEX_COLOR.fullmatch(item[field]) is None:
            problems.add("theme.color", f"{path}.{field}",
                         "Use a six-digit hexadecimal print color such as #333333.")


def validate_format_v2(
    payload: str | Mapping[str, Any],
    *,
    available_icons: Any = (),
    available_pictures: Any = (),
    available_blocks: Any = (),
    available_fonts: Any = (),
    available_assets: Any = (),
) -> ValidatedFormatV2:
    """Validate and canonicalize one V2 Book Format.

    Inventories accept an iterable of ``(id, version)`` pairs or a mapping from
    those pairs to immutable store records/manifests.  Supplying block/asset/font
    metadata enables dependency, block-size, PDF-trim, and embedding checks.  A
    referenced item absent from its inventory always fails before rendering.
    """
    data = _plain_json(payload)
    problems = _Problems()
    # ``pictures`` was added to schema v2 without making it mandatory, so
    # immutable formats published before the picture library remain valid.
    _object(data, fields=_TOP_FIELDS, required=_TOP_FIELDS - {"pictures"},
            path="$", problems=problems)
    _validate_description(data, problems)

    icon_inventory = _inventory(available_icons)
    picture_inventory = _inventory(available_pictures)
    block_inventory = _inventory(available_blocks)
    font_inventory = _inventory(available_fonts)
    asset_inventory = _inventory(available_assets)

    trims = _validate_trims(data.get("supported_trims"), problems)
    assets_by_key, asset_refs = _validate_assets(data.get("assets"), asset_inventory, problems)
    # A format whose blocks draw no icons (classic blocks, say) selects none.
    selected_icons, _ = _validate_ref_list(
        data.get("icons"), name="icons", path="$.icons", minimum=0, maximum=500,
        inventory=icon_inventory, problems=problems)
    selected_pictures, _ = _validate_ref_list(
        data.get("pictures", []), name="pictures", path="$.pictures", minimum=0, maximum=500,
        inventory=picture_inventory, problems=problems)
    selected_fonts = _validate_fonts(data.get("fonts"), font_inventory, problems)
    maximum_slots = _validate_page_model(data.get("page_model"), problems)
    block_refs, block_units = _validate_blocks(
        data.get("blocks"), block_inventory, selected_icons, selected_pictures,
        selected_fonts, problems)
    used_assets = _validate_title_page(
        data.get("title_page"), trims, assets_by_key, asset_refs, asset_inventory, problems)
    title_mode = data.get("title_page", {}).get("mode") if isinstance(data.get("title_page"), dict) else None
    page_model = data.get("page_model") if isinstance(data.get("page_model"), dict) else {}
    revision = page_model.get("layout_revision", 1)
    if title_mode == "book-pdf" and not (type(revision) is int and revision >= 2):
        problems.add("title.book_pdf_revision", "$.title_page.mode",
                     "A title page uploaded with each book needs layout_revision 2 or later.")
    used_blocks = _validate_progression(data.get("progression"), block_refs, problems)
    _validate_theme(data.get("theme"), problems)

    for ref in sorted(asset_refs - used_assets):
        problems.add("asset.unused", "$.assets",
                     f"Asset {ref[0]} v{ref[1]} is selected but unused by the title page.")
    for block_id in sorted(set(block_refs) - used_blocks):
        problems.add("block.unused", "$.blocks",
                     f"Block '{block_id}' is selected but is not used by any progression phase.")
    if maximum_slots is not None:
        for block_id, units in sorted(block_units.items()):
            slots_needed = PAGE_UNITS // units
            if slots_needed > maximum_slots:
                problems.add("block.uncomposable", "$.page_model.max_slots",
                             f"Block '{block_id}' needs {slots_needed} slots to fill a page,"
                             f" but max_slots is {maximum_slots}.")

    problems.raise_if_any()
    canonical = json.dumps(data, ensure_ascii=False, allow_nan=False,
                           sort_keys=True, separators=(",", ":"))
    fingerprint = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return ValidatedFormatV2(copy.deepcopy(data), canonical, fingerprint)


def format_v2_capabilities() -> dict[str, Any]:
    """Stable facts for the future Book Format wizard and prompt builder."""
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": FORMAT_KIND,
        "supported_trims": list(SUPPORTED_TRIMS),
        "page_units": PAGE_UNITS,
        "block_sizes": dict(BLOCK_SIZE_UNITS),
        "progression_modes": list(PROGRESSION_MODES),
        "title_page_modes": ["dynamic", "pdf", "book-pdf"],
        "trusted_title_templates": list(TRUSTED_TITLE_TEMPLATES),
        "resource_kinds": ["icons", "pictures", "fonts"],
        "layout_revisions": list(LAYOUT_REVISIONS),
        "current_layout_revision": CURRENT_LAYOUT_REVISION,
        "block_fits": list(BLOCK_FITS),
        "age_bands": list(AGE_BANDS),
        "block_styles": list(BLOCK_STYLES),
    }
