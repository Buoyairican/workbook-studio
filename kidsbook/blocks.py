"""The 12 block renderers.

Every renderer has the signature `(data, profile, density) -> str`. Each one
owns its own markup and its own answer space. A model supplies words, numbers
and an integer `count`; it never supplies a size, a colour or a tag.

`count: 15` draws exactly 15 objects because `count` is an integer and this is
a for-loop. That failure mode is structurally impossible rather than merely
unlikely, which is the entire point of the architecture.
"""
from __future__ import annotations

import math
from html import escape
from typing import Callable

from . import icons, logic
from .density import Density
from .profiles import EXPANDABLE, AgeProfile

Renderer = Callable[[dict, AgeProfile, Density], str]
REGISTRY: dict[str, Renderer] = {}


def block(name: str):
    def deco(fn: Renderer) -> Renderer:
        REGISTRY[name] = fn
        return fn
    return deco


# ------------------------------------------------------------------ helpers
def e(text) -> str:
    return escape(str(text if text is not None else ""), quote=False)


def head(data: dict, profile: AgeProfile, icon: str | None = None) -> str:
    heading = data.get("heading")
    label = data.get("label")
    if not heading and not label:
        return ""
    bits = []
    if icon and profile.decoration != "clean":
        bits.append(icons.use(icon, "icon icon--sm"))
    if heading:
        bits.append(f"<h2>{e(heading)}</h2>")
    if label:
        bits.append(f'<span class="label-pill">{e(label)}</span>')
    return f'<div class="block-head">{"".join(bits)}</div>'


def instruction(data: dict) -> str:
    text = data.get("instruction")
    return f'<p class="instruction">{e(text)}</p>' if text else ""


def answer_lines(n: int, d: Density) -> str:
    n = max(1, int(n or 1))
    if d.answer_cap is not None:
        n = min(n, d.answer_cap)
    return '<div class="answer-lines">' + ("<i></i>" * n) + "</div>"


def wrap(name: str, inner: str, *, framed: bool = True, dashed: bool = False) -> str:
    grow = " block--grow" if name in EXPANDABLE else ""
    if not framed:
        return f'<section class="block{grow}" data-block="{name}">{inner}</section>'
    cls = "frame frame--dashed" if dashed else "frame"
    return (
        f'<section class="block{grow}" data-block="{name}">'
        f'<div class="{cls}">{inner}</div></section>'
    )


# -------------------------------------------------------------------- blocks
@block("explain")
def explain(data: dict, p: AgeProfile, d: Density) -> str:
    body = f'<p class="explain-body">{e(data.get("body"))}</p>'
    hi = data.get("highlight")
    hl = f'<p class="highlight">{e(hi)}</p>' if hi else ""
    return wrap("explain", head(data, p, "lightbulb") + body + hl)


@block("example")
def example(data: dict, p: AgeProfile, d: Density) -> str:
    steps = "".join(
        f'<div class="step"><span class="step-n">{i}</span>'
        f'<span class="t-body">{e(s)}</span></div>'
        for i, s in enumerate(data.get("steps", []), 1)
    )
    prompt = data.get("prompt")
    pr = f'<p class="explain-body"><strong>{e(prompt)}</strong></p>' if prompt else ""
    res = data.get("result")
    rs = f'<p class="result">{e(res)}</p>' if res else ""
    return wrap("example", head(data, p, "sparkles") + pr
                + f'<div class="steps">{steps}</div>' + rs)


MAX_ICON_IN = 1.15          # a counting object never prints bigger than this
TRAY_LABEL_ALLOWANCE = 1.6  # inches taken by the row label and answer slot
FRAME_CHROME_IN = 0.30      # frame padding, top and bottom
HEAD_IN = 0.45              # a block heading
INSTRUCTION_IN = 0.32       # one line of instruction
TRAY_SAFETY = 0.82          # the estimate is an estimate


def icon_multiplier(counts: list[int], p: AgeProfile,
                    chrome_in: float = 0.0) -> float:
    """Object scale for one count-objects block, solved from page geometry.

    The old renderer drew five stars and eighteen stars at the same size, so a
    small group left most of its tray empty — on 8.5x11, most of a very large
    tray. This walks candidate sizes and keeps the largest whose wrapped rows
    still fit the height this block will actually get (`slot_h_in`, estimated
    per page by render.py) once its heading, instruction and frame padding are
    paid for. Geometry the renderer knows; the JSON still supplies nothing but
    an integer.
    """
    n = max(counts or [0])
    groups = max(1, len(counts))
    if n <= 0:
        return 1.0

    avail_w = max(1.0, p.content_w_in - TRAY_LABEL_ALLOWANCE)
    tray_h = (p.slot_h_in - chrome_in - FRAME_CHROME_IN) * TRAY_SAFETY
    avail_h = max(0.35, tray_h / groups)
    gap = 0.09

    best = 1.0
    step = 1.0
    while step <= 2.6:
        size = p.icon_in * step
        if size > MAX_ICON_IN:
            break
        per_row = max(1, int((avail_w + gap) // (size + gap)))
        rows = -(-n // per_row)
        used = rows * (size + gap) - gap
        # The tray also has a hard CSS ceiling (--tray-rows). Sizing past it
        # does not overflow the page, it silently clips the last row, which
        # no measurement upstream would catch.
        if used <= avail_h and used <= size * p.tray_rows and rows <= 4:
            best = step
        step += 0.05
    # Never shrink below the band's own icon size; that is the density
    # ladder's job, and it measures instead of estimating.
    return round(max(1.0, best), 2)


@block("count-objects")
def count_objects(data: dict, p: AgeProfile, d: Density) -> str:
    rows = []
    counts = [max(0, min(int(g.get("count", 0)), 20))
              for g in data.get("groups", [])]
    chrome = (HEAD_IN if (data.get("heading") or data.get("label")) else 0.0)
    chrome += INSTRUCTION_IN if data.get("instruction") else 0.0
    mult = icon_multiplier(counts, p, chrome)
    for group in data.get("groups", []):
        icon = group.get("icon", "circle")
        n = max(0, min(int(group.get("count", 0)), 20))
        tray = "".join(icons.use(icon) for _ in range(n))
        label = group.get("label")
        lbl = f'<span class="t-body">{e(label)}</span>' if label else ""
        rows.append(
            f'<div class="count-row">{lbl}'
            f'<div class="icon-tray">{tray}</div>'
            f'<div class="count-answer"><span class="answer-slot"></span></div></div>'
        )
    return wrap(
        "count-objects",
        head(data, p, "sparkles") + instruction(data)
        + f'<div class="count-groups" style="--icon-mult:{mult}">'
        f'{"".join(rows)}</div>',
        dashed=True,
    )


@block("problem-grid")
def problem_grid(data: dict, p: AgeProfile, d: Density) -> str:
    problems = list(data.get("problems", []))[:12]
    if len(problems) >= 9 and len(problems) % 4 == 0:
        cols = 4
    elif len(problems) >= 6 and len(problems) % 3 == 0:
        cols = 3
    else:
        cols = 2
    lines = data.get("answer_lines", 1)
    cells = "".join(
        f'<div class="problem-cell"><span class="problem-text">{e(q)}</span>'
        f"{answer_lines(lines, d)}</div>"
        for q in problems
    )
    grid = (f'<div class="problem-grid" '
            f'style="grid-template-columns:repeat({cols},1fr)">{cells}</div>')
    return wrap("problem-grid", head(data, p, "pencil") + instruction(data) + grid)


@block("match-columns")
def match_columns(data: dict, p: AgeProfile, d: Density) -> str:
    def col(items, side):
        cells = "".join(
            f'<div class="match-item"><span class="t-body">{e(x)}</span>'
            f'<span class="match-dot"></span></div>'
            if side == "left" else
            f'<div class="match-item"><span class="match-dot"></span>'
            f'<span class="t-body">{e(x)}</span></div>'
            for x in items
        )
        return f'<div class="match-col match-col--{side}">{cells}</div>'

    body = (f'<div class="match">{col(data.get("left", []), "left")}'
            f'<div class="match-gap"></div>'
            f'{col(data.get("right", []), "right")}</div>')
    return wrap("match-columns", head(data, p, "check") + instruction(data) + body,
                dashed=True)


@block("sequence-fill")
def sequence_fill(data: dict, p: AgeProfile, d: Density) -> str:
    rows = []
    for seq in data.get("sequences", []):
        cells = []
        for item in seq.get("items", []):
            if item is None or item == "":
                cells.append('<span class="seq-cell seq-cell--blank">&nbsp;</span>')
            else:
                cells.append(f'<span class="seq-cell">{e(item)}</span>')
        rows.append(f'<div class="sequence">{"".join(cells)}</div>')
    return wrap("sequence-fill",
                head(data, p, "sparkles") + instruction(data)
                + f'<div class="sequences">{"".join(rows)}</div>')


@block("trace")
def trace(data: dict, p: AgeProfile, d: Density) -> str:
    rows = []
    for line in data.get("lines", []):
        text = str(line.get("text", "")).strip()
        if not text:
            continue
        # The renderer decides how many times the phrase repeats, from the
        # measured width of the band's trace line. A model asked for `repeat`
        # will happily put "! exclamation point" on a line three times and the
        # third copy gets clipped mid-word on the printed page.
        fits = max(1, p.trace_chars // (len(text) + 1))
        repeat = min(fits, 8)
        ghost = "".join(f"<span>{e(text)}</span>" for _ in range(repeat))
        rows.append(f'<div class="trace-line"><div class="trace-ghost">{ghost}</div></div>')
    return wrap("trace",
                head(data, p, "pencil") + instruction(data)
                + f'<div class="trace-lines">{"".join(rows)}</div>',
                dashed=True)


@block("sort-boxes")
def sort_boxes(data: dict, p: AgeProfile, d: Density) -> str:
    chips = "".join(f'<span class="sort-chip">{e(x)}</span>'
                    for x in data.get("items", []))
    boxes = "".join(
        f'<div class="sort-box"><div class="sort-box-label">{e(lbl)}</div></div>'
        for lbl in (data.get("left_label", "Group 1"), data.get("right_label", "Group 2"))
    )
    return wrap("sort-boxes",
                head(data, p, "shapes" if "shapes" in icons.library()["icons"] else "circle")
                + instruction(data)
                + f'<div class="sort-items">{chips}</div>'
                + f'<div class="sort-boxes">{boxes}</div>')


@block("read-passage")
def read_passage(data: dict, p: AgeProfile, d: Density) -> str:
    lines = data.get("answer_lines", 1)
    qs = "".join(
        f'<div class="question"><span class="question-text">{i}. {e(q)}</span>'
        f"{answer_lines(lines, d)}</div>"
        for i, q in enumerate(data.get("questions", []), 1)
    )
    return wrap("read-passage",
                head(data, p, "book-open")
                + f'<p class="passage">{e(data.get("passage"))}</p>'
                + f'<div class="questions">{qs}</div>')


@block("draw-frame")
def draw_frame(data: dict, p: AgeProfile, d: Density) -> str:
    label = data.get("frame_label")
    lbl = f'<span class="draw-label">{e(label)}</span>' if label else ""
    doodles = ""
    if p.decoration == "playful":
        doodles = (f'<span class="corner-doodle corner-doodle--tl">'
                   f'{icons.use("star", "icon icon--xs")}</span>'
                   f'<span class="corner-doodle corner-doodle--br">'
                   f'{icons.use("sparkles", "icon icon--xs")}</span>')
    return wrap("draw-frame",
                head(data, p, "pencil") + instruction(data)
                + f'<div class="draw-box">{doodles}{lbl}</div>',
                framed=False)


@block("mini-review")
def mini_review(data: dict, p: AgeProfile, d: Density) -> str:
    lines = data.get("answer_lines", 1)
    qs = "".join(
        f'<div class="question"><span class="question-text">{i}. {e(q)}</span>'
        f"{answer_lines(lines, d)}</div>"
        for i, q in enumerate(data.get("questions", [])[:2], 1)
    )
    badge = (f'<span class="badge">{icons.use("award", "icon icon--xs")}'
             f'{e(data.get("badge", "Great Job!"))}</span>')
    return wrap("mini-review",
                head(data, p) + badge
                + f'<p class="recap">{e(data.get("recap"))}</p>'
                + f'<div class="questions">{qs}</div>')


@block("tip-callout")
def tip_callout(data: dict, p: AgeProfile, d: Density) -> str:
    icon = icons.use(data.get("icon", "lightbulb"), "icon icon--sm")
    inner = (f'<div class="tip">{icon}<div>'
             f'{head(data, p)}<p class="t-body">{e(data.get("tip"))}</p>'
             f"</div></div>")
    return wrap("tip-callout", inner, framed=False)


# --------------------------------------------------------- maze generator
# Recursive-backtracker maze on an NxN grid, seeded so a rerun of the same
# page produces the same maze. The model supplies size and theme icons; it
# never supplies a path. A generated maze is guaranteed solvable, which a
# model-authored grid of walls is not.
def _generate_maze(n: int, seed: int) -> tuple[list[list[int]], list[list[int]]]:
    import random
    rng = random.Random(seed)
    # walls[r][c] is a 4-bit mask: 1=N open, 2=E open, 4=S open, 8=W open
    walls = [[0] * n for _ in range(n)]
    visited = [[False] * n for _ in range(n)]
    DIRS = [(0, -1, 1, 4), (1, 0, 2, 8), (0, 1, 4, 1), (-1, 0, 8, 2)]

    def carve(r: int, c: int) -> None:
        visited[r][c] = True
        order = DIRS[:]
        rng.shuffle(order)
        for dc, dr, bit_here, bit_there in order:
            nr, nc = r + dr, c + dc
            if 0 <= nr < n and 0 <= nc < n and not visited[nr][nc]:
                walls[r][c] |= bit_here
                walls[nr][nc] |= bit_there
                carve(nr, nc)

    carve(0, 0)
    return walls, visited


@block("maze-path")
def maze_path(data: dict, p: AgeProfile, d: Density) -> str:
    n = max(5, min(int(data.get("size", 6)), 9))
    seed = int(data.get("seed", 0)) or hash(data.get("heading", "")) & 0xFFFF
    walls, _ = _generate_maze(n, seed)
    cell = 100 / n  # viewBox units, square 0-100
    lines = []
    for r in range(n):
        for c in range(n):
            x, y = c * cell, r * cell
            w = walls[r][c]
            if not w & 1:  # N wall
                lines.append(f'<line x1="{x:.2f}" y1="{y:.2f}" '
                             f'x2="{x + cell:.2f}" y2="{y:.2f}"/>')
            if not w & 2:  # E wall
                lines.append(f'<line x1="{x + cell:.2f}" y1="{y:.2f}" '
                             f'x2="{x + cell:.2f}" y2="{y + cell:.2f}"/>')
            if not w & 4:  # S wall
                lines.append(f'<line x1="{x:.2f}" y1="{y + cell:.2f}" '
                             f'x2="{x + cell:.2f}" y2="{y + cell:.2f}"/>')
            if not w & 8:  # W wall
                lines.append(f'<line x1="{x:.2f}" y1="{y:.2f}" '
                             f'x2="{x:.2f}" y2="{y + cell:.2f}"/>')
    border = (f'<rect x="0" y="0" width="100" height="100" fill="none" '
              f'class="maze-border"/>')
    start_icon = icons.resolve(data.get("start_icon", "star"))
    end_icon = icons.resolve(data.get("end_icon", "gift"))
    mark_r = cell * 0.32
    marks = (
        f'<use href="#i-{start_icon}" x="{cell*0.18:.2f}" y="{cell*0.18:.2f}" '
        f'width="{mark_r*2:.2f}" height="{mark_r*2:.2f}" class="maze-mark"/>'
        f'<use href="#i-{end_icon}" x="{100-cell+cell*0.18:.2f}" '
        f'y="{100-cell+cell*0.18:.2f}" width="{mark_r*2:.2f}" '
        f'height="{mark_r*2:.2f}" class="maze-mark"/>'
    )
    svg = (f'<svg class="maze-grid" viewBox="0 0 100 100" '
           f'preserveAspectRatio="xMidYMid meet">'
           f'{border}{"".join(lines)}{marks}</svg>')
    goal = data.get("goal")
    cap = f'<p class="maze-goal">{e(goal)}</p>' if goal else ""
    return wrap("maze-path",
                head(data, p, "rocket") + f'<div class="maze-wrap">{svg}</div>{cap}',
                framed=False)


# --------------------------------------------------- spot-the-difference
def _spot_positions(total: int, changed: int, seed: int) -> set[int]:
    import random
    rng = random.Random(seed)
    return set(rng.sample(range(total), min(changed, total)))


@block("spot-the-difference")
def spot_the_difference(data: dict, p: AgeProfile, d: Density) -> str:
    count = max(6, min(int(data.get("count", 10)), 16))
    changed_n = max(1, min(int(data.get("changed", 2)), 4))
    seed = (hash(data.get("heading", "")) ^ count ^ changed_n) & 0xFFFF
    positions = _spot_positions(count, changed_n, seed)
    icon = data.get("icon", "star")
    alt = data.get("alt_icon") or icon

    def grid(swap: bool) -> str:
        cells = []
        for i in range(count):
            use_alt = swap and i in positions
            name = alt if use_alt else icon
            cells.append(
                f'<span class="spot-cell{" spot-cell--diff" if use_alt else ""}">'
                f'{icons.use(name)}</span>'
            )
        return f'<div class="spot-grid">{"".join(cells)}</div>'

    panels = (f'<div class="spot-panel">{grid(False)}</div>'
              f'<div class="spot-panel">{grid(True)}</div>')
    return wrap("spot-the-difference",
                head(data, p, "sparkles") + instruction(data)
                + f'<div class="spot-panels">{panels}</div>',
                dashed=True)


# ----------------------------------------------------------- code-breaker
@block("code-breaker")
def code_breaker(data: dict, p: AgeProfile, d: Density) -> str:
    key = data.get("key", [])
    key_map = {str(k.get("value", "")).upper(): k.get("symbol", "?") for k in key}
    key_row = "".join(
        f'<div class="code-key-item"><span class="code-symbol">{e(k.get("symbol"))}</span>'
        f'<span class="code-value">{e(k.get("value"))}</span></div>'
        for k in key
    )
    answer = str(data.get("answer", "")).upper()
    puzzle_cells = "".join(
        f'<div class="code-puzzle-cell">'
        f'<span class="code-symbol code-symbol--lg">{e(key_map.get(ch, "?"))}</span>'
        f'<span class="code-answer-slot"></span></div>'
        if ch.strip() else '<div class="code-puzzle-gap"></div>'
        for ch in answer
    )
    reveal = data.get("reveal")
    footer = f'<p class="code-reveal-label">{e(reveal)}</p>' if reveal else ""
    return wrap("code-breaker",
                head(data, p, "key") + instruction(data)
                + f'<div class="code-key-row">{key_row}</div>'
                + f'<div class="code-puzzle-row">{puzzle_cells}</div>'
                + footer,
                dashed=True)


# --------------------------------------------------------- build-a-story
@block("build-a-story")
def build_a_story(data: dict, p: AgeProfile, d: Density) -> str:
    template = str(data.get("template", ""))
    blanks = data.get("blanks", [])
    parts = template.split("{}")
    pieces = []
    for i, chunk in enumerate(parts):
        pieces.append(e(chunk))
        if i < len(parts) - 1:
            hint = blanks[i] if i < len(blanks) else ""
            pieces.append(
                f'<span class="story-blank">'
                f'<span class="story-blank-line"></span>'
                f'<span class="story-blank-hint">{e(hint)}</span></span>'
            )
    story = f'<p class="story-body">{"".join(pieces)}</p>'
    return wrap("build-a-story",
                head(data, p, "pencil") + instruction(data) + story)


# ------------------------------------------------------------ spinner
@block("spinner-choice")
def spinner_choice(data: dict, p: AgeProfile, d: Density) -> str:
    segments = data.get("segments", [])[:8]
    n = max(1, len(segments))
    sweep = 360 / n
    wedges = []
    labels = []
    cx, cy, r = 50, 50, 46
    for i, seg in enumerate(segments):
        a0 = math.radians(i * sweep - 90)
        a1 = math.radians((i + 1) * sweep - 90)
        x0, y0 = cx + r * math.cos(a0), cy + r * math.sin(a0)
        x1, y1 = cx + r * math.cos(a1), cy + r * math.sin(a1)
        large = 1 if sweep > 180 else 0
        wedges.append(
            f'<path d="M{cx},{cy} L{x0:.2f},{y0:.2f} '
            f'A{r},{r} 0 {large} 1 {x1:.2f},{y1:.2f} Z" '
            f'class="spinner-wedge spinner-wedge--{i % 2}"/>'
        )
        mid = math.radians((i + 0.5) * sweep - 90)
        ix, iy = cx + r * 0.62 * math.cos(mid), cy + r * 0.62 * math.sin(mid)
        ic = icons.resolve(seg.get("icon", "circle"))
        s = r * 0.34
        labels.append(
            f'<use href="#i-{ic}" x="{ix - s/2:.2f}" y="{iy - s/2:.2f}" '
            f'width="{s:.2f}" height="{s:.2f}" class="spinner-icon"/>'
        )
    hub = f'<circle cx="{cx}" cy="{cy}" r="4" class="spinner-hub"/>'
    pointer = f'<polygon points="50,2 45,12 55,12" class="spinner-pointer"/>'
    svg = (f'<svg class="spinner-wheel" viewBox="0 0 100 100">'
           f'{"".join(wedges)}{"".join(labels)}{hub}{pointer}</svg>')
    prompt = data.get("prompt")
    pr = f'<p class="spinner-prompt">{e(prompt)}</p>' if prompt else ""
    lines = data.get("answer_lines", 1)
    return wrap("spinner-choice",
                head(data, p, "star")
                + f'<div class="spinner-wrap">{svg}</div>'
                + pr + answer_lines(lines, d),
                framed=False)


# ============================================================ coding: 5-6
# A shared vocabulary and one grid-drawing helper serve every path/arrow
# block below, so a 5-year-old sees the same character-on-a-grid picture
# language on every page instead of a different diagram style per block.

# The walkers themselves live in logic.py, because the answer key, the
# content linter and these renderers must agree about where a path ends. When
# each kept its own copy they did not: the renderer happily drew a path that
# left the grid, and nothing downstream could tell.
_DIR_VECTOR = logic.DIR_VECTOR
_DIR_ICON = {"up": "arrow-up", "down": "arrow-down",
             "left": "arrow-left", "right": "arrow-right"}
_FACING_ICON = _DIR_ICON


def _grid_svg(size: int, *, cells: dict[tuple[int, int], str] | None = None,
              path_cells: set[tuple[int, int]] | None = None,
              facing: str | None = None,
              facing_at: tuple[int, int] | None = None) -> str:
    """A plain size x size grid with icon markers dropped into named cells.

    `cells` maps (x, y) -> icon name, drawn centered in that cell.
    `path_cells` are shaded lightly. Nothing in this pipeline shades a route
    the child is supposed to work out any more — shading the answer onto the
    page was the reason the two "do these end in the same place?" pages could
    be answered without reading the arrows at all.

    `facing` draws a small arrow beside the character, because `forward` is
    not a direction until you know which way it is pointing.
    """
    cell = 100 / size
    lines = [f'<rect x="0" y="0" width="100" height="100" '
             f'class="grid-border" fill="none"/>']
    for i in range(1, size):
        lines.append(f'<line x1="{i*cell:.2f}" y1="0" x2="{i*cell:.2f}" '
                     f'y2="100" class="grid-line"/>')
        lines.append(f'<line x1="0" y1="{i*cell:.2f}" x2="100" '
                     f'y2="{i*cell:.2f}" class="grid-line"/>')
    for (x, y) in (path_cells or ()):
        if 0 <= x < size and 0 <= y < size:
            lines.append(f'<rect x="{x*cell:.2f}" y="{y*cell:.2f}" '
                         f'width="{cell:.2f}" height="{cell:.2f}" '
                         f'class="grid-path"/>')
    for (x, y), name in (cells or {}).items():
        if not (0 <= x < size and 0 <= y < size):
            continue
        ic = icons.resolve(name)
        s = cell * 0.6
        cx, cy = x * cell + (cell - s) / 2, y * cell + (cell - s) / 2
        lines.append(f'<use href="#i-{ic}" x="{cx:.2f}" y="{cy:.2f}" '
                     f'width="{s:.2f}" height="{s:.2f}" class="grid-icon"/>')
    if facing and facing_at:
        fx, fy = facing_at
        if 0 <= fx < size and 0 <= fy < size:
            s = cell * 0.28
            cx = fx * cell + cell - s * 1.15
            cy = fy * cell + s * 0.15
            ic = icons.resolve(_FACING_ICON.get(facing, "arrow-up"))
            lines.append(f'<use href="#i-{ic}" x="{cx:.2f}" y="{cy:.2f}" '
                         f'width="{s:.2f}" height="{s:.2f}" '
                         f'class="grid-facing"/>')
    return (f'<svg class="grid-svg" viewBox="0 0 100 100" '
           f'preserveAspectRatio="xMidYMid meet">{"".join(lines)}</svg>')


def _arrow_row(steps: list[str], *, numbered: bool = False) -> str:
    """A horizontal row of direction-arrow icons, e.g. for a command list.

    There is deliberately no `bad_index` any more. Both blocks that used it
    ask the child to FIND the bad step, and both drew it in a different
    border — the answer, printed on the question.
    """
    cells = []
    for i, s in enumerate(steps):
        num = f'<span class="arrow-n">{i + 1}</span>' if numbered else ""
        cells.append(f'<span class="arrow-step">{num}'
                     f'{icons.use(_DIR_ICON.get(s, "arrow-up"))}</span>')
    return f'<div class="arrow-row">{"".join(cells)}</div>'


@block("sequence-cards")
def sequence_cards(data: dict, p: AgeProfile, d: Density) -> str:
    """Scrambled move cards the child numbers so the character reaches a goal.

    The first version of this block printed the steps in the order the model
    sent them, each card already numbered 1, 2, 3, 4, under the instruction
    "Put these cards in order." There was nothing to do and no way to tell
    whether an ordering was right, because no goal was drawn.

    Now the model sends the steps in the CORRECT order (which `logic.py`
    checks actually walks start to goal), the renderer scrambles them from
    the block's seed and prints an empty box on each card, and the grid shows
    where the character starts and where it has to finish.
    """
    steps = list(data.get("steps", []))
    size = int(data.get("size", 4))
    start = tuple(data.get("start", [0, 0]))
    goal = tuple(data.get("goal", [size - 1, size - 1]))
    char = data.get("character", "bot")

    svg = _grid_svg(size, cells={start: char, goal: "flag"})
    order = logic.scramble(len(steps), logic.seed_of(data))
    cards = "".join(
        f'<div class="seq-card"><span class="seq-card-box"></span>'
        f'{icons.use(_DIR_ICON.get(steps[i], "arrow-up"))}</div>'
        for i in order
    )
    caption = data.get("goal_text")
    cap = (f'<p class="seq-goal">{icons.use(char, "icon icon--sm")} '
           f'{e(caption)}</p>') if caption else ""
    return wrap("sequence-cards",
                head(data, p, "bot") + instruction(data) + cap
                + f'<div class="grid-with-row grid-with-row--compact">'
                f'<div class="grid-wrap grid-wrap--small">{svg}</div>'
                f'<div class="seq-cards">{cards}</div></div>')


@block("follow-the-arrows")
def follow_the_arrows(data: dict, p: AgeProfile, d: Density) -> str:
    size = int(data.get("size", 4))
    start = tuple(data.get("start", [0, 0]))
    steps = data.get("steps", [])
    char = data.get("character", "bot")
    svg = _grid_svg(size, cells={start: char}, path_cells={start})
    row = _arrow_row(steps, numbered=True)
    return wrap("follow-the-arrows",
                head(data, p, "arrow-right") + instruction(data)
                + f'<div class="grid-with-row"><div class="grid-wrap">{svg}</div>'
                + row + '</div>')
    # No extra answer lines: the child marks the square they land on, and
    # this block already measures 6.6-7.0in of a 7.5in page. Adding writing
    # lines under it pushed it past the ceiling, which does not print badly
    # -- it makes the budget reject every page the block appears on.


@block("debug-the-path")
def debug_the_path(data: dict, p: AgeProfile, d: Density) -> str:
    size = int(data.get("size", 4))
    start = tuple(data.get("start", [0, 0]))
    goal = tuple(data.get("goal", [size - 1, size - 1]))
    steps = data.get("steps", [])
    char = data.get("character", "bot")
    svg = _grid_svg(size, cells={start: char, goal: "flag"})
    # numbered, NOT marked: `bad_index` is the answer key, and it used to be
    # drawn on the page as a dashed border round the very step the child was
    # asked to find.
    row = _arrow_row(steps, numbered=True)
    return wrap("debug-the-path",
                head(data, p, "x") + instruction(data)
                + f'<div class="grid-with-row"><div class="grid-wrap">{svg}</div>'
                + row + '</div>', dashed=True)


@block("pattern-repeat")
def pattern_repeat(data: dict, p: AgeProfile, d: Density) -> str:
    unit = data.get("unit", [])
    repeats = int(data.get("repeats", 2))
    blanks = max(1, min(int(data.get("blanks", 2)), 3))
    group = "".join(icons.use(u, "icon icon--sm") for u in unit)
    groups = "".join(f'<span class="repeat-group">{group}</span>'
                     for _ in range(repeats))
    # The old version drew the pattern and then an answer line, which asked
    # nothing in particular. Empty slots in the pattern's own shape ask the
    # only question a repeating unit can ask: what goes here?
    gaps = "".join('<span class="pattern-gap"></span>' for _ in range(blanks))
    return wrap("pattern-repeat",
                head(data, p, "repeat") + instruction(data)
                + f'<div class="repeat-row">{groups}'
                f'<span class="repeat-group repeat-group--open">{gaps}</span>'
                f'</div>')


@block("same-or-different-path")
def same_or_different_path(data: dict, p: AgeProfile, d: Density) -> str:
    """Two routes from one start; does the child end up in the same cell?

    This block used to shade both routes onto the grid and drop a flag and a
    star on the two end cells. That is the answer. It also let the routes run
    off the grid, which is how a 4x4 page shipped showing a car, one shaded
    cell and two paths that mostly happened somewhere off the paper.

    The grid is now empty except for the start; `logic.validate_block` proves
    both routes stay on it.
    """
    a, b = data.get("path_a", []), data.get("path_b", [])
    char = data.get("character", "bot")
    size = int(data.get("size", 4))
    start = tuple(data.get("start", [0, 0]))
    svg = _grid_svg(size, cells={start: char}, path_cells={start})
    return wrap("same-or-different-path",
                head(data, p, char) + instruction(data)
                + f'<div class="grid-with-row grid-with-row--compact">'
                f'<div class="grid-wrap grid-wrap--small">{svg}</div>'
                + f'<div class="dual-row"><div class="dual-line">'
                f'<span class="dual-tag">A</span>{_arrow_row(a)}</div>'
                f'<div class="dual-line"><span class="dual-tag">B</span>'
                f'{_arrow_row(b)}</div></div></div>'
                + answer_lines(1, d))


@block("maze-arrows")
def maze_arrows(data: dict, p: AgeProfile, d: Density) -> str:
    size = max(4, min(int(data.get("size", 5)), 6))
    seed = int(data.get("seed", 0)) or (hash(data.get("heading", "")) & 0xFFFF)
    walls, _ = _generate_maze(size, seed)
    cell = 100 / size
    lines = []
    for r in range(size):
        for c in range(size):
            x, y = c * cell, r * cell
            w = walls[r][c]
            if not w & 1:
                lines.append(f'<line x1="{x:.2f}" y1="{y:.2f}" x2="{x+cell:.2f}" y2="{y:.2f}"/>')
            if not w & 2:
                lines.append(f'<line x1="{x+cell:.2f}" y1="{y:.2f}" x2="{x+cell:.2f}" y2="{y+cell:.2f}"/>')
            if not w & 4:
                lines.append(f'<line x1="{x:.2f}" y1="{y+cell:.2f}" x2="{x+cell:.2f}" y2="{y+cell:.2f}"/>')
            if not w & 8:
                lines.append(f'<line x1="{x:.2f}" y1="{y:.2f}" x2="{x:.2f}" y2="{y+cell:.2f}"/>')
    char = icons.resolve(data.get("character", "bot"))
    s = cell * 0.6
    marks = (f'<use href="#i-{char}" x="{cell*0.2:.2f}" y="{cell*0.2:.2f}" '
            f'width="{s:.2f}" height="{s:.2f}"/>'
            f'<use href="#i-flag" x="{100-cell+cell*0.2:.2f}" '
            f'y="{100-cell+cell*0.2:.2f}" width="{s:.2f}" height="{s:.2f}"/>')
    svg = (f'<svg class="maze-grid" viewBox="0 0 100 100">'
          f'<rect x="0" y="0" width="100" height="100" class="maze-border" fill="none"/>'
          f'{"".join(lines)}{marks}</svg>')
    return wrap("maze-arrows",
                head(data, p, "bot") + instruction(data)
                + f'<div class="maze-wrap">{svg}</div>', framed=False)


@block("sort-by-rule")
def sort_by_rule(data: dict, p: AgeProfile, d: Density) -> str:
    rule = data.get("rule")
    items = data.get("items", [])
    yes_label = data.get("bin_yes", "Yes")
    no_label = data.get("bin_no", "No")
    tray = _numbered_tray(items)
    return wrap("sort-by-rule",
                head(data, p, "check") + instruction(data)
                + f'<p class="rule-text">{e(rule)}</p>'
                + tray
                + f'<div class="sort-bins"><div class="sort-bin">'
                f'<span class="sort-bin-label">{e(yes_label)}</span></div>'
                f'<div class="sort-bin"><span class="sort-bin-label">'
                f'{e(no_label)}</span></div></div>')


@block("count-the-steps")
def count_the_steps(data: dict, p: AgeProfile, d: Density) -> str:
    steps = data.get("steps", [])
    row = _arrow_row(steps)
    char = icons.use(data.get("character", "bot"), "icon icon--sm")
    # "How many steps?" over a row of five arrows is a question a child
    # answers by looking, not by reading. A tally per direction plus a total
    # asks four small questions that need the arrows read one at a time.
    tallies = "".join(
        f'<div class="tally"><span class="tally-icon">'
        f'{icons.use(_DIR_ICON[dname])}</span><span class="tally-box"></span>'
        f'</div>' for dname in logic.DIRECTIONS)
    return wrap("count-the-steps",
                head(data, p, "arrow-right") + instruction(data)
                + f'<p class="seq-goal">{char}</p>' + row
                + f'<div class="tally-row">{tallies}'
                f'<div class="tally tally--total">'
                f'<span class="tally-label">All</span>'
                f'<span class="tally-box"></span></div></div>')


@block("what-comes-next")
def what_comes_next(data: dict, p: AgeProfile, d: Density) -> str:
    pattern = data.get("pattern", [])
    blanks = data.get("blanks", 1)
    shown = pattern[:-blanks] if blanks < len(pattern) else pattern
    icons_row = "".join(icons.use(x, "icon icon--sm") for x in shown)
    gaps = "".join('<span class="pattern-gap">?</span>' for _ in range(blanks))
    return wrap("what-comes-next",
                head(data, p, "sparkles") + instruction(data)
                + f'<div class="repeat-row">{icons_row}{gaps}</div>')


@block("match-action-result")
def match_action_result(data: dict, p: AgeProfile, d: Density) -> str:
    pairs = data.get("pairs", [])

    def _left_item(pr: dict) -> str:
        label = pr.get("action_label")
        label_html = f'<span class="maction-label">{e(label)}</span>' if label else ""
        return (f'<div class="maction-item"><span class="maction-dot"></span>'
                f'{icons.use(pr.get("action_icon", "star"), "icon icon--sm")}'
                f'{label_html}</div>')

    left = "".join(_left_item(pr) for pr in pairs)
    right = "".join(
        f'<div class="maction-item maction-item--right">'
        f'<span class="maction-dot"></span>'
        f'{icons.use(pr.get("result_icon","heart"), "icon icon--sm")}</div>'
        for pr in pairs)
    return wrap("match-action-result",
                head(data, p, "check") + instruction(data)
                + f'<div class="maction-columns"><div class="maction-col">{left}</div>'
                f'<div class="maction-col">{right}</div></div>')


@block("odd-one-out")
def odd_one_out(data: dict, p: AgeProfile, d: Density) -> str:
    rows = data.get("rows", [])
    parts = []
    for ri, r in enumerate(rows):
        items = "".join(
            f'<span class="odd-item">{icons.use(it, "icon icon--sm")}</span>'
            for it in r.get("items", []))
        parts.append(f'<div class="odd-row">'
                     f'<span class="odd-tag">{chr(ord("A") + ri)}</span>'
                     f'{items}</div>')
    return wrap("odd-one-out",
                head(data, p, "x") + instruction(data)
                + f'<div class="odd-rows">{"".join(parts)}</div>')


@block("build-the-order")
def build_the_order(data: dict, p: AgeProfile, d: Density) -> str:
    steps = data.get("steps", [])
    cards = "".join(
        f'<div class="order-card">{icons.use(s.get("icon","star"), "icon icon--sm")}'
        f'<span class="order-text">{e(s.get("text"))}</span>'
        f'<span class="order-blank"></span></div>'
        for s in steps
    )
    return wrap("build-the-order",
                head(data, p, "check-check") + instruction(data)
                + f'<div class="order-cards">{cards}</div>')


@block("loop-count")
def loop_count(data: dict, p: AgeProfile, d: Density) -> str:
    icon = data.get("icon", "star")
    times = data.get("times", 3)
    label = data.get("action_label")
    badge = (f'<div class="loop-badge">{icons.use(icon, "icon icon--sm")}'
            f'<span class="loop-times">&times;{times}</span></div>')
    cap = f'<p class="seq-goal">{e(label)}</p>' if label else ""
    return wrap("loop-count",
                head(data, p, "repeat") + instruction(data) + cap + badge
                + answer_lines(data.get("answer_lines", 1), d), framed=False)


@block("path-choice")
def path_choice(data: dict, p: AgeProfile, d: Density) -> str:
    size = int(data.get("size", 4))
    start = tuple(data.get("start", [0, 0]))
    goal = tuple(data.get("goal", [size - 1, size - 1]))
    char = data.get("character", "bot")
    svg = _grid_svg(size, cells={start: char, goal: "flag"})
    row_a = _arrow_row(data.get("path_a", []))
    row_b = _arrow_row(data.get("path_b", []))
    return wrap("path-choice",
                head(data, p, "flag") + instruction(data)
                + f'<div class="grid-with-row grid-with-row--compact">'
                f'<div class="grid-wrap grid-wrap--small">{svg}</div>'
                f'<div class="dual-row">'
                f'<div class="dual-line"><span class="dual-tag">A</span>{row_a}</div>'
                f'<div class="dual-line"><span class="dual-tag">B</span>{row_b}</div>'
                f'</div></div>')


@block("celebrate-done")
def celebrate_done(data: dict, p: AgeProfile, d: Density) -> str:
    icon = icons.use(data.get("icon", "award"), "icon icon--lg")
    return wrap("celebrate-done",
                f'<div class="celebrate">{icon}'
                f'<p class="celebrate-msg">{e(data.get("message"))}</p></div>',
                framed=False)


# ============================================================ coding: 7-8
_COMMAND_LABEL = {"forward": "Forward", "turn-left": "Turn Left",
                  "turn-right": "Turn Right"}
_COMMAND_ICON = {"forward": "arrow-up", "turn-left": "rotate-ccw",
                 "turn-right": "rotate-cw"}


def _command_row(commands: list[str], *, numbered: bool = False) -> str:
    cells = []
    for i, c in enumerate(commands):
        num = f'<span class="cmd-n">{i + 1}</span>' if numbered else ""
        cells.append(
            f'<div class="cmd-step">{num}'
            f'{icons.use(_COMMAND_ICON.get(c, "arrow-up"), "icon icon--sm")}'
            f'<span class="cmd-label">{e(_COMMAND_LABEL.get(c, c))}</span></div>'
        )
    return f'<div class="cmd-row">{"".join(cells)}</div>'


_OP_WORDS = {"add": "Add", "subtract": "Subtract", "multiply": "Multiply by"}


def _op_words(step: dict) -> str:
    return f"{_OP_WORDS.get(step.get('op', 'add'), 'Add')} {step.get('value', 0)}"


def _numbered_tray(items: list[dict], *, tick: bool = False) -> str:
    """A tray of icons, each with its own number and a box to mark.

    The old tray was a bare row of icons under a rule. A child asked to sort
    ten pictures into two bins had nowhere to write which was which, and when
    every icon name in a batch happened to be one the library did not have,
    the whole tray printed as identical circles.
    """
    cells = []
    for i, it in enumerate(items, 1):
        cells.append(
            f'<div class="tray-item"><span class="tray-n">{i}</span>'
            f'{icons.use(it.get("icon", "star"), "icon icon--sm")}'
            f'<span class="tray-box"></span></div>')
    cls = "sort-tray sort-tray--tick" if tick else "sort-tray"
    return f'<div class="{cls}">{"".join(cells)}</div>'


@block("command-sequence")
def command_sequence(data: dict, p: AgeProfile, d: Density) -> str:
    size = int(data.get("size", 5))
    start = tuple(data.get("start", [0, size - 1]))
    commands = data.get("commands", [])
    char = data.get("character", "bot")
    facing = data.get("facing", "up")
    svg = _grid_svg(size, cells={start: char}, facing=facing, facing_at=start)
    row = _command_row(commands, numbered=True)
    return wrap("command-sequence",
                head(data, p, "code") + instruction(data)
                + f'<div class="grid-with-row"><div class="grid-wrap">{svg}</div>'
                + row + '</div>')
    # No extra answer lines: the child marks the square they land on, and
    # this block already measures 6.6-7.0in of a 7.5in page. Adding writing
    # lines under it pushed it past the ceiling, which does not print badly
    # -- it makes the budget reject every page the block appears on.


@block("loop-block")
def loop_block(data: dict, p: AgeProfile, d: Density) -> str:
    times = data.get("times", 3)
    commands = data.get("commands", [])
    inner = _command_row(commands)
    return wrap("loop-block",
                head(data, p, "repeat") + instruction(data)
                + f'<div class="loop-frame"><span class="loop-frame-label">'
                f'Repeat {times} times</span>{inner}</div>'
                + answer_lines(data.get("answer_lines", 1), d), dashed=True)


@block("bug-hunt")
def bug_hunt(data: dict, p: AgeProfile, d: Density) -> str:
    size = int(data.get("size", 5))
    start = tuple(data.get("start", [0, 0]))
    goal = tuple(data.get("goal_cell", [size - 1, size - 1]))
    facing = data.get("facing", "up")
    char = data.get("character", "bot")
    commands = data.get("commands", [])
    # A bug hunt with no grid is unanswerable: nothing on the page says where
    # the robot was meant to end up. And the buggy command is numbered, not
    # outlined -- `bad_index` and `answer_note` are answer key, not content.
    svg = _grid_svg(size, cells={start: char, goal: "flag"},
                    facing=facing, facing_at=start)
    row = _command_row(commands, numbered=True)
    return wrap("bug-hunt",
                head(data, p, "x") + instruction(data)
                + f'<div class="grid-with-row grid-with-row--compact">'
                f'<div class="grid-wrap grid-wrap--small">{svg}</div>'
                + row + '</div>'
                + answer_lines(1, d), dashed=True)


@block("if-then-rule")
def if_then_rule(data: dict, p: AgeProfile, d: Density) -> str:
    cond, then = data.get("condition"), data.get("then_action")
    items = data.get("items", [])
    rule = f'<p class="rule-text">IF {e(cond)}, THEN {e(then)}.</p>'
    return wrap("if-then-rule",
                head(data, p, "check") + instruction(data)
                + rule + _numbered_tray(items, tick=True))


@block("flowchart-fill")
def flowchart_fill(data: dict, p: AgeProfile, d: Density) -> str:
    steps = data.get("steps", [])
    blank_i = data.get("blank_index", 0)
    nodes = []
    for i, s in enumerate(steps):
        if i == blank_i:
            nodes.append('<div class="flow-node flow-node--blank">?</div>')
        else:
            nodes.append(f'<div class="flow-node">{e(s)}</div>')
        if i < len(steps) - 1:
            nodes.append(icons.use("arrow-right", "icon icon--sm flow-arrow"))
    # `answer_hint` printed the answer under the question. It is now a
    # multiple choice: three or four options, one of them right, none marked.
    opts = data.get("options", [])
    bank = "".join(f'<span class="wordbank-item">{e(o)}</span>' for o in opts)
    return wrap("flowchart-fill",
                head(data, p, "arrow-right") + instruction(data)
                + f'<div class="flow-row">{"".join(nodes)}</div>'
                + (f'<div class="wordbank">{bank}</div>' if bank else "")
                + answer_lines(1, d))


@block("predict-output")
def predict_output(data: dict, p: AgeProfile, d: Density) -> str:
    size = int(data.get("size", 5))
    start = tuple(data.get("start", [0, 0]))
    commands = data.get("commands", [])
    char = data.get("character", "bot")
    facing = data.get("facing", "up")
    svg = _grid_svg(size, cells={start: char}, facing=facing, facing_at=start)
    row = _command_row(commands, numbered=True)
    return wrap("predict-output",
                head(data, p, "code") + instruction(data)
                + f'<div class="grid-with-row"><div class="grid-wrap">{svg}</div>'
                + row + '</div>' + answer_lines(1, d))


@block("algorithm-order")
def algorithm_order(data: dict, p: AgeProfile, d: Density) -> str:
    goal = data.get("goal")
    steps = data.get("steps", [])
    cards = "".join(
        f'<div class="order-card"><span class="order-text">{e(s)}</span>'
        f'<span class="order-blank"></span></div>' for s in steps
    )
    cap = f'<p class="seq-goal">{e(goal)}</p>' if goal else ""
    return wrap("algorithm-order",
                head(data, p, "check-check") + instruction(data) + cap
                + f'<div class="order-cards">{cards}</div>')


@block("variable-box")
def variable_box(data: dict, p: AgeProfile, d: Density) -> str:
    label = data.get("label", "x")
    start_val = data.get("start_value", 0)
    steps = data.get("steps", [])
    # Steps are structured now ({op, value}), so the answer key can be
    # computed and a step that drives the value below zero is rejected.
    rows = "".join(
        f'<div class="var-row"><span class="var-step-text">'
        f'{e(_op_words(s))}</span>'
        f'<span class="var-box">{e(label)} = <span class="var-blank"></span></span></div>'
        for s in steps
    )
    return wrap("variable-box",
                head(data, p, "square") + instruction(data)
                + f'<p class="rule-text">Start: {e(label)} = {start_val}</p>'
                + f'<div class="var-rows">{rows}</div>')


@block("compare-paths")
def compare_paths(data: dict, p: AgeProfile, d: Density) -> str:
    goal = data.get("goal")
    a, b = data.get("path_a", []), data.get("path_b", [])
    cap = f'<p class="seq-goal">{e(goal)}</p>' if goal else ""
    return wrap("compare-paths",
                head(data, p, "arrow-left") + instruction(data) + cap
                + f'<div class="dual-row"><div>A: {_command_row(a)}</div>'
                f'<div>B: {_command_row(b)}</div></div>'
                + answer_lines(1, d))


@block("nested-loop")
def nested_loop(data: dict, p: AgeProfile, d: Density) -> str:
    outer, inner = data.get("outer_times", 2), data.get("inner_times", 2)
    cmd = data.get("command", "forward")
    inner_html = _command_row([cmd])
    return wrap("nested-loop",
                head(data, p, "repeat") + instruction(data)
                + f'<div class="loop-frame"><span class="loop-frame-label">'
                f'Repeat {outer} times</span>'
                f'<div class="loop-frame loop-frame--nested">'
                f'<span class="loop-frame-label">Repeat {inner} times</span>'
                f'{inner_html}</div></div>'
                + answer_lines(1, d), dashed=True)


@block("debug-the-loop")
def debug_the_loop(data: dict, p: AgeProfile, d: Density) -> str:
    times = data.get("times", 3)
    commands = data.get("commands", [])
    inner = _command_row(commands)
    # `bug` used to be printed under the loop. It was the answer to "why is
    # this loop wrong?" — it now lives in `answer_note` and only reaches the
    # answer key.
    return wrap("debug-the-loop",
                head(data, p, "x") + instruction(data)
                + f'<div class="loop-frame loop-frame--bad">'
                f'<span class="loop-frame-label">Repeat {times} times</span>'
                f'{inner}</div>'
                + answer_lines(data.get("answer_lines", 2), d), dashed=True)


@block("condition-sort")
def condition_sort(data: dict, p: AgeProfile, d: Density) -> str:
    cond = data.get("condition")
    items = data.get("items", [])
    yes_label = data.get("path_yes", "Yes")
    no_label = data.get("path_no", "No")
    tray = _numbered_tray(items)
    return wrap("condition-sort",
                head(data, p, "check") + instruction(data)
                + f'<p class="rule-text">IF {e(cond)}...</p>'
                + tray
                + f'<div class="sort-bins"><div class="sort-bin">'
                f'<span class="sort-bin-label">{e(yes_label)}</span></div>'
                f'<div class="sort-bin"><span class="sort-bin-label">'
                f'{e(no_label)}</span></div></div>')


@block("write-the-code")
def write_the_code(data: dict, p: AgeProfile, d: Density) -> str:
    size = int(data.get("size", 5))
    start = tuple(data.get("start", [0, 0]))
    char = data.get("character", "bot")
    goal = data.get("goal")
    # The goal was a sentence and the grid was empty, so "write commands to
    # reach the flag" pointed at a flag that was never drawn.
    goal_cell = tuple(data.get("goal_cell", [size - 1, size - 1]))
    svg = _grid_svg(size, cells={start: char, goal_cell: "flag"},
                    facing=data.get("facing", "up"), facing_at=start)
    bank = data.get("word_bank", [])
    bank_html = "".join(
        f'<span class="wordbank-item">{icons.use(_COMMAND_ICON.get(c,"arrow-up"),"icon icon--sm")}'
        f'{e(_COMMAND_LABEL.get(c, c))}</span>' for c in bank
    )
    cap = f'<p class="seq-goal">{e(goal)}</p>' if goal else ""
    blanks = "".join('<span class="write-blank"></span>' for _ in range(3))
    return wrap("write-the-code",
                head(data, p, "pencil") + instruction(data) + cap
                + f'<div class="grid-with-row grid-with-row--compact">'
                f'<div class="grid-wrap grid-wrap--small">{svg}</div>'
                f'<div class="wordbank">{bank_html}</div>'
                f'<div class="write-blanks">{blanks}</div></div>')


@block("trace-the-flowchart")
def trace_the_flowchart(data: dict, p: AgeProfile, d: Density) -> str:
    steps = data.get("steps", [])
    decision = data.get("decision")
    yes_p, no_p = data.get("yes_path"), data.get("no_path")
    nodes = []
    for i, s in enumerate(steps):
        nodes.append(f'<div class="flow-node">{e(s)}</div>')
        if i < len(steps) - 1:
            nodes.append(icons.use("arrow-right", "icon icon--sm flow-arrow"))
    branch = ""
    if decision:
        branch = (
            f'<div class="flow-branch"><div class="flow-diamond">{e(decision)}</div>'
            f'<div class="flow-branch-paths">'
            # Not "&rarr;": Comic Neue has no U+2192, so Chromium silently
            # substituted DejaVu Sans for that one glyph and embedded a
            # second font in the interior. The sprite arrow is always
            # available and matches the arrows every other block draws.
            f'<span>Yes {icons.use("arrow-right", "icon icon--sm")} {e(yes_p)}</span>'
            f'<span>No {icons.use("arrow-right", "icon icon--sm")} {e(no_p)}</span>'
            f'</div></div>'
        )
    return wrap("trace-the-flowchart",
                head(data, p, "arrow-right") + instruction(data)
                + f'<div class="flow-row">{"".join(nodes)}</div>' + branch
                + answer_lines(1, d))


@block("code-review")
def code_review(data: dict, p: AgeProfile, d: Density) -> str:
    commands = data.get("commands", [])
    row = _command_row(commands, numbered=True)
    # `explanation` was printed on the page next to "does this work?".
    return wrap("code-review",
                head(data, p, "check-check") + instruction(data) + row
                + '<div class="yesno"><span class="yesno-box">Yes</span>'
                '<span class="yesno-box">No</span></div>'
                + answer_lines(1, d), dashed=True)


# ---------------------------------------------------------------- dispatch
def render_block(data: dict, profile: AgeProfile, density: Density) -> str:
    name = data.get("block")
    try:
        renderer = REGISTRY[name]
    except KeyError:
        raise ValueError(f"unknown block {name!r}; known: {sorted(REGISTRY)}") from None
    if name not in profile.blocks:
        raise ValueError(f"block {name!r} is not whitelisted for band {profile.band}")
    return renderer(data, profile, density)


_BLOCK_HEAD_ICON: dict[str, str] = {
    "explain": "lightbulb", "example": "sparkles", "count-objects": "sparkles",
    "problem-grid": "pencil", "match-columns": "check",
    "sequence-fill": "sparkles", "trace": "pencil", "sort-boxes": "circle",
    "read-passage": "book-open", "draw-frame": "pencil",
    "tip-callout": "lightbulb", "maze-path": "rocket",
    "spot-the-difference": "sparkles", "code-breaker": "key",
    "build-a-story": "pencil", "spinner-choice": "star",
    "sequence-cards": "bot", "follow-the-arrows": "arrow-right",
    "debug-the-path": "x", "pattern-repeat": "repeat",
    "maze-arrows": "bot", "sort-by-rule": "check",
    "count-the-steps": "arrow-right", "what-comes-next": "sparkles",
    "match-action-result": "check", "odd-one-out": "x",
    "build-the-order": "check-check", "loop-count": "repeat",
    "path-choice": "flag", "command-sequence": "code",
    "loop-block": "repeat", "bug-hunt": "x", "if-then-rule": "check",
    "flowchart-fill": "arrow-right", "predict-output": "code",
    "algorithm-order": "check-check", "variable-box": "square",
    "compare-paths": "arrow-left", "nested-loop": "repeat",
    "debug-the-loop": "x", "condition-sort": "check",
    "write-the-code": "pencil", "trace-the-flowchart": "arrow-right",
    "code-review": "check-check",
}


def icons_used(page: dict) -> set[str]:
    """Every icon symbol the sprite must carry for this page.

    This used to walk a hand-written list of field names — `icon`, `alt_icon`,
    `character`, `groups[].icon` and so on. Every block added since then put
    its icons in a field the walk did not know about, and the symptom was not
    an error: the `<use>` simply resolved to nothing and the page printed
    blank boxes where the pictures should have been.

    The sprite for the entire 57-icon library is about 20KB once, against a
    book with thousands of `<use>` references, so the whole library is now
    emitted and the class of bug is gone rather than patched.
    """
    return set(icons.names())


# The reasoning and puzzle blocks register themselves into REGISTRY on
# import. Kept in their own module because they are a different kind of
# thing: their content is generated and proved here, not written by a model.
from . import puzzles  # noqa: E402,F401  (import for side effects)
