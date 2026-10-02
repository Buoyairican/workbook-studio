"""The dot grid: place the parts of a block on invisible dots, by JSON.

The block area is covered by a grid of dots, ``columns`` across and ``rows``
down, numbered from 1 at the top left.  Each part is placed by the dot its
middle sits on (``"at": [column, row]``, in quarter steps), so moving a part
is changing a number.  The dots never print; the Library preview shows them.

Two kinds of block use it:

- **AI blocks** (Block Lab) use a ``dot_grid`` layout piece whose items are
  text, word banks, pictures, icons, circles, boxes and lines::

      {"type": "dot_grid", "columns": 12, "rows": 8, "items": [
        {"kind": "text", "at": [6.5, 1], "width": 10, "source": "title"},
        {"kind": "circle", "at": [4, 5], "radius": 2.5},
        {"kind": "line", "from": [1, 7], "to": [12, 7]}]}

- **Classic blocks** (now Venn Sort) keep their brain - the classic engine
  still checks the content and writes the answer key - and a new version may
  move their parts with ``"grid": {"parts": {...}, "lines": [...]}`` on the
  ``classic_block`` layout.  Parts left out keep their default place.

Studio refuses a layout whose parts touch: text on a circle's or a box's
line, two parts on top of each other, anything outside the dots.  It checks
the example content when a block version is saved and each page's content.

A block without a grid prints exactly as before.  Nothing in the pinned
modules is edited: ``install`` registers the piece and the classic ``grid``
field with the package checks and renderer at run time.
"""
from __future__ import annotations

import copy
import html
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

STEP = 10                         # SVG units between two dots
PAD = 1.0                         # the smallest gap between two parts, in SVG units
SIZES = {"small": 5.5, "medium": 7.0, "large": 8.5}     # text height, SVG units
MIN_TEXT = 4.5                    # text shrinks to fit its width, never below this
CHIP_TEXT = 6.0
INK = "currentColor"


# =============================================================================================
# Measuring and placing
# =============================================================================================

@lru_cache(maxsize=1)
def _advances() -> tuple[dict[int, float], float]:
    """Comic Neue Bold advance widths, as a share of the font size."""
    try:
        from fontTools.ttLib import TTFont

        font = TTFont(Path(__file__).resolve().parent.parent / "assets" / "fonts"
                      / "ComicNeue-Bold.ttf")
        scale = font["head"].unitsPerEm
        metrics = font["hmtx"].metrics
        cmap = font.getBestCmap()
        widths = {code: metrics[name][0] / scale for code, name in cmap.items() if name in metrics}
        return widths, sum(widths.values()) / max(1, len(widths))
    except Exception:          # the font is missing: a safe, wide guess
        return {}, 0.62


def text_width(text: str, size: float) -> float:
    widths, fallback = _advances()
    # 12% spare room: the book's font may be a little wider than Comic Neue.
    return sum(widths.get(ord(character), fallback) for character in text) * size * 1.12


class _Box:
    def __init__(self, left: float, top: float, right: float, bottom: float):
        self.left, self.top, self.right, self.bottom = left, top, right, bottom

    def touches(self, other: "_Box") -> bool:
        return (min(self.right, other.right) - max(self.left, other.left) > -PAD
                and min(self.bottom, other.bottom) - max(self.top, other.top) > -PAD)

    def holds(self, other: "_Box") -> bool:
        """``other`` is fully inside this box, clear of its line."""
        return (other.left >= self.left + PAD and other.right <= self.right - PAD
                and other.top >= self.top + PAD and other.bottom <= self.bottom - PAD)


def _xy(point) -> tuple[float, float]:
    return point[0] * STEP, point[1] * STEP


def _text(name: str, text: str, part: dict) -> dict:
    """Text centred on its dot: shrunk to its width, then split over two lines."""
    width = part.get("width", 5) * STEP
    size = SIZES[part.get("size", "medium")]
    lines = [text]
    while text_width(text, size) > width and size > MIN_TEXT:
        size = max(MIN_TEXT, size - 0.25)
    if text_width(text, size) > width and " " in text.strip():
        words = text.split()
        best = min(range(1, len(words)), key=lambda cut: max(
            text_width(" ".join(words[:cut]), size), text_width(" ".join(words[cut:]), size)))
        lines = [" ".join(words[:best]), " ".join(words[best:])]
    x, y = _xy(part["at"])
    line_height = size * 1.15
    height = line_height * len(lines)
    drawn = max(text_width(line, size) for line in lines)
    return {"kind": "text", "name": name, "lines": lines, "size": size, "x": x, "y": y,
            "line_height": line_height, "overflow": drawn > width + 0.01,
            "box": _Box(x - drawn / 2, y - height / 2, x + drawn / 2, y + height / 2)}


def _bank_rows(words: list[str], width: float, size: float) -> list[list[tuple[str, float]]]:
    gap, pad_x = 2.0, 2.2
    rows: list[list[tuple[str, float]]] = [[]]
    used = 0.0
    for word in words:
        chip = text_width(word, size) + 2 * pad_x
        if rows[-1] and used + gap + chip > width:
            rows.append([])
            used = 0.0
        used += (gap if rows[-1] else 0) + chip
        rows[-1].append((word, chip))
    return rows


def _bank(name: str, words: list[str], part: dict) -> dict:
    """A word bank: dashed chips in centred rows inside its width.

    Long words make the chips a little smaller first, so the bank stays on
    two rows where it can; only then does it take more rows.
    """
    width = part.get("width", 12) * STEP
    size = CHIP_TEXT
    rows = _bank_rows(words, width, size)
    while len(rows) > 2 and size > MIN_TEXT:
        size = max(MIN_TEXT, size - 0.25)
        rows = _bank_rows(words, width, size)
    gap, chip_h = 2.0, size * 1.6
    x, y = _xy(part["at"])
    height = len(rows) * chip_h + (len(rows) - 1) * gap
    top = y - height / 2
    chips = []
    widest = 0.0
    for index, row in enumerate(rows):
        total = sum(chip for _, chip in row) + gap * (len(row) - 1)
        widest = max(widest, total)
        left = x - total / 2
        for word, chip in row:
            chips.append({"text": word, "x": left, "y": top + index * (chip_h + gap),
                          "w": chip, "h": chip_h, "size": size})
            left += chip + gap
    return {"kind": "bank", "name": name, "chips": chips,
            "box": _Box(x - widest / 2, top, x + widest / 2, top + height)}


def _circle(name: str, part: dict) -> dict:
    x, y = _xy(part["at"])
    radius = part.get("radius", 3) * STEP
    return {"kind": "circle", "name": name, "x": x, "y": y, "r": radius,
            "box": _Box(x - radius, y - radius, x + radius, y + radius)}


def _square(kind: str, name: str, identifier: str, part: dict) -> dict:
    x, y = _xy(part["at"])
    half = part.get("size", 2) * STEP / 2
    return {"kind": kind, "name": name, "id": identifier, "x": x - half, "y": y - half,
            "side": half * 2, "box": _Box(x - half, y - half, x + half, y + half)}


def _rect(name: str, part: dict) -> dict:
    x, y = _xy(part["at"])
    width, height = part["width"] * STEP, part["height"] * STEP
    return {"kind": "box", "name": name, "dashed": bool(part.get("dashed")),
            "box": _Box(x - width / 2, y - height / 2, x + width / 2, y + height / 2)}


def _line(name: str, part: dict) -> dict:
    return {"kind": "line", "name": name, "from": part["from"], "to": part["to"],
            "dashed": bool(part.get("dashed")), "box": None}


# =============================================================================================
# What may not touch
# =============================================================================================

def _circle_relation(box: _Box, circle: dict) -> str:
    """'outside', 'inside' or 'crosses' (with a PAD gap from the circle's line)."""
    cx, cy, radius = circle["x"], circle["y"], circle["r"]
    nearest_x = min(max(cx, box.left), box.right)
    nearest_y = min(max(cy, box.top), box.bottom)
    if math.hypot(nearest_x - cx, nearest_y - cy) >= radius + PAD:
        return "outside"
    corners = [(box.left, box.top), (box.right, box.top), (box.left, box.bottom),
               (box.right, box.bottom)]
    if all(math.hypot(x - cx, y - cy) <= radius - PAD for x, y in corners):
        return "inside"
    return "crosses"


def _crosses_line(box: _Box, line: dict) -> bool:
    (x1, y1), (x2, y2) = _xy(line["from"]), _xy(line["to"])
    left, top, right, bottom = box.left - PAD, box.top - PAD, box.right + PAD, box.bottom + PAD
    low, high = 0.0, 1.0          # clip the segment to the padded box (Liang-Barsky)
    for p, q in ((-(x2 - x1), x1 - left), (x2 - x1, right - x1),
                 (-(y2 - y1), y1 - top), (y2 - y1, bottom - y1)):
        if p == 0:
            if q < 0:
                return False
        else:
            t = q / p
            if p < 0:
                low = max(low, t)
            else:
                high = min(high, t)
            if low > high:
                return False
    return True


def _low(text: str) -> str:
    return text[:1].lower() + text[1:]


_BANK_HINT = " If these are page words, use shorter words in the word bank."


def _problems(drawn: list[dict], columns: int, rows: int, say: Callable[[str], str]) -> list[str]:
    """Plain reasons why these placed parts would print badly."""
    width, height = (columns + 1) * STEP, (rows + 1) * STEP
    found = []
    flat = [part for part in drawn if part["kind"] not in ("circle", "line", "box")]
    boxes = [part for part in drawn if part["kind"] == "box"]
    circles = [part for part in drawn if part["kind"] == "circle"]
    lines = [part for part in drawn if part["kind"] == "line"]
    for part in drawn:
        if part["kind"] == "line":
            points = [_xy(part["from"]), _xy(part["to"])]
            outside = any(not (0 <= x <= width and 0 <= y <= height) for x, y in points)
        else:
            box = part["box"]
            outside = box.left < 0 or box.top < 0 or box.right > width or box.bottom > height
        if outside:
            found.append(f"{say(part['name'])} goes outside the dots. Move it inside the "
                         f"{columns}×{rows} dots, or make it smaller.")
        if part.get("overflow"):
            found.append(f"{say(part['name'])} \"{' '.join(part['lines'])}\" is too long for "
                         "its width. Give it a larger width or use fewer words.")
    bank_hint = lambda *parts: _BANK_HINT * any(part["kind"] == "bank" for part in parts)
    for index, first in enumerate(flat):
        for second in flat[index + 1:]:
            if first["box"].touches(second["box"]):
                found.append(f"{say(first['name'])} touches {_low(say(second['name']))}. "
                             f"Move one of them.{bank_hint(first, second)}")
    for index, box in enumerate(boxes):
        for other in boxes[index + 1:]:
            if box["box"].touches(other["box"]) and not (box["box"].holds(other["box"])
                                                         or other["box"].holds(box["box"])):
                found.append(f"{say(box['name'])} touches {_low(say(other['name']))}. "
                             "Leave a gap, or use lines to make cells.")
        for part in flat:
            if box["box"].touches(part["box"]) and not box["box"].holds(part["box"]):
                found.append(f"{say(part['name'])} touches the line of "
                             f"{_low(say(box['name']))}. Put it fully inside or outside "
                             f"the box.{bank_hint(part)}")
    for part in flat + boxes:
        for circle in circles:
            relation = _circle_relation(part["box"], circle)
            if relation == "crosses" or (relation == "inside" and part["kind"] == "bank"):
                found.append(f"{say(part['name'])} touches the line of "
                             f"{_low(say(circle['name']))}. Move it fully "
                             f"{'outside' if part['kind'] == 'bank' else 'inside or outside'} "
                             f"the circle.{bank_hint(part)}")
        for line in lines:
            if part["kind"] != "box" and _crosses_line(part["box"], line):
                found.append(f"{say(part['name'])} touches {_low(say(line['name']))} "
                             f"(from {line['from']} to {line['to']}). Move one of them."
                             f"{bank_hint(part)}")
    return list(dict.fromkeys(found))


# =============================================================================================
# Drawing
# =============================================================================================

def _f(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


_IMG_SRC = re.compile(r'src="(data:image/[a-z+]+;base64,[A-Za-z0-9+/=]+)"')
_SVG_OPEN = re.compile(r"^\s*<svg\b")


def _svg(drawn: list[dict], columns: int, rows: int, *, dots: bool = False,
         icon_renderer: Callable[[str], str] | None = None,
         picture_renderer: Callable[[str], str] | None = None) -> str:
    width, height = (columns + 1) * STEP, (rows + 1) * STEP
    # wbp-table: the print check counts the whole drawing as printed (not empty) space.
    out = [f'<svg class="wbp-grid-svg wbp-table" viewBox="0 0 {width} {height}" '
           f'width="100%" height="100%" preserveAspectRatio="xMidYMid meet" role="img">']
    if dots:
        out.append(f'<rect x="0" y="0" width="{width}" height="{height}" fill="none" '
                   'stroke="#9aa79f" stroke-width="0.4" stroke-dasharray="2 2"/>')
        for column in range(1, columns + 1):
            out.append(f'<text x="{column * STEP}" y="4" font-size="3.2" fill="#c2185b" '
                       f'text-anchor="middle">{column}</text>')
        for row in range(1, rows + 1):
            out.append(f'<text x="2.6" y="{row * STEP + 1.1}" font-size="3.2" fill="#c2185b" '
                       f'text-anchor="middle">{row}</text>')
            for column in range(1, columns + 1):
                out.append(f'<circle cx="{column * STEP}" cy="{row * STEP}" r="0.8" '
                           'fill="#e8175d"/>')
    for part in drawn:
        kind = part["kind"]
        if kind == "line":
            (x1, y1), (x2, y2) = _xy(part["from"]), _xy(part["to"])
            dash = ' stroke-dasharray="2 1.5"' if part["dashed"] else ""
            out.append(f'<line x1="{_f(x1)}" y1="{_f(y1)}" x2="{_f(x2)}" y2="{_f(y2)}" '
                       f'stroke="{INK}" stroke-width="0.9" stroke-linecap="round"{dash}/>')
        elif kind == "box":
            box = part["box"]
            dash = ' stroke-dasharray="2 1.5"' if part["dashed"] else ""
            out.append(f'<rect x="{_f(box.left)}" y="{_f(box.top)}" '
                       f'width="{_f(box.right - box.left)}" height="{_f(box.bottom - box.top)}" '
                       f'rx="1.5" fill="none" stroke="{INK}" stroke-width="0.9"{dash}/>')
        elif kind == "circle":
            out.append(f'<circle cx="{_f(part["x"])}" cy="{_f(part["y"])}" r="{_f(part["r"])}" '
                       f'fill="none" stroke="{INK}" stroke-width="1.1"/>')
        elif kind == "text":
            first = part["y"] - part["line_height"] * (len(part["lines"]) - 1) / 2
            for index, line in enumerate(part["lines"]):
                out.append(f'<text x="{_f(part["x"])}" y="{_f(first + index * part["line_height"])}" '
                           f'font-size="{_f(part["size"])}" font-weight="700" fill="{INK}" '
                           f'text-anchor="middle" dominant-baseline="central">'
                           f'{html.escape(line)}</text>')
        elif kind == "bank":
            for chip in part["chips"]:
                out.append(f'<rect x="{_f(chip["x"])}" y="{_f(chip["y"])}" width="{_f(chip["w"])}" '
                           f'height="{_f(chip["h"])}" rx="1.6" fill="none" stroke="{INK}" '
                           'stroke-width="0.35" stroke-dasharray="1.2 0.9"/>')
                out.append(f'<text x="{_f(chip["x"] + chip["w"] / 2)}" '
                           f'y="{_f(chip["y"] + chip["h"] / 2)}" font-size="{_f(chip["size"])}" '
                           f'fill="{INK}" text-anchor="middle" dominant-baseline="central">'
                           f'{html.escape(chip["text"])}</text>')
        elif kind == "picture":
            markup = picture_renderer(part["id"]) if picture_renderer else ""
            source = _IMG_SRC.search(markup)
            place = (f'x="{_f(part["x"])}" y="{_f(part["y"])}" width="{_f(part["side"])}" '
                     f'height="{_f(part["side"])}"')
            out.append(f'<image {place} href="{source[1]}" preserveAspectRatio="xMidYMid meet"/>'
                       if source else
                       f'<rect {place} fill="none" stroke="{INK}" stroke-width="0.4" '
                       'stroke-dasharray="1 1"/>')
        elif kind == "icon":
            markup = icon_renderer(part["id"]) if icon_renderer else ""
            place = (f'<svg x="{_f(part["x"])}" y="{_f(part["y"])}" width="{_f(part["side"])}" '
                     f'height="{_f(part["side"])}"')
            out.append(_SVG_OPEN.sub(place, markup, count=1) if _SVG_OPEN.match(markup) else
                       f'<rect x="{_f(part["x"])}" y="{_f(part["y"])}" width="{_f(part["side"])}" '
                       f'height="{_f(part["side"])}" fill="none" stroke="{INK}" '
                       'stroke-width="0.4" stroke-dasharray="1 1"/>')
    out.append("</svg>")
    return "".join(out)


# =============================================================================================
# How many dots: from the block's shape on the page
# =============================================================================================

_HEADING_IN = 0.7                 # the block's heading bar and padding, inches
_MIN_ROWS = {"full": 6, "one_third": 6, "one_fifth": 3}


@lru_cache(maxsize=None)
def block_shape(size: str) -> float:
    """Height / width of the drawing area of a block of this size (both page sizes)."""
    from kidsbook import config as C

    from .block_packages import SIZE_UNITS, TOTAL_PAGE_UNITS

    ratios = []
    for trim in ("6x9", "8.5x11"):
        page = C.get_trim(trim)
        height = page.content_h * SIZE_UNITS[size] / TOTAL_PAGE_UNITS - _HEADING_IN
        ratios.append(height / (page.content_w - 0.3))
    return sum(ratios) / len(ratios)


@lru_cache(maxsize=None)
def recommended(size: str) -> dict:
    """The dots for a block of this size: about square spacing, filling its shape.

    A full page is tall (12 x 18 dots); a one-third block is wide and low
    (16 x 6); a one-fifth block is a strip (18 x 3).  Small blocks get more
    columns so they still have a few rows to place things on.
    """
    shape = block_shape(size)
    for columns in range(12, 25, 2):
        rows = min(24, round((columns + 1) * shape - 1))
        if rows >= _MIN_ROWS.get(size, 4):
            return {"columns": columns, "rows": rows}
    return {"columns": 24, "rows": max(3, min(24, round(25 * shape - 1)))}


def table_example(source: str = "words", count: int = 8) -> dict:
    """A one-third dot_grid: a table of cells, each with a word on top and room to draw."""
    across = count // 2
    width = 16 / across
    items: list[dict] = [{"kind": "box", "at": [8.5, 3.5], "width": 16, "height": 6}]
    items += [{"kind": "line", "from": [0.5 + width * index, 0.5],
               "to": [0.5 + width * index, 6.5]} for index in range(1, across)]
    items += [{"kind": "line", "from": [0.5, 3.5], "to": [16.5, 3.5]}]
    items += [{"kind": "text", "at": [0.5 + width * (index % across + 0.5),
                                      1.25 + 3 * (index // across)],
               "width": width - 0.5, "source": source, "index": index}
              for index in range(count)]
    return {"type": "dot_grid", "columns": 16, "rows": 6, "items": items}


def shape_problem(size: str, columns: int, rows: int) -> str | None:
    """A grid whose shape is far from its block's leaves big empty strips."""
    shape = block_shape(size)
    grid = (rows + 1) / (columns + 1)
    if 0.7 * shape <= grid <= 1.4 * shape:
        return None
    best = recommended(size)
    kind = {"full": "A full-page block", "one_third": "A one-third block",
            "one_fifth": "A one-fifth block"}.get(size, "This block")
    return (f"{kind} is {'taller' if grid < shape else 'wider'} than a {columns} x {rows} grid, "
            f"so the drawing would leave empty space. Use {best['columns']} columns and "
            f"{best['rows']} rows of dots.")


# =============================================================================================
# AI blocks: the dot_grid layout piece
# =============================================================================================

ITEM_FIELDS: dict[str, tuple[set[str], set[str]]] = {
    "text": ({"at", "width", "size", "source", "literal", "index"}, {"at"}),
    "words": ({"at", "width", "source"}, {"at", "source"}),
    "picture": ({"at", "size", "picture", "source", "index"}, {"at", "size"}),
    "icon": ({"at", "size", "icon", "source", "index"}, {"at", "size"}),
    "circle": ({"at", "radius"}, {"at", "radius"}),
    "box": ({"at", "width", "height", "dashed"}, {"at", "width", "height"}),
    "line": ({"from", "to", "dashed"}, {"from", "to"}),
}

# The field holding a text, picture or icon item's own value, used instead of ``source``.
_LITERAL_FIELDS = {"text": "literal", "picture": "picture", "icon": "icon"}

HELP = ("{type, columns, rows, items}: place every part exactly on an invisible grid of dots, "
        "columns across and rows down (Studio gives the numbers for each block size: full "
        "12 x 18, one_third 16 x 6, one_fifth 18 x 3), numbered from 1 at the top left. Each item "
        "has a kind and sits with its middle on \"at\": [column, row] (steps of 0.25). Kinds: "
        "text {at, source|literal, index?, width?, size? small|medium|large} (shrinks to its "
        "width, then two lines); words {at, source (array of strings), width?} (a word bank); "
        "picture {at, size, picture|source, index?} and icon {at, size, icon|source, index?} "
        "(size = dots across); circle {at, radius}; box {at, width, height, dashed?} (an "
        "answer or drawing space; text and pictures may sit fully inside it); line {from, "
        "to, dashed?} (dividing lines that make cells). index picks one item of an array "
        "field whose minItems is above it. Parts may not touch, cross a line or a circle's "
        "line, or leave the dots: Studio refuses the block and names the part. Use it when "
        "parts need exact places: diagrams, labelled drawings, tables of cells, Venn "
        "diagrams. It fills the block's spare space and keeps its shape.")


def _number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _quarter(value: float) -> bool:
    return abs(value * 4 - round(value * 4)) < 1e-9


def _point(value: Any) -> bool:
    return (isinstance(value, list) and len(value) == 2
            and all(_number(item) and -1 <= item <= 25 and _quarter(item) for item in value))


def _measure(value: Any, low: float, high: float) -> bool:
    return _number(value) and low <= value <= high and _quarter(value)


def _validate_dot_grid(node: dict, path: str, ctx) -> None:
    if "template" in path:
        ctx.add("component.dot_grid", path, "A dot_grid cannot be inside a repeat.")
        return
    for name, low in (("columns", 4), ("rows", 3)):
        if type(node.get(name)) is not int or not low <= node[name] <= 24:
            ctx.add("component.dot_grid", f"{path}.{name}",
                    f"{name} must be a whole number from {low} to 24.")
    items = node.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= 80:
        ctx.add("component.dot_grid", f"{path}.items", "items must be a list of 1 to 80 parts.")
        return
    for index, item in enumerate(items):
        where = f"{path}.items[{index}]"
        if not isinstance(item, dict) or item.get("kind") not in ITEM_FIELDS:
            ctx.add("component.dot_grid", where,
                    f"Each item needs a kind: {', '.join(ITEM_FIELDS)}.")
            continue
        kind = item["kind"]
        allowed, required = ITEM_FIELDS[kind]
        extra = set(item) - allowed - {"kind"}
        missing = required - set(item)
        if extra:
            ctx.add("component.dot_grid", where, f"A {kind} item has unknown fields: "
                    f"{', '.join(sorted(extra))}.")
        if missing:
            ctx.add("component.dot_grid", where, f"A {kind} item needs: "
                    f"{', '.join(sorted(missing))}.")
        for field in ("at", "from", "to"):
            if field in item and not _point(item[field]):
                ctx.add("component.dot_grid", f"{where}.{field}",
                        f"{field} must be [column, row], in steps of 0.25.")
        for field, low, high in (("width", 0.5, 25), ("height", 0.5, 25), ("radius", 0.5, 12)):
            if field in item and not _measure(item[field], low, high):
                ctx.add("component.dot_grid", f"{where}.{field}",
                        f"{field} must be from {low} to {high}, in steps of 0.25.")
        if kind in ("picture", "icon") and "size" in item and not _measure(item["size"], 0.5, 12):
            ctx.add("component.dot_grid", f"{where}.size",
                    "size must be from 0.5 to 12 dots, in steps of 0.25.")
        if kind == "text" and "size" in item and item["size"] not in SIZES:
            ctx.add("component.dot_grid", f"{where}.size", "Text size is small, medium or large.")
        if "dashed" in item and not isinstance(item["dashed"], bool):
            ctx.add("component.dot_grid", f"{where}.dashed", "dashed must be true or false.")
        _validate_value(kind, item, where, ctx)


def _validate_value(kind: str, item: dict, where: str, ctx) -> None:
    """Where a text, word bank, picture or icon item gets its value, checked against the schema."""
    if kind in ("circle", "box", "line"):
        return
    literal = _LITERAL_FIELDS.get(kind)
    has_literal, has_source = literal in item if literal else False, "source" in item
    if kind != "words" and has_literal == has_source:
        ctx.add("component.dot_grid", where,
                f"A {kind} item needs exactly one of {literal} or source.")
        return
    if has_literal:
        value = item[literal]
        if kind == "text" and (not isinstance(value, str) or not 1 <= len(value) <= 200):
            ctx.add("component.dot_grid", f"{where}.literal", "Literal text is 1 to 200 characters.")
        if kind == "picture" and value not in ctx.pictures:
            ctx.add("component.dot_grid", f"{where}.picture",
                    f"Picture '{value}' is not declared in assets.pictures.")
        if kind == "icon" and value not in ctx.icons:
            ctx.add("component.dot_grid", f"{where}.icon",
                    f"Icon '{value}' is not declared in assets.icons.")
        if "index" in item:
            ctx.add("component.dot_grid", f"{where}.index", "index goes with source.")
        return
    schema = ctx.resolve(item["source"]) if isinstance(item["source"], str) else None
    if "index" in item:
        if type(item["index"]) is not int or item["index"] < 0:
            ctx.add("component.dot_grid", f"{where}.index", "index must be 0 or more.")
            return
        if (not isinstance(schema, dict) or schema.get("type") != "array"
                or not isinstance(schema.get("minItems"), int)
                or schema["minItems"] <= item["index"]):
            ctx.add("component.dot_grid", f"{where}.index",
                    "index needs an array field whose minItems is above it, so the item "
                    "always exists.")
            return
        schema = schema.get("items")
    kind_of = schema.get("type") if isinstance(schema, dict) else None
    if kind == "text" and kind_of not in ("string", "integer", "number"):
        ctx.add("component.dot_grid", f"{where}.source",
                "Text source must name a string or number field (or use index on an array).")
    elif kind == "words" and (kind_of != "array" or not isinstance(schema.get("items"), dict)
                              or schema["items"].get("type") != "string"):
        ctx.add("component.dot_grid", f"{where}.source",
                "A word bank source must name an array of strings.")
    elif kind in ("picture", "icon"):
        enum = schema.get("enum") if isinstance(schema, dict) else None
        allowed = ctx.pictures if kind == "picture" else ctx.icons
        if kind_of != "string" or not isinstance(enum, list):
            ctx.add("component.dot_grid", f"{where}.source",
                    f"A {kind} source must be a string enum in content_schema.")
        elif any(value not in allowed for value in enum):
            ctx.add("component.dot_grid", f"{where}.source",
                    f"Every {kind} value must be declared in assets.{kind}s.")


def _item_name(index: int, item: dict, drawn: dict | None = None) -> str:
    label = f"Item {index + 1} ({item.get('kind')}"
    if drawn and drawn.get("lines"):
        label += f" \"{' '.join(drawn['lines'])[:24]}\""
    return label + ")"


def _dot_grid_parts(node: dict, value: Callable[[dict], Any]) -> tuple[list[dict], dict[str, str]]:
    """The placed parts of a dot_grid, and the name of each for messages."""
    drawn, names = [], {}
    for index, item in enumerate(node["items"]):
        kind, name = item["kind"], f"item-{index}"
        if kind == "line":
            part = _line(name, item)
        elif kind == "circle":
            part = _circle(name, item)
        elif kind == "box":
            part = _rect(name, item)
        else:
            found = value(item)
            if found is None:
                continue
            if kind == "text":
                part = _text(name, str(found), {"width": 5, **item})
            elif kind == "words":
                part = _bank(name, [str(word) for word in found], {"width": 12, **item})
            else:
                part = _square(kind, name, str(found), item)
        drawn.append(part)
        names[name] = _item_name(index, item, part)
    return drawn, names


def _values(lookup: Callable[[str], Any]) -> Callable[[dict], Any]:
    def value(item: dict) -> Any:
        literal = _LITERAL_FIELDS.get(item["kind"])
        if literal and literal in item:
            return item[literal]
        try:
            found = lookup(item["source"])
            return found[item["index"]] if "index" in item else found
        except (KeyError, IndexError, TypeError):
            return None
    return value


def dot_grid_problems(node: dict, content: dict) -> list[str]:
    from .block_packages import _lookup

    drawn, names = _dot_grid_parts(node, _values(lambda source: _lookup(content, source)))
    return _problems(drawn, node["columns"], node["rows"], lambda name: names.get(name, name))


def render_dot_grid(node: dict, classes: str, lookup, text, icon_renderer, picture_renderer,
                    *, dots: bool = False) -> str:
    # ``text`` escapes a value exactly once whether or not the data arrived
    # escaped; unescaping that gives the words to measure.
    raw = _values(lookup)

    def value(item: dict) -> Any:
        found = raw(item)
        if found is None or item["kind"] in ("picture", "icon"):
            return found
        if isinstance(found, list):
            return [html.unescape(text(word)) for word in found]
        return html.unescape(text(found))

    drawn, _ = _dot_grid_parts(node, value)
    body = _svg(drawn, node["columns"], node["rows"], dots=dots,
                icon_renderer=icon_renderer, picture_renderer=picture_renderer)
    names = classes.split()
    names += [] if "wbp-dot-grid" in names else ["wbp-dot-grid"]
    return f'<div class="{html.escape(" ".join(names), quote=True)}">{body}</div>'


def dot_grid_nodes(layout: Any):
    stack = [layout]
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        if node.get("type") == "dot_grid":
            yield node
        stack.extend(node.get("children", []) if isinstance(node.get("children"), list) else [])


DOT_GRID_CSS = (".wbp-dot-grid{display:flex;align-items:center;justify-content:center;"
                "min-height:0;min-width:0;align-self:stretch;flex:1 1 auto}"
                ".wbp-dot-grid>svg{display:block;width:100%;height:100%;max-height:100%}"
                ".wbp-classic .wbp-grid-area{min-height:0;flex:1 1 0;align-self:stretch}"
                ".wbp-classic .wbp-grid-area>svg{display:block;width:100%;height:100%;"
                "max-height:100%}")


def uses_dot_grid(layout: Any) -> bool:
    return any(True for _ in dot_grid_nodes(layout))


def package_preview(package: dict, *, dots: bool = True) -> list[dict]:
    """Each example of an AI block's dot grids drawn on the dots, with its problems."""
    from .block_checks import filled
    from .block_packages import _lookup

    examples = []
    for name in ("normal", "maximum"):
        # with the fields Studio works out itself, as the example prints
        content = filled(package.get("rules"), (package.get("fixtures") or {}).get(name))
        if not isinstance(content, dict):
            continue
        for node in dot_grid_nodes(package.get("layout")):
            examples.append({
                "name": name,
                "svg": render_dot_grid(node, "", lambda source: _lookup(content, source),
                                       lambda value: html.escape(str(value), quote=True),
                                       None, None, dots=dots),
                "problems": dot_grid_problems(node, content)})
    return examples


# =============================================================================================
# Classic blocks: moving the parts of an existing drawing
# =============================================================================================

PART_NAMES = {
    "left_label": "the left label", "right_label": "the right label",
    "left_circle": "the left circle", "right_circle": "the right circle",
    "word_bank": "the word bank",
}

DEFAULTS: dict[str, dict] = {
    "venn-sort": {
        # Venn Sort is a full-page block: 12 x 18 dots (see ``recommended``).
        "columns": 12, "rows": 18,
        "parts": {
            "left_label": {"at": [3.25, 4], "width": 5.5, "size": "medium"},
            "right_label": {"at": [9.75, 4], "width": 5.5, "size": "medium"},
            "left_circle": {"at": [4.5, 9.5], "radius": 3.75},
            "right_circle": {"at": [8.5, 9.5], "radius": 3.75},
            "word_bank": {"at": [6.5, 15.5], "width": 12},
        },
        "lines": [],
    },
}

_PART_FIELDS = {
    "left_label": {"at", "width", "size"}, "right_label": {"at", "width", "size"},
    "left_circle": {"at", "radius"}, "right_circle": {"at", "radius"},
    "word_bank": {"at", "width"},
}


def grid_blocks() -> dict[str, dict]:
    """Every classic block that can use the dot grid, with its default layout and parts."""
    return {f"classic-{block_id}": {"default": default_grid(block_id),
                                     "parts": {name: PART_NAMES[name] for name in grid["parts"]}}
            for block_id, grid in DEFAULTS.items()}


def supports(block_id: str) -> bool:
    return block_id in DEFAULTS


def default_grid(block_id: str) -> dict:
    return copy.deepcopy(DEFAULTS[block_id])


def shape_problems(block_id: str, grid: Any) -> list[str]:
    """Plain reasons why ``grid`` is not a usable dot grid for this classic block."""
    if not supports(block_id):
        return [f"The classic block '{block_id}' cannot use a dot grid yet."]
    if not isinstance(grid, dict):
        return ["grid must be an object."]
    problems = []
    unknown = set(grid) - {"columns", "rows", "parts", "lines"}
    if unknown:
        problems.append(f"grid has unknown fields: {', '.join(sorted(unknown))}.")
    for name in ("columns", "rows"):
        if name in grid and (type(grid[name]) is not int or not 4 <= grid[name] <= 24):
            problems.append(f"grid.{name} must be a whole number from 4 to 24.")
    parts = grid.get("parts", {})
    if not isinstance(parts, dict):
        return problems + ["grid.parts must be an object."]
    for name, part in parts.items():
        if name not in _PART_FIELDS:
            problems.append(f"grid.parts.{name} is not a part of this block. "
                            f"Parts: {', '.join(_PART_FIELDS)}.")
            continue
        if not isinstance(part, dict):
            problems.append(f"grid.parts.{name} must be an object.")
            continue
        extra = set(part) - _PART_FIELDS[name]
        if extra:
            problems.append(f"grid.parts.{name} has unknown fields: {', '.join(sorted(extra))}.")
        if "at" in part and not _point(part["at"]):
            problems.append(f"grid.parts.{name}.at must be [column, row], in steps of 0.25.")
        for field, low, high in (("width", 1, 25), ("radius", 0.5, 12)):
            if field in part and not _measure(part[field], low, high):
                problems.append(f"grid.parts.{name}.{field} must be from {low} to {high}, "
                                "in steps of 0.25.")
        if "size" in part and part["size"] not in SIZES:
            problems.append(f"grid.parts.{name}.size must be small, medium or large.")
    lines = grid.get("lines", [])
    if not isinstance(lines, list) or len(lines) > 20:
        problems.append("grid.lines must be a list of at most 20 lines.")
    else:
        for index, line in enumerate(lines):
            if (not isinstance(line, dict) or set(line) != {"from", "to"}
                    or not _point(line["from"]) or not _point(line["to"])):
                problems.append(f"grid.lines[{index}] must be {{\"from\": [column, row], "
                                "\"to\": [column, row]}.")
    return problems


def merged(block_id: str, grid: dict | None) -> dict:
    """The block's default grid with the given changes on top."""
    result = default_grid(block_id)
    grid = grid or {}
    for name in ("columns", "rows"):
        if name in grid:
            result[name] = grid[name]
    for name, part in (grid.get("parts") or {}).items():
        result["parts"].setdefault(name, {}).update(copy.deepcopy(part))
    if "lines" in grid:
        result["lines"] = copy.deepcopy(grid["lines"])
    return result


def _venn_parts(content: dict, grid: dict) -> list[dict]:
    parts = grid["parts"]
    words = [str(item.get("text", "")) for item in content.get("items", [])
             if isinstance(item, dict)]
    return [
        _circle("left_circle", parts["left_circle"]),
        _circle("right_circle", parts["right_circle"]),
        _text("left_label", str(content.get("left_label", "Group A")), parts["left_label"]),
        _text("right_label", str(content.get("right_label", "Group B")), parts["right_label"]),
        _bank("word_bank", words, parts["word_bank"]),
    ]


_PARTS: dict[str, Callable[[dict, dict], list[dict]]] = {"venn-sort": _venn_parts}


def _classic_drawn(block_id: str, content: dict, full: dict) -> list[dict]:
    lines = [_line(f"line-{index}", line) for index, line in enumerate(full.get("lines", []))]
    return lines + _PARTS[block_id](content, full)


def _say_part(name: str) -> str:
    if name.startswith("line-"):
        return "A dividing line"
    return PART_NAMES.get(name, name.replace("_", " ")).capitalize()


def check(block_id: str, content: dict, grid: dict | None) -> list[str]:
    """Plain reasons why this classic layout would print badly with this content."""
    problems = shape_problems(block_id, grid or {})
    if problems:
        return problems
    full = merged(block_id, grid)
    drawn = _classic_drawn(block_id, content, full)
    found = _problems(drawn, full["columns"], full["rows"], _say_part)
    if block_id == "venn-sort":
        left, right = [part for part in drawn if part["kind"] == "circle"]
        gap = math.hypot(left["x"] - right["x"], left["y"] - right["y"])
        if gap >= left["r"] + right["r"] - STEP:
            found.append("The two circles must overlap by at least one dot, or no word can "
                         "go in the middle.")
        elif gap + min(left["r"], right["r"]) <= max(left["r"], right["r"]) + STEP:
            found.append("One circle sits inside the other. Move them apart so each one has "
                         "its own side.")
        elif left["x"] >= right["x"]:
            found.append("The left circle must be to the left of the right circle.")
    return found


def svg(block_id: str, content: dict, grid: dict | None, *, dots: bool = False) -> str:
    """A classic block's drawing as one SVG; ``dots`` adds the grid for the preview."""
    full = merged(block_id, grid)
    return _svg(_classic_drawn(block_id, content, full), full["columns"], full["rows"], dots=dots)


_VENN_AREA = re.compile(r'<div class="venn-wrap">.*?</svg></div><div class="venn-tray">.*?</div>',
                        re.S)


def render(block_id: str, content: dict, grid: dict | None) -> str:
    """The classic block with its drawing replaced by the dot-grid drawing."""
    from . import classic_blocks

    markup = classic_blocks.render(block_id, content)
    area = f'<div class="venn-wrap wbp-grid-area">{svg(block_id, content, grid)}</div>'
    replaced, count = _VENN_AREA.subn(lambda _: area, markup, count=1)
    if count != 1:
        raise ValueError(f"the classic {block_id} drawing could not be placed on the grid")
    return replaced


# =============================================================================================
# Hooking into the package checks and renderer
# =============================================================================================

def install() -> None:
    """Register the dot grid with block packages (once per process)."""
    from . import block_components as components
    from . import block_packages as packages

    if getattr(packages, "_studio_grid", False):
        return
    fields, required = components.COMPONENT_FIELDS["classic_block"]
    components.COMPONENT_FIELDS["classic_block"] = (set(fields) | {"grid"}, required)
    components.COMPONENT_FIELDS["dot_grid"] = ({"columns", "rows", "items"},
                                               {"columns", "rows", "items"})
    components.COMPONENT_HELP["dot_grid"] = HELP
    components.COMPONENT_TYPES = frozenset(components.COMPONENT_FIELDS)
    components._PRINTS = components._PRINTS | {"dot_grid"}
    components.GROWING = components.GROWING | {"dot_grid"}
    packages._NODE_TYPES = packages._NODE_TYPES | {"dot_grid"}

    original_validate = components.validate

    def validate(node, path, ctx):
        if isinstance(node, dict) and node.get("type") == "dot_grid":
            _validate_dot_grid(node, path, ctx)
            return
        original_validate(node, path, ctx)
        if isinstance(node, dict) and node.get("type") == "classic_block" and "grid" in node:
            for problem in shape_problems(node.get("block"), node["grid"]):
                ctx.add("component.grid", f"{path}.grid", problem)
            if supports(node.get("block")) and not shape_problems(node.get("block"), node["grid"]):
                from .classic_blocks import fixtures

                for name, sample in fixtures(node["block"]).items():
                    for problem in check(node["block"], sample, node["grid"])[:3]:
                        ctx.add("component.grid", f"{path}.grid",
                                f"With the {name} example content: {problem}")

    components.validate = validate

    original_render = components.render

    def render_component(node, classes, lookup, text, icon_renderer, picture_renderer):
        if node["type"] == "dot_grid":
            return render_dot_grid(node, classes, lookup, text, icon_renderer, picture_renderer)
        return original_render(node, classes, lookup, text, icon_renderer, picture_renderer)

    components.render = render_component

    original_problems = packages._classic_problems

    def classic_problems(package, content, base_path):
        found = original_problems(package, content, base_path)
        layout = package.get("layout")
        if found or not isinstance(content, dict) or not isinstance(layout, dict):
            return found
        if layout.get("type") == "classic_block" and "grid" in layout:
            return [packages.PackageDiagnostic("content.grid", base_path, problem)
                    for problem in check(layout["block"], content, layout["grid"])]
        if (base_path == "$.fixtures.normal" and layout.get("type") == "dot_grid"
                and package.get("size") in packages.SIZE_UNITS):
            problem = shape_problem(package["size"], layout["columns"], layout["rows"])
            if problem:
                found.append(packages.PackageDiagnostic("layout.grid_shape", "$.layout", problem))
        for node in dot_grid_nodes(layout):
            found += [packages.PackageDiagnostic("content.grid", base_path, problem)
                      for problem in dot_grid_problems(node, content)]
        return found

    packages._classic_problems = classic_problems

    original_render_node = packages._render_node

    def render_node(node, data, *args, **kwargs):
        if node.get("type") == "classic_block" and "grid" in node:
            from . import classic_blocks

            content = classic_blocks.unescape(data) if kwargs.get("dynamic_is_escaped") else data
            return render(node["block"], content, node["grid"])
        return original_render_node(node, data, *args, **kwargs)

    packages._render_node = render_node

    # Only packages that use a dot_grid get its stylesheet: the stylesheet is
    # part of every book's fingerprint, so other blocks must not change.
    original_definition = packages.WorkbookBlockPackage.to_block_definition

    def to_block_definition(self, *args, **kwargs):
        definition = original_definition(self, *args, **kwargs)
        layout = self.manifest().get("layout")
        if uses_dot_grid(layout) or (isinstance(layout, dict) and "grid" in layout
                                     and layout.get("type") == "classic_block"):
            from dataclasses import replace

            definition = replace(definition,
                                 css=packages.CSS_CHUNK.join([definition.css, DOT_GRID_CSS]))
        return definition

    packages.WorkbookBlockPackage.to_block_definition = to_block_definition
    packages._studio_grid = True
