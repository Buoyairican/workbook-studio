"""Offline stand-in for stages 1 and 2.

Not a fallback for production books — it exists so the deterministic half of
the pipeline (render, fit, export, preflight) can be tested, benchmarked and
regression-checked without spending a token or holding an API key. It emits
schema-valid output, exercises all 47 blocks, and deliberately includes some
overlong prose so the density ladder gets hit.
"""
from __future__ import annotations

import random

from . import budget
from . import config as C
from . import icons
from .profiles import EXPANDABLE, get_profile
from .render import FRONT_MATTER_PAGES
from . import logic
from .schema import _COMMANDS, _DIRECTIONS

FIRST = FRONT_MATTER_PAGES + 1

LONG = ("Numbers are all around us, from the buttons on a lift to the pages in "
        "a favourite book, and once you start looking you will find them in "
        "places you never expected. Counting carefully is the first step, "
        "because a number you rush is a number you get wrong. Take your time "
        "on every question here, point at each object as you count it, and say "
        "the number out loud so your ears agree with your eyes.")


def _pairs(whitelist: list[str], rng: random.Random, n: int,
           trim: str = C.DEFAULT_TRIM) -> list[list[str]]:
    """One block mix per page: inside the count range AND the page budget.

    Same job the planner does for a real book, done by rejection sampling so
    the offline path exercises the same constraints the model is held to.
    """
    spec = C.get_trim(trim)
    lo, hi = spec.blocks_min, spec.blocks_max
    fillers = [b for b in whitelist if b in EXPANDABLE] or whitelist
    out: list[list[str]] = []
    prev: list[str] | None = None
    guard = 0
    while len(out) < n:
        guard += 1
        # Solo pages exist for the handful of blocks that fill a page alone,
        # not as a coin flip: rng.randint(lo, hi) made half of a 6x9 book
        # single-block. Bias toward a full page and let budget.check reject
        # the picks that cannot fill one. Picking only lo or hi worked at 6x9
        # (where that IS 1 or 2) but skipped 2 and 3 entirely at 8.5x11, so
        # step down from hi rather than jumping to lo.
        size = hi
        if lo < hi and rng.random() < 0.3:
            size = max(lo, hi - rng.randint(1, hi - lo))
        if len(whitelist) < size:
            size = len(whitelist)
        group = rng.sample(whitelist, size)
        need = 2 if size >= 3 else 1
        while sum(1 for b in group if b in EXPANDABLE) < need:
            i = next(i for i, b in enumerate(group) if b not in EXPANDABLE)
            group[i] = rng.choice(fillers)
        if len(set(group)) != size:
            continue
        if prev and sorted(group) == sorted(prev):
            continue
        if budget.check(group, spec) is not None:
            if guard % 400:
                continue
        out.append(group)
        prev = group
        guard = 0
    return out


def make_plan(niche: str, age_band: str, n_pages: int, seed: int = 7,
              trim: str = C.DEFAULT_TRIM,
              blocks: list[str] | None = None) -> dict:
    """`blocks` is the stage-0 working set, so the offline path narrows the
    catalogue exactly as a real book does instead of sampling all sixty."""
    rng = random.Random(seed)
    profile = get_profile(age_band)
    names = icons.names()
    whitelist = [b for b in (blocks or profile.blocks) if b in profile.blocks]
    pairs = _pairs(whitelist, rng, n_pages, trim)

    pages = []
    for i, pair in enumerate(pairs):
        difficulty = min(5, 1 + (i * 5) // max(1, n_pages))
        pages.append({
            "page": FIRST + i,
            "blocks": pair,
            "skill": f"{niche}: skill step {i + 1}",
            "difficulty": difficulty,
            "icons": [rng.choice(names)],
            "brief": f"practise {niche} at step {i + 1}",
        })

    sections = [
        {"title": f"Part {n + 1}: {niche.title()} Step by Step",
         "first_page": FIRST + n * max(1, n_pages // 4)}
        for n in range(min(4, max(3, n_pages // 8)))
    ]
    seen, uniq = set(), []
    for s in sections:
        if s["first_page"] in seen:
            continue
        seen.add(s["first_page"])
        uniq.append(s)

    return {
        "book_type": "teaching",
        "age_band": age_band,
        "toc_title": "What's Inside",
        "sections": uniq,
        "pages": pages,
    }


# ------------------------------------------------- valid-instance helpers
# The samples below are searched, not written by hand. A hand-written sample
# passes the schema and then fails the content lint the moment a path leaves
# the grid or a "find the bug" program happens to work -- which is exactly
# the failure this release is about, reproduced offline.
_DIRS = list(_DIRECTIONS)
_CMDS = list(_COMMANDS)


def _path_in(rng: random.Random, size: int, start: tuple[int, int],
             n: int) -> list[str]:
    for _ in range(400):
        steps = [rng.choice(_DIRS) for _ in range(n)]
        if not logic.off_grid(logic.walk(start, steps), size):
            return steps
    return ["right"] * min(n, size - 1)


def _icons(rng: random.Random, n: int) -> list[str]:
    return rng.sample(icons.names(), n)


def _flagged(rng: random.Random, n: int, key: str) -> list[dict]:
    """n items with distinct icons and both flag values present."""
    picks = _icons(rng, n)
    flags = [True, False] + [bool(rng.getrandbits(1)) for _ in range(n - 2)]
    rng.shuffle(flags)
    return [{"icon": ic, key: fl} for ic, fl in zip(picks, flags)]


def _block(name: str, i: int, rng: random.Random, niche: str) -> dict:
    icon = rng.choice(icons.names())
    n = 3 + (i % 6)
    if name == "explain":
        return {"block": "explain", "heading": f"About {niche.title()}",
                "body": LONG if i % 9 == 0 else
                        "Look at the group. Count each one. Write the number you find.",
                "highlight": "Start on the left!"}
    if name == "example":
        return {"block": "example", "heading": "Watch This One",
                "prompt": f"{n} + {n + 1} = ?",
                "steps": [f"Count out {n}.", f"Now add {n + 1} more.",
                          "Count the whole group."],
                "result": f"{n} + {n + 1} = {2 * n + 1}"}
    if name == "count-objects":
        return {"block": "count-objects", "heading": "Count and Write",
                "instruction": "How many do you see?",
                "groups": [{"icon": icon, "count": 4 + (i % 8), "label": "How many?"},
                           {"icon": rng.choice(icons.names()), "count": 3 + (i % 5),
                            "label": "And these?"}]}
    if name == "problem-grid":
        cnt = 6 if i % 2 else 4
        return {"block": "problem-grid", "heading": "Your Turn!",
                "instruction": "Solve each one.",
                "problems": [f"{a} + {a + i % 7} =" for a in range(10, 10 + cnt)],
                "answer_lines": 1}
    if name == "match-columns":
        return {"block": "match-columns", "heading": "Draw a Line",
                "instruction": "Match each one to its pair.",
                "left": [str(x) for x in range(1, 5)],
                "right": ["one", "two", "three", "four"]}
    if name == "sequence-fill":
        return {"block": "sequence-fill", "heading": "What Comes Next?",
                "instruction": "Fill in the missing numbers.",
                "sequences": [{"items": ["2", "4", None, "8", None]},
                              {"items": ["5", None, "15", "20", None]}]}
    if name == "trace":
        return {"block": "trace", "heading": "Trace It",
                "instruction": "Trace each shape, then try one on your own.",
                "lines": [{"text": "1 2 3"}, {"text": "4 5 6"}]}
    if name == "sort-boxes":
        return {"block": "sort-boxes", "heading": "Sort Them Out",
                "instruction": "Write each word in the right box.",
                "left_label": "Even", "right_label": "Odd",
                "items": ["2", "7", "10", "13", "4", "9"]}
    if name == "read-passage":
        return {"block": "read-passage", "heading": "Read and Answer",
                "passage": LONG if i % 5 == 0 else
                           "Sam had six apples. He gave two to his sister. "
                           "Then he found three more under the tree.",
                "questions": ["How many apples did Sam start with?",
                              "How many does he have now?"],
                "answer_lines": 1}
    if name == "draw-frame":
        return {"block": "draw-frame", "heading": "Draw It",
                "instruction": f"Draw something that shows {niche}.",
                "frame_label": "My drawing"}
    if name == "mini-review":
        return {"block": "mini-review", "heading": "Look How Far You Came",
                "badge": "Great Job!",
                "recap": "You counted, you added, and you checked your work.",
                "questions": ["Which page was easiest?", "Which one took longest?"],
                "answer_lines": 2}
    if name == "tip-callout":
        return {"block": "tip-callout", "heading": "Remember",
                "tip": "Count slowly and point at each one as you go.",
                "icon": "lightbulb"}
    if name == "maze-path":
        return {"block": "maze-path", "heading": "Find the Way",
                "goal": f"Help the {icon} reach the prize!",
                "size": 6 + (i % 4), "start_icon": icon,
                "end_icon": rng.choice(icons.names()), "seed": i * 17 + 3}
    if name == "spot-the-difference":
        alt = rng.choice([x for x in icons.names() if x != icon])
        return {"block": "spot-the-difference", "heading": "Spot the Swaps",
                "instruction": "Circle the ones that changed.",
                "icon": icon, "count": 10, "changed": 2, "alt_icon": alt}
    if name == "code-breaker":
        key = [{"symbol": s, "value": v} for s, v in
               # ASCII only. Comic Neue has no glyph for the geometric
               # shapes, so Chromium substituted DejaVu Sans for them and
               # embedded a second font in the interior.
               [("@", "C"), ("#", "A"), ("+", "T"),
                ("=", "S"), ("%", "O")]]
        return {"block": "code-breaker", "heading": "Crack the Code",
                "instruction": "Use the key to decode the word.",
                "key": key, "answer": "CAT" if i % 2 else "COAT",
                "reveal": "It's an animal!" if i % 2 else "It's something you wear!"}
    if name == "build-a-story":
        return {"block": "build-a-story", "heading": "Write Your Own",
                "instruction": "Fill in the blanks with your own words.",
                "template": ("Once there was a {} who loved to {}. Every "
                             "day it would count to {} and then go find a "
                             "{}."),
                "blanks": ["silly animal", "silly action", "a number", "a place"]}
    if name == "spinner-choice":
        return {"block": "spinner-choice", "heading": "Give It a Spin",
                "segments": [{"icon": rng.choice(icons.names()), "label": str(x)}
                             for x in range(1, 5 + (i % 4))],
                "prompt": "Spin and solve one on your page.", "answer_lines": 1}

    # ------------------------------------------------------ coding: 4-6
    if name == "sequence-cards":
        size = 4
        start = (0, size - 1)
        steps = _path_in(rng, size, start, 3 + (i % 2))
        return {"block": "sequence-cards", "heading": "Get There in Order",
                "instruction": "Number the cards so the robot reaches the flag.",
                "goal_text": "Reach the flag", "character": "bot",
                "size": size, "start": list(start),
                "goal": list(logic.end_cell(start, steps)),
                "steps": steps, "seed": i * 31 + 5}
    if name == "follow-the-arrows":
        size = 4
        start = (0, 0)
        return {"block": "follow-the-arrows", "heading": "Where Do You Land?",
                "instruction": "Follow the arrows. Mark where you stop.",
                "size": size, "start": list(start),
                "steps": _path_in(rng, size, start, 3 + (i % 3)),
                "character": "bot"}
    if name == "debug-the-path":
        size = 4
        start = (0, 0)
        for _ in range(200):
            steps = _path_in(rng, size, start, 4)
            bad = rng.randrange(len(steps))
            fix = rng.choice([d for d in _DIRS if d != steps[bad]])
            fixed = steps[:bad] + [fix] + steps[bad + 1:]
            goal = logic.end_cell(start, fixed)
            if (logic.off_grid(logic.walk(start, fixed), size)
                    or logic.end_cell(start, steps) == goal):
                continue
            return {"block": "debug-the-path", "heading": "Find the Wrong Step",
                    "instruction": "One arrow is wrong. Circle it.",
                    "size": size, "start": list(start), "goal": list(goal),
                    "steps": steps, "bad_index": bad, "character": "bot"}
    if name == "pattern-repeat":
        return {"block": "pattern-repeat", "heading": "Keep It Going",
                "instruction": "Draw the pictures that come next.",
                "unit": _icons(rng, 2), "repeats": 2 + (i % 3),
                "blanks": 2}
    if name == "same-or-different-path":
        size = 4
        start = (1, 2)
        a = _path_in(rng, size, start, 3)
        b = a[::-1] if i % 2 else _path_in(rng, size, start, 3)
        # A reversed path is not automatically a legal one: reversing the
        # order of the moves does not reverse the route.
        for _ in range(50):
            if b != a and not logic.off_grid(logic.walk(start, b), size):
                break
            b = _path_in(rng, size, start, 3)
        return {"block": "same-or-different-path", "heading": "Same Place?",
                "instruction": "Do both paths end on the same square?",
                "size": size, "start": list(start),
                "path_a": a, "path_b": b, "character": "bot"}
    if name == "maze-arrows":
        return {"block": "maze-arrows", "heading": "Maze Time",
                "instruction": "Trace a path from the robot to the flag.",
                "size": 5, "seed": i * 13 + 7, "character": "bot"}
    if name == "sort-by-rule":
        return {"block": "sort-by-rule", "heading": "Sort the Pictures",
                "instruction": "Write each number in the right box.",
                "rule": "Things you can eat", "items": _flagged(rng, 8, "fits"),
                "bin_yes": "Can eat", "bin_no": "Cannot eat"}
    if name == "count-the-steps":
        return {"block": "count-the-steps", "heading": "Count Each Way",
                "instruction": "How many arrows point each way?",
                "steps": [rng.choice(_DIRS) for _ in range(4 + (i % 4))],
                "character": "bot"}
    if name == "what-comes-next":
        unit = _icons(rng, 2)
        return {"block": "what-comes-next", "heading": "What Comes Next?",
                "instruction": "Draw or name what comes next.",
                "pattern": (unit * 4)[:6], "blanks": 1}
    if name == "match-action-result":
        pool = _icons(rng, 8)
        pairs = [{"action_icon": pool[j], "action_label": "Do this",
                  "result_icon": pool[j + 4]} for j in range(4)]
        return {"block": "match-action-result", "heading": "Match It Up",
                "instruction": "Draw a line from each action to what it does.",
                "pairs": pairs}
    if name == "odd-one-out":
        rows = []
        # Distinct silhouettes, not just distinct names: these print at
        # about 0.3in in black and white.
        shapes = ["star", "heart", "circle", "triangle", "square", "diamond",
                  "hexagon", "flag", "key", "bell", "leaf", "apple"]
        for r in range(2 + (i % 2)):
            same, odd = rng.sample(shapes, 2)
            items = [same] * 3
            items[(i + r) % 3] = odd
            rows.append({"items": items, "odd_index": (i + r) % 3})
        return {"block": "odd-one-out", "heading": "Spot the Odd One",
                "instruction": "Circle the one that does not belong.",
                "rows": rows}
    if name == "build-the-order":
        steps = [{"icon": "sun", "text": "Wake up"},
                 {"icon": "backpack", "text": "Get dressed"},
                 {"icon": "bus", "text": "Go to school"}]
        rng.shuffle(steps)
        return {"block": "build-the-order", "heading": "Put It in Order",
                "instruction": "Number the steps 1, 2, 3.", "steps": steps}
    if name == "loop-count":
        return {"block": "loop-count", "heading": "Loop It",
                "instruction": "How many claps in all?",
                "icon": rng.choice(icons.names()), "action_label": "Clap once",
                "times": 3 + (i % 4), "answer_lines": 1}
    if name == "path-choice":
        size = 4
        start = (0, 0)
        for _ in range(200):
            a = _path_in(rng, size, start, 4)
            goal = logic.end_cell(start, a)
            b = _path_in(rng, size, start, 3)
            if logic.end_cell(start, b) != goal and goal != start:
                return {"block": "path-choice", "heading": "Which Path Works?",
                        "instruction": "Circle the path that reaches the flag.",
                        "size": size, "start": list(start), "goal": list(goal),
                        "path_a": a, "path_b": b, "character": "bot"}
    if name == "celebrate-done":
        return {"block": "celebrate-done", "icon": "award",
                "message": "You finished this section. Great work!"}

    # ----------------------------------------------------- coding: 7-12
    if name in ("command-sequence", "predict-output"):
        size = 5
        start = (2, 3)
        facing = rng.choice(_DIRS)
        for _ in range(300):
            cmds = [rng.choice(_CMDS) for _ in range(3 + (i % 3))]
            states = logic.run(start, facing, cmds)
            if not logic.off_grid([(x, y) for x, y, _ in states], size):
                break
        else:
            cmds = ["turn-left", "turn-right", "turn-left"]
        if name == "command-sequence":
            return {"block": "command-sequence", "heading": "Run the Commands",
                    "instruction": "Where does the robot stop?",
                    "size": size, "start": list(start), "facing": facing,
                    "commands": cmds, "character": "bot", "answer_lines": 1}
        return {"block": "predict-output", "heading": "Predict the Ending",
                "instruction": "Do not walk it. Say where it stops.",
                "size": size, "start": list(start), "facing": facing,
                "commands": cmds, "character": "bot"}
    if name == "loop-block":
        return {"block": "loop-block", "heading": "Count the Loop",
                "instruction": "How many commands run in all?",
                "times": 2 + (i % 4),
                "commands": [rng.choice(_CMDS) for _ in range(1 + (i % 2))],
                "answer_lines": 1}
    if name == "bug-hunt":
        size, start = 5, (2, 2)
        facing = rng.choice(_DIRS)
        for _ in range(300):
            cmds = [rng.choice(_CMDS) for _ in range(4 + (i % 3))]
            bad = rng.randrange(len(cmds))
            fix = rng.choice([c for c in _CMDS if c != cmds[bad]])
            fixed = cmds[:bad] + [fix] + cmds[bad + 1:]
            goal = logic.run(start, facing, fixed)[-1][:2]
            if logic.off_grid([goal], size):
                continue
            if logic.run(start, facing, cmds)[-1][:2] == goal:
                continue
            return {"block": "bug-hunt", "heading": "Find the Bug",
                    "instruction": "One command stops it reaching the flag.",
                    "size": size, "start": list(start), "facing": facing,
                    "goal_cell": list(goal), "commands": cmds,
                    "bad_index": bad, "character": "bot",
                    "answer_note": f"command {bad + 1}"}
    if name == "if-then-rule":
        return {"block": "if-then-rule", "heading": "If This, Then That",
                "instruction": "Tick every picture the rule applies to.",
                "condition": "it is a fruit", "then_action": "put it in the basket",
                "items": _flagged(rng, 6, "matches")}
    if name == "flowchart-fill":
        return {"block": "flowchart-fill", "heading": "Fill In the Step",
                "instruction": "Which step is missing?",
                "steps": ["Start", "Wake up", "?", "Go to school"],
                "blank_index": 2,
                "options": ["Get dressed", "Go to bed", "Turn off the light"],
                "answer_index": 0}
    if name == "algorithm-order":
        steps = ["Get the bread", "Add peanut butter", "Add jelly",
                 "Put the slices together"]
        rng.shuffle(steps)
        return {"block": "algorithm-order", "heading": "Order the Steps",
                "instruction": "Number these steps in the right order.",
                "goal": "Make a sandwich", "steps": steps}
    if name == "variable-box":
        return {"block": "variable-box", "heading": "Track the Value",
                "instruction": "Write the value after each step.",
                "label": "score", "start_value": 2 + (i % 3),
                "steps": [{"op": "add", "value": 2},
                          {"op": "add", "value": 3},
                          {"op": "subtract", "value": 1}]}
    if name == "compare-paths":
        return {"block": "compare-paths", "heading": "Which Way Is Shorter?",
                "instruction": "Which program uses fewer commands?",
                "goal": "Reach the flag",
                "path_a": [rng.choice(_CMDS) for _ in range(3)],
                "path_b": [rng.choice(_CMDS) for _ in range(5)],
                "answer_lines": 1}
    if name == "nested-loop":
        return {"block": "nested-loop", "heading": "Loops Inside Loops",
                "instruction": "How many moves happen in all?",
                "outer_times": 2 + (i % 2), "inner_times": 2 + (i % 3),
                "command": "forward", "answer_lines": 1}
    if name == "debug-the-loop":
        return {"block": "debug-the-loop", "heading": "Fix the Loop",
                "instruction": "Why does this loop go wrong? Write your answer.",
                "times": 4 + (i % 3),
                "commands": [rng.choice(_CMDS) for _ in range(1 + (i % 2))],
                "answer_note": "it repeats past the edge of the grid",
                "answer_lines": 2}
    if name == "condition-sort":
        return {"block": "condition-sort", "heading": "Sort by the Rule",
                "instruction": "Write each number under Yes or No.",
                "condition": "it has wings", "items": _flagged(rng, 8, "matches"),
                "path_yes": "Flies", "path_no": "Does not fly"}
    if name == "write-the-code":
        size, start = 5, (0, 4)
        return {"block": "write-the-code", "heading": "Write Your Own Code",
                "instruction": "Write commands that reach the flag.",
                "goal": "Get the robot to the flag", "size": size,
                "start": list(start), "goal_cell": [3, 1], "facing": "up",
                "character": "bot", "word_bank": list(_COMMANDS)}
    if name == "trace-the-flowchart":
        return {"block": "trace-the-flowchart", "heading": "Follow the Chart",
                "instruction": "Trace the path and write the ending.",
                "steps": ["Start", "Check the weather"],
                "decision": "Is it raining?",
                "yes_path": "Bring an umbrella", "no_path": "Wear sunglasses"}
    if name == "code-review":
        return {"block": "code-review", "heading": "Does This Work?",
                "instruction": "Read the code. Does it reach the goal?",
                "commands": [rng.choice(_CMDS) for _ in range(3 + (i % 3))],
                "reaches_goal": bool(i % 2),
                "answer_note": "the last turn faces the wrong way"}

    # ------------------------------------------------ reasoning + puzzles
    if name == "matrix-reasoning":
        return {"block": "matrix-reasoning", "heading": "Which One Fits?",
                "instruction": "Each picture appears once in every row and "
                               "column. Circle the missing one.",
                "symbols": _icons(rng, 3), "seed": i * 7 + 11}
    if name == "analogy-pairs":
        qs = [{"a": "big", "b": "small", "c": "tall",
               "options": ["short", "wide", "heavy"], "answer_index": 0},
              {"a": "day", "b": "night", "c": "hot",
               "options": ["warm", "cold", "sunny"], "answer_index": 1}]
        return {"block": "analogy-pairs", "heading": "Finish the Pair",
                "instruction": "Circle the word that finishes each pair.",
                "questions": qs}
    if name == "true-or-false":
        return {"block": "true-or-false", "heading": "True or False?",
                "instruction": "Circle T or F for each one.",
                "statements": [
                    {"text": "A week has seven days.", "true": True},
                    {"text": "A triangle has four sides.", "true": False},
                    {"text": "Ten is more than nine.", "true": True},
                    {"text": "The sun comes up at night.", "true": False}]}
    if name == "venn-sort":
        return {"block": "venn-sort", "heading": "Where Does It Go?",
                "instruction": "Write each word in the right part of the rings.",
                "left_label": "Has wings", "right_label": "Lives in water",
                "items": [{"text": "duck", "region": "both"},
                          {"text": "eagle", "region": "left"},
                          {"text": "fish", "region": "right"},
                          {"text": "bat", "region": "left"},
                          {"text": "frog", "region": "right"}]}
    if name == "logic-grid":
        return {"block": "logic-grid", "heading": "Who Picked What?",
                "instruction": "Use the clues. Tick one box in every row.",
                "category_names": "Child", "category_things": "Pet",
                "names": ["Ana", "Ben", "Cara"],
                "things": ["cat", "dog", "fish"], "seed": i * 5 + 3}
    if name == "logic-story":
        return {"block": "logic-story", "heading": "Think It Through",
                "passage": ("Mia has more marbles than Leo. Leo has more "
                            "than Sam. Sam has six marbles and Leo has "
                            "nine."),
                "questions": ["Who has the most marbles?",
                              "Could Mia have eight marbles? Why not?"],
                "answers": ["Mia", "no, she has more than nine"],
                "answer_lines": 2}
    if name == "number-pyramid":
        return {"block": "number-pyramid", "heading": "Build the Pyramid",
                "instruction": "Add the two below to fill each box.",
                "base": [1 + (i % 4), 2 + (i % 3), 3, 2]}
    if name == "magic-square":
        return {"block": "magic-square", "heading": "Make Every Line Match",
                "instruction": "Fill the empty boxes.", "seed": i * 9 + 2}
    if name == "mini-sudoku":
        return {"block": "mini-sudoku", "heading": "Mini Sudoku",
                "instruction": "Every row, column and small box holds 1 to 4.",
                "clues": 8, "seed": i * 11 + 4}
    if name == "symbol-equation":
        a, b = _icons(rng, 2)
        return {"block": "symbol-equation", "heading": "Picture Algebra",
                "instruction": "What is each picture worth?",
                "icon_a": a, "icon_b": b, "seed": i * 3 + 1}
    if name == "balance-scale":
        a, b = _icons(rng, 2)
        return {"block": "balance-scale", "heading": "Balance It",
                "instruction": "How many small ones balance the big one?",
                "icon_big": a, "icon_small": b, "seed": i * 6 + 8}
    if name == "function-machine":
        return {"block": "function-machine", "heading": "The Number Machine",
                "instruction": "Work out the rule, then fill the gaps.",
                "op": "add", "value": 3 + (i % 4),
                "inputs": [1, 4, 7, 10][:3 + (i % 2)],
                "blanks": 1, "hide_rule": bool(i % 2)}
    if name == "count-and-compare":
        a, b = _icons(rng, 2)
        return {"block": "count-and-compare", "heading": "Which Has More?",
                "instruction": "Count each row. Circle the row with more.",
                "groups": [{"icon": a, "count": 4 + (i % 3)},
                           {"icon": b, "count": 7 + (i % 3)}]}
    if name == "word-search":
        return {"block": "word-search", "heading": "Find the Words",
                "instruction": "Words go across, down and diagonally.",
                "words": ["CAT", "DOG", "BIRD", "FISH"], "size": 9,
                "seed": i * 17 + 6}
    if name == "mirror-draw":
        return {"block": "mirror-draw", "heading": "Finish the Picture",
                "instruction": "Draw the other half so both sides match.",
                "size": 6, "seed": i * 21 + 9}

def write_pages(plan: dict, niche: str, seed: int = 11) -> list[dict]:
    rng = random.Random(seed)
    return [
        {"page": entry["page"],
         "blocks": [_block(b, i, rng, niche) for b in entry["blocks"]]}
        for i, entry in enumerate(plan["pages"])
    ]


def write_intro(niche: str, title: str) -> dict:
    return {
        "heading": "Welcome!",
        "paragraphs": [
            f"This book is all about {niche}. Every page gives you something to "
            f"do, not just something to read.",
            "Work through it in order. Each page builds on the one before, so by "
            "the end you will be doing things that looked hard on day one.",
        ],
    }
