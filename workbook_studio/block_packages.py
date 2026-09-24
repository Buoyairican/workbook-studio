"""Safe, declarative Workbook Block Packages.

This is the version-2 block authoring boundary.  A package is data, never a
Python/JavaScript/HTML/CSS program.  It may only compose the primitives and
style tokens in this module.  That makes packages suitable for copying from
an LLM: unknown capabilities fail closed before a definition is published.

The module is intentionally not wired into the V1 Guided Library yet.  Its
public validation and ``to_block_definition`` adapter are the integration
points for the Block Lab and the future version-2 category runtime.
"""
from __future__ import annotations

import copy
import hashlib
import html
import json
import math
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator

from kidsbook import config as C

from . import block_components as components
from . import classic_blocks as classic
from .extension_blocks import BlockDefinition
from .format_v2_design import AGE_BANDS, DEFAULT_AGE_BAND, tokens as design_tokens


SCHEMA_VERSION = 2
PACKAGE_KIND = "workbook-block"
SIZE_UNITS = {"one_fifth": 3, "one_third": 5, "full": 15}
TOTAL_PAGE_UNITS = 15

_ID = re.compile(r"[a-z][a-z0-9-]{0,63}\Z", re.ASCII)
_FIELD = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z", re.ASCII)
_SHA = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_DRAFT = "https://json-schema.org/draft/2020-12/schema"
_MAX_DOCUMENT_BYTES = 512_000
_MAX_LAYOUT_DEPTH = 12
_MAX_LAYOUT_NODES = 200

_STYLE_TOKENS: dict[str, frozenset[str]] = {
    "border": frozenset({"none", "thin", "medium", "dashed", "dotted"}),
    "background": frozenset({"transparent", "paper", "soft", "accent-light"}),
    "padding": frozenset({"none", "xs", "sm", "md", "lg"}),
    "gap": frozenset({"none", "xs", "sm", "md", "lg"}),
    "align": frozenset({"start", "center", "end", "stretch"}),
    "justify": frozenset({"start", "center", "end", "between", "evenly"}),
    "font_size": frozenset({"caption", "body", "label", "heading"}),
    "font_weight": frozenset({"regular", "semibold", "bold"}),
    "text_align": frozenset({"left", "center", "right"}),
    "icon_size": frozenset({"xs", "sm", "md", "lg", "xl"}),
    "radius": frozenset({"none", "sm", "md", "full"}),
}

# These are part of the authoring contract, not arbitrary CSS measurements.
# Block Lab exposes them to an external model so a proposed package can reason
# about print scale before Studio performs its private browser/PDF proof.
FONT_SIZE_POINTS = {"caption": 9, "body": 13, "label": 15, "heading": 18}
ICON_SIZE_POINTS = {"xs": 18, "sm": 28, "md": 42, "lg": 60, "xl": 90}
PICTURE_SIZE_POINTS = {"xs": 36, "sm": 54, "md": 72, "lg": 96, "xl": 144}
SPACE_POINTS = {"none": 0, "xs": 3, "sm": 6, "md": 10, "lg": 16}

_CONTAINER_TYPES = frozenset({"stack", "row", "grid", "box"})
_LEAF_TYPES = frozenset({
    "text", "icon", "picture", "writing_lines", "choice_list", "divider", "spacer",
})
_NODE_TYPES = _CONTAINER_TYPES | _LEAF_TYPES | {"repeat"} | components.COMPONENT_TYPES

_PACKAGE_FIELDS = {
    "schema_version", "kind", "id", "version", "label", "order", "size",
    "content_prompt", "content_schema", "assets", "layout", "rules", "fixtures", "shell",
}


@dataclass(frozen=True)
class PackageDiagnostic:
    """One stable, UI-friendly validation problem."""

    code: str
    path: str
    message: str
    hint: str = ""

    def as_dict(self) -> dict[str, str]:
        result = {"code": self.code, "path": self.path, "message": self.message}
        if self.hint:
            result["hint"] = self.hint
        return result


class BlockPackageValidationError(ValueError):
    """Raised with every deterministic package diagnostic, not only the first."""

    def __init__(self, diagnostics: Iterable[PackageDiagnostic]):
        self.diagnostics = tuple(diagnostics)
        first = self.diagnostics[0] if self.diagnostics else PackageDiagnostic(
            "package.invalid", "$", "The block package is invalid.")
        super().__init__(f"{first.path}: {first.message}")

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": "invalid_block_package",
            "message": "This block package cannot be activated.",
            "details": [item.as_dict() for item in self.diagnostics],
        }


class _Problems:
    def __init__(self) -> None:
        self.items: list[PackageDiagnostic] = []

    def add(self, code: str, path: str, message: str, hint: str = "") -> None:
        # Keep malformed LLM output useful without allowing an unbounded error response.
        if len(self.items) < 100:
            self.items.append(PackageDiagnostic(code, path, message, hint))

    def raise_if_any(self) -> None:
        if self.items:
            raise BlockPackageValidationError(self.items)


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
                raise ValueError("The package is larger than 512 KB")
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
        raise BlockPackageValidationError((PackageDiagnostic(
            "package.json", "$", "The block package is not valid JSON.", str(exc)),)) from exc
    if not isinstance(result, dict):
        raise BlockPackageValidationError((PackageDiagnostic(
            "package.type", "$", "The block package must be a JSON object."),))
    return result


def _exact_fields(value: Any, fields: set[str], path: str, problems: _Problems,
                  *, required: set[str] | None = None) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        problems.add("object.required", path, "This value must be an object.")
        return None
    required = fields if required is None else required
    missing = sorted(required - value.keys())
    unknown = sorted(value.keys() - fields)
    if missing:
        problems.add("field.missing", path, f"Missing fields: {', '.join(missing)}.")
    if unknown:
        problems.add(
            "field.unknown", path, f"Unsupported fields: {', '.join(unknown)}.",
            "Remove them or use a supported Workbook Block Package field.",
        )
    return value


def _valid_id(value: Any) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _validate_identity(data: dict[str, Any], problems: _Problems) -> None:
    if data.get("schema_version") != SCHEMA_VERSION:
        problems.add("package.schema_version", "$.schema_version",
                     f"schema_version must be {SCHEMA_VERSION}.")
    if data.get("kind") != PACKAGE_KIND:
        problems.add("package.kind", "$.kind", f"kind must be '{PACKAGE_KIND}'.")
    if not _valid_id(data.get("id")):
        problems.add("package.id", "$.id", "Use a lowercase ID such as identify-feeling.")
    version = data.get("version")
    if type(version) is not int or not 1 <= version <= 99_999_999:
        problems.add("package.version", "$.version", "Version must be a positive whole number.")
    label = data.get("label")
    if not isinstance(label, str) or not label.strip() or len(label) > 160:
        problems.add("package.label", "$.label", "Provide a label from 1 to 160 characters.")
    order = data.get("order")
    if type(order) is not int or not 0 <= order <= 100_000:
        problems.add("package.order", "$.order", "Order must be a whole number from 0 to 100000.")
    if not isinstance(data.get("size"), str) or data["size"] not in SIZE_UNITS:
        problems.add("package.size", "$.size",
                     "Size must be one_fifth, one_third, or full.")
    prompt = data.get("content_prompt")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 4000:
        problems.add("package.content_prompt", "$.content_prompt",
                     "Provide content instructions from 1 to 4000 characters.")


def _schema_type(schema: Any) -> str | None:
    return schema.get("type") if isinstance(schema, dict) and isinstance(schema.get("type"), str) else None


def _validate_content_schema(schema: Any, path: str, problems: _Problems, depth: int = 0) -> None:
    if not isinstance(schema, dict):
        problems.add("schema.object", path, "Every content schema must be an object.")
        return
    if depth > 6:
        problems.add("schema.depth", path, "Content schemas may be nested at most 6 levels.")
        return
    value_type = schema.get("type")
    if not isinstance(value_type, str):
        # e.g. ["string", "null"]: report it instead of failing on an unhashable key.
        problems.add("schema.type", f"{path}.type",
                     "Use one explicit type: object, array, string, integer, number, or boolean.")
        return
    allowed_by_type = {
        "object": {"type", "properties", "required", "additionalProperties"},
        "array": {"type", "items", "minItems", "maxItems"},
        "string": {"type", "minLength", "maxLength", "enum"},
        "integer": {"type", "minimum", "maximum", "enum"},
        "number": {"type", "minimum", "maximum", "enum"},
        "boolean": {"type"},
    }
    allowed = allowed_by_type.get(value_type)
    if allowed is None:
        problems.add("schema.type", f"{path}.type",
                     "Use one explicit type: object, array, string, integer, number, or boolean.")
        return
    if depth == 0:
        allowed = allowed | {"$schema"}
        if schema.get("$schema", _DRAFT) != _DRAFT:
            problems.add("schema.draft", f"{path}.$schema",
                         "Only JSON Schema Draft 2020-12 is supported.")
    unknown = sorted(schema.keys() - allowed)
    if unknown:
        problems.add("schema.keyword", path,
                     f"Unsupported schema keywords: {', '.join(unknown)}.",
                     "References, code, formats, and regular expressions are intentionally unavailable.")

    if value_type == "object":
        properties = schema.get("properties")
        required = schema.get("required")
        if schema.get("additionalProperties") is not False:
            problems.add("schema.closed", f"{path}.additionalProperties",
                         "Object schemas must set additionalProperties to false.")
        if not isinstance(properties, dict) or not properties or len(properties) > 64:
            problems.add("schema.properties", f"{path}.properties",
                         "Define between 1 and 64 named properties.")
            properties = {}
        if (not isinstance(required, list) or any(not isinstance(name, str) for name in required)
                or len(set(required)) != len(required)):
            problems.add("schema.required", f"{path}.required",
                         "required must be a list of unique property names.")
            required = []
        for name in properties:
            if not _FIELD.fullmatch(name):
                problems.add("schema.field", f"{path}.properties",
                             f"'{name}' is not a safe field name.")
        missing = sorted(set(required) - properties.keys())
        if missing:
            problems.add("schema.required_unknown", f"{path}.required",
                         f"Required fields are not defined: {', '.join(missing)}.")
        for name, child in properties.items():
            _validate_content_schema(child, f"{path}.properties.{name}", problems, depth + 1)
        return

    if value_type == "array":
        minimum, maximum = schema.get("minItems"), schema.get("maxItems")
        if (type(minimum) is not int or type(maximum) is not int
                or not 0 <= minimum <= maximum <= 100):
            problems.add("schema.array_bounds", path,
                         "Arrays need whole-number minItems and maxItems with 0 <= min <= max <= 100.")
        _validate_content_schema(schema.get("items"), f"{path}.items", problems, depth + 1)
        return

    if value_type == "string":
        minimum, maximum = schema.get("minLength"), schema.get("maxLength")
        if (type(minimum) is not int or type(maximum) is not int
                or not 0 <= minimum <= maximum <= 2000):
            problems.add("schema.string_bounds", path,
                         "Strings need minLength and maxLength with 0 <= min <= max <= 2000.")
    elif value_type in {"integer", "number"}:
        minimum, maximum = schema.get("minimum"), schema.get("maximum")
        if (isinstance(minimum, bool) or isinstance(maximum, bool)
                or not isinstance(minimum, (int, float)) or not isinstance(maximum, (int, float))
                or not math.isfinite(minimum) or not math.isfinite(maximum)
                or minimum > maximum):
            problems.add("schema.number_bounds", path,
                         "Numbers need finite minimum and maximum values with minimum <= maximum.")

    if "enum" in schema:
        enum = schema["enum"]
        if not isinstance(enum, list) or not 1 <= len(enum) <= 100:
            problems.add("schema.enum", f"{path}.enum", "enum must contain 1 to 100 values.")
        elif len({json.dumps(item, sort_keys=True) for item in enum}) != len(enum):
            problems.add("schema.enum_duplicate", f"{path}.enum", "enum values must be unique.")
        else:
            expected = {"string": str, "integer": int, "number": (int, float)}[value_type]
            if any(isinstance(item, bool) or not isinstance(item, expected) for item in enum):
                problems.add("schema.enum_type", f"{path}.enum",
                             f"Every enum value must match type {value_type}.")


def _resolve_schema(schema: dict[str, Any], source: str,
                    item_schema: dict[str, Any] | None = None) -> dict[str, Any] | None:
    if source == "$item":
        return item_schema
    if source.startswith("$item."):
        current = item_schema
        parts = source[6:].split(".")
    else:
        current = schema
        parts = source.split(".")
    for part in parts:
        if not isinstance(current, dict) or current.get("type") != "object":
            return None
        current = current.get("properties", {}).get(part)
    return current if isinstance(current, dict) else None


def _asset_refs(value: Any, path: str, problems: _Problems) -> list[dict[str, Any]]:
    if not isinstance(value, list) or len(value) > 512:
        problems.add("asset.list", path, "Assets must be a list containing at most 512 references.")
        return []
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, ref in enumerate(value):
        item_path = f"{path}[{index}]"
        item = _exact_fields(ref, {"id", "version"}, item_path, problems)
        if item is None:
            continue
        if not _valid_id(item.get("id")):
            problems.add("asset.id", f"{item_path}.id", "Use a lowercase asset ID.")
            continue
        version = item.get("version")
        if type(version) is not int or not 1 <= version <= 99_999_999:
            problems.add("asset.version", f"{item_path}.version",
                         "Asset versions must be positive whole numbers.")
            continue
        if item["id"] in seen:
            problems.add("asset.duplicate", item_path,
                         f"Asset '{item['id']}' is listed more than once.")
            continue
        seen.add(item["id"])
        result.append({"id": item["id"], "version": version})
    return result


def _normalize_available(values: Iterable[str | tuple[str, int]] | None) -> set[str | tuple[str, int]] | None:
    if values is None:
        return None
    return set(values)


def _validate_assets(data: Any, problems: _Problems,
                     available_icons: set[str | tuple[str, int]] | None,
                     available_pictures: set[str | tuple[str, int]] | None,
                     available_fonts: set[str | tuple[str, int]] | None,
                     ) -> tuple[set[str], set[str], set[str]]:
    # ``pictures`` is additive and optional so already-published schema-v2
    # packages keep their byte-for-byte definition and behaviour.
    assets = _exact_fields(
        data, {"icons", "pictures", "fonts"}, "$.assets", problems,
        required={"icons", "fonts"},
    )
    if assets is None:
        return set(), set(), set()
    icons = _asset_refs(assets.get("icons"), "$.assets.icons", problems)
    pictures = _asset_refs(assets.get("pictures", []), "$.assets.pictures", problems)
    fonts = _asset_refs(assets.get("fonts"), "$.assets.fonts", problems)
    for kind, refs, available in (
        ("icon", icons, available_icons),
        ("picture", pictures, available_pictures),
        ("font", fonts, available_fonts),
    ):
        if available is None:
            continue
        for ref in refs:
            exact = (ref["id"], ref["version"])
            if exact not in available and ref["id"] not in available:
                problems.add(
                    "asset.missing", f"$.assets.{kind}s",
                    f"{kind.title()} '{ref['id']}' version {ref['version']} is not installed.",
                    f"Install or select that {kind} before activating this block.",
                )
    return (
        {item["id"] for item in icons},
        {item["id"] for item in pictures},
        {item["id"] for item in fonts},
    )


def _validate_style(value: Any, path: str, problems: _Problems, fonts: set[str]) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        problems.add("style.object", path, "Style must be an object of named design tokens.")
        return
    allowed = set(_STYLE_TOKENS) | {"font"}
    unknown = sorted(value.keys() - allowed)
    if unknown:
        problems.add("style.property", path,
                     f"Unsupported style properties: {', '.join(unknown)}.",
                     "Raw CSS and measurements are not permitted in a block package.")
    for name, choices in _STYLE_TOKENS.items():
        if name in value and (not isinstance(value[name], str) or value[name] not in choices):
            problems.add("style.token", f"{path}.{name}",
                         f"Use one of: {', '.join(sorted(choices))}.")
    if "font" in value and (not isinstance(value["font"], str) or value["font"] not in fonts):
        problems.add("style.font", f"{path}.font",
                     f"Font '{value['font']}' is not declared in assets.fonts.")


def _node_fields(node_type: str) -> tuple[set[str], set[str]]:
    common = {"type", "style"}
    if node_type in components.COMPONENT_TYPES:
        fields, required = components.COMPONENT_FIELDS[node_type]
        return common | fields, {"type"} | required
    if node_type in {"stack", "row", "box"}:
        return common | {"children"}, {"type", "children"}
    if node_type == "grid":
        return common | {"children", "columns"}, {"type", "children", "columns"}
    if node_type == "text":
        return common | {"source", "literal"}, {"type"}
    if node_type == "icon":
        return common | {"icon", "source", "label"}, {"type"}
    if node_type == "picture":
        return common | {"picture", "source", "label", "fit", "size"}, {"type", "fit", "size"}
    if node_type == "writing_lines":
        return common | {"count", "line_style"}, {"type", "count", "line_style"}
    if node_type == "choice_list":
        return common | {"source", "columns", "marker"}, {"type", "source", "columns", "marker"}
    if node_type == "divider":
        return common, {"type"}
    if node_type == "spacer":
        return common | {"size"}, {"type", "size"}
    if node_type == "repeat":
        return common | {"source", "columns", "template"}, {"type", "source", "columns", "template"}
    return common, {"type"}


def _validate_layout(node: Any, path: str, root_schema: dict[str, Any], problems: _Problems,
                     icons: set[str], pictures: set[str], fonts: set[str], counter: list[int], depth: int = 0,
                     item_schema: dict[str, Any] | None = None) -> None:
    if not isinstance(node, dict):
        problems.add("layout.node", path, "Every layout node must be an object.")
        return
    counter[0] += 1
    if counter[0] > _MAX_LAYOUT_NODES:
        if counter[0] == _MAX_LAYOUT_NODES + 1:
            problems.add("layout.nodes", path, f"Layouts may contain at most {_MAX_LAYOUT_NODES} nodes.")
        return
    if depth > _MAX_LAYOUT_DEPTH:
        problems.add("layout.depth", path, f"Layouts may be nested at most {_MAX_LAYOUT_DEPTH} levels.")
        return
    node_type = node.get("type")
    if not isinstance(node_type, str) or node_type not in _NODE_TYPES:
        problems.add("layout.type", f"{path}.type",
                     f"Unknown primitive '{node_type}'.",
                     f"Use one of: {', '.join(sorted(_NODE_TYPES))}.")
        return
    allowed, required = _node_fields(node_type)
    _exact_fields(node, allowed, path, problems, required=required)
    _validate_style(node.get("style"), f"{path}.style", problems, fonts)

    if node_type in components.COMPONENT_TYPES:
        components.validate(node, path, components._Context(
            lambda source: _resolve_schema(root_schema, source, item_schema),
            problems.add, icons, pictures))
        return

    if node_type in _CONTAINER_TYPES:
        children = node.get("children")
        if not isinstance(children, list) or not 1 <= len(children) <= 50:
            problems.add("layout.children", f"{path}.children",
                         "A container needs between 1 and 50 child nodes.")
            return
        if node_type == "grid" and (type(node.get("columns")) is not int
                                    or not 1 <= node["columns"] <= 6):
            problems.add("layout.columns", f"{path}.columns", "Grid columns must be from 1 to 6.")
        for index, child in enumerate(children):
            _validate_layout(child, f"{path}.children[{index}]", root_schema, problems,
                             icons, pictures, fonts, counter, depth + 1, item_schema)
        return

    if node_type == "text":
        has_source = "source" in node
        has_literal = "literal" in node
        if has_source == has_literal:
            problems.add("layout.text_value", path,
                         "Text needs exactly one of source or literal.")
        if has_literal and (not isinstance(node["literal"], str) or len(node["literal"]) > 1000):
            problems.add("layout.literal", f"{path}.literal",
                         "Literal text must be a string of at most 1000 characters.")
        if has_source:
            field_schema = _resolve_schema(root_schema, node["source"], item_schema) \
                if isinstance(node["source"], str) else None
            if _schema_type(field_schema) not in {"string", "integer", "number"}:
                problems.add("layout.source", f"{path}.source",
                             "Text source must name a string or number in content_schema.")
        return

    if node_type == "icon":
        has_icon = "icon" in node
        has_source = "source" in node
        if has_icon == has_source:
            problems.add("layout.icon_value", path,
                         "Icon needs exactly one of icon or source.")
        if has_icon and (not isinstance(node.get("icon"), str) or node.get("icon") not in icons):
            problems.add("layout.icon_asset", f"{path}.icon",
                         f"Icon '{node.get('icon')}' is not declared in assets.icons.")
        if has_source:
            field_schema = _resolve_schema(root_schema, node["source"], item_schema) \
                if isinstance(node["source"], str) else None
            enum = field_schema.get("enum") if isinstance(field_schema, dict) else None
            if _schema_type(field_schema) != "string" or not isinstance(enum, list):
                problems.add("layout.icon_source", f"{path}.source",
                             "A dynamic icon source must be a string enum in content_schema.")
            elif any(not isinstance(icon, str) or icon not in icons for icon in enum):
                problems.add("layout.icon_enum", f"{path}.source",
                             "Every dynamic icon value must be declared in assets.icons.")
        if "label" in node and (not isinstance(node["label"], str) or len(node["label"]) > 160):
            problems.add("layout.icon_label", f"{path}.label",
                         "Icon label must be text of at most 160 characters.")
        return

    if node_type == "picture":
        has_picture = "picture" in node
        has_source = "source" in node
        if has_picture == has_source:
            problems.add("layout.picture_value", path,
                         "Picture needs exactly one of picture or source.")
        if (has_picture and
                (not isinstance(node.get("picture"), str) or node.get("picture") not in pictures)):
            problems.add("layout.picture_asset", f"{path}.picture",
                         f"Picture '{node.get('picture')}' is not declared in assets.pictures.")
        if has_source:
            field_schema = _resolve_schema(root_schema, node["source"], item_schema) \
                if isinstance(node["source"], str) else None
            enum = field_schema.get("enum") if isinstance(field_schema, dict) else None
            if _schema_type(field_schema) != "string" or not isinstance(enum, list):
                problems.add("layout.picture_source", f"{path}.source",
                             "A dynamic picture source must be a string enum in content_schema.")
            elif any(not isinstance(picture, str) or picture not in pictures for picture in enum):
                problems.add("layout.picture_enum", f"{path}.source",
                             "Every dynamic picture value must be declared in assets.pictures.")
        if "label" in node and (not isinstance(node["label"], str) or len(node["label"]) > 160):
            problems.add("layout.picture_label", f"{path}.label",
                         "Picture label must be text of at most 160 characters.")
        if node.get("fit") != "contain":
            problems.add("layout.picture_fit", f"{path}.fit",
                         "Picture fit must be contain so workbook artwork is never cropped.")
        if node.get("size") not in PICTURE_SIZE_POINTS:
            problems.add("layout.picture_size", f"{path}.size",
                         "Picture size must be xs, sm, md, lg, or xl.")
        return

    if node_type == "writing_lines":
        if type(node.get("count")) is not int or not 1 <= node["count"] <= 12:
            problems.add("layout.line_count", f"{path}.count", "Writing line count must be from 1 to 12.")
        if node.get("line_style") not in {"solid", "dashed", "dotted"}:
            problems.add("layout.line_style", f"{path}.line_style",
                         "Line style must be solid, dashed, or dotted.")
        return

    if node_type == "choice_list":
        field_schema = _resolve_schema(root_schema, node.get("source"), item_schema) \
            if isinstance(node.get("source"), str) else None
        if (_schema_type(field_schema) != "array"
                or _schema_type(field_schema.get("items") if field_schema else None) != "string"):
            problems.add("layout.choice_source", f"{path}.source",
                         "Choice source must name an array of strings in content_schema.")
        if type(node.get("columns")) is not int or not 1 <= node["columns"] <= 4:
            problems.add("layout.columns", f"{path}.columns", "Choice columns must be from 1 to 4.")
        if node.get("marker") not in {"circle", "square", "letter", "number", "none"}:
            problems.add("layout.marker", f"{path}.marker",
                         "Marker must be circle, square, letter, number, or none.")
        return

    if node_type == "spacer" and node.get("size") not in {"xs", "sm", "md", "lg"}:
        problems.add("layout.spacer", f"{path}.size", "Spacer size must be xs, sm, md, or lg.")
        return

    if node_type == "repeat":
        field_schema = _resolve_schema(root_schema, node.get("source"), item_schema) \
            if isinstance(node.get("source"), str) else None
        if _schema_type(field_schema) != "array":
            problems.add("layout.repeat_source", f"{path}.source",
                         "Repeat source must name an array in content_schema.")
            child_item = None
        else:
            child_item = field_schema.get("items")
        if type(node.get("columns")) is not int or not 1 <= node["columns"] <= 6:
            problems.add("layout.columns", f"{path}.columns", "Repeat columns must be from 1 to 6.")
        _validate_layout(node.get("template"), f"{path}.template", root_schema, problems,
                         icons, pictures, fonts, counter, depth + 1, child_item)


def _validate_shell(data: dict[str, Any], schema: dict[str, Any], icons: set[str],
                    problems: _Problems) -> None:
    """``shell`` is optional so packages published before it stay valid.

    With a shell, Studio draws the block's frame and heading bar itself: the
    named content field is printed as the instruction, beside an optional
    declared icon, in the Book Format's block style.
    """
    if "shell" not in data:
        return
    shell = _exact_fields(data["shell"], {"instruction", "icon"}, "$.shell", problems,
                          required={"instruction"})
    if shell is None:
        return
    path = shell.get("instruction")
    field = (_resolve_schema(schema, path)
             if isinstance(path, str) and path and not path.startswith("$item") else None)
    if _schema_type(field) != "string":
        problems.add("shell.instruction", "$.shell.instruction",
                     "shell.instruction must name a string field in content_schema, such as instruction.",
                     "Studio prints that field as the block's instruction; do not repeat it in the layout.")
    if "icon" in shell and (not isinstance(shell["icon"], str) or shell["icon"] not in icons):
        problems.add("shell.icon", "$.shell.icon",
                     f"Icon '{shell.get('icon')}' is not declared in assets.icons.")


def _classic_problems(package: Mapping[str, Any], content: Any,
                      base_path: str) -> list[PackageDiagnostic]:
    """The classic engine's own schema and answerability checks, if classic."""
    layout = package.get("layout")
    if (not isinstance(layout, dict) or layout.get("type") != "classic_block"
            or layout.get("block") not in classic.CLASSIC_IDS or not isinstance(content, dict)):
        return []
    return [PackageDiagnostic("content.classic", base_path, message)
            for message in classic.problems(layout["block"], content)]


def _field_schema(schema: dict[str, Any], field: Any) -> dict[str, Any] | None:
    return _resolve_schema(schema, field) if isinstance(field, str) else None


def _validate_rules(value: Any, schema: dict[str, Any], problems: _Problems) -> None:
    rules = _exact_fields(value, {"answer", "assertions"}, "$.rules", problems)
    if rules is None:
        return
    answer = rules.get("answer")
    if not isinstance(answer, dict) or not isinstance(answer.get("type"), str):
        problems.add("rules.answer", "$.rules.answer", "Answer must be a declarative answer object.")
    else:
        answer_type = answer["type"]
        fields = {
            "open_response": ({"type", "text"}, {"type", "text"}),
            "field": ({"type", "field"}, {"type", "field"}),
            "join": ({"type", "field", "separator"}, {"type", "field", "separator"}),
            "indexed_choice": ({"type", "choices_field", "index_field"},
                               {"type", "choices_field", "index_field"}),
            "classic": ({"type"}, {"type"}),
        }
        if answer_type not in fields:
            problems.add("rules.answer_type", "$.rules.answer.type",
                         "Answer type must be open_response, field, join, indexed_choice, "
                         "or classic.")
        else:
            _exact_fields(answer, fields[answer_type][0], "$.rules.answer", problems,
                          required=fields[answer_type][1])
            if answer_type == "open_response":
                if not isinstance(answer.get("text"), str) or not answer["text"].strip() \
                        or len(answer["text"]) > 300:
                    problems.add("rules.answer_text", "$.rules.answer.text",
                                 "Open-response answer text must contain 1 to 300 characters.")
            elif answer_type == "field":
                field = _field_schema(schema, answer.get("field"))
                if field is None:
                    problems.add("rules.answer_field", "$.rules.answer.field",
                                 "Answer field is not defined in content_schema.")
                elif _schema_type(field) not in {"string", "integer", "number", "boolean"}:
                    problems.add("rules.answer_field", "$.rules.answer.field",
                                 "Answer field must be text, a number, or a yes/no value.")
            elif answer_type == "join":
                field = _field_schema(schema, answer.get("field"))
                item_type = _schema_type(field.get("items") if field else None)
                if (_schema_type(field) != "array"
                        or item_type not in {"string", "integer", "number", "boolean"}):
                    problems.add("rules.answer_field", "$.rules.answer.field",
                                 "Join answer field must be an array of text, numbers, or yes/no values.")
                if not isinstance(answer.get("separator"), str) or len(answer["separator"]) > 20:
                    problems.add("rules.answer_separator", "$.rules.answer.separator",
                                 "Join separator must be text of at most 20 characters.")
            elif answer_type == "indexed_choice":
                choices = _field_schema(schema, answer.get("choices_field"))
                index = _field_schema(schema, answer.get("index_field"))
                if (_schema_type(choices) != "array"
                        or _schema_type(choices.get("items") if choices else None) != "string"):
                    problems.add("rules.answer_choices", "$.rules.answer.choices_field",
                                 "choices_field must be an array of strings.")
                if _schema_type(index) != "integer":
                    problems.add("rules.answer_index", "$.rules.answer.index_field",
                                 "index_field must be an integer.")

    assertions = rules.get("assertions")
    if not isinstance(assertions, list) or len(assertions) > 50:
        problems.add("rules.assertions", "$.rules.assertions",
                     "Assertions must be a list containing at most 50 rules.")
        return
    for index, assertion in enumerate(assertions):
        path = f"$.rules.assertions[{index}]"
        if not isinstance(assertion, dict):
            problems.add("rules.assertion", path, "Every assertion must be an object.")
            continue
        kind = assertion.get("type")
        shapes = {
            "nonblank": {"type", "field"},
            "distinct": {"type", "field", "case_insensitive"},
            "member": {"type", "value_field", "array_field"},
            "equals": {"type", "left_field", "right_field"},
        }
        fields = shapes.get(kind) if isinstance(kind, str) else None
        if fields is None:
            problems.add("rules.assertion_type", f"{path}.type",
                         "Assertion type must be nonblank, distinct, member, or equals.")
            continue
        _exact_fields(assertion, fields, path, problems)
        if kind == "nonblank":
            if _schema_type(_field_schema(schema, assertion.get("field"))) != "string":
                problems.add("rules.assertion_field", f"{path}.field",
                             "nonblank field must be a string.")
        elif kind == "distinct":
            field = _field_schema(schema, assertion.get("field"))
            if _schema_type(field) != "array":
                problems.add("rules.assertion_field", f"{path}.field",
                             "distinct field must be an array.")
            if type(assertion.get("case_insensitive")) is not bool:
                problems.add("rules.assertion_option", f"{path}.case_insensitive",
                             "case_insensitive must be true or false.")
        elif kind == "member":
            if _field_schema(schema, assertion.get("value_field")) is None:
                problems.add("rules.assertion_field", f"{path}.value_field",
                             "value_field is not defined.")
            if _schema_type(_field_schema(schema, assertion.get("array_field"))) != "array":
                problems.add("rules.assertion_field", f"{path}.array_field",
                             "array_field must be an array.")
        else:
            for name in ("left_field", "right_field"):
                if _field_schema(schema, assertion.get(name)) is None:
                    problems.add("rules.assertion_field", f"{path}.{name}",
                                 f"{name} is not defined.")


def _lookup(data: Any, path: str, item: Any = None) -> Any:
    if path == "$item":
        return item
    if path.startswith("$item."):
        value, parts = item, path[6:].split(".")
    else:
        value, parts = data, path.split(".")
    for part in parts:
        if not isinstance(value, dict) or part not in value:
            raise KeyError(path)
        value = value[part]
    return value


def _semantic_problems(rules: dict[str, Any], content: dict[str, Any], base_path: str) -> list[PackageDiagnostic]:
    result: list[PackageDiagnostic] = []
    assertions = rules.get("assertions")
    if not isinstance(assertions, list):
        return result
    for index, assertion in enumerate(assertions):
        if not isinstance(assertion, dict) or not isinstance(assertion.get("type"), str):
            continue
        kind = assertion["type"]
        path = f"{base_path}.rules[{index}]"
        try:
            if kind == "nonblank":
                value = _lookup(content, assertion["field"])
                if isinstance(value, str) and value.strip():
                    continue
                result.append(PackageDiagnostic("content.nonblank", path,
                                                f"'{assertion['field']}' cannot be blank."))
            elif kind == "distinct":
                values = _lookup(content, assertion["field"])
                normalized = [item.casefold()
                              if assertion.get("case_insensitive") and isinstance(item, str)
                              else item for item in values]
                serialized = [json.dumps(item, sort_keys=True, ensure_ascii=False)
                              for item in normalized]
                if len(set(serialized)) != len(serialized):
                    result.append(PackageDiagnostic(
                        "content.distinct", path,
                        f"'{assertion['field']}' values must be distinct."))
            elif kind == "member":
                value = _lookup(content, assertion["value_field"])
                values = _lookup(content, assertion["array_field"])
                if value not in values:
                    result.append(PackageDiagnostic(
                        "content.member", path,
                        f"'{assertion['value_field']}' must occur in '{assertion['array_field']}'."))
            elif kind == "equals":
                left = _lookup(content, assertion["left_field"])
                right = _lookup(content, assertion["right_field"])
                if left != right:
                    result.append(PackageDiagnostic(
                        "content.equals", path,
                        f"'{assertion['left_field']}' must equal '{assertion['right_field']}'."))
        except (KeyError, TypeError, ValueError):
            # Static package validation reports malformed rules and schemas.
            # Avoid obscuring those useful diagnostics with an implementation error.
            continue

    answer = rules.get("answer")
    if isinstance(answer, dict) and answer.get("type") == "indexed_choice":
        try:
            choices = _lookup(content, answer["choices_field"])
            answer_index = _lookup(content, answer["index_field"])
            if (type(answer_index) is not int or not isinstance(choices, list)
                    or not 0 <= answer_index < len(choices)):
                result.append(PackageDiagnostic(
                    "content.answer_index", f"{base_path}.{answer.get('index_field', 'answer')}",
                    "Answer index is outside the choices array."))
        except (KeyError, TypeError):
            pass
    return result


def _validate_fixture_content(name: str, content: Any, schema: dict[str, Any], rules: dict[str, Any],
                              problems: _Problems) -> None:
    path = f"$.fixtures.{name}"
    try:
        validator = Draft202012Validator(schema)
        errors = sorted(validator.iter_errors(content),
                        key=lambda item: (tuple(str(part) for part in item.absolute_path), item.message))
    except Exception:
        # The schema's own diagnostic is more useful than a cascading fixture error.
        return
    for error in errors:
        suffix = "".join(f"[{part}]" if isinstance(part, int) else f".{part}"
                         for part in error.absolute_path)
        problems.add("fixture.schema", f"{path}{suffix}", error.message)
    if isinstance(content, dict) and not errors:
        problems.items.extend(_semantic_problems(rules, content, path))


def _validate_fixtures(value: Any, schema: dict[str, Any], rules: Any, problems: _Problems) -> None:
    fixtures = _exact_fields(value, {"minimum", "normal", "maximum"}, "$.fixtures", problems)
    if fixtures is None or not isinstance(rules, dict) or not isinstance(rules.get("assertions"), list):
        return
    for name in ("minimum", "normal", "maximum"):
        _validate_fixture_content(name, fixtures.get(name), schema, rules, problems)


def _canonical(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _classes(style: Any) -> str:
    if not isinstance(style, dict):
        return ""
    return " ".join(f"wbp-{name.replace('_', '-')}-{value}" for name, value in sorted(style.items()))


def _render_value(value: Any) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return str(value)


IconRenderer = Callable[[str], str]
PictureRenderer = Callable[[str], str]


LAYOUT_REVISIONS = (1, 2)

_FRAME_BORDERS = frozenset({"thin", "medium", "dashed", "dotted"})
_FRAME_BACKGROUNDS = frozenset({"soft", "accent-light"})
_PRINTED_LEAVES = frozenset({"text", "icon", "picture", "choice_list"})


def _prints_content(node: dict[str, Any]) -> bool:
    kind = node["type"]
    if kind in components.COMPONENT_TYPES:
        return components.prints_content(node)
    if kind in _PRINTED_LEAVES:
        return True
    if kind in _CONTAINER_TYPES:
        return any(_prints_content(child) for child in node["children"])
    if kind == "repeat":
        return _prints_content(node["template"])
    return False


def _framed(node: dict[str, Any]) -> bool:
    style = node.get("style") if isinstance(node.get("style"), dict) else {}
    return (style.get("border") in _FRAME_BORDERS
            or style.get("background") in _FRAME_BACKGROUNDS)


def _fill_classes(layout: dict[str, Any]) -> tuple[dict[int, tuple[str, ...]], bool]:
    """Decide, once per layout, which nodes may use a slot's spare height.

    Layout revision 2 gives spare height to the places a child writes or
    draws: writing lines, and framed containers that print nothing (answer
    and drawing areas).  Text, icons and pictures keep their token size.  A
    framed empty box inside a row or a grid of three or more columns is a
    letter/answer cell: it keeps a usable minimum size but never stretches,
    so a row of letter boxes does not turn into tall bars.

    Returns extra classes by node identity and whether the root can grow.
    """
    classes: dict[int, list[str]] = {}

    def add(node: dict[str, Any], name: str) -> None:
        classes.setdefault(id(node), []).append(name)

    def visit(node: dict[str, Any], context: str, columns: int) -> bool:
        kind = node["type"]
        if kind == "writing_lines":
            # Lines spread out to at most a comfortable handwriting pitch;
            # more height is left for answer areas.  In a row they stretch
            # to the row's height so they stay level with the row's text.
            if context != "row":
                add(node, f"wbp-lines-{node['count']}")
            return True
        if kind in components.GROWING:
            return True
        if kind == "repeat":
            if visit(node["template"], "grid", node["columns"]):
                add(node["template"], "wbp-grow")
                return True
            return False
        if kind not in _CONTAINER_TYPES:
            return False
        child_context = {"row": "row", "grid": "grid"}.get(kind, "column")
        child_columns = node["columns"] if kind == "grid" else 1
        grows = False
        for child in node["children"]:
            if visit(child, child_context, child_columns):
                add(child, "wbp-grow")
                grows = True
        if _framed(node) and not _prints_content(node):
            if not grows and (context == "row" or (context == "grid" and columns >= 3)):
                add(node, "wbp-answer-cell")
                return False
            add(node, "wbp-answer-area")
            return True
        style = node.get("style") if isinstance(node.get("style"), dict) else {}
        if grows and kind in {"stack", "box"} and "justify" not in style:
            # Height the growing items cannot use is shared above and below
            # the content instead of collecting at the bottom.
            add(node, "wbp-fill-center")
        return grows

    grows = visit(layout, "column", 1)
    return {key: tuple(value) for key, value in classes.items()}, grows


def layout_grows(layout: Mapping[str, Any]) -> bool:
    """Whether a validated layout has writing or answer space that uses spare height."""
    return _fill_classes(dict(layout))[1]


def _render_body(layout: dict[str, Any], data: dict[str, Any], icon_renderer: IconRenderer | None,
                 picture_renderer: PictureRenderer | None, *, dynamic_is_escaped: bool,
                 layout_revision: int, shell: Mapping[str, Any] | None = None) -> str:
    """Render the layout for one layout revision.

    Revision 1 output is frozen: it is exactly the markup published books
    already use.  Revision 2 wraps the layout in a slot body that fills its
    slot and annotates nodes that may use spare height; a package shell adds
    Studio's frame and heading bar around it.
    """
    instruction = ""
    if shell:
        instruction = _render_value(_lookup(data, shell["instruction"]))
        if not dynamic_is_escaped:
            instruction = html.escape(instruction, quote=True)
    if layout_revision == 1:
        body = _render_node(layout, data, icon_renderer, picture_renderer,
                            dynamic_is_escaped=dynamic_is_escaped)
        if shell:
            # Revision 1 has no frames; the instruction is still printed.
            body = (f'<p class="wbp-text wbp-font-size-label wbp-font-weight-bold">'
                    f"{instruction}</p>{body}")
        return body
    if layout_revision not in LAYOUT_REVISIONS:
        raise ValueError(f"unsupported layout revision: {layout_revision!r}")
    extra, grows = _fill_classes(layout)
    if grows:
        extra[id(layout)] = extra.get(id(layout), ()) + ("wbp-grow",)
    body = _render_node(layout, data, icon_renderer, picture_renderer,
                        dynamic_is_escaped=dynamic_is_escaped, extra_classes=extra)
    placement = "wbp-slot-fill" if grows else "wbp-slot-center"
    body = f'<div class="wbp-slot-body {placement}">{body}</div>'
    if not shell:
        return body
    icon = ""
    if shell.get("icon"):
        icon_id = str(shell["icon"])
        mark = (icon_renderer(icon_id) if icon_renderer else
                f'<span class="wbp-icon-placeholder" data-icon="{html.escape(icon_id, quote=True)}"></span>')
        icon = f'<div class="fv2-shell-icon" aria-hidden="true">{mark}</div>'
    return (f'<div class="fv2-shell"><div class="fv2-shell-head">{icon}'
            f'<p class="fv2-shell-instruction">{instruction}</p></div>{body}</div>')


def _render_node(node: dict[str, Any], data: dict[str, Any], icon_renderer: IconRenderer | None,
                 picture_renderer: PictureRenderer | None = None,
                 item: Any = None, *, dynamic_is_escaped: bool = False,
                 extra_classes: Mapping[int, tuple[str, ...]] | None = None) -> str:
    kind = node["type"]
    classes = f"wbp-{kind.replace('_', '-')} {_classes(node.get('style'))}".strip()
    if extra_classes and id(node) in extra_classes:
        classes = f"{classes} {' '.join(extra_classes[id(node)])}"
    class_attr = html.escape(classes, quote=True)
    if kind == "classic_block":
        # Trusted classic renderer: it escapes every value itself.
        return classic.render(node["block"], classic.unescape(data) if dynamic_is_escaped
                              else data)
    if kind in components.COMPONENT_TYPES:
        def text(value: Any) -> str:
            rendered = _render_value(value)
            return rendered if dynamic_is_escaped else html.escape(rendered, quote=True)

        return components.render(node, classes, lambda source: _lookup(data, source, item), text,
                                 icon_renderer, picture_renderer)
    if kind in _CONTAINER_TYPES:
        extra = f' data-columns="{node["columns"]}"' if kind == "grid" else ""
        children = "".join(_render_node(child, data, icon_renderer, picture_renderer, item,
                                        dynamic_is_escaped=dynamic_is_escaped,
                                        extra_classes=extra_classes)
                           for child in node["children"])
        return f'<div class="{class_attr}"{extra}>{children}</div>'
    if kind == "text":
        if "literal" in node:
            value = html.escape(node["literal"], quote=True)
        else:
            value = _render_value(_lookup(data, node["source"], item))
            if not dynamic_is_escaped:
                value = html.escape(value, quote=True)
        return f'<p class="{class_attr}">{value}</p>'
    if kind == "icon":
        icon_id = node.get("icon") or _lookup(data, node["source"], item)
        label = html.escape(node.get("label", str(icon_id).replace("-", " ").title()), quote=True)
        body = (icon_renderer(str(icon_id)) if icon_renderer else
                f'<span class="wbp-icon-placeholder" data-icon="{html.escape(str(icon_id), quote=True)}"></span>')
        return f'<div class="{class_attr}" role="img" aria-label="{label}">{body}</div>'
    if kind == "picture":
        picture_id = node.get("picture") or _lookup(data, node["source"], item)
        label = html.escape(
            node.get("label", str(picture_id).replace("-", " ").title()), quote=True)
        body = (picture_renderer(str(picture_id)) if picture_renderer else
                f'<span class="wbp-picture-placeholder" '
                f'data-picture="{html.escape(str(picture_id), quote=True)}"></span>')
        size = html.escape(str(node["size"]), quote=True)
        return (f'<div class="{class_attr} wbp-picture-size-{size}" role="img" '
                f'aria-label="{label}" data-picture-fit="contain">{body}</div>')
    if kind == "writing_lines":
        lines = "".join(f'<span class="wbp-writing-line wbp-line-{node["line_style"]}"></span>'
                        for _ in range(node["count"]))
        return f'<div class="{class_attr}">{lines}</div>'
    if kind == "choice_list":
        entries = []
        marker = node["marker"]
        for index, choice in enumerate(_lookup(data, node["source"], item)):
            if marker == "letter":
                marker_html = f'<span>{chr(65 + index)}</span>'
            elif marker == "number":
                marker_html = f'<span>{index + 1}</span>'
            elif marker in {"circle", "square"}:
                marker_html = (f'<span class="wbp-choice-marker wbp-choice-marker-{marker}" '
                               f'role="img" aria-label="Empty {marker}"></span>')
            else:
                marker_html = '<span aria-hidden="true"></span>'
            rendered = _render_value(choice)
            if not dynamic_is_escaped:
                rendered = html.escape(rendered, quote=True)
            entries.append(f'<div class="wbp-choice">{marker_html}<span>{rendered}</span></div>')
        return (f'<div class="{class_attr}" data-columns="{node["columns"]}">'
                f'{"".join(entries)}</div>')
    if kind == "divider":
        return f'<div class="{class_attr}" aria-hidden="true"></div>'
    if kind == "spacer":
        return f'<div class="{class_attr} wbp-spacer-{node["size"]}" aria-hidden="true"></div>'
    values = _lookup(data, node["source"], item)
    children = "".join(_render_node(node["template"], data, icon_renderer, picture_renderer, child,
                                    dynamic_is_escaped=dynamic_is_escaped,
                                    extra_classes=extra_classes) for child in values)
    return f'<div class="{class_attr}" data-columns="{node["columns"]}">{children}</div>'


_PACKAGE_CSS = """
.wbp-root { display:flex; flex-direction:column; color:var(--wbp-ink,#111); }
.wbp-stack,.wbp-box { display:flex; flex-direction:column; }
.wbp-row { display:flex; flex-direction:row; flex-wrap:wrap; }
.wbp-grid,.wbp-repeat,.wbp-choice-list { display:grid; grid-template-columns:repeat(var(--wbp-columns,1),minmax(0,1fr)); }
.wbp-grid[data-columns="2"],.wbp-repeat[data-columns="2"],.wbp-choice-list[data-columns="2"] { --wbp-columns:2; }
.wbp-grid[data-columns="3"],.wbp-repeat[data-columns="3"],.wbp-choice-list[data-columns="3"] { --wbp-columns:3; }
.wbp-grid[data-columns="4"],.wbp-repeat[data-columns="4"],.wbp-choice-list[data-columns="4"] { --wbp-columns:4; }
.wbp-grid[data-columns="5"],.wbp-repeat[data-columns="5"] { --wbp-columns:5; }
.wbp-grid[data-columns="6"],.wbp-repeat[data-columns="6"] { --wbp-columns:6; }
.wbp-border-none { border:none; }.wbp-border-thin { border:1px solid currentColor; }
.wbp-border-medium { border:2px solid currentColor; }.wbp-border-dashed { border:1px dashed currentColor; }
.wbp-border-dotted { border:1px dotted currentColor; }.wbp-background-transparent { background:transparent; }
.wbp-background-paper { background:#fff; }.wbp-background-soft { background:#f2f2f2; }
.wbp-background-accent-light { background:var(--wbp-accent-light,#e8e8e8); }
.wbp-padding-none { padding:0; }.wbp-padding-xs { padding:3pt; }.wbp-padding-sm { padding:6pt; }
.wbp-padding-md { padding:10pt; }.wbp-padding-lg { padding:16pt; }
.wbp-gap-none { gap:0; }.wbp-gap-xs { gap:3pt; }.wbp-gap-sm { gap:6pt; }
.wbp-gap-md { gap:10pt; }.wbp-gap-lg { gap:16pt; }
.wbp-align-start { align-items:flex-start; }.wbp-align-center { align-items:center; }
.wbp-align-end { align-items:flex-end; }.wbp-align-stretch { align-items:stretch; }
.wbp-justify-start { justify-content:flex-start; }.wbp-justify-center { justify-content:center; }
.wbp-justify-end { justify-content:flex-end; }.wbp-justify-between { justify-content:space-between; }
.wbp-justify-evenly { justify-content:space-evenly; }
.wbp-font-size-caption { font-size:9pt; }.wbp-font-size-body { font-size:13pt; }
.wbp-font-size-label { font-size:15pt; }.wbp-font-size-heading { font-size:18pt; }
.wbp-font-weight-regular { font-weight:400; }.wbp-font-weight-semibold { font-weight:600; }
.wbp-font-weight-bold { font-weight:700; }.wbp-text-align-left { text-align:left; }
.wbp-text-align-center { text-align:center; }.wbp-text-align-right { text-align:right; }
.wbp-radius-none { border-radius:0; }.wbp-radius-sm { border-radius:4pt; }
.wbp-radius-md { border-radius:8pt; }.wbp-radius-full { border-radius:999pt; }
.wbp-icon { display:flex; }.wbp-icon svg { width:100%; height:100%; }
.wbp-icon-size-xs { width:18pt; height:18pt; }.wbp-icon-size-sm { width:28pt; height:28pt; }
.wbp-icon-size-md { width:42pt; height:42pt; }.wbp-icon-size-lg { width:60pt; height:60pt; }
.wbp-icon-size-xl { width:90pt; height:90pt; }.wbp-writing-lines { display:grid; gap:12pt; }
.wbp-picture { display:flex; align-items:center; justify-content:center; max-width:100%; flex:0 0 auto; }
.wbp-picture img { display:block; width:100%; height:100%; max-width:100%; max-height:100%; object-fit:contain; }
.wbp-picture-size-xs { width:36pt; height:36pt; }.wbp-picture-size-sm { width:54pt; height:54pt; }
.wbp-picture-size-md { width:72pt; height:72pt; }.wbp-picture-size-lg { width:96pt; height:96pt; }
.wbp-picture-size-xl { width:144pt; height:144pt; }
.wbp-writing-line { display:block; min-height:22pt; border-bottom:1px solid currentColor; }
.wbp-line-dashed { border-bottom-style:dashed; }.wbp-line-dotted { border-bottom-style:dotted; }
.wbp-choice { display:flex; gap:6pt; align-items:flex-start; min-width:0; overflow-wrap:anywhere; }
.wbp-choice-marker { display:inline-block; flex:none; align-self:center; width:.9em; height:.9em;
  box-sizing:border-box; border:.075em solid currentColor; }
.wbp-choice-marker-circle { border-radius:50%; }
.wbp-divider { border-top:1px solid currentColor; }.wbp-spacer-xs { height:3pt; }
.wbp-spacer-sm { height:6pt; }.wbp-spacer-md { height:10pt; }.wbp-spacer-lg { height:16pt; }
""".strip()

# Layout revision 2 corrections.  Every rule is scoped to ``.fv2-r2`` so pages
# rendered with revision 1 keep their published appearance byte for byte.
#  - The slot body fills the slot.  Content that has somewhere to write or draw
#    takes the spare height; other content is centred instead of leaving an
#    empty strip at the bottom of the slot.  Writing lines spread out to at
#    most the age band's handwriting pitch; answer areas take the rest.
#  - Writing lines, dividers, grids and choice lists span the width available
#    even inside a centre-aligned stack, where they previously collapsed to
#    zero width.
#  - Framed boxes that print nothing never collapse below a usable size.
#  - Text starts at the body token size with no browser paragraph margins, so
#    the Block Lab proof and the printed page space text identically; only
#    gap and padding tokens add space.
#  - Growing items keep their automatic minimum size, so content that is too
#    tall still overflows the slot (and fails the proof) instead of being
#    squeezed on top of its neighbours.
#  - Every size token reads a variable set for the format's age band and the
#    trim (format_v2_design), and a package with a ``shell`` gets a frame and
#    heading bar drawn by Studio in the format's block style.  The frame
#    never clips: content too tall for the slot must stay measurable as
#    overflow, never be cut off silently in print.
_PACKAGE_CSS_R2 = (
    # Defaults: band 7-9 on 6x9.  A book or proof overrides them for its band.
    f".fv2-r2 {{ {design_tokens(DEFAULT_AGE_BAND, '6x9').css_variables()} }}\n"
) + """
.fv2-r2 .wbp-slot-body { display:flex; flex-direction:column; height:100%; min-height:0;
  font-size:var(--fv2-font-body); line-height:var(--fv2-line-height); }
.fv2-r2 :where(.wbp-text) { margin:0; }
.fv2-r2 .wbp-slot-center { justify-content:center; }
.fv2-r2 .wbp-slot-body > .wbp-grow { flex:1 1 auto; }
.fv2-r2 .wbp-stack > .wbp-grow,.fv2-r2 .wbp-box > .wbp-grow { flex:1 1 auto; align-self:stretch; }
.fv2-r2 .wbp-row > .wbp-grow { align-self:stretch; }
.fv2-r2 .wbp-grid.wbp-grow,.fv2-r2 .wbp-repeat.wbp-grow { grid-auto-rows:minmax(min-content,1fr); }
.fv2-r2 .wbp-writing-lines,.fv2-r2 .wbp-divider,.fv2-r2 .wbp-grid,.fv2-r2 .wbp-repeat,
.fv2-r2 .wbp-choice-list { align-self:stretch; justify-self:stretch; min-width:0; }
.fv2-r2 :where(.wbp-writing-lines) { gap:var(--fv2-writing-gap); }
.fv2-r2 .wbp-writing-line { min-height:var(--fv2-line-min); }
.fv2-r2 .wbp-row > .wbp-writing-lines { flex:1 1 40%; min-width:35%; }
.fv2-r2 .wbp-writing-lines.wbp-grow { display:flex; flex-direction:column; justify-content:space-evenly; }
.fv2-r2 .wbp-fill-center { justify-content:center; }
.fv2-r2 .wbp-answer-area { align-self:stretch; min-height:var(--fv2-area); }
.fv2-r2 .wbp-answer-cell { min-width:var(--fv2-cell); min-height:var(--fv2-cell); }
.fv2-r2 .fv2-shell { display:flex; flex-direction:column; height:100%; min-height:0; }
.fv2-r2 .fv2-shell > .wbp-slot-body { flex:1 1 auto; height:auto; }
.fv2-r2 .fv2-shell-head { flex:none; display:flex; align-items:center; gap:var(--fv2-space-sm); }
.fv2-r2 .fv2-shell-instruction { margin:0; font-family:var(--fv2-heading-font,inherit); font-weight:700;
  font-size:var(--fv2-instruction); line-height:1.2; color:var(--fv2-heading-color,#111); }
.fv2-r2 .fv2-shell-icon { flex:none; display:flex; align-items:center; justify-content:center;
  width:calc(var(--fv2-instruction) * 1.8); height:calc(var(--fv2-instruction) * 1.8);
  border-radius:999pt; background:var(--fv2-accent-soft,#eee); color:var(--fv2-heading-color,#111); }
.fv2-r2 .fv2-shell-icon svg,.fv2-r2 .fv2-shell-icon .wbp-icon-placeholder {
  display:block; width:62%; height:62%; }
.fv2-style-card .fv2-shell,.fv2-style-outline .fv2-shell { border:1.25pt solid var(--fv2-rule-color,#555);
  border-radius:8pt; }
.fv2-style-card .fv2-shell-head,.fv2-style-outline .fv2-shell-head {
  padding:var(--fv2-space-xs) var(--fv2-space-sm); border-bottom:1pt solid var(--fv2-rule-color,#555); }
.fv2-style-card .fv2-shell-head { background:var(--fv2-accent-soft,#eee); border-radius:6.75pt 6.75pt 0 0; }
.fv2-style-card .fv2-shell > .wbp-slot-body,.fv2-style-outline .fv2-shell > .wbp-slot-body {
  padding:var(--fv2-space-sm); }
.fv2-style-plain .fv2-shell-head { padding-bottom:var(--fv2-space-xs); }
""".strip() + "\n" + "\n".join(
    # Every size token measures what the format's age band and the trim say.
    [f".fv2-r2 .wbp-font-size-{role} {{ font-size:var(--fv2-font-{role}); }}"
     for role in FONT_SIZE_POINTS]
    + [f".fv2-r2 .wbp-icon-size-{step} {{ width:var(--fv2-icon-{step}); height:var(--fv2-icon-{step}); }}"
       for step in ICON_SIZE_POINTS]
    + [f".fv2-r2 .wbp-picture-size-{step} {{ width:var(--fv2-picture-{step}); "
       f"height:var(--fv2-picture-{step}); }}" for step in PICTURE_SIZE_POINTS]
    + [f".fv2-r2 .wbp-{kind}-{step} {{ {rule}:var(--fv2-space-{step}); }}"
       for kind, rule in (("padding", "padding"), ("gap", "gap"), ("spacer", "height"))
       for step in ("xs", "sm", "md", "lg")]
    + [f".fv2-r2 .wbp-lines-{count}.wbp-grow {{ max-height:calc({count} * var(--fv2-line-pitch)"
       f" + {count - 1} * var(--fv2-writing-gap)); }}" for count in range(1, 13)]
)


# Separates the shared stylesheets inside one package's CSS so a book can
# print each shared stylesheet once however many packages use it.
CSS_CHUNK = "\n/* wbp-shared-css */\n"


def package_css(layout_revision: int = 1) -> str:
    """Trusted stylesheet for packages rendered with one layout revision.

    Revision-2 sizes are CSS variables.  The page (or proof) that renders
    the packages sets them from ``format_v2_design.tokens`` for its age band
    and trim, so this stylesheet is the same for every book.
    """
    if layout_revision == 1:
        return _PACKAGE_CSS
    if layout_revision not in LAYOUT_REVISIONS:
        raise ValueError(f"unsupported layout revision: {layout_revision!r}")
    return f"{_PACKAGE_CSS}\n{_PACKAGE_CSS_R2}"


@dataclass(frozen=True)
class WorkbookBlockPackage:
    """An immutable, validated package represented by canonical JSON."""

    id: str
    version: int
    label: str
    order: int
    size: str
    fingerprint: str
    canonical_json: str

    def manifest(self) -> dict[str, Any]:
        return json.loads(self.canonical_json)

    @property
    def units(self) -> int:
        return SIZE_UNITS[self.size]

    def slot_height_inches(self, trim: str) -> float:
        return C.get_trim(trim).content_h * self.units / TOTAL_PAGE_UNITS

    def validate_content(self, payload: str | Mapping[str, Any]) -> dict[str, Any]:
        content = _plain_json(payload)
        package = self.manifest()
        validator = Draft202012Validator(package["content_schema"])
        diagnostics = []
        for error in sorted(validator.iter_errors(content),
                            key=lambda item: (tuple(str(part) for part in item.absolute_path), item.message)):
            suffix = "".join(f"[{part}]" if isinstance(part, int) else f".{part}"
                             for part in error.absolute_path)
            diagnostics.append(PackageDiagnostic("content.schema", f"${suffix}", error.message))
        if not diagnostics:
            diagnostics.extend(_semantic_problems(package["rules"], content, "$"))
            diagnostics.extend(_classic_problems(package, content, "$"))
        if diagnostics:
            raise BlockPackageValidationError(diagnostics)
        return content

    def render(self, payload: str | Mapping[str, Any],
               icon_renderer: IconRenderer | None = None,
               picture_renderer: PictureRenderer | None = None,
               *, layout_revision: int = 1) -> str:
        content = self.validate_content(payload)
        package = self.manifest()
        body = _render_body(package["layout"], content, icon_renderer, picture_renderer,
                            dynamic_is_escaped=False, layout_revision=layout_revision,
                            shell=package.get("shell"))
        return (f'<section class="wbp-root wbp-size-{self.size}" '
                f'data-workbook-block="{self.id}" data-block-version="{self.version}">{body}</section>')

    def answer(self, payload: str | Mapping[str, Any]) -> str:
        content = self.validate_content(payload)
        package = self.manifest()
        answer = package["rules"]["answer"]
        kind = answer["type"]
        if kind == "classic":
            return classic.answer(package["layout"]["block"], content)
        if kind == "open_response":
            return answer["text"]
        if kind == "field":
            return _render_value(_lookup(content, answer["field"]))
        if kind == "join":
            return answer["separator"].join(_render_value(item)
                                             for item in _lookup(content, answer["field"]))
        choices = _lookup(content, answer["choices_field"])
        index = _lookup(content, answer["index_field"])
        if not 0 <= index < len(choices):
            raise BlockPackageValidationError((PackageDiagnostic(
                "content.answer_index", f"$.{answer['index_field']}",
                "Answer index is outside the choices array."),))
        return f"{chr(65 + index)}. {choices[index]}"

    def to_block_definition(self, icon_renderer: IconRenderer | None = None,
                            picture_renderer: PictureRenderer | None = None,
                            *, layout_revision: int = 1) -> BlockDefinition:
        """Adapt this package to the existing isolated category registry.

        The existing registry escapes strings before calling ``renderer``;
        this adapter therefore renders its already-escaped copy without
        interpreting any value as markup.  Asset resolution remains an
        explicit, trusted runtime dependency.  ``layout_revision`` selects
        the page layout rules of the Book Format that uses this package.
        """
        if layout_revision not in LAYOUT_REVISIONS:
            raise ValueError(f"unsupported layout revision: {layout_revision!r}")
        package = self.manifest()
        if package["assets"]["icons"] and icon_renderer is None:
            raise ValueError("an icon renderer is required for this package")
        if package["assets"].get("pictures") and picture_renderer is None:
            raise ValueError("a picture renderer is required for this package")

        def semantic_validator(data: dict[str, Any]) -> None:
            diagnostics = (_semantic_problems(package["rules"], data, "$")
                           + _classic_problems(package, data, "$"))
            if diagnostics:
                raise ValueError(diagnostics[0].message)

        def renderer(escaped_data: dict[str, Any]) -> str:
            return _render_body(package["layout"], escaped_data, icon_renderer, picture_renderer,
                                dynamic_is_escaped=True, layout_revision=layout_revision,
                                shell=package.get("shell"))

        def budget(data: dict[str, Any], trim: str) -> float:
            return self.slot_height_inches(trim)

        def answer(data: dict[str, Any]) -> str:
            spec = package["rules"]["answer"]
            if spec["type"] == "classic":
                return classic.answer(package["layout"]["block"], classic.unescape(data))
            if spec["type"] == "open_response":
                return spec["text"]
            if spec["type"] == "field":
                return _render_value(_lookup(data, spec["field"]))
            if spec["type"] == "join":
                return spec["separator"].join(_render_value(item)
                                               for item in _lookup(data, spec["field"]))
            choices = _lookup(data, spec["choices_field"])
            index = _lookup(data, spec["index_field"])
            if not 0 <= index < len(choices):
                raise ValueError("answer index is outside the choices array")
            return f"{chr(65 + index)}. {choices[index]}"

        def mock() -> dict[str, Any]:
            return copy.deepcopy(package["fixtures"]["normal"])

        prompt_contract = (
            f"{package['content_prompt']}\n"
            f"Return content matching this JSON Schema: {_canonical(package['content_schema'])}"
        )
        if package.get("shell"):
            prompt_contract += (
                f"\nThe '{package['shell']['instruction']}' field is printed as this block's "
                "heading: one short sentence telling the child what to do."
            )
        return BlockDefinition(
            id=self.id,
            order=self.order,
            schema=package["content_schema"],
            prompt_contract=prompt_contract,
            renderer=renderer,
            budget=budget,
            semantic_validator=semantic_validator,
            answer=answer,
            # Component styles are added only for packages that use them, so
            # revision-1 pages of older packages keep their exact stylesheet.
            css=CSS_CHUNK.join(
                [package_css(layout_revision)]
                + ([components.COMPONENT_CSS]
                   if components.uses_components(package["layout"]) else [])
                + ([classic.stylesheet()]
                   if package["layout"].get("type") == "classic_block" else [])),
            mock_factory=mock,
            configuration_digest=self.fingerprint,
        )


def validate_block_package(
        payload: str | Mapping[str, Any], *,
        available_icons: Iterable[str | tuple[str, int]] | None = None,
        available_pictures: Iterable[str | tuple[str, int]] | None = None,
        available_fonts: Iterable[str | tuple[str, int]] | None = None,
        ) -> WorkbookBlockPackage:
    """Validate and canonicalize one untrusted V2 package.

    Passing the installed asset inventory enables the missing-asset gate.
    Inventory entries may be IDs (when only availability matters) or exact
    ``(id, version)`` pairs (recommended for activation).
    """
    data = _plain_json(payload)
    problems = _Problems()
    # ``shell`` is optional: packages published before it remain valid.
    _exact_fields(data, _PACKAGE_FIELDS, "$", problems, required=_PACKAGE_FIELDS - {"shell"})
    _validate_identity(data, problems)

    schema = data.get("content_schema")
    _validate_content_schema(schema, "$.content_schema", problems)
    if not isinstance(schema, dict) or schema.get("type") != "object":
        problems.add("schema.root", "$.content_schema", "The root content schema must be an object.")
        schema = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
    else:
        try:
            Draft202012Validator.check_schema(schema)
        except Exception as exc:
            problems.add("schema.invalid", "$.content_schema", "The content schema is invalid.", str(exc))

    icons, pictures, fonts = _validate_assets(
        data.get("assets"), problems,
        _normalize_available(available_icons), _normalize_available(available_pictures),
        _normalize_available(available_fonts),
    )
    _validate_layout(data.get("layout"), "$.layout", schema, problems,
                     icons, pictures, fonts, [0])
    _validate_shell(data, schema, icons, problems)
    layout = data.get("layout")
    classic_layout = isinstance(layout, dict) and layout.get("type") == "classic_block"
    classic_answer = (isinstance(data.get("rules"), dict)
                      and isinstance(data["rules"].get("answer"), dict)
                      and data["rules"]["answer"].get("type") == "classic")
    if classic_layout != classic_answer:
        problems.add("rules.classic", "$.rules.answer.type",
                     "A classic_block layout and the classic answer type go together.")
    _validate_rules(data.get("rules"), schema, problems)
    _validate_fixtures(data.get("fixtures"), schema, data.get("rules"), problems)
    if not problems.items and isinstance(data.get("fixtures"), dict):
        for name in ("minimum", "normal", "maximum"):
            problems.items.extend(_classic_problems(data, data["fixtures"].get(name),
                                                    f"$.fixtures.{name}"))
    problems.raise_if_any()

    canonical = _canonical(data)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert _SHA.fullmatch(digest)
    return WorkbookBlockPackage(
        id=data["id"], version=data["version"], label=data["label"],
        order=data["order"], size=data["size"], fingerprint=digest,
        canonical_json=canonical,
    )


def block_package_capabilities() -> dict[str, Any]:
    """Return the machine-readable allowlist used by the future prompt builder."""
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": PACKAGE_KIND,
        "sizes": dict(SIZE_UNITS),
        "page_units": TOTAL_PAGE_UNITS,
        "layout_primitives": sorted(_NODE_TYPES),
        "style_tokens": {name: sorted(values) for name, values in _STYLE_TOKENS.items()},
        "measurements": {
            "font_sizes_pt": dict(FONT_SIZE_POINTS),
            "icon_sizes_pt": dict(ICON_SIZE_POINTS),
            "picture_sizes_pt": dict(PICTURE_SIZE_POINTS),
            "padding_and_gap_pt": dict(SPACE_POINTS),
            "writing_line_min_height_pt": 22,
            "writing_line_gap_pt": 12,
        },
        "shell": {"fields": ["instruction", "icon"], "required": ["instruction"]},
        "components": dict(components.COMPONENT_HELP),
        "age_bands": {
            band: {trim: design_tokens(band, trim).as_dict() for trim in ("6x9", "8.5x11")}
            for band in AGE_BANDS
        },
        "rules": {
            "answers": ["open_response", "field", "join", "indexed_choice"],
            "assertions": ["nonblank", "distinct", "member", "equals"],
        },
        "restrictions": [
            "JSON data only",
            "no HTML, CSS, JavaScript, Python, URLs, network requests, or filesystem paths",
            "all text and arrays must have explicit maximum bounds",
            "all icons, pictures, and fonts must be versioned asset references",
            "minimum, normal, and maximum fixtures are required",
        ],
    }
