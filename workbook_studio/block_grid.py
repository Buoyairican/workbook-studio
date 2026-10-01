"""The dot grid: move the parts of a classic block by writing JSON.

A block keeps its brain (the classic engine still checks the content and
writes the answer key); only where its parts are drawn changes.  The block
area is covered by an invisible grid of dots, ``columns`` across and
``rows`` down, numbered from 1 at the top left.  Each part is placed by the
dot its middle sits on::

    "layout": {"type": "classic_block", "block": "venn-sort",
               "grid": {"columns": 12, "rows": 11,
                        "parts": {"left_label": {"at": [3.5, 1], "width": 5}},
                        "lines": [{"from": [0.5, 3], "to": [12.5, 3]}]}}

Parts left out keep their default place, so a grid that moves one label is a
single line.  Positions may fall between dots in quarter steps.

Studio refuses a layout whose parts touch: a label on a circle's line, two
labels on top of each other, anything outside the block.  The dots never
print; the Library preview can show them.

A block version without ``grid`` prints exactly as before.  Nothing in the
pinned modules is edited: ``install`` teaches the package checks the new
field and hands grid layouts to this renderer at run time.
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
MIN_TEXT = 4.5                    # a label shrinks to fit its width, never below this
CHIP_TEXT = 6.0
INK = "currentColor"

PART_NAMES = {
    "left_label": "the left label", "right_label": "the right label",
    "left_circle": "the left circle", "right_circle": "the right circle",
    "word_bank": "the word bank",
}

DEFAULTS: dict[str, dict] = {
    "venn-sort": {
        "columns": 12, "rows": 12,
        "parts": {
            "left_label": {"at": [3.5, 1], "width": 5, "size": "medium"},
            "right_label": {"at": [9.5, 1], "width": 5, "size": "medium"},
            "left_circle": {"at": [4.75, 5.5], "radius": 3.5},
            "right_circle": {"at": [8.25, 5.5], "radius": 3.5},
            "word_bank": {"at": [6.5, 10.75], "width": 12},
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
    """Every block that can use the dot grid, with its default layout and parts."""
    return {f"classic-{block_id}": {"default": default_grid(block_id),
                                     "parts": {name: PART_NAMES[name] for name in grid["parts"]}}
            for block_id, grid in DEFAULTS.items()}


def supports(block_id: str) -> bool:
    return block_id in DEFAULTS


def default_grid(block_id: str) -> dict:
    return copy.deepcopy(DEFAULTS[block_id])


# --- the shape of a grid -------------------------------------------------------------------

def _number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _quarter(value: float) -> bool:
    return abs(value * 4 - round(value * 4)) < 1e-9


def shape_problems(block_id: str, grid: Any) -> list[str]:
    """Plain reasons why ``grid`` is not a usable dot grid for this block."""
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
            if field in part and not (_number(part[field]) and low <= part[field] <= high
                                      and _quarter(part[field])):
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


def _point(value: Any) -> bool:
    return (isinstance(value, list) and len(value) == 2
            and all(_number(item) and -1 <= item <= 25 and _quarter(item) for item in value))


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


# --- measuring text ------------------------------------------------------------------------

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


# --- placing the parts ---------------------------------------------------------------------

class _Box:
    def __init__(self, name: str, left: float, top: float, right: float, bottom: float):
        self.name, self.left, self.top, self.right, self.bottom = name, left, top, right, bottom

    def touches(self, other: "_Box") -> bool:
        return (min(self.right, other.right) - max(self.left, other.left) > -PAD
                and min(self.bottom, other.bottom) - max(self.top, other.top) > -PAD)


def _xy(point) -> tuple[float, float]:
    return point[0] * STEP, point[1] * STEP


def _label(name: str, text: str, part: dict) -> dict:
    """One label: shrunk to its width, then split over two lines if it must."""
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
            "box": _Box(name, x - drawn / 2, y - height / 2, x + drawn / 2, y + height / 2)}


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


def _bank(words: list[str], part: dict) -> dict:
    """The word bank: dashed chips in centred rows inside its width.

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
    return {"kind": "bank", "name": "word_bank", "chips": chips,
            "box": _Box("word_bank", x - widest / 2, top, x + widest / 2, top + height)}


def _circle(name: str, part: dict) -> dict:
    x, y = _xy(part["at"])
    radius = part.get("radius", 3) * STEP
    return {"kind": "circle", "name": name, "x": x, "y": y, "r": radius,
            "box": _Box(name, x - radius, y - radius, x + radius, y + radius)}


def _venn_parts(content: dict, grid: dict) -> list[dict]:
    parts = grid["parts"]
    words = [str(item.get("text", "")) for item in content.get("items", [])
             if isinstance(item, dict)]
    return [
        _circle("left_circle", parts["left_circle"]),
        _circle("right_circle", parts["right_circle"]),
        _label("left_label", str(content.get("left_label", "Group A")), parts["left_label"]),
        _label("right_label", str(content.get("right_label", "Group B")), parts["right_label"]),
        _bank(words, parts["word_bank"]),
    ]


_PARTS: dict[str, Callable[[dict, dict], list[dict]]] = {"venn-sort": _venn_parts}


# --- what may not touch --------------------------------------------------------------------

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
    # Clip the segment to the padded box (Liang-Barsky).
    low, high = 0.0, 1.0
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


def _say(name: str) -> str:
    return PART_NAMES.get(name, name.replace("_", " "))


_BANK_HINT = " If these are page words, use shorter words in the word bank."


def check(block_id: str, content: dict, grid: dict | None) -> list[str]:
    """Plain reasons why this layout would print badly with this content."""
    problems = shape_problems(block_id, grid or {})
    if problems:
        return problems
    full = merged(block_id, grid)
    columns, rows = full["columns"], full["rows"]
    parts = _PARTS[block_id](content, full)
    width, height = (columns + 1) * STEP, (rows + 1) * STEP
    found = []
    for part in parts:
        box = part["box"]
        if box.left < 0 or box.top < 0 or box.right > width or box.bottom > height:
            found.append(f"{_say(part['name']).capitalize()} goes outside the block. Move it "
                         f"inside the {columns}×{rows} dots, or make it smaller.")
        if part.get("overflow"):
            found.append(f"{_say(part['name']).capitalize()} \"{' '.join(part['lines'])}\" is "
                         "too long for its width. Give it a larger width or use fewer words.")
    flat = [part for part in parts if part["kind"] != "circle"]
    circles = [part for part in parts if part["kind"] == "circle"]
    for index, first in enumerate(flat):
        for second in flat[index + 1:]:
            if first["box"].touches(second["box"]):
                found.append(f"{_say(first['name']).capitalize()} touches "
                             f"{_say(second['name'])}. Move one of them."
                             + _BANK_HINT * ("word_bank" in (first["name"], second["name"])))
    for part in flat:
        for circle in circles:
            relation = _circle_relation(part["box"], circle)
            if relation == "crosses" or (relation == "inside" and part["kind"] == "bank"):
                found.append(f"{_say(part['name']).capitalize()} touches the line of "
                             f"{_say(circle['name'])}. Move it fully outside the circle."
                             + _BANK_HINT * (part["kind"] == "bank"))
        for line in full.get("lines", []):
            if _crosses_line(part["box"], line):
                found.append(f"{_say(part['name']).capitalize()} touches a dividing line "
                             f"from {line['from']} to {line['to']}. Move one of them.")
    if block_id == "venn-sort":
        left, right = circles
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


# --- drawing -------------------------------------------------------------------------------

def _f(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def svg(block_id: str, content: dict, grid: dict | None, *, dots: bool = False) -> str:
    """The block area as one SVG; ``dots`` adds the grid for the Library preview."""
    full = merged(block_id, grid)
    columns, rows = full["columns"], full["rows"]
    width, height = (columns + 1) * STEP, (rows + 1) * STEP
    out = [f'<svg class="wbp-grid-svg" viewBox="0 0 {width} {height}" width="100%" '
           f'height="100%" preserveAspectRatio="xMidYMid meet" role="img">']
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
    for line in full.get("lines", []):
        (x1, y1), (x2, y2) = _xy(line["from"]), _xy(line["to"])
        out.append(f'<line x1="{_f(x1)}" y1="{_f(y1)}" x2="{_f(x2)}" y2="{_f(y2)}" '
                   f'stroke="{INK}" stroke-width="0.9" stroke-linecap="round"/>')
    for part in _PARTS[block_id](content, full):
        if part["kind"] == "circle":
            out.append(f'<circle cx="{_f(part["x"])}" cy="{_f(part["y"])}" r="{_f(part["r"])}" '
                       f'fill="none" stroke="{INK}" stroke-width="1.1"/>')
        elif part["kind"] == "text":
            first = part["y"] - part["line_height"] * (len(part["lines"]) - 1) / 2
            for index, line in enumerate(part["lines"]):
                out.append(f'<text x="{_f(part["x"])}" y="{_f(first + index * part["line_height"])}" '
                           f'font-size="{_f(part["size"])}" font-weight="700" fill="{INK}" '
                           f'text-anchor="middle" dominant-baseline="central">'
                           f'{html.escape(line)}</text>')
        else:
            for chip in part["chips"]:
                out.append(f'<rect x="{_f(chip["x"])}" y="{_f(chip["y"])}" width="{_f(chip["w"])}" '
                           f'height="{_f(chip["h"])}" rx="1.6" fill="none" stroke="{INK}" '
                           'stroke-width="0.35" stroke-dasharray="1.2 0.9"/>')
                out.append(f'<text x="{_f(chip["x"] + chip["w"] / 2)}" '
                           f'y="{_f(chip["y"] + chip["h"] / 2)}" font-size="{_f(chip["size"])}" '
                           f'fill="{INK}" text-anchor="middle" dominant-baseline="central">'
                           f'{html.escape(chip["text"])}</text>')
    out.append("</svg>")
    return "".join(out)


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


# --- hooking into the package checks and renderer ------------------------------------------

def install() -> None:
    """Let block packages carry a ``grid`` on a classic block (once per process)."""
    from . import block_components as components
    from . import block_packages as packages

    if getattr(packages, "_studio_grid", False):
        return
    fields, required = components.COMPONENT_FIELDS["classic_block"]
    components.COMPONENT_FIELDS["classic_block"] = (set(fields) | {"grid"}, required)

    original_validate = components.validate

    def validate(node, path, ctx):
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

    original_problems = packages._classic_problems

    def classic_problems(package, content, base_path):
        found = original_problems(package, content, base_path)
        layout = package.get("layout")
        if (not found and isinstance(layout, dict) and layout.get("type") == "classic_block"
                and "grid" in layout and isinstance(content, dict)):
            found = [packages.PackageDiagnostic("content.grid", base_path, problem)
                     for problem in check(layout["block"], content, layout["grid"])]
        return found

    packages._classic_problems = classic_problems

    original_render = packages._render_node

    def render_node(node, data, *args, **kwargs):
        if node.get("type") == "classic_block" and "grid" in node:
            from . import classic_blocks

            content = classic_blocks.unescape(data) if kwargs.get("dynamic_is_escaped") else data
            return render(node["block"], content, node["grid"])
        return original_render(node, data, *args, **kwargs)

    packages._render_node = render_node
    packages._studio_grid = True
