"""Validated, self-contained SVG icons for *new* guided book definitions.

This module is deliberately separate from ``kidsbook.icons``. A book/category
pins a :class:`GuidedIconPack` fingerprint; changing an uploaded icon therefore
requires a new definition version and cannot silently change an older book.

Only simple, static SVG geometry is accepted. Validation is intentionally
conservative: unsupported SVG features must be converted to paths before
upload. This is a safety/structure gate, not a substitute for the private
print-layout test required before activating a definition. License metadata
records the uploader's claim; it cannot establish ownership or permission.
"""
from __future__ import annotations

import hashlib
import html
import json
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Iterable, Mapping

from .models import StudioError


_SVG_NS = "http://www.w3.org/2000/svg"
_ID = re.compile(r"[a-z][a-z0-9-]{0,63}\Z", re.ASCII)
_CSS_CLASSES = re.compile(r"[a-zA-Z_][a-zA-Z0-9_-]*(?: [a-zA-Z_][a-zA-Z0-9_-]*)*\Z", re.ASCII)
_LICENSES = frozenset({
    "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "CC0-1.0",
    "CC-BY-3.0", "CC-BY-4.0", "CC-BY-SA-3.0", "CC-BY-SA-4.0",
    "ISC", "MIT", "OFL-1.1", "Unlicense", "LicenseRef-UserOwned",
})
_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?\Z", re.ASCII)
_PATH_TOKEN = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", re.ASCII)
_XML_PROLOG = re.compile(r'''\A\s*<\?xml\s+version=["']1\.0["'](?:\s+encoding=["']UTF-8["'])?\s*\?>''', re.ASCII)
_PATH_ARITY = {"m": 2, "l": 2, "h": 1, "v": 1, "c": 6, "s": 4,
               "q": 4, "t": 2, "a": 7, "z": 0}
_GEOMETRY = {
    "path": frozenset({"d"}),
    "circle": frozenset({"cx", "cy", "r"}),
    "ellipse": frozenset({"cx", "cy", "rx", "ry"}),
    "rect": frozenset({"x", "y", "width", "height", "rx", "ry"}),
    "line": frozenset({"x1", "y1", "x2", "y2"}),
    "polyline": frozenset({"points"}),
    "polygon": frozenset({"points"}),
}
_PAINT = frozenset({"fill", "stroke", "stroke-width", "stroke-linecap",
                    "stroke-linejoin", "stroke-miterlimit", "fill-rule",
                    "fill-opacity", "stroke-opacity", "opacity"})
_NUMERIC = frozenset({"cx", "cy", "r", "rx", "ry", "x", "y", "width", "height",
                      "x1", "y1", "x2", "y2", "stroke-width", "stroke-miterlimit",
                      "fill-opacity", "stroke-opacity", "opacity"})
_COLORS = frozenset({"none", "currentColor", "black", "white"})
_MAX_SVG_BYTES = 64 * 1024
_MAX_ELEMENTS = 128
_MAX_DEPTH = 12
_MAX_COORD = 4096.0


@dataclass(frozen=True)
class IconSpec:
    """One uploaded icon; ``svg`` contains a complete standalone SVG file."""

    id: str
    label: str
    keywords: tuple[str, ...]
    license: str
    svg: str
    attribution: str = ""
    source: str = ""


@dataclass(frozen=True)
class _CompiledIcon:
    spec: IconSpec
    view_box: str
    root_paint: str
    inner: str


def _invalid(icon_id: str, issue: str) -> StudioError:
    return StudioError("invalid_guided_icon", f"Icon '{icon_id}' cannot be used: {issue}",
                       details=(issue,))


def _number(value: str, *, icon_id: str, name: str, limit: float = _MAX_COORD) -> float:
    if not _NUMBER.fullmatch(value):
        raise _invalid(icon_id, f"{name} must be a plain number without units.")
    number = float(value)
    if not math.isfinite(number) or abs(number) > limit:
        raise _invalid(icon_id, f"{name} is outside the supported size range.")
    return number


def _number_list(value: str, *, icon_id: str, name: str) -> list[float]:
    if len(value) > 8192:
        raise _invalid(icon_id, f"{name} is too long.")
    pieces = [part for part in re.split(r"[\s,]+", value.strip()) if part]
    if not pieces:
        raise _invalid(icon_id, f"{name} is empty.")
    return [_number(part, icon_id=icon_id, name=name) for part in pieces]


def _path(value: str, *, icon_id: str) -> None:
    if not value or len(value) > 8192:
        raise _invalid(icon_id, "Path data is empty or too long.")
    tokens = []
    position = 0
    for match in _PATH_TOKEN.finditer(value):
        if re.search(r"[^\s,]", value[position:match.start()]):
            raise _invalid(icon_id, "Path data contains an unsupported command or character.")
        tokens.append(match.group())
        position = match.end()
    if not tokens or re.search(r"[^\s,]", value[position:]):
        raise _invalid(icon_id, "Path data contains an unsupported command or character.")
    if tokens[0] not in ("M", "m"):
        raise _invalid(icon_id, "A path must start with a move command.")
    index = 0
    draws = False
    while index < len(tokens):
        command = tokens[index]
        if command not in _PATH_ARITY and command.lower() not in _PATH_ARITY:
            raise _invalid(icon_id, "Malformed path command.")
        index += 1
        arity = _PATH_ARITY[command.lower()]
        next_command = index
        while next_command < len(tokens) and tokens[next_command] not in _PATH_ARITY and tokens[next_command].lower() not in _PATH_ARITY:
            next_command += 1
        args = tokens[index:next_command]
        if arity == 0:
            if args:
                raise _invalid(icon_id, "Close-path cannot have coordinates.")
        elif len(args) < arity or len(args) % arity:
            raise _invalid(icon_id, f"Path command {command} has incomplete coordinates.")
        if (command.lower() == "m" and len(args) > 2) or command.lower() not in {"m", "z"}:
            draws = True
        for offset, token in enumerate(args):
            number = _number(token, icon_id=icon_id, name="path coordinate")
            if command.lower() == "a" and offset % 7 in (3, 4) and number not in (0, 1):
                raise _invalid(icon_id, "Arc flags must be 0 or 1.")
        index = next_command
    if not draws:
        raise _invalid(icon_id, "The path has no line or curve to print.")


def _svg_name(tag: str, *, icon_id: str) -> str:
    if tag.startswith("{"):
        namespace, _, name = tag[1:].partition("}")
        if namespace != _SVG_NS:
            raise _invalid(icon_id, "Only the SVG namespace is allowed.")
        return name
    return tag


def _attributes(tag: str, attrs: Mapping[str, str], *, icon_id: str) -> str:
    permitted = (_PAINT | _GEOMETRY.get(tag, frozenset())) if tag != "svg" else (_PAINT | {"viewBox", "width", "height"})
    if tag == "g":
        permitted = _PAINT
    result = []
    if len(attrs) > 20:
        raise _invalid(icon_id, "A shape has too many attributes.")
    for name, value in sorted(attrs.items()):
        if name not in permitted:
            raise _invalid(icon_id, f"Unsupported SVG attribute: {name}.")
        if len(value) > 8192:
            raise _invalid(icon_id, f"SVG attribute {name} is too long.")
        if name in _NUMERIC:
            number = _number(value, icon_id=icon_id, name=name)
            if name in {"r", "rx", "ry", "width", "height"} and number <= 0:
                raise _invalid(icon_id, f"{name} must be greater than zero to print.")
            if name in {"stroke-width", "stroke-miterlimit"} and number < 0:
                raise _invalid(icon_id, f"{name} cannot be negative.")
            if name in {"opacity", "stroke-opacity", "fill-opacity"} and not 0 <= number <= 1:
                raise _invalid(icon_id, f"{name} must be between 0 and 1.")
        elif name == "d":
            _path(value, icon_id=icon_id)
        elif name == "points":
            coordinates = _number_list(value, icon_id=icon_id, name="points")
            minimum = 6 if tag == "polygon" else 4
            if len(coordinates) < minimum or len(coordinates) % 2:
                raise _invalid(icon_id, "Shape points must be complete coordinate pairs.")
        elif name in {"fill", "stroke"}:
            if value not in _COLORS and not re.fullmatch(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?", value):
                raise _invalid(icon_id, f"Unsupported {name} color; use a solid color or currentColor.")
        elif name == "stroke-linecap" and value not in {"butt", "round", "square"}:
            raise _invalid(icon_id, "Unsupported stroke-linecap.")
        elif name == "stroke-linejoin" and value not in {"miter", "round", "bevel"}:
            raise _invalid(icon_id, "Unsupported stroke-linejoin.")
        elif name in {"fill-rule"} and value not in {"nonzero", "evenodd"}:
            raise _invalid(icon_id, "Unsupported fill-rule.")
        result.append(f'{name}="{html.escape(value, quote=True)}"')
    return " ".join(result)


def _compile_svg(spec: IconSpec) -> _CompiledIcon:
    icon_id = spec.id
    if not isinstance(spec.svg, str) or not spec.svg.strip():
        raise _invalid(icon_id, "The SVG asset is missing.")
    try:
        encoded = spec.svg.encode("utf-8")
    except UnicodeError as exc:
        raise _invalid(icon_id, "The SVG must be UTF-8 text.") from exc
    if len(encoded) > _MAX_SVG_BYTES:
        raise _invalid(icon_id, "The SVG exceeds the 64 KiB upload limit.")
    prolog = _XML_PROLOG.match(spec.svg)
    body = spec.svg[prolog.end():] if prolog else spec.svg
    if "<!" in body or "<?" in body:
        raise _invalid(icon_id, "SVG doctypes, comments, and processing instructions are not allowed.")
    try:
        root = ET.fromstring(encoded)
    except ET.ParseError as exc:
        raise _invalid(icon_id, f"The SVG is not well formed: {exc}.") from exc
    if _svg_name(root.tag, icon_id=icon_id) != "svg":
        raise _invalid(icon_id, "The asset must have an <svg> root.")
    if root.attrib.get("viewBox") is None:
        raise _invalid(icon_id, "The SVG needs a viewBox so it prints at a predictable size.")
    box = _number_list(root.attrib["viewBox"], icon_id=icon_id, name="viewBox")
    if len(box) != 4 or not 1 <= box[2] <= 1024 or not 1 <= box[3] <= 1024:
        raise _invalid(icon_id, "The viewBox needs four numbers and a size from 1 to 1024.")
    for dimension, box_dimension in (("width", box[2]), ("height", box[3])):
        if dimension in root.attrib:
            value = _number(root.attrib[dimension], icon_id=icon_id, name=dimension)
            if value <= 0 or value > 1024 or not math.isclose(value, box_dimension):
                raise _invalid(icon_id, f"The {dimension} must match the viewBox size.")
    count = 0
    shape_count = 0
    visible_shapes = 0

    def paint_state(attrs: Mapping[str, str], parent: Mapping[str, object]
                    ) -> dict[str, object]:
        return {
            "fill": attrs.get("fill", parent["fill"]),
            "stroke": attrs.get("stroke", parent["stroke"]),
            "stroke_width": float(attrs.get("stroke-width", parent["stroke_width"])),
            "fill_opacity": float(attrs.get("fill-opacity", parent["fill_opacity"])),
            "stroke_opacity": float(attrs.get("stroke-opacity", parent["stroke_opacity"])),
            # SVG opacity is not inherited, but nested opacity groups multiply.
            "opacity": float(parent["opacity"]) * float(attrs.get("opacity", "1")),
        }

    def has_ink(color: object) -> bool:
        return color not in {"none", "white", "#fff", "#FFF", "#ffffff", "#FFFFFF"}

    def render(element: ET.Element, depth: int, inherited: Mapping[str, object]) -> str:
        nonlocal count, shape_count, visible_shapes
        count += 1
        if count > _MAX_ELEMENTS or depth > _MAX_DEPTH:
            raise _invalid(icon_id, "The SVG has too many elements or nesting levels.")
        tag = _svg_name(element.tag, icon_id=icon_id)
        if tag not in (*_GEOMETRY, "g"):
            raise _invalid(icon_id, f"Unsupported SVG element: {tag}.")
        if element.text and element.text.strip() or element.tail and element.tail.strip():
            raise _invalid(icon_id, "Text is not allowed inside SVG icons.")
        attrs = _attributes(tag, element.attrib, icon_id=icon_id)
        state = paint_state(element.attrib, inherited)
        if tag == "path" and "d" not in element.attrib:
            raise _invalid(icon_id, "A path is missing its geometry.")
        if tag in {"polyline", "polygon"} and "points" not in element.attrib:
            raise _invalid(icon_id, f"A {tag} is missing its points.")
        if tag == "circle" and "r" not in element.attrib:
            raise _invalid(icon_id, "A circle is missing its radius.")
        if tag == "ellipse" and not {"rx", "ry"} <= element.attrib.keys():
            raise _invalid(icon_id, "An ellipse is missing a radius.")
        if tag == "rect" and not {"width", "height"} <= element.attrib.keys():
            raise _invalid(icon_id, "A rectangle is missing its size.")
        if tag == "line" and not {"x1", "y1", "x2", "y2"} <= element.attrib.keys():
            raise _invalid(icon_id, "A line is missing endpoints.")
        if tag != "g":
            shape_count += 1
            fill_prints = (tag not in {"line", "polyline"}
                           and has_ink(state["fill"])
                           and float(state["fill_opacity"]) > 0
                           and float(state["opacity"]) > 0)
            stroke_prints = (has_ink(state["stroke"])
                             and float(state["stroke_width"]) > 0
                             and float(state["stroke_opacity"]) > 0
                             and float(state["opacity"]) > 0)
            if fill_prints or stroke_prints:
                visible_shapes += 1
            if list(element):
                raise _invalid(icon_id, "Geometry elements cannot contain children.")
        children = "".join(render(child, depth + 1, state) for child in element)
        return f'<{tag}{(" " + attrs) if attrs else ""}>{children}</{tag}>'

    if root.text and root.text.strip():
        raise _invalid(icon_id, "Text is not allowed inside SVG icons.")
    _attributes("svg", root.attrib, icon_id=icon_id)
    root_paint = _attributes("g", {key: value for key, value in root.attrib.items() if key in _PAINT}, icon_id=icon_id)
    initial = paint_state(root.attrib, {
        "fill": "black", "stroke": "none", "stroke_width": 1.0,
        "fill_opacity": 1.0, "stroke_opacity": 1.0, "opacity": 1.0,
    })
    inner = "".join(render(child, 1, initial) for child in root)
    if not shape_count:
        raise _invalid(icon_id, "The SVG contains no printable geometry.")
    if not visible_shapes:
        raise _invalid(icon_id, "The SVG has no visible printed ink.")
    box_text = " ".join(format(number, ".12g") for number in box)
    return _CompiledIcon(spec=spec, view_box=box_text, root_paint=root_paint, inner=inner)


def _coerce_spec(value: IconSpec | Mapping[str, object]) -> IconSpec:
    if isinstance(value, IconSpec):
        spec = value
    elif isinstance(value, Mapping):
        required = {"id", "label", "keywords", "license", "svg"}
        optional = {"attribution", "source"}
        if not required <= value.keys() or value.keys() - required - optional:
            raise StudioError("invalid_guided_icon", "An icon definition is incomplete or has unknown fields.")
        keywords = value["keywords"]
        if not isinstance(keywords, (list, tuple)):
            raise StudioError("invalid_guided_icon", "Icon keywords must be a list of words.")
        spec = IconSpec(id=value["id"], label=value["label"], keywords=tuple(keywords),
                        license=value["license"], svg=value["svg"],
                        attribution=value.get("attribution", ""), source=value.get("source", ""))
    else:
        raise StudioError("invalid_guided_icon", "An icon definition must be an object.")
    if not isinstance(spec.id, str) or not _ID.fullmatch(spec.id):
        raise StudioError("invalid_guided_icon", "Icon IDs must be lowercase ASCII slugs of at most 64 characters.")
    if not isinstance(spec.label, str) or not spec.label.strip() or len(spec.label) > 80:
        raise _invalid(spec.id, "Add a short human-readable label.")
    if not isinstance(spec.keywords, tuple) or not spec.keywords or len(spec.keywords) > 16 or any(
        not isinstance(word, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9 -]{0,39}", word)
        for word in spec.keywords
    ):
        raise _invalid(spec.id, "Add 1–16 simple search keywords.")
    if len({word.lower() for word in spec.keywords}) != len(spec.keywords):
        raise _invalid(spec.id, "Remove duplicate keywords.")
    if not isinstance(spec.license, str) or spec.license not in _LICENSES:
        raise _invalid(spec.id, "Choose a supported SPDX license ID or LicenseRef-UserOwned.")
    if (not isinstance(spec.attribution, str) or len(spec.attribution) > 500
            or not isinstance(spec.source, str) or len(spec.source) > 500):
        raise _invalid(spec.id, "Attribution and source must be short text.")
    if spec.license.startswith(("CC-BY-", "CC-BY-SA-")) and not spec.attribution.strip():
        raise _invalid(spec.id, "CC-BY icons need attribution text.")
    return spec


class GuidedIconPack:
    """Immutable collection of uploaded icons with no missing-icon fallback.

    ``ids`` is a sorted tuple. ``use(id)`` produces a same-document reference;
    the caller inserts ``sprite(used_ids)`` into that HTML document once.
    ``fingerprint()`` is stable across icon input order and SVG attribute order.
    """

    def __init__(self, specs: Iterable[IconSpec | Mapping[str, object]]):
        icons: dict[str, _CompiledIcon] = {}
        for raw in specs:
            spec = _coerce_spec(raw)
            if spec.id in icons:
                raise _invalid(spec.id, "Duplicate icon ID.")
            icons[spec.id] = _compile_svg(spec)
        self._icons = icons
        self.ids = tuple(sorted(icons))

    def require(self, ids: Iterable[str]) -> tuple[str, ...]:
        """Resolve references before rendering; every unknown ID is an error."""
        try:
            requested = tuple(ids)
        except TypeError as exc:
            raise StudioError("unknown_guided_icon", "Icon references must be a list.") from exc
        if any(not isinstance(icon_id, str) or icon_id not in self._icons for icon_id in requested):
            missing = sorted({str(icon_id) for icon_id in requested if not isinstance(icon_id, str) or icon_id not in self._icons})
            raise StudioError("unknown_guided_icon", "A block refers to an icon that is not installed.",
                              details=(", ".join(missing),))
        return requested

    def use(self, icon_id: str, cls: str = "icon") -> str:
        self.require((icon_id,))
        if not isinstance(cls, str) or not _CSS_CLASSES.fullmatch(cls):
            raise StudioError("invalid_guided_icon_class", "Icon CSS classes must be simple names.")
        return (f'<svg class="{cls}" aria-hidden="true" xmlns="{_SVG_NS}">'
                f'<use href="#guided-icon-{icon_id}"/></svg>')

    def sprite(self, used: Iterable[str] | None = None) -> str:
        keys = self.ids if used is None else tuple(sorted(set(self.require(used))))
        symbols = []
        for icon_id in keys:
            item = self._icons[icon_id]
            paint = f" {item.root_paint}" if item.root_paint else ""
            symbols.append(f'<symbol id="guided-icon-{icon_id}" viewBox="{item.view_box}"{paint}>'
                           f'{item.inner}</symbol>')
        return (f'<svg xmlns="{_SVG_NS}" aria-hidden="true" width="0" height="0">'
                f'{"".join(symbols)}</svg>')

    def proof_previews(self) -> str:
        """Actual production ``<use>`` elements for the private raster proof."""
        previews = []
        for icon_id in self.ids:
            previews.append(
                f'<svg xmlns="{_SVG_NS}" class="icon" '
                f'data-guided-icon-proof="{html.escape(icon_id, quote=True)}" '
                f'aria-hidden="true"><use href="#guided-icon-{icon_id}"/></svg>'
            )
        return ('<div class="guided-icons" data-guided-icon-proof-sheet="true" aria-hidden="true" '
                'style="position:absolute;width:0;height:0;overflow:hidden;opacity:0">'
                f'{"".join(previews)}</div>')

    def fingerprint(self) -> str:
        records = []
        for icon_id in self.ids:
            item = self._icons[icon_id]
            spec = item.spec
            records.append({"id": icon_id, "label": spec.label, "keywords": spec.keywords,
                            "license": spec.license, "attribution": spec.attribution,
                            "source": spec.source, "view_box": item.view_box,
                            "root_paint": item.root_paint, "inner": item.inner})
        canonical = json.dumps(records, sort_keys=True, ensure_ascii=False,
                               separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
