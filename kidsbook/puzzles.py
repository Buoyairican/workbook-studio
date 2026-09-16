"""Renderers for the reasoning and puzzle blocks.

These are the blocks that are not about the book's subject at all — they are
about whether the child can think. A grammar workbook and a coding workbook
can both use `matrix-reasoning`, `analogy-pairs` or `mini-sudoku`, which is
why they live in their own module and are offered to every niche.

Half of them are *generated*: the model sends a seed and two icon names, and
the puzzle itself is built by `logic.py`. That is deliberate. A model asked to
invent a sudoku will produce a grid with no solution or four of them; a model
asked to invent a magic square will produce one that does not add up. Code
that generates and then *proves* the puzzle cannot do either.
"""
from __future__ import annotations

from . import icons, logic
from .blocks import (answer_lines, block, e, head, instruction, wrap)
from .density import Density
from .profiles import AgeProfile


# ------------------------------------------------------------------ helpers
def _icon(name: str, cls: str = "icon icon--sm") -> str:
    return icons.use(name, cls)


def _blank(cls: str = "puz-blank") -> str:
    return f'<span class="{cls}"></span>'


def _option_row(options: list[str], *, icons_mode: bool = False) -> str:
    cells = []
    for i, opt in enumerate(options):
        body = _icon(opt) if icons_mode else e(opt)
        cells.append(f'<div class="opt-card"><span class="opt-letter">'
                     f'{chr(ord("A") + i)}</span>{body}</div>')
    return f'<div class="opt-row">{"".join(cells)}</div>'


def _num_grid(rows: list[list[str]], *, cls: str = "") -> str:
    """A bordered table of short strings; empty string prints a blank cell."""
    out = []
    for row in rows:
        cells = "".join(
            f'<div class="ngrid-cell{" ngrid-cell--blank" if v == "" else ""}">'
            f'{e(v)}</div>' for v in row)
        out.append(f'<div class="ngrid-row">{cells}</div>')
    return f'<div class="ngrid {cls}">{"".join(out)}</div>'


# ========================================================= reasoning / IQ
@block("matrix-reasoning")
def matrix_reasoning(data: dict, p: AgeProfile, d: Density) -> str:
    syms = data.get("symbols", ["star", "heart", "circle"])
    m = logic.matrix_puzzle(len(syms), logic.seed_of(data))
    n = m["size"]
    syms = (syms + ["circle"] * n)[:n]

    rows = []
    for r in range(n):
        cells = []
        for c in range(n):
            if (r, c) == m["blank"]:
                cells.append('<div class="mx-cell mx-cell--blank">?</div>')
            else:
                cells.append(f'<div class="mx-cell">{_icon(syms[m["grid"][r][c]])}</div>')
        rows.append(f'<div class="mx-row">{"".join(cells)}</div>')

    options = _option_row([syms[i] for i in m["options"]], icons_mode=True)
    return wrap("matrix-reasoning",
                head(data, p, "sparkles") + instruction(data)
                + f'<div class="mx-grid">{"".join(rows)}</div>' + options)


@block("analogy-pairs")
def analogy_pairs(data: dict, p: AgeProfile, d: Density) -> str:
    rows = []
    for q in data.get("questions", []):
        opts = "".join(f'<span class="an-opt">{e(o)}</span>'
                       for o in q.get("options", []))
        rows.append(
            f'<div class="an-row"><div class="an-q">'
            f'<b>{e(q.get("a"))}</b> is to <b>{e(q.get("b"))}</b> '
            f'as <b>{e(q.get("c"))}</b> is to {_blank("an-gap")}</div>'
            f'<div class="an-opts">{opts}</div></div>')
    return wrap("analogy-pairs",
                head(data, p, "lightbulb") + instruction(data)
                + f'<div class="an-rows">{"".join(rows)}</div>')


@block("true-or-false")
def true_or_false(data: dict, p: AgeProfile, d: Density) -> str:
    rows = []
    for s in data.get("statements", []):
        rows.append(
            f'<div class="tf-row"><span class="tf-text">{e(s.get("text"))}</span>'
            f'<span class="tf-marks"><span class="tf-mark">T</span>'
            f'<span class="tf-mark">F</span></span></div>')
    return wrap("true-or-false",
                head(data, p, "check") + instruction(data)
                + f'<div class="tf-rows">{"".join(rows)}</div>')


@block("venn-sort")
def venn_sort(data: dict, p: AgeProfile, d: Density) -> str:
    left = e(data.get("left_label", "Group A"))
    right = e(data.get("right_label", "Group B"))
    svg = (
        '<svg class="venn-svg" viewBox="0 0 320 180" '
        'preserveAspectRatio="xMidYMid meet">'
        '<circle cx="118" cy="95" r="76" class="venn-ring"/>'
        '<circle cx="202" cy="95" r="76" class="venn-ring"/>'
        f'<text x="62" y="26" class="venn-label">{left}</text>'
        f'<text x="258" y="26" class="venn-label" text-anchor="end">{right}</text>'
        '</svg>')
    tray = "".join(f'<span class="venn-item">{e(it.get("text"))}</span>'
                   for it in data.get("items", []))
    return wrap("venn-sort",
                head(data, p, "circle") + instruction(data)
                + f'<div class="venn-wrap">{svg}</div>'
                + f'<div class="venn-tray">{tray}</div>')


@block("logic-grid")
def logic_grid(data: dict, p: AgeProfile, d: Density) -> str:
    names = data.get("names", [])
    things = data.get("things", [])
    n = min(len(names), len(things)) or 3
    g = logic.logic_grid(logic.seed_of(data), n)

    header = "".join(f'<div class="lg-head">{e(t)}</div>' for t in things[:n])
    rows = [f'<div class="lg-row"><div class="lg-head lg-head--corner">'
            f'{e(data.get("category_names", "Who"))}</div>{header}</div>']
    for i in range(n):
        cells = "".join('<div class="lg-cell"></div>' for _ in range(n))
        rows.append(f'<div class="lg-row"><div class="lg-head lg-head--row">'
                    f'{e(names[i])}</div>{cells}</div>')

    clues = "".join(
        f'<li>{e(names[i])} did not pick the {e(things[j])}.</li>'
        for i, j in g["clues"] if i < len(names) and j < len(things))
    return wrap("logic-grid",
                head(data, p, "key") + instruction(data)
                + f'<ol class="lg-clues">{clues}</ol>'
                + f'<div class="lg-grid">{"".join(rows)}</div>')


@block("logic-story")
def logic_story(data: dict, p: AgeProfile, d: Density) -> str:
    qs = "".join(
        f'<li class="ls-q">{e(q)}{answer_lines(data.get("answer_lines", 1), d)}</li>'
        for q in data.get("questions", []))
    return wrap("logic-story",
                head(data, p, "book-open")
                + f'<p class="passage">{e(data.get("passage"))}</p>'
                + f'<ol class="ls-questions">{qs}</ol>')


# =========================================================== number puzzles
@block("number-pyramid")
def number_pyramid(data: dict, p: AgeProfile, d: Density) -> str:
    rows = logic.number_pyramid(data.get("base", [1, 2, 3]))
    html = []
    for i, row in enumerate(reversed(rows)):
        bottom = i == len(rows) - 1
        cells = "".join(
            f'<div class="pyr-cell{"" if bottom else " pyr-cell--blank"}">'
            f'{row[j] if bottom else ""}</div>' for j in range(len(row)))
        html.append(f'<div class="pyr-row">{cells}</div>')
    return wrap("number-pyramid",
                head(data, p, "triangle") + instruction(data)
                + f'<div class="pyr">{"".join(html)}</div>')


@block("magic-square")
def magic_square(data: dict, p: AgeProfile, d: Density) -> str:
    m = logic.magic_square(logic.seed_of(data))
    blanks = set(m["blanks"])
    rows = [["" if (r, c) in blanks else str(m["grid"][r][c])
             for c in range(3)] for r in range(3)]
    return wrap("magic-square",
                head(data, p, "square") + instruction(data)
                + f'<p class="rule-text">Every row and every column adds up '
                f'to {m["total"]}.</p>'
                + _num_grid(rows, cls="ngrid--square"))


@block("mini-sudoku")
def mini_sudoku(data: dict, p: AgeProfile, d: Density) -> str:
    puz = logic.mini_sudoku(logic.seed_of(data),
                            int(data.get("clues", 8)))["puzzle"]
    syms = data.get("symbols")
    out = []
    for r, row in enumerate(puz):
        cells = []
        for c, v in enumerate(row):
            edge = ("sud-cell--right" if c == 1 else "") + \
                   (" sud-cell--bottom" if r == 1 else "")
            if v == 0:
                cells.append(f'<div class="sud-cell {edge}"></div>')
            elif syms:
                cells.append(f'<div class="sud-cell {edge}">'
                             f'{_icon(syms[v - 1])}</div>')
            else:
                cells.append(f'<div class="sud-cell {edge}">{v}</div>')
        out.append(f'<div class="sud-row">{"".join(cells)}</div>')
    legend = ""
    if syms:
        legend = ('<div class="sud-legend">'
                  + "".join(_icon(s) for s in syms) + "</div>")
    return wrap("mini-sudoku",
                head(data, p, "hexagon") + instruction(data)
                + f'<div class="sud-grid">{"".join(out)}</div>' + legend)


@block("symbol-equation")
def symbol_equation(data: dict, p: AgeProfile, d: Density) -> str:
    s = logic.symbol_equations(logic.seed_of(data))
    ia, ib = data.get("icon_a", "star"), data.get("icon_b", "heart")
    pick = {"a": ia, "b": ib}

    lines = []
    for ln in s["lines"]:
        left = f'<span class="eq-plus">+</span>'.join(
            f'<span class="eq-term">{_icon(pick[t])}</span>' for t in ln["left"])
        right = (f'<span class="eq-num">{ln["right"]}</span>'
                 if ln["right"] is not None else _blank("eq-blank"))
        lines.append(f'<div class="eq-line">{left}'
                     f'<span class="eq-eq">=</span>{right}</div>')
    return wrap("symbol-equation",
                head(data, p, "key") + instruction(data)
                + f'<div class="eq-lines">{"".join(lines)}</div>')


@block("balance-scale")
def balance_scale(data: dict, p: AgeProfile, d: Density) -> str:
    s = logic.scale_ratio(logic.seed_of(data))
    big, small = data.get("icon_big", "apple"), data.get("icon_small", "cherry")
    pan_l = f'<div class="pan">{_icon(big)}</div>'
    pan_r = f'<div class="pan">{"".join(_icon(small) for _ in range(s["k"]))}</div>'
    scale = (f'<div class="scale"><div class="scale-arm">{pan_l}'
             f'<span class="scale-eq">=</span>{pan_r}</div>'
             f'<div class="scale-post"></div></div>')
    qs = "".join(
        f'<div class="scale-q">'
        f'{"".join(_icon(big) for _ in range(q))}'
        f'<span class="scale-eq">=</span>{_blank("eq-blank")}'
        f'<span class="scale-unit">{_icon(small)}</span></div>'
        for q in s["questions"])
    return wrap("balance-scale",
                head(data, p, "ruler") + instruction(data) + scale
                + f'<div class="scale-qs">{qs}</div>')


@block("function-machine")
def function_machine(data: dict, p: AgeProfile, d: Density) -> str:
    inputs = data.get("inputs", [1, 2, 3])
    outputs = logic.function_machine(data.get("op", "add"),
                                     int(data.get("value", 1)), inputs)
    n_blank = max(1, min(int(data.get("blanks", 1)), len(inputs)))
    hide_rule = bool(data.get("hide_rule"))

    rule_word = {"add": "Add", "subtract": "Subtract",
                 "multiply": "Multiply by"}.get(data.get("op", "add"), "Add")
    rule = ("<span class=\"fm-rule-hidden\">?</span>" if hide_rule
            else f'{rule_word} {e(data.get("value"))}')

    rows = []
    for i, (a, b) in enumerate(zip(inputs, outputs)):
        blank = i >= len(inputs) - n_blank
        rows.append(
            f'<div class="fm-row"><span class="fm-in">{a}</span>'
            f'<span class="fm-arrow">{_icon("arrow-right", "icon icon--sm")}</span>'
            + (_blank("fm-out-blank") if blank
               else f'<span class="fm-out">{b}</span>')
            + '</div>')
    return wrap("function-machine",
                head(data, p, "repeat") + instruction(data)
                + f'<div class="fm-machine"><span class="fm-label">Rule</span>'
                f'<span class="fm-rule">{rule}</span></div>'
                + f'<div class="fm-rows">{"".join(rows)}</div>')


@block("count-and-compare")
def count_and_compare(data: dict, p: AgeProfile, d: Density) -> str:
    rows = []
    for g in data.get("groups", []):
        tray = "".join(_icon(g.get("icon", "star"), "icon")
                       for _ in range(int(g.get("count", 1))))
        rows.append(f'<div class="cc-row"><div class="cc-tray">{tray}</div>'
                    f'<span class="cc-box"></span></div>')
    return wrap("count-and-compare",
                head(data, p, "sparkles") + instruction(data)
                + f'<div class="cc-rows">{"".join(rows)}</div>')


# ================================================================ literacy
@block("word-search")
def word_search(data: dict, p: AgeProfile, d: Density) -> str:
    try:
        ws = logic.word_search(data.get("words", []),
                               int(data.get("size", 10)), logic.seed_of(data))
    except ValueError:
        # lint rejects this before a build, so this path only runs if someone
        # renders an unvalidated page by hand. Print nothing rather than a
        # half grid that looks deliberate.
        return wrap("word-search", head(data, p, "book-open")
                    + '<p class="instruction">(grid could not be built)</p>')
    rows = "".join(
        '<div class="wsr">' + "".join(f'<span class="wsc">{ch}</span>'
                                      for ch in row) + '</div>'
        for row in ws["grid"])
    words = "".join(f'<span class="ws-word">{e(w.upper())}</span>'
                    for w in data.get("words", []))
    return wrap("word-search",
                head(data, p, "book-open") + instruction(data)
                + f'<div class="ws-grid">{rows}</div>'
                + f'<div class="ws-words">{words}</div>')


@block("mirror-draw")
def mirror_draw(data: dict, p: AgeProfile, d: Density) -> str:
    size = max(5, min(int(data.get("size", 6)), 8))
    cells = set(logic.mirror_shape(size, logic.seed_of(data)))
    cell = 100 / size
    parts = ['<rect x="0" y="0" width="100" height="100" class="grid-border" '
             'fill="none"/>']
    for i in range(1, size):
        parts.append(f'<line x1="{i*cell:.2f}" y1="0" x2="{i*cell:.2f}" '
                     f'y2="100" class="grid-line"/>')
        parts.append(f'<line x1="0" y1="{i*cell:.2f}" x2="100" '
                     f'y2="{i*cell:.2f}" class="grid-line"/>')
    for (x, y) in cells:
        parts.append(f'<rect x="{x*cell:.2f}" y="{y*cell:.2f}" '
                     f'width="{cell:.2f}" height="{cell:.2f}" '
                     f'class="mirror-fill"/>')
    mid = (size // 2) * cell
    parts.append(f'<line x1="{mid:.2f}" y1="0" x2="{mid:.2f}" y2="100" '
                 f'class="mirror-line"/>')
    svg = (f'<svg class="grid-svg" viewBox="0 0 100 100" '
           f'preserveAspectRatio="xMidYMid meet">{"".join(parts)}</svg>')
    return wrap("mirror-draw",
                head(data, p, "sparkles") + instruction(data)
                + f'<div class="grid-with-row"><div class="grid-wrap">{svg}'
                f'</div></div>')
