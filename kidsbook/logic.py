"""Deterministic puzzle logic: walkers, generators, solvers, validators.

Why this module exists
----------------------
The first coding-block release shipped pages like "Put these cards in order"
above four cards already numbered 1, 2, 3, 4, and "Which does not belong?"
above three identical circles. Neither is a rendering bug. Both are the same
architectural hole: the pipeline could prove a page *fits* and could prove it
*validates*, but nothing anywhere could prove the page was **answerable**.

So every block that has a right answer now has its answer computed here, in
Python, from the same JSON the renderer draws. A page that cannot be solved
is rejected at content-lint time with the reason, exactly like a schema
failure. Blocks whose puzzle is *generated* (sudoku, magic square, matrix
reasoning...) are generated here too, from an integer seed, so the renderer
and the answer key cannot disagree — they call the same function.

Nothing in this module is ever chosen by a model. A model supplies a seed, a
few icon names and a difficulty; the puzzle itself is arithmetic.
"""
from __future__ import annotations

import random
from typing import Any, Iterable

# --------------------------------------------------------------- vocabulary
# y grows DOWNWARD: row 0 is the top row of a printed grid. `up` is -1 in y.
# This is stated in the prompts too, because a model that assumes the maths
# convention writes paths that walk off the top of the page.
DIRECTIONS = ("up", "down", "left", "right")
COMMANDS = ("forward", "turn-left", "turn-right")

DIR_VECTOR: dict[str, tuple[int, int]] = {
    "up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0),
}
FACINGS = ("up", "right", "down", "left")

DIR_WORD = {"up": "up", "down": "down", "left": "left", "right": "right"}


# ------------------------------------------------------------------ walkers
def walk(start: Iterable[int], steps: list[str]) -> list[tuple[int, int]]:
    """Every cell visited, starting cell included."""
    x, y = tuple(start)  # type: ignore[misc]
    cells = [(x, y)]
    for s in steps:
        dx, dy = DIR_VECTOR.get(s, (0, 0))
        x, y = x + dx, y + dy
        cells.append((x, y))
    return cells


def end_cell(start: Iterable[int], steps: list[str]) -> tuple[int, int]:
    return walk(start, steps)[-1]


def run(start: Iterable[int], facing: str,
        commands: list[str]) -> list[tuple[int, int, str]]:
    """Every state visited by a forward/turn-left/turn-right program."""
    x, y = tuple(start)  # type: ignore[misc]
    f = facing if facing in FACINGS else "up"
    states = [(x, y, f)]
    for c in commands:
        if c == "forward":
            dx, dy = DIR_VECTOR[f]
            x, y = x + dx, y + dy
        elif c == "turn-left":
            f = FACINGS[(FACINGS.index(f) - 1) % 4]
        elif c == "turn-right":
            f = FACINGS[(FACINGS.index(f) + 1) % 4]
        states.append((x, y, f))
    return states


def off_grid(cells: Iterable[tuple[int, int]], size: int) -> list[tuple[int, int]]:
    return [c for c in cells if not (0 <= c[0] < size and 0 <= c[1] < size)]


def cell_name(cell: tuple[int, int]) -> str:
    """Human-readable cell reference for an answer key: column letter, row no."""
    x, y = cell
    return f"{chr(ord('A') + x)}{y + 1}"


def seed_of(block: dict, fallback: int = 0) -> int:
    """Stable integer seed for a generated puzzle.

    Falls back to a hash of the block's own words rather than to a constant,
    so a model that forgets `seed` still gets a different puzzle per page
    instead of the same one eighty times.
    """
    s = block.get("seed")
    if isinstance(s, int):
        return s
    text = f"{block.get('block','')}|{block.get('heading','')}|{block.get('instruction','')}"
    h = 0
    for ch in text:
        h = (h * 131 + ord(ch)) & 0xFFFFFF
    return h or fallback


# =========================================================== generators
# Each returns a fully-solved puzzle plus which cells are blanked. The
# renderer draws the blanks; the answer key prints the solution. Both read
# the same return value, so they cannot drift apart.

def latin_square(n: int, seed: int) -> list[list[int]]:
    """An n x n grid where every symbol index appears once per row and column."""
    rng = random.Random(seed)
    rows = [[(c + r) % n for c in range(n)] for r in range(n)]
    order_r = list(range(n)); rng.shuffle(order_r)
    order_c = list(range(n)); rng.shuffle(order_c)
    perm = list(range(n)); rng.shuffle(perm)
    return [[perm[rows[r][c]] for c in order_c] for r in order_r]


def matrix_puzzle(n_symbols: int, seed: int) -> dict:
    """A Latin-square reasoning matrix with the last cell removed.

    The rule ("every row and every column shows each picture exactly once")
    is real, checkable, and gives exactly one correct answer — which is what
    the old `odd-one-out`-shaped guesswork never had.
    """
    n = max(3, min(n_symbols, 4))
    grid = latin_square(n, seed)
    answer = grid[n - 1][n - 1]
    options = list(range(n))
    rng = random.Random(seed ^ 0x5A5A)
    rng.shuffle(options)
    return {
        "grid": grid,
        "blank": (n - 1, n - 1),
        "answer": answer,
        "options": options,
        "answer_option": options.index(answer),
        "size": n,
    }


def number_pyramid(base: list[int]) -> list[list[int]]:
    """Rows from the base upward; each cell is the sum of the two below it."""
    rows = [list(base)]
    while len(rows[-1]) > 1:
        low = rows[-1]
        rows.append([low[i] + low[i + 1] for i in range(len(low) - 1)])
    return rows


_LO_SHU = [[2, 7, 6], [9, 5, 1], [4, 3, 8]]


def magic_square(seed: int) -> dict:
    """A 3x3 magic square plus the cells to blank.

    Built by transforming Lo Shu (rotate/reflect, then scale and shift), so
    the row/column/diagonal sum is always the same and the blanks are always
    recoverable from the printed sum.
    """
    rng = random.Random(seed)
    g = [row[:] for row in _LO_SHU]
    for _ in range(rng.randrange(4)):
        g = [list(r) for r in zip(*g[::-1])]
    if rng.random() < 0.5:
        g = [row[::-1] for row in g]
    step = rng.choice([1, 1, 2, 3])
    shift = rng.choice([0, 1, 2, 5, 10])
    g = [[v * step + shift for v in row] for row in g]
    total = sum(g[0])
    cells = [(r, c) for r in range(3) for c in range(3)]
    rng.shuffle(cells)
    blanks = sorted(cells[:rng.choice([3, 4])])
    return {"grid": g, "total": total, "blanks": blanks}


def _sudoku4_solve(grid: list[list[int]], limit: int = 2) -> int:
    """Count solutions (up to `limit`) of a 4x4 sudoku. Uniqueness proof."""
    def ok(g, r, c, v):
        if any(g[r][x] == v for x in range(4)):
            return False
        if any(g[y][c] == v for y in range(4)):
            return False
        br, bc = (r // 2) * 2, (c // 2) * 2
        return all(g[br + dy][bc + dx] != v
                   for dy in range(2) for dx in range(2))

    def rec(g) -> int:
        for r in range(4):
            for c in range(4):
                if g[r][c] == 0:
                    found = 0
                    for v in range(1, 5):
                        if ok(g, r, c, v):
                            g[r][c] = v
                            found += rec(g)
                            g[r][c] = 0
                            if found >= limit:
                                return found
                    return found
        return 1

    return rec([row[:] for row in grid])


def mini_sudoku(seed: int, clues: int = 8) -> dict:
    """A 4x4 sudoku with exactly one solution, verified by search."""
    rng = random.Random(seed)
    sol = latin_square(4, seed)
    # A Latin square is not necessarily a sudoku; repair the 2x2 boxes by
    # searching for a full solution that agrees with its first row.
    base = [[(v + 1) for v in row] for row in sol]
    if _sudoku4_solve([[0] * 4 for _ in range(4)], limit=1) == 0:  # pragma: no cover
        raise RuntimeError("4x4 sudoku is always solvable")
    grid = [[0] * 4 for _ in range(4)]
    order = [(r, c) for r in range(4) for c in range(4)]
    rng.shuffle(order)
    # Fill by backtracking, biased by the Latin square so seeds differ.
    def fill(i: int) -> bool:
        if i == 16:
            return True
        r, c = order[i]
        vals = [base[r][c]] + [v for v in range(1, 5) if v != base[r][c]]
        for v in vals:
            if any(grid[r][x] == v for x in range(4)):
                continue
            if any(grid[y][c] == v for y in range(4)):
                continue
            br, bc = (r // 2) * 2, (c // 2) * 2
            if any(grid[br + dy][bc + dx] == v
                   for dy in range(2) for dx in range(2)):
                continue
            grid[r][c] = v
            if fill(i + 1):
                return True
            grid[r][c] = 0
        return False

    fill(0)
    solution = [row[:] for row in grid]

    # Remove clues while the puzzle stays unique.
    cells = [(r, c) for r in range(4) for c in range(4)]
    rng.shuffle(cells)
    puzzle = [row[:] for row in solution]
    target_blanks = 16 - max(4, min(clues, 12))
    removed = 0
    for r, c in cells:
        if removed >= target_blanks:
            break
        keep = puzzle[r][c]
        puzzle[r][c] = 0
        if _sudoku4_solve(puzzle) == 1:
            removed += 1
        else:
            puzzle[r][c] = keep
    return {"puzzle": puzzle, "solution": solution}


def symbol_equations(seed: int) -> dict:
    """Two picture-unknowns and three equations with one integer solution."""
    rng = random.Random(seed)
    a = rng.randint(2, 9)
    b = rng.randint(2, 9)
    while b == a:
        b = rng.randint(2, 9)
    return {
        "a": a, "b": b,
        "lines": [
            {"left": ["a", "a"], "right": 2 * a},
            {"left": ["a", "b"], "right": a + b},
            {"left": ["b"], "right": None},      # the question
        ],
    }


_OPS = {
    "add": lambda v, k: v + k,
    "subtract": lambda v, k: v - k,
    "multiply": lambda v, k: v * k,
}
_OP_WORD = {"add": "Add", "subtract": "Subtract", "multiply": "Multiply by"}


def function_machine(op: str, value: int, inputs: list[int]) -> list[int]:
    fn = _OPS.get(op, _OPS["add"])
    return [fn(v, value) for v in inputs]


def scale_ratio(seed: int) -> dict:
    """`1 big = k small`, plus two questions whose answers are multiples."""
    rng = random.Random(seed)
    k = rng.choice([2, 3, 4])
    q1 = rng.choice([2, 3])
    q2 = q1 + rng.choice([1, 2])
    return {"k": k, "questions": [q1, q2], "answers": [q1 * k, q2 * k]}


def logic_grid(seed: int, n: int = 3) -> dict:
    """A small deduction puzzle with clues proven to give one solution.

    Clues are generated as negatives ("Ana did not pick the drum") and added
    one at a time until brute force over every permutation leaves exactly
    one candidate. Uniqueness is proven, not asserted.
    """
    import itertools
    rng = random.Random(seed)
    n = max(3, min(n, 4))
    truth = list(range(n))
    rng.shuffle(truth)
    perms = list(itertools.permutations(range(n)))

    candidates = [(i, j) for i in range(n) for j in range(n) if truth[i] != j]
    rng.shuffle(candidates)

    clues: list[tuple[int, int]] = []
    for cand in candidates:
        alive = [p for p in perms
                 if all(p[i] != j for i, j in clues + [cand])]
        if not alive:
            continue
        clues.append(cand)
        if len(alive) == 1:
            break
    return {"truth": truth, "clues": clues, "n": n}


_FILLER = "ABCDEFGHIJKLMNOPRSTUVWY"


def word_search(words: list[str], size: int, seed: int) -> dict:
    """Place every word or raise. Grid, placements and a filler pass."""
    rng = random.Random(seed)
    words = [w.strip().upper().replace(" ", "") for w in words if w.strip()]
    size = max(size, max((len(w) for w in words), default=4) + 1)
    size = min(size, 14)
    grid = [[""] * size for _ in range(size)]
    dirs = [(1, 0), (0, 1), (1, 1)]
    placements: list[dict] = []

    for word in sorted(words, key=len, reverse=True):
        spots = [(dx, dy, x, y)
                 for dx, dy in dirs
                 for y in range(size) for x in range(size)
                 if 0 <= x + dx * (len(word) - 1) < size
                 and 0 <= y + dy * (len(word) - 1) < size]
        rng.shuffle(spots)
        placed = False
        for dx, dy, x, y in spots:
            if all(grid[y + dy * i][x + dx * i] in ("", word[i])
                   for i in range(len(word))):
                for i, ch in enumerate(word):
                    grid[y + dy * i][x + dx * i] = ch
                placements.append({"word": word, "x": x, "y": y,
                                   "dx": dx, "dy": dy})
                placed = True
                break
        if not placed:
            raise ValueError(
                f"{word!r} does not fit in a {size}x{size} grid alongside the "
                f"others — use fewer or shorter words")

    for y in range(size):
        for x in range(size):
            if not grid[y][x]:
                grid[y][x] = rng.choice(_FILLER)
    return {"grid": grid, "placements": placements, "size": size}


def mirror_shape(size: int, seed: int) -> list[tuple[int, int]]:
    """Filled cells on the left half of a grid, for a symmetry exercise."""
    rng = random.Random(seed)
    half = size // 2
    cells: set[tuple[int, int]] = set()
    y = rng.randrange(size)
    x = half - 1
    cells.add((x, y))
    for _ in range(size + 2):
        x = max(0, min(half - 1, x + rng.choice([-1, 0, 1])))
        y = max(0, min(size - 1, y + rng.choice([-1, 0, 1])))
        cells.add((x, y))
    return sorted(cells)


# ============================================================ validation
# Every entry answers one question: can a child actually do this page?

def _size_of(b: dict, default: int = 4) -> int:
    s = b.get("size", default)
    return s if isinstance(s, int) and s > 0 else default


def _paths_in_bounds(b: dict, key: str, start, size: int) -> list[str]:
    steps = b.get(key) or []
    bad = off_grid(walk(start, steps), size)
    if bad:
        return [f"`{key}` walks off the {size}x{size} grid at "
                f"{bad[0]} — remember row 0 is the TOP row, so `up` is only "
                f"legal when the character is not already on row 0"]
    return []


def validate_block(b: dict) -> list[str]:
    """Semantic problems with one content block. Empty list = answerable."""
    kind = b.get("block")
    out: list[str] = []

    # ---------------------------------------------------- grid + arrow family
    if kind in ("follow-the-arrows", "sequence-cards", "debug-the-path",
                "path-choice", "same-or-different-path"):
        size = _size_of(b)
        start = tuple(b.get("start", [0, 0]))
        if off_grid([start], size):
            out.append(f"`start` {list(start)} is outside the {size}x{size} grid")

    if kind == "follow-the-arrows":
        out += _paths_in_bounds(b, "steps", tuple(b.get("start", [0, 0])),
                                _size_of(b))

    if kind == "sequence-cards":
        size, start = _size_of(b), tuple(b.get("start", [0, 0]))
        goal = tuple(b.get("goal", [0, 0]))
        steps = b.get("steps", [])
        out += _paths_in_bounds(b, "steps", start, size)
        if not out and end_cell(start, steps) != goal:
            out.append(
                "the steps do not reach `goal` when put in the right order — "
                "the child is asked to order the cards so the character lands "
                "on the goal, so the ordered steps must end exactly there")
        if len(set(map(tuple, [steps]))) and len(steps) < 3:
            out.append("needs at least 3 cards to be worth ordering")

    if kind == "debug-the-path":
        size, start = _size_of(b), tuple(b.get("start", [0, 0]))
        goal = tuple(b.get("goal", [size - 1, size - 1]))
        steps = list(b.get("steps", []))
        bad = b.get("bad_index", 0)
        if not isinstance(bad, int) or not (0 <= bad < len(steps)):
            out.append(f"`bad_index` {bad} is not a position in `steps`")
        elif end_cell(start, steps) == goal:
            out.append("this path already reaches the goal, so there is no "
                       "broken step to find — change one step so it misses")
        else:
            fixes = [d for d in DIRECTIONS
                     if d != steps[bad]
                     and end_cell(start, steps[:bad] + [d] + steps[bad + 1:]) == goal
                     and not off_grid(walk(start, steps[:bad] + [d] + steps[bad + 1:]), size)]
            if not fixes:
                out.append(
                    f"changing step {bad + 1} alone cannot reach the goal, so "
                    f"the puzzle has no answer — either move `goal` or pick a "
                    f"`bad_index` whose correction does reach it")

    if kind == "path-choice":
        size, start = _size_of(b), tuple(b.get("start", [0, 0]))
        goal = tuple(b.get("goal", [size - 1, size - 1]))
        a, bb = b.get("path_a", []), b.get("path_b", [])
        hits = [end_cell(start, a) == goal, end_cell(start, bb) == goal]
        if hits.count(True) != 1:
            out.append(
                "exactly one of `path_a` / `path_b` must reach `goal` — "
                + ("both do" if all(hits) else "neither does")
                + ", so the child has nothing to choose between")

    if kind == "same-or-different-path":
        size, start = _size_of(b), tuple(b.get("start", [0, 0]))
        out += _paths_in_bounds(b, "path_a", start, size)
        out += _paths_in_bounds(b, "path_b", start, size)
        if b.get("path_a") == b.get("path_b"):
            out.append("`path_a` and `path_b` are identical — the answer is "
                       "visible without walking either of them")

    if kind in ("command-sequence", "predict-output", "write-the-code"):
        size = _size_of(b, 5)
        start = tuple(b.get("start", [0, 0]))
        facing = b.get("facing", "up")
        if off_grid([start], size):
            out.append(f"`start` {list(start)} is outside the {size}x{size} grid")
        if kind != "write-the-code":
            states = run(start, facing, b.get("commands", []))
            bad = off_grid([(x, y) for x, y, _ in states], size)
            if bad:
                out.append(
                    f"the robot leaves the {size}x{size} grid at {bad[0]} — "
                    f"it starts at {list(start)} facing {facing}, and row 0 is "
                    f"the top row")
        else:
            goal = tuple(b.get("goal_cell", [size - 1, size - 1]))
            if off_grid([goal], size):
                out.append(f"`goal_cell` {list(goal)} is outside the grid")
            if goal == start:
                out.append("`goal_cell` is the starting cell — there is "
                           "nothing to write")

    if kind == "bug-hunt":
        size = _size_of(b, 5)
        start = tuple(b.get("start", [0, 0]))
        facing = b.get("facing", "up")
        goal = tuple(b.get("goal_cell", [size - 1, size - 1]))
        cmds = list(b.get("commands", []))
        bad = b.get("bad_index", 0)
        if not isinstance(bad, int) or not (0 <= bad < len(cmds)):
            out.append(f"`bad_index` {bad} is not a position in `commands`")
        else:
            reached = run(start, facing, cmds)[-1][:2]
            if reached == goal:
                out.append("this program already reaches the goal, so there "
                           "is no bug to hunt")
            else:
                fixes = [c for c in COMMANDS if c != cmds[bad]
                         and run(start, facing,
                                 cmds[:bad] + [c] + cmds[bad + 1:])[-1][:2] == goal]
                if not fixes:
                    out.append(
                        f"swapping command {bad + 1} cannot make the program "
                        f"reach {list(goal)} — the page has no answer")

    # ------------------------------------------------------------ rule family
    if kind in ("sort-by-rule", "if-then-rule", "condition-sort"):
        key = "fits" if kind == "sort-by-rule" else "matches"
        flags = [bool(it.get(key)) for it in b.get("items", [])]
        if not flags:
            out.append("no items to sort")
        elif all(flags) or not any(flags):
            out.append(
                f"every item has the same `{key}` value — a sorting page needs "
                f"items on both sides of the rule, or one bin prints empty")
        seen = [it.get("icon") for it in b.get("items", [])]
        if len(set(seen)) < max(2, len(seen) // 2):
            out.append("the items repeat the same one or two pictures — a "
                       "child cannot tell which tray item is which")

    if kind == "odd-one-out":
        for ri, row in enumerate(b.get("rows", []), 1):
            items = row.get("items", [])
            oi = row.get("odd_index", 0)
            if not (0 <= oi < len(items)):
                out.append(f"row {ri}: `odd_index` {oi} is out of range")
                continue
            others = [x for i, x in enumerate(items) if i != oi]
            if len(set(others)) != 1:
                out.append(
                    f"row {ri}: the items that are meant to belong together "
                    f"are {sorted(set(others))} — all of them except the odd "
                    f"one must be the SAME picture, or nothing marks the odd "
                    f"one out")
            elif items[oi] in others:
                out.append(f"row {ri}: the odd item is the same picture as "
                           f"the rest, so no answer is possible")

    if kind == "what-comes-next":
        pat = b.get("pattern", [])
        unit = _period(pat)
        if unit is None:
            out.append(
                f"`pattern` {pat} does not repeat a unit, so there is no "
                f"single correct 'next' — build it from a repeating unit of "
                f"2 or 3 pictures (e.g. star, heart, star, heart, ...)")

    if kind == "pattern-repeat":
        unit = b.get("unit", [])
        if len(set(unit)) < 2:
            out.append("`unit` uses the same picture twice — a pattern needs "
                       "at least two different pictures")

    if kind == "match-columns":
        left, right = b.get("left", []), b.get("right", [])
        if len(left) != len(right):
            out.append(f"{len(left)} left entries and {len(right)} right "
                       f"entries cannot pair up")

    if kind == "match-action-result":
        pairs = b.get("pairs", [])
        lefts = [p.get("action_icon") for p in pairs]
        rights = [p.get("result_icon") for p in pairs]
        if len(set(rights)) != len(rights):
            out.append("two rows share the same result picture — the child "
                       "cannot know which line is right")
        if len(set(lefts)) != len(lefts):
            out.append("two rows share the same action picture")

    # ---------------------------------------------------------- loop family
    if kind == "loop-block":
        if not b.get("commands"):
            out.append("a loop with no commands repeats nothing")
    if kind == "nested-loop":
        total = int(b.get("outer_times", 0)) * int(b.get("inner_times", 0))
        if total < 4:
            out.append("outer x inner is under 4 — too small to be worth "
                       "tracing through two loops")

    if kind == "variable-box":
        val = b.get("start_value", 0)
        for i, st in enumerate(b.get("steps", []), 1):
            op, amount = st.get("op", "add"), int(st.get("value", 0))
            val = _OPS.get(op, _OPS["add"])(val, amount)
            if val < 0:
                out.append(f"step {i} takes the value below zero ({val}) — "
                           f"keep every intermediate value at 0 or above")
                break
            if val > 999:
                out.append(f"step {i} takes the value to {val}, too big for "
                           f"mental arithmetic")
                break

    if kind == "function-machine":
        outs = function_machine(b.get("op", "add"), int(b.get("value", 1)),
                                b.get("inputs", []))
        if any(o < 0 for o in outs):
            out.append("the rule produces a negative number")
        if any(o > 200 for o in outs):
            out.append("the rule produces a number over 200")
        if len(set(b.get("inputs", []))) != len(b.get("inputs", [])):
            out.append("`inputs` repeats a number — a repeated row gives the "
                       "rule away for free")

    if kind == "number-pyramid":
        base = b.get("base", [])
        if any(v < 0 for v in base):
            out.append("`base` contains a negative number")
        top = number_pyramid(base)[-1][0] if base else 0
        if top > 200:
            out.append(f"the top of the pyramid reaches {top} — lower the "
                       f"base numbers")

    if kind == "true-or-false":
        flags = [bool(s.get("true")) for s in b.get("statements", [])]
        if not flags or all(flags) or not any(flags):
            out.append("a true/false page needs at least one of each")

    if kind == "venn-sort":
        regions = [it.get("region") for it in b.get("items", [])]
        for want in ("left", "right", "both"):
            if want not in regions:
                out.append(f"no item belongs in the {want!r} region — all "
                           f"three regions of the diagram must be usable")

    if kind == "analogy-pairs":
        for i, q in enumerate(b.get("questions", []), 1):
            opts = q.get("options", [])
            ai = q.get("answer_index", 0)
            if not (0 <= ai < len(opts)):
                out.append(f"question {i}: `answer_index` is out of range")
            elif len(set(opts)) != len(opts):
                out.append(f"question {i}: two options are identical")

    if kind == "flowchart-fill":
        opts = b.get("options", [])
        ai = b.get("answer_index", 0)
        if not (0 <= ai < len(opts)):
            out.append("`answer_index` does not point at one of `options`")
        elif len(set(opts)) != len(opts):
            out.append("two options are identical")

    if kind == "logic-story":
        if len(b.get("questions", [])) != len(b.get("answers", [])):
            out.append("every question needs one entry in `answers` (the "
                       "answer key — it is never printed on the page)")

    if kind == "count-and-compare":
        groups = b.get("groups", [])
        counts = [g.get("count") for g in groups]
        if len(set(counts)) != len(counts):
            out.append("two groups hold the same number, so 'which has more' "
                       "has no answer")
        if len({g.get("icon") for g in groups}) != len(groups):
            out.append("each group needs its own picture")

    if kind == "word-search":
        try:
            word_search(b.get("words", []), int(b.get("size", 10)),
                        seed_of(b))
        except ValueError as exc:
            out.append(str(exc))

    if kind == "code-breaker":
        values = {str(k.get("value", "")).upper() for k in b.get("key", [])}
        answer = str(b.get("answer", "")).upper()
        missing = sorted({c for c in answer if c.strip()} - values)
        if missing:
            out.append(f"answer uses {missing}, which the key cannot decode")

    if kind == "build-a-story":
        slots = str(b.get("template", "")).count("{}")
        if slots != len(b.get("blanks", [])):
            out.append(f"template has {slots} '{{}}' slots but "
                       f"{len(b.get('blanks', []))} blanks")

    return out


def _period(seq: list) -> list | None:
    """Shortest repeating unit of a sequence, or None if it does not repeat."""
    n = len(seq)
    for p in range(1, max(2, n // 2) + 1):
        if p >= n:
            break
        if all(seq[i] == seq[i % p] for i in range(n)) and len(set(seq[:p])) > 1:
            return seq[:p]
    return None


# ============================================================== answer key
def answer_for(b: dict) -> str | None:
    """One line of answer key, or None for open-ended blocks.

    Printed by `kidsbook answers`. It exists as much for the author as for
    the reader: a block whose answer cannot be stated is usually a block
    whose question was never really asked.
    """
    kind = b.get("block")
    size = _size_of(b)
    start = tuple(b.get("start", [0, 0]))

    if kind == "follow-the-arrows":
        return f"lands on {cell_name(end_cell(start, b.get('steps', [])))}"
    if kind == "sequence-cards":
        order = _card_order(b)
        return "order the cards " + ", ".join(str(i + 1) for i in order)
    if kind == "count-the-steps":
        steps = b.get("steps", [])
        tally = ", ".join(f"{d}: {steps.count(d)}" for d in DIRECTIONS
                          if steps.count(d))
        return f"{tally}; {len(steps)} steps in all"
    if kind == "debug-the-path":
        i = b.get("bad_index", 0)
        goal = tuple(b.get("goal", [size - 1, size - 1]))
        steps = list(b.get("steps", []))
        fixes = [d for d in DIRECTIONS if 0 <= i < len(steps) and d != steps[i]
                 and end_cell(start, steps[:i] + [d] + steps[i + 1:]) == goal]
        return f"step {i + 1} is wrong; it should be {' or '.join(fixes) or '?'}"
    if kind == "same-or-different-path":
        a = end_cell(start, b.get("path_a", []))
        bb = end_cell(start, b.get("path_b", []))
        return ("yes, both end on " + cell_name(a)) if a == bb else \
               f"no — A ends on {cell_name(a)}, B ends on {cell_name(bb)}"
    if kind == "path-choice":
        goal = tuple(b.get("goal", [size - 1, size - 1]))
        return "A" if end_cell(start, b.get("path_a", [])) == goal else "B"
    if kind in ("command-sequence", "predict-output"):
        x, y, f = run(start, b.get("facing", "up"),
                      b.get("commands", []))[-1]
        return f"stops on {cell_name((x, y))} facing {f}"
    if kind == "bug-hunt":
        i = b.get("bad_index", 0)
        return f"command {i + 1} is the bug"
    if kind == "loop-block":
        return (f"{int(b.get('times', 0)) * len(b.get('commands', []))} "
                f"commands run in all")
    if kind == "nested-loop":
        return (f"{int(b.get('outer_times', 0)) * int(b.get('inner_times', 0))} "
                f"moves in all")
    if kind == "loop-count":
        return f"{b.get('times', 0)} in all"
    if kind == "variable-box":
        val = b.get("start_value", 0)
        seq = []
        for st in b.get("steps", []):
            val = _OPS.get(st.get("op", "add"), _OPS["add"])(val, int(st.get("value", 0)))
            seq.append(str(val))
        return " -> ".join(seq)
    if kind == "function-machine":
        outs = function_machine(b.get("op", "add"), int(b.get("value", 1)),
                                b.get("inputs", []))
        rule = f"{_OP_WORD.get(b.get('op', 'add'))} {b.get('value')}"
        return f"rule: {rule}; outputs {', '.join(map(str, outs))}"
    if kind == "number-pyramid":
        rows = number_pyramid(b.get("base", []))
        return " / ".join(" ".join(map(str, r)) for r in rows[1:])
    if kind == "magic-square":
        m = magic_square(seed_of(b))
        return ("row/column total " + str(m["total"]) + "; missing "
                + ", ".join(str(m["grid"][r][c]) for r, c in m["blanks"]))
    if kind == "mini-sudoku":
        s = mini_sudoku(seed_of(b))["solution"]
        return " / ".join("".join(map(str, r)) for r in s)
    if kind == "matrix-reasoning":
        m = matrix_puzzle(len(b.get("symbols", [])) or 3, seed_of(b))
        return f"option {chr(ord('A') + m['answer_option'])}"
    if kind == "symbol-equation":
        s = symbol_equations(seed_of(b))
        return f"{b.get('icon_a')} = {s['a']}, {b.get('icon_b')} = {s['b']}"
    if kind == "balance-scale":
        s = scale_ratio(seed_of(b))
        return "; ".join(f"{q} = {a}" for q, a in zip(s["questions"], s["answers"]))
    if kind == "logic-grid":
        g = logic_grid(seed_of(b), len(b.get("names", [])) or 3)
        names = b.get("names", [])
        things = b.get("things", [])
        return "; ".join(f"{names[i]}: {things[j]}"
                         for i, j in enumerate(g["truth"])
                         if i < len(names) and j < len(things))
    if kind == "true-or-false":
        return ", ".join(f"{i}{'T' if s.get('true') else 'F'}"
                         for i, s in enumerate(b.get("statements", []), 1))
    if kind == "venn-sort":
        return ", ".join(f"{it.get('text')}: {it.get('region')}"
                         for it in b.get("items", []))
    if kind == "analogy-pairs":
        return "; ".join(
            f"{i}. {q.get('options', [])[q.get('answer_index', 0)]}"
            for i, q in enumerate(b.get("questions", []), 1)
            if 0 <= q.get("answer_index", 0) < len(q.get("options", [])))
    if kind == "flowchart-fill":
        opts = b.get("options", [])
        i = b.get("answer_index", 0)
        return opts[i] if 0 <= i < len(opts) else None
    if kind == "odd-one-out":
        return ", ".join(f"row {i}: #{r.get('odd_index', 0) + 1}"
                         for i, r in enumerate(b.get("rows", []), 1))
    if kind == "count-and-compare":
        groups = b.get("groups", [])
        if groups:
            top = max(groups, key=lambda g: g.get("count", 0))
            return f"{top.get('icon')} has the most ({top.get('count')})"
    if kind == "logic-story":
        return " | ".join(b.get("answers", []))
    if kind == "code-breaker":
        return str(b.get("answer", ""))
    if kind == "word-search":
        return ", ".join(w.upper() for w in b.get("words", []))
    if kind == "code-review":
        return "yes, it works" if b.get("reaches_goal") else "no, it does not"
    if kind == "sort-by-rule":
        yes = [it.get("icon") for it in b.get("items", []) if it.get("fits")]
        return "in the yes bin: " + ", ".join(yes)
    if kind in ("if-then-rule", "condition-sort"):
        yes = [it.get("icon") for it in b.get("items", []) if it.get("matches")]
        return "rule applies to: " + ", ".join(yes)
    if kind == "what-comes-next":
        pat = b.get("pattern", [])
        unit = _period(pat) or []
        n = int(b.get("blanks", 1))
        shown = len(pat) - n
        return ", ".join(unit[(shown + i) % len(unit)] for i in range(n)) \
            if unit else None
    return None


def _card_order(b: dict) -> list[int]:
    """Where each printed card belongs in the correct order.

    The renderer scrambles the cards deterministically from the same seed,
    so this reads the scramble back rather than guessing at it.
    """
    steps = b.get("steps", [])
    order = scramble(len(steps), seed_of(b))
    return [order.index(i) + 0 for i in range(len(steps))]


def scramble(n: int, seed: int) -> list[int]:
    """A deterministic permutation of range(n) that is never the identity."""
    if n < 2:
        return list(range(n))
    rng = random.Random(seed ^ 0x9E37)
    order = list(range(n))
    for _ in range(8):
        rng.shuffle(order)
        if order != list(range(n)):
            break
    else:  # pragma: no cover - vanishingly unlikely
        order = order[1:] + order[:1]
    return order
