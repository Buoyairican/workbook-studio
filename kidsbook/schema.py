"""JSON schemas and the post-hoc plan check.

Validation is free and instant, so it happens on every model output. A stage-2
schema failure retries that one batch of 8 pages, never the whole book.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from jsonschema import Draft202012Validator

from . import budget
from . import config as C
from .profiles import ALL_BLOCKS, EXPANDABLE

BOOK_TYPES = ["activity", "teaching", "reference", "early-learning"]
AGE_BANDS = ["4-6", "7-9", "10-12"]


@dataclass(frozen=True)
class BlockLimits:
    """Per-trim payload sizes for content blocks."""
    problems_max: int = 9
    match_max: int = 5
    sort_items_max: int = 8
    sequences_max: int = 4
    trace_lines_max: int = 6
    count_groups_max: int = 3
    passage_max_chars: int = 600
    explain_max_chars: int = 400


TRIM_LIMITS: dict[str, BlockLimits] = {
    "6x9": BlockLimits(),
    # These were sized when an 8.5x11 page carried two blocks. It now carries
    # three or four, so per-block space is close to 6x9 again; only the
    # width-driven blocks (a wider grid, a longer writing line) keep a bump.
    "8.5x11": BlockLimits(
        problems_max=12,
        match_max=6,
        sort_items_max=10,
        sequences_max=5,
        trace_lines_max=6,
        count_groups_max=3,
        passage_max_chars=650,
        explain_max_chars=450,
    ),
}


def limits_for_trim(trim_label: str) -> BlockLimits:
    return TRIM_LIMITS.get(trim_label, BlockLimits())


# ------------------------------------------------------------- stage 1 plan
def _plan_schema(bpp: tuple[int, int]) -> dict[str, Any]:
    """The plan schema for a given blocks-per-page range. 6x9 books are 1 to
    2; 8.5x11 books are 3 to 4, because the page is 78% bigger and a two-block
    payload cannot fill it however the renderer is tuned. Which count a given
    page may use is decided by `budget.check`, not by the schema — 6x9 allows
    a solo page only because a handful of blocks (mazes, grids, spinners) are
    page-sized on their own; the budget floor rejects any smaller block that
    tries to stand alone."""
    schema = copy.deepcopy(PLAN_SCHEMA)
    blocks = schema["properties"]["pages"]["items"]["properties"]["blocks"]
    blocks["minItems"], blocks["maxItems"] = bpp
    return schema


PLAN_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["book_type", "age_band", "toc_title", "sections", "pages"],
    "additionalProperties": False,
    "properties": {
        "book_type": {"enum": BOOK_TYPES},
        "age_band": {"enum": AGE_BANDS},
        "toc_title": {"type": "string", "minLength": 3, "maxLength": 60},
        "sections": {
            "type": "array",
            "minItems": 3,
            "maxItems": 16,
            "items": {
                "type": "object",
                "required": ["title", "first_page"],
                "additionalProperties": False,
                "properties": {
                    "title": {"type": "string", "minLength": 2, "maxLength": 70},
                    "first_page": {"type": "integer", "minimum": 5},
                },
            },
        },
        "pages": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["page", "blocks", "skill", "difficulty", "brief"],
                "additionalProperties": False,
                "properties": {
                    "page": {"type": "integer", "minimum": 5},
                    "blocks": {
                        "type": "array",
                        # Placeholders: _plan_schema() overwrites both from the
                        # trim's blocks_per_page range before validating.
                        "minItems": 1,
                        "maxItems": 2,
                        "items": {"enum": ALL_BLOCKS},
                    },
                    "skill": {"type": "string", "minLength": 3, "maxLength": 120},
                    "difficulty": {"type": "integer", "minimum": 1, "maximum": 5},
                    "icons": {"type": "array", "maxItems": 4,
                              "items": {"type": "string"}},
                    "brief": {"type": "string", "minLength": 5, "maxLength": 300},
                },
            },
        },
    },
}

# ---------------------------------------------------------- stage 2 content
_HEAD = {
    "heading": {"type": "string", "minLength": 1, "maxLength": 60},
    "label": {"type": "string", "maxLength": 24},
    "instruction": {"type": "string", "maxLength": 160},
}
_ANSWER_LINES = {"type": "integer", "minimum": 1, "maximum": 3}

# Shared vocabularies for the coding blocks. Keeping these as closed enums
# (rather than free-text commands) means every renderer can draw a
# consistent arrow/label for a given value, and a lint check can compute
# where a sequence actually ends up -- neither is possible if the model is
# free to invent its own verb for "turn left".
_DIRECTIONS = ("up", "down", "left", "right")
_COMMANDS = ("forward", "turn-left", "turn-right")


# Icon names are a closed enum, not a free string.
#
# This is the fix for the two pages that printed as rows of identical empty
# circles. `icons.resolve()` falls back to `circle` for a name the library
# does not have, which is right for a renderer -- a broken <use> is worse --
# but it meant a batch where the writer invented plausible names ("robot",
# "arrow_up", "shape1") rendered as a puzzle with no distinguishable pieces
# and nothing anywhere reported a problem. An enum makes that batch fail
# validation instead, naming the field and the bad value.
def _icon_names() -> list[str]:
    from . import icons
    return icons.names()


_ICON = {"enum": _icon_names()}


def _icon_list(lo: int, hi: int) -> dict:
    return {"type": "array", "minItems": lo, "maxItems": hi, "items": dict(_ICON)}


# Field names that carry a single icon, anywhere in any block schema.
_ICON_KEYS = {
    "icon", "alt_icon", "character", "start_icon", "end_icon",
    "action_icon", "result_icon", "icon_a", "icon_b", "icon_big",
    "icon_small",
}
# Field names that carry a list of icons.
_ICON_ARRAY_KEYS = {"unit", "pattern", "symbols"}


def _enforce_icons(node, key: str | None = None):
    """Replace every icon-shaped string field with the enum, recursively.

    Done as a pass over the built schemas rather than by hand at each of the
    thirty-odd sites, because doing it by hand is exactly how the field list
    in `blocks.icons_used` fell out of date and started dropping symbols.
    """
    if isinstance(node, dict):
        if key in _ICON_KEYS and node.get("type") == "string":
            return dict(_ICON)
        if key in _ICON_ARRAY_KEYS and node.get("type") == "array":
            node = dict(node)
            node["items"] = dict(_ICON)
            return node
        return {k: _enforce_icons(v, k if k not in ("properties", "items")
                                  else key)
                for k, v in node.items()}
    if isinstance(node, list):
        return [_enforce_icons(v, key) for v in node]
    return node


# A [column, row] cell reference. Bounds against `size` cannot be expressed
# in JSON Schema, so `logic.validate_block` checks them.
_CELL = {"type": "array", "minItems": 2, "maxItems": 2,
         "items": {"type": "integer", "minimum": 0, "maximum": 5}}
_SEED = {"type": "integer", "minimum": 0, "maximum": 999999}

# Answer-key text. Never rendered on the page -- it exists so the author can
# print an answer key and so a reviewer can see what the page is asking.
_ANSWER_NOTE = {"type": "string", "maxLength": 100}

_FLAGGED_ITEM = {
    "type": "object",
    "required": ["icon", "matches"],
    "additionalProperties": False,
    "properties": {
        "icon": {"type": "string"},
        "matches": {"type": "boolean"},
    },
}


def _blk(name: str, required: list[str], props: dict) -> dict:
    return {
        "type": "object",
        "required": ["block"] + required,
        "additionalProperties": False,
        "properties": {"block": {"const": name}, **_HEAD, **props},
    }


def _build_block_schemas(lim: BlockLimits) -> list[dict]:
    return [
        _blk("explain", ["heading", "body"], {
            "body": {"type": "string", "minLength": 10,
                     "maxLength": lim.explain_max_chars},
            "highlight": {"type": "string", "maxLength": 120},
        }),
        _blk("example", ["heading", "steps"], {
            "prompt": {"type": "string", "maxLength": 120},
            "steps": {"type": "array", "minItems": 2, "maxItems": 4,
                      "items": {"type": "string", "maxLength": 120}},
            "result": {"type": "string", "maxLength": 120},
        }),
        _blk("count-objects", ["heading", "groups"], {
            "groups": {
                "type": "array", "minItems": 1,
                "maxItems": lim.count_groups_max,
                "items": {
                    "type": "object",
                    "required": ["icon", "count"],
                    "additionalProperties": False,
                    "properties": {
                        "icon": {"type": "string"},
                        "count": {"type": "integer", "minimum": 1, "maximum": 20},
                        "label": {"type": "string", "maxLength": 40},
                    },
                },
            },
        }),
        _blk("problem-grid", ["heading", "problems"], {
            "problems": {"type": "array", "minItems": 4,
                         "maxItems": lim.problems_max,
                         "items": {"type": "string", "maxLength": 40}},
            "answer_lines": _ANSWER_LINES,
        }),
        _blk("match-columns", ["heading", "left", "right"], {
            "left": {"type": "array", "minItems": 3,
                     "maxItems": lim.match_max,
                     "uniqueItems": True,
                     "items": {"type": "string", "maxLength": 40}},
            "right": {"type": "array", "minItems": 3,
                      "maxItems": lim.match_max,
                      "uniqueItems": True,
                      "items": {"type": "string", "maxLength": 40}},
        }),
        _blk("sequence-fill", ["heading", "sequences"], {
            "sequences": {
                "type": "array", "minItems": 1,
                "maxItems": lim.sequences_max,
                "items": {
                    "type": "object",
                    "required": ["items"],
                    "additionalProperties": False,
                    "properties": {
                        "items": {
                            "type": "array", "minItems": 3, "maxItems": 10,
                            "items": {"type": ["string", "null"], "maxLength": 12},
                        }
                    },
                },
            },
        }),
        _blk("trace", ["heading", "lines"], {
            "lines": {
                "type": "array", "minItems": 1,
                "maxItems": lim.trace_lines_max,
                "items": {
                    "type": "object",
                    "required": ["text"],
                    "additionalProperties": False,
                    "properties": {
                        "text": {"type": "string", "minLength": 1, "maxLength": 24},
                    },
                },
            },
        }),
        _blk("sort-boxes", ["heading", "left_label", "right_label", "items"], {
            "left_label": {"type": "string", "maxLength": 28},
            "right_label": {"type": "string", "maxLength": 28},
            "items": {"type": "array", "minItems": 4,
                      "maxItems": lim.sort_items_max,
                      "uniqueItems": True,
                      "items": {"type": "string", "maxLength": 24}},
        }),
        _blk("read-passage", ["heading", "passage", "questions"], {
            "passage": {"type": "string", "minLength": 20,
                        "maxLength": lim.passage_max_chars},
            "questions": {"type": "array", "minItems": 2, "maxItems": 3,
                          "items": {"type": "string", "maxLength": 120}},
            "answer_lines": _ANSWER_LINES,
        }),
        _blk("draw-frame", ["heading", "instruction"], {
            "frame_label": {"type": "string", "maxLength": 40},
        }),
        _blk("mini-review", ["heading", "recap", "questions"], {
            "recap": {"type": "string", "minLength": 10, "maxLength": 300},
            "questions": {"type": "array", "minItems": 2, "maxItems": 2,
                          "items": {"type": "string", "maxLength": 120}},
            "badge": {"type": "string", "maxLength": 24},
            "answer_lines": _ANSWER_LINES,
        }),
        _blk("tip-callout", ["tip"], {
            "tip": {"type": "string", "minLength": 5, "maxLength": 220},
            "icon": {"type": "string"},
        }),
        _blk("maze-path", ["heading", "goal", "size"], {
            "goal": {"type": "string", "maxLength": 60},
            "size": {"type": "integer", "minimum": 5, "maximum": 9},
            "start_icon": {"type": "string"},
            "end_icon": {"type": "string"},
            "seed": {"type": "integer", "minimum": 0, "maximum": 999999},
        }),
        _blk("spot-the-difference",
             ["heading", "icon", "count", "changed", "alt_icon"], {
            "instruction": {"type": "string", "maxLength": 160},
            "icon": {"type": "string"},
            "count": {"type": "integer", "minimum": 6, "maximum": 16},
            "changed": {"type": "integer", "minimum": 1, "maximum": 4},
            "alt_icon": {"type": "string"},
        }),
        _blk("code-breaker", ["heading", "key", "answer"], {
            "instruction": {"type": "string", "maxLength": 160},
            "key": {
                "type": "array", "minItems": 3, "maxItems": 10,
                "items": {
                    "type": "object",
                    "required": ["symbol", "value"],
                    "additionalProperties": False,
                    "properties": {
                        # ASCII printable only. Comic Neue covers Latin-1
                        # and common punctuation and nothing else, so a
                        # star or a heart here does not print as a star --
                        # it silently pulls a whole second font into the
                        # interior for one glyph. Pictures come from the
                        # icon library; this field is for typed symbols.
                        "symbol": {"type": "string", "minLength": 1,
                                   "maxLength": 3, "pattern": r"^[!-~]+$"},
                        "value": {"type": "string", "maxLength": 3},
                    },
                },
            },
            "answer": {"type": "string", "minLength": 1, "maxLength": 20},
            "reveal": {"type": "string", "maxLength": 60},
        }),
        _blk("build-a-story", ["heading", "template", "blanks"], {
            "instruction": {"type": "string", "maxLength": 160},
            "template": {"type": "string", "minLength": 20, "maxLength": 500},
            "blanks": {
                "type": "array", "minItems": 3, "maxItems": 8,
                "items": {"type": "string", "maxLength": 24},
            },
        }),
        _blk("spinner-choice", ["heading", "segments", "prompt"], {
            "segments": {
                "type": "array", "minItems": 4, "maxItems": 8,
                "items": {
                    "type": "object",
                    "required": ["icon", "label"],
                    "additionalProperties": False,
                    "properties": {
                        "icon": {"type": "string"},
                        "label": {"type": "string", "maxLength": 24},
                    },
                },
            },
            "prompt": {"type": "string", "maxLength": 160},
            "answer_lines": _ANSWER_LINES,
        }),

        # ---------------------------------------------- coding, ages 4-6
        # Shared, tiny direction vocabulary; the model names a direction and
        # never draws one. Grids are [column, row] with row 0 at the top --
        # `logic.validate_block` rejects any path that leaves the grid, which
        # is what produced the 4x4 page with a car, one shaded square and two
        # routes that happened off the edge of the paper.
        _blk("sequence-cards",
             ["heading", "size", "start", "goal", "steps"], {
            "instruction": {"type": "string", "maxLength": 160},
            "size": {"type": "integer", "minimum": 3, "maximum": 5},
            "start": _CELL,
            "goal": _CELL,
            "goal_text": {"type": "string", "maxLength": 60},
            "character": {"type": "string"},
            "seed": _SEED,
            # In the CORRECT order. The renderer scrambles them and prints an
            # empty number box on each card; sending them pre-ordered and
            # pre-numbered is what made "put these cards in order" a page
            # with nothing to do.
            "steps": {
                "type": "array", "minItems": 3, "maxItems": 4,
                "items": {"enum": list(_DIRECTIONS)},
            },
        }),
        _blk("follow-the-arrows", ["heading", "size", "start", "steps"], {
            "instruction": {"type": "string", "maxLength": 160},
            "size": {"type": "integer", "minimum": 3, "maximum": 5},
            "start": _CELL,
            "steps": {
                "type": "array", "minItems": 2, "maxItems": 6,
                "items": {"enum": list(_DIRECTIONS)},
            },
            "character": {"type": "string"},
        }),
        _blk("debug-the-path",
             ["heading", "size", "start", "steps", "goal", "bad_index"], {
            "instruction": {"type": "string", "maxLength": 160},
            "size": {"type": "integer", "minimum": 3, "maximum": 5},
            "start": _CELL,
            "goal": _CELL,
            "steps": {
                "type": "array", "minItems": 3, "maxItems": 6,
                "items": {"enum": list(_DIRECTIONS)},
            },
            "bad_index": {"type": "integer", "minimum": 0, "maximum": 5},
            "character": {"type": "string"},
        }),
        _blk("pattern-repeat", ["heading", "unit", "repeats"], {
            "instruction": {"type": "string", "maxLength": 160},
            "unit": {"type": "array", "minItems": 2, "maxItems": 3,
                     "items": {"type": "string"}},
            "repeats": {"type": "integer", "minimum": 2, "maximum": 5},
            "blanks": {"type": "integer", "minimum": 1, "maximum": 3},
        }),
        _blk("same-or-different-path",
             ["heading", "size", "start", "path_a", "path_b"], {
            "instruction": {"type": "string", "maxLength": 160},
            "size": {"type": "integer", "minimum": 3, "maximum": 5},
            "start": _CELL,
            "path_a": {
                "type": "array", "minItems": 2, "maxItems": 5,
                "items": {"enum": list(_DIRECTIONS)},
            },
            "path_b": {
                "type": "array", "minItems": 2, "maxItems": 5,
                "items": {"enum": list(_DIRECTIONS)},
            },
            "character": {"type": "string"},
        }),
        _blk("maze-arrows", ["heading", "size", "seed"], {
            "instruction": {"type": "string", "maxLength": 160},
            "size": {"type": "integer", "minimum": 4, "maximum": 6},
            "seed": _SEED,
            "character": {"type": "string"},
        }),
        _blk("sort-by-rule", ["heading", "rule", "items"], {
            "instruction": {"type": "string", "maxLength": 160},
            "rule": {"type": "string", "maxLength": 80},
            "items": {
                "type": "array", "minItems": 6, "maxItems": 10,
                "items": {
                    "type": "object",
                    "required": ["icon", "fits"],
                    "additionalProperties": False,
                    "properties": {
                        "icon": {"type": "string"},
                        "fits": {"type": "boolean"},
                    },
                },
            },
            "bin_yes": {"type": "string", "maxLength": 20},
            "bin_no": {"type": "string", "maxLength": 20},
        }),
        _blk("count-the-steps", ["heading", "steps"], {
            "instruction": {"type": "string", "maxLength": 160},
            "steps": {
                "type": "array", "minItems": 2, "maxItems": 8,
                "items": {"enum": list(_DIRECTIONS)},
            },
            "character": {"type": "string"},
        }),
        _blk("what-comes-next", ["heading", "pattern", "blanks"], {
            "instruction": {"type": "string", "maxLength": 160},
            "pattern": {"type": "array", "minItems": 4, "maxItems": 8,
                        "items": {"type": "string"}},
            "blanks": {"type": "integer", "minimum": 1, "maximum": 2},
        }),
        _blk("match-action-result", ["heading", "pairs"], {
            "instruction": {"type": "string", "maxLength": 160},
            "pairs": {
                "type": "array", "minItems": 3, "maxItems": 5,
                "items": {
                    "type": "object",
                    "required": ["action_icon", "result_icon"],
                    "additionalProperties": False,
                    "properties": {
                        "action_icon": {"type": "string"},
                        "action_label": {"type": "string", "maxLength": 24},
                        "result_icon": {"type": "string"},
                        "result_label": {"type": "string", "maxLength": 24},
                    },
                },
            },
        }),
        _blk("odd-one-out", ["heading", "rows"], {
            "instruction": {"type": "string", "maxLength": 160},
            "rows": {
                "type": "array", "minItems": 2, "maxItems": 4,
                "items": {
                    "type": "object",
                    "required": ["items", "odd_index"],
                    "additionalProperties": False,
                    "properties": {
                        "items": _icon_list(3, 5),
                        "odd_index": {"type": "integer", "minimum": 0,
                                      "maximum": 4},
                    },
                },
            },
        }),
        _blk("build-the-order", ["heading", "steps"], {
            "instruction": {"type": "string", "maxLength": 160},
            "steps": {
                "type": "array", "minItems": 3, "maxItems": 4,
                "items": {
                    "type": "object",
                    "required": ["icon", "text"],
                    "additionalProperties": False,
                    "properties": {
                        "icon": {"type": "string"},
                        "text": {"type": "string", "maxLength": 40},
                    },
                },
            },
        }),
        _blk("loop-count", ["heading", "icon", "times"], {
            "instruction": {"type": "string", "maxLength": 160},
            "icon": {"type": "string"},
            "action_label": {"type": "string", "maxLength": 24},
            "times": {"type": "integer", "minimum": 2, "maximum": 6},
            "answer_lines": _ANSWER_LINES,
        }),
        _blk("path-choice",
             ["heading", "size", "start", "goal", "path_a", "path_b"], {
            "instruction": {"type": "string", "maxLength": 160},
            "size": {"type": "integer", "minimum": 3, "maximum": 5},
            "start": _CELL,
            "goal": _CELL,
            "path_a": {
                "type": "array", "minItems": 2, "maxItems": 5,
                "items": {"enum": list(_DIRECTIONS)},
            },
            "path_b": {
                "type": "array", "minItems": 2, "maxItems": 5,
                "items": {"enum": list(_DIRECTIONS)},
            },
            "character": {"type": "string"},
        }),
        _blk("celebrate-done", ["message"], {
            "message": {"type": "string", "minLength": 5, "maxLength": 160},
            "icon": {"type": "string"},
        }),

        # ---------------------------------------------- coding, ages 7-12
        # `facing` is required wherever `forward` appears. It was optional,
        # which meant the page drew a robot with no heading above a list of
        # commands that only mean something relative to one.
        _blk("command-sequence",
             ["heading", "size", "start", "facing", "commands"], {
            "instruction": {"type": "string", "maxLength": 160},
            "size": {"type": "integer", "minimum": 4, "maximum": 6},
            "start": _CELL,
            "facing": {"enum": list(_DIRECTIONS)},
            "commands": {
                "type": "array", "minItems": 3, "maxItems": 7,
                "items": {"enum": list(_COMMANDS)},
            },
            "character": {"type": "string"},
            "answer_lines": _ANSWER_LINES,
        }),
        _blk("loop-block", ["heading", "times", "commands"], {
            "instruction": {"type": "string", "maxLength": 160},
            "times": {"type": "integer", "minimum": 2, "maximum": 6},
            "commands": {
                "type": "array", "minItems": 1, "maxItems": 4,
                "items": {"enum": list(_COMMANDS)},
            },
            "answer_lines": _ANSWER_LINES,
        }),
        _blk("bug-hunt",
             ["heading", "size", "start", "facing", "goal_cell",
              "commands", "bad_index"], {
            "instruction": {"type": "string", "maxLength": 160},
            "size": {"type": "integer", "minimum": 4, "maximum": 6},
            "start": _CELL,
            "goal_cell": _CELL,
            "facing": {"enum": list(_DIRECTIONS)},
            "commands": {
                "type": "array", "minItems": 3, "maxItems": 7,
                "items": {"enum": list(_COMMANDS)},
            },
            "bad_index": {"type": "integer", "minimum": 0, "maximum": 6},
            "character": {"type": "string"},
            "answer_note": _ANSWER_NOTE,
        }),
        _blk("if-then-rule",
             ["heading", "condition", "then_action", "items"], {
            "instruction": {"type": "string", "maxLength": 160},
            "condition": {"type": "string", "maxLength": 60},
            "then_action": {"type": "string", "maxLength": 60},
            "items": {
                "type": "array", "minItems": 5, "maxItems": 8,
                "items": _FLAGGED_ITEM,
            },
        }),
        _blk("flowchart-fill",
             ["heading", "steps", "blank_index", "options", "answer_index"], {
            "instruction": {"type": "string", "maxLength": 160},
            "steps": {"type": "array", "minItems": 3, "maxItems": 5,
                      "items": {"type": "string", "maxLength": 40}},
            "blank_index": {"type": "integer", "minimum": 0, "maximum": 4},
            # Was `answer_hint`, which the renderer printed under the
            # flowchart -- the answer, on the question.
            "options": {"type": "array", "minItems": 3, "maxItems": 4,
                        "uniqueItems": True,
                        "items": {"type": "string", "maxLength": 40}},
            "answer_index": {"type": "integer", "minimum": 0, "maximum": 3},
        }),
        _blk("predict-output",
             ["heading", "size", "start", "facing", "commands"], {
            "instruction": {"type": "string", "maxLength": 160},
            "size": {"type": "integer", "minimum": 4, "maximum": 6},
            "start": _CELL,
            "facing": {"enum": list(_DIRECTIONS)},
            "commands": {
                "type": "array", "minItems": 3, "maxItems": 6,
                "items": {"enum": list(_COMMANDS)},
            },
            "character": {"type": "string"},
        }),
        _blk("algorithm-order", ["heading", "goal", "steps"], {
            "instruction": {"type": "string", "maxLength": 160},
            "goal": {"type": "string", "maxLength": 60},
            "steps": {"type": "array", "minItems": 3, "maxItems": 5,
                      "uniqueItems": True,
                      "items": {"type": "string", "maxLength": 50}},
        }),
        _blk("variable-box",
             ["heading", "label", "start_value", "steps"], {
            "instruction": {"type": "string", "maxLength": 160},
            "label": {"type": "string", "maxLength": 20},
            "start_value": {"type": "integer", "minimum": 0, "maximum": 20},
            # Structured, so the answer key is computable and a step that
            # drives the value negative is caught before it prints.
            "steps": {
                "type": "array", "minItems": 2, "maxItems": 5,
                "items": {
                    "type": "object",
                    "required": ["op", "value"],
                    "additionalProperties": False,
                    "properties": {
                        "op": {"enum": ["add", "subtract", "multiply"]},
                        "value": {"type": "integer", "minimum": 1,
                                  "maximum": 10},
                    },
                },
            },
        }),
        _blk("compare-paths", ["heading", "goal", "path_a", "path_b"], {
            "instruction": {"type": "string", "maxLength": 160},
            "goal": {"type": "string", "maxLength": 60},
            "path_a": {"type": "array", "minItems": 2, "maxItems": 8,
                       "items": {"enum": list(_COMMANDS)}},
            "path_b": {"type": "array", "minItems": 2, "maxItems": 8,
                       "items": {"enum": list(_COMMANDS)}},
            "answer_lines": _ANSWER_LINES,
        }),
        _blk("nested-loop",
             ["heading", "outer_times", "inner_times", "command"], {
            "instruction": {"type": "string", "maxLength": 160},
            "outer_times": {"type": "integer", "minimum": 2, "maximum": 4},
            "inner_times": {"type": "integer", "minimum": 2, "maximum": 4},
            "command": {"enum": list(_COMMANDS)},
            "answer_lines": _ANSWER_LINES,
        }),
        _blk("debug-the-loop",
             ["heading", "times", "commands", "answer_note"], {
            "instruction": {"type": "string", "maxLength": 160},
            "times": {"type": "integer", "minimum": 2, "maximum": 6},
            "commands": {"type": "array", "minItems": 1, "maxItems": 4,
                         "items": {"enum": list(_COMMANDS)}},
            "answer_note": _ANSWER_NOTE,
            "answer_lines": _ANSWER_LINES,
        }),
        _blk("condition-sort", ["heading", "condition", "items"], {
            "instruction": {"type": "string", "maxLength": 160},
            "condition": {"type": "string", "maxLength": 60},
            "items": {"type": "array", "minItems": 6, "maxItems": 10,
                      "items": _FLAGGED_ITEM},
            "path_yes": {"type": "string", "maxLength": 20},
            "path_no": {"type": "string", "maxLength": 20},
        }),
        _blk("write-the-code",
             ["heading", "goal", "size", "start", "goal_cell", "facing"], {
            "instruction": {"type": "string", "maxLength": 160},
            "goal": {"type": "string", "maxLength": 60},
            "size": {"type": "integer", "minimum": 4, "maximum": 6},
            "start": _CELL,
            "goal_cell": _CELL,
            "facing": {"enum": list(_DIRECTIONS)},
            "character": {"type": "string"},
            "word_bank": {"type": "array", "minItems": 3, "maxItems": 6,
                          "items": {"enum": list(_COMMANDS)}},
        }),
        _blk("trace-the-flowchart", ["heading", "steps", "decision"], {
            "instruction": {"type": "string", "maxLength": 160},
            "steps": {"type": "array", "minItems": 2, "maxItems": 4,
                      "items": {"type": "string", "maxLength": 40}},
            "decision": {"type": "string", "maxLength": 60},
            "yes_path": {"type": "string", "maxLength": 40},
            "no_path": {"type": "string", "maxLength": 40},
        }),
        _blk("code-review", ["heading", "commands", "reaches_goal"], {
            "instruction": {"type": "string", "maxLength": 160},
            "commands": {"type": "array", "minItems": 3, "maxItems": 6,
                         "items": {"enum": list(_COMMANDS)}},
            "reaches_goal": {"type": "boolean"},
            "answer_note": _ANSWER_NOTE,
        }),

        # ======================================== reasoning + puzzle blocks
        # Subject-independent: a phonics book and a coding book can both use
        # these. Several are GENERATED -- the model sends a seed and a couple
        # of icon names and `logic.py` builds and proves the puzzle, because
        # a model asked to invent a sudoku produces a grid with no solution
        # or with four of them.
        _blk("matrix-reasoning", ["heading", "symbols", "seed"], {
            "instruction": {"type": "string", "maxLength": 160},
            "symbols": {"type": "array", "minItems": 3, "maxItems": 4,
                        "uniqueItems": True, "items": {"type": "string"}},
            "seed": _SEED,
        }),
        _blk("analogy-pairs", ["heading", "questions"], {
            "instruction": {"type": "string", "maxLength": 160},
            "questions": {
                "type": "array", "minItems": 2, "maxItems": 4,
                "items": {
                    "type": "object",
                    "required": ["a", "b", "c", "options", "answer_index"],
                    "additionalProperties": False,
                    "properties": {
                        "a": {"type": "string", "maxLength": 24},
                        "b": {"type": "string", "maxLength": 24},
                        "c": {"type": "string", "maxLength": 24},
                        "options": {"type": "array", "minItems": 3,
                                    "maxItems": 4, "uniqueItems": True,
                                    "items": {"type": "string",
                                              "maxLength": 24}},
                        "answer_index": {"type": "integer", "minimum": 0,
                                         "maximum": 3},
                    },
                },
            },
        }),
        _blk("true-or-false", ["heading", "statements"], {
            "instruction": {"type": "string", "maxLength": 160},
            "statements": {
                "type": "array", "minItems": 4, "maxItems": 6,
                "items": {
                    "type": "object",
                    "required": ["text", "true"],
                    "additionalProperties": False,
                    "properties": {
                        "text": {"type": "string", "minLength": 4,
                                 "maxLength": 90},
                        "true": {"type": "boolean"},
                    },
                },
            },
        }),
        _blk("venn-sort",
             ["heading", "left_label", "right_label", "items"], {
            "instruction": {"type": "string", "maxLength": 160},
            "left_label": {"type": "string", "maxLength": 24},
            "right_label": {"type": "string", "maxLength": 24},
            "items": {
                "type": "array", "minItems": 5, "maxItems": 8,
                "items": {
                    "type": "object",
                    "required": ["text", "region"],
                    "additionalProperties": False,
                    "properties": {
                        "text": {"type": "string", "maxLength": 20},
                        "region": {"enum": ["left", "right", "both"]},
                    },
                },
            },
        }),
        _blk("logic-grid", ["heading", "names", "things", "seed"], {
            "instruction": {"type": "string", "maxLength": 160},
            "category_names": {"type": "string", "maxLength": 20},
            "category_things": {"type": "string", "maxLength": 20},
            "names": {"type": "array", "minItems": 3, "maxItems": 4,
                      "uniqueItems": True,
                      "items": {"type": "string", "maxLength": 14}},
            "things": {"type": "array", "minItems": 3, "maxItems": 4,
                       "uniqueItems": True,
                       "items": {"type": "string", "maxLength": 14}},
            "seed": _SEED,
        }),
        _blk("logic-story", ["heading", "passage", "questions", "answers"], {
            "passage": {"type": "string", "minLength": 40,
                        "maxLength": lim.passage_max_chars},
            "questions": {"type": "array", "minItems": 2, "maxItems": 3,
                          "items": {"type": "string", "maxLength": 120}},
            "answers": {"type": "array", "minItems": 2, "maxItems": 3,
                        "items": {"type": "string", "maxLength": 80}},
            "answer_lines": _ANSWER_LINES,
        }),
        _blk("number-pyramid", ["heading", "base"], {
            "instruction": {"type": "string", "maxLength": 160},
            "base": {"type": "array", "minItems": 3, "maxItems": 5,
                     "items": {"type": "integer", "minimum": 0,
                               "maximum": 20}},
        }),
        _blk("magic-square", ["heading", "seed"], {
            "instruction": {"type": "string", "maxLength": 160},
            "seed": _SEED,
        }),
        _blk("mini-sudoku", ["heading", "seed"], {
            "instruction": {"type": "string", "maxLength": 160},
            "symbols": {"type": "array", "minItems": 4, "maxItems": 4,
                        "uniqueItems": True, "items": {"type": "string"}},
            "clues": {"type": "integer", "minimum": 5, "maximum": 10},
            "seed": _SEED,
        }),
        _blk("symbol-equation", ["heading", "icon_a", "icon_b", "seed"], {
            "instruction": {"type": "string", "maxLength": 160},
            "icon_a": {"type": "string"},
            "icon_b": {"type": "string"},
            "seed": _SEED,
        }),
        _blk("balance-scale",
             ["heading", "icon_big", "icon_small", "seed"], {
            "instruction": {"type": "string", "maxLength": 160},
            "icon_big": {"type": "string"},
            "icon_small": {"type": "string"},
            "seed": _SEED,
        }),
        _blk("function-machine",
             ["heading", "op", "value", "inputs", "blanks"], {
            "instruction": {"type": "string", "maxLength": 160},
            "op": {"enum": ["add", "subtract", "multiply"]},
            "value": {"type": "integer", "minimum": 1, "maximum": 10},
            "inputs": {"type": "array", "minItems": 3, "maxItems": 5,
                       "uniqueItems": True,
                       "items": {"type": "integer", "minimum": 0,
                                 "maximum": 50}},
            "blanks": {"type": "integer", "minimum": 1, "maximum": 2},
            "hide_rule": {"type": "boolean"},
        }),
        _blk("count-and-compare", ["heading", "groups"], {
            "instruction": {"type": "string", "maxLength": 160},
            "groups": {
                "type": "array", "minItems": 2, "maxItems": 3,
                "items": {
                    "type": "object",
                    "required": ["icon", "count"],
                    "additionalProperties": False,
                    "properties": {
                        "icon": {"type": "string"},
                        "count": {"type": "integer", "minimum": 1,
                                  "maximum": 12},
                    },
                },
            },
        }),
        _blk("word-search", ["heading", "words", "seed"], {
            "instruction": {"type": "string", "maxLength": 160},
            "words": {"type": "array", "minItems": 4, "maxItems": 8,
                      "uniqueItems": True,
                      "items": {"type": "string", "minLength": 3,
                                "maxLength": 9, "pattern": "^[A-Za-z]+$"}},
            "size": {"type": "integer", "minimum": 8, "maximum": 12},
            "seed": _SEED,
        }),
        _blk("mirror-draw", ["heading", "size", "seed"], {
            "instruction": {"type": "string", "maxLength": 160},
            "size": {"type": "integer", "minimum": 5, "maximum": 8},
            "seed": _SEED,
        }),
    ]


def _build_block_schemas_checked(lim: BlockLimits) -> list[dict]:
    """Block schemas with every icon field narrowed to the real library."""
    return [_enforce_icons(s) for s in _build_block_schemas(lim)]


# Default schemas for backward compat (6x9)
BLOCK_SCHEMAS = _build_block_schemas_checked(BlockLimits())


def _build_batch_schema(lim: BlockLimits,
                        bpp: tuple[int, int] = (C.BLOCKS_PER_PAGE,
                                                C.BLOCKS_PER_PAGE)) -> dict[str, Any]:
    blocks = _build_block_schemas_checked(lim)
    page = {
        "type": "object",
        "required": ["page", "blocks"],
        "additionalProperties": False,
        "properties": {
            "page": {"type": "integer", "minimum": 5},
            "blocks": {
                "type": "array",
                "minItems": bpp[0],
                "maxItems": bpp[1],
                "items": {"oneOf": blocks},
            },
        },
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "required": ["pages"],
        "additionalProperties": False,
        "properties": {"pages": {"type": "array", "minItems": 1, "items": page}},
    }


PAGE_SCHEMA: dict[str, Any] = {
    # Not referenced anywhere in the pipeline -- kept because it reads like a
    # public constant. Bounds follow the default trim's range rather than a
    # hard-coded 2 so it cannot drift from the schemas that are actually used.
    "type": "object",
    "required": ["page", "blocks"],
    "additionalProperties": False,
    "properties": {
        "page": {"type": "integer", "minimum": 5},
        "blocks": {
            "type": "array",
            "minItems": C.blocks_per_page(C.DEFAULT_TRIM)[0],
            "maxItems": C.blocks_per_page(C.DEFAULT_TRIM)[1],
            "items": {"oneOf": BLOCK_SCHEMAS},
        },
    },
}

BATCH_SCHEMA: dict[str, Any] = _build_batch_schema(BlockLimits())

INTRO_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["heading", "paragraphs"],
    "additionalProperties": False,
    "properties": {
        "heading": {"type": "string", "minLength": 3, "maxLength": 60},
        "paragraphs": {"type": "array", "minItems": 2, "maxItems": 4,
                       "items": {"type": "string", "minLength": 20, "maxLength": 500}},
    },
}

def _selection_schema() -> dict:
    from .select import SELECTION_SCHEMA
    return SELECTION_SCHEMA


_VALIDATORS = {
    "plan": Draft202012Validator(PLAN_SCHEMA),
    "batch": Draft202012Validator(BATCH_SCHEMA),
    "intro": Draft202012Validator(INTRO_SCHEMA),
}


def _validator_for(kind: str) -> Draft202012Validator:
    if kind == "selection":
        # Imported lazily: select.py imports budget and profiles, which
        # import this module.
        return Draft202012Validator(_selection_schema())
    return _VALIDATORS[kind]


@lru_cache(maxsize=4)
def _batch_validator(trim_label: str) -> Draft202012Validator:
    lim = limits_for_trim(trim_label)
    return Draft202012Validator(
        _build_batch_schema(lim, C.blocks_per_page(trim_label)))


@lru_cache(maxsize=4)
def _plan_validator(trim_label: str) -> Draft202012Validator:
    return Draft202012Validator(_plan_schema(C.blocks_per_page(trim_label)))


class SchemaError(ValueError):
    pass


def validate(kind: str, data: Any, trim: str = C.DEFAULT_TRIM) -> None:
    if kind == "batch":
        v = _batch_validator(trim)
    elif kind == "plan":
        v = _plan_validator(trim)
    else:
        v = _validator_for(kind)
    errors = sorted(v.iter_errors(data), key=lambda e: list(e.path))
    if errors:
        lines = [f"  {'/'.join(str(p) for p in e.path) or '<root>'}: {e.message}"
                 for e in errors[:8]]
        raise SchemaError(f"{kind} JSON failed schema:\n" + "\n".join(lines))


# A block-pair that recurs too often reads as a template even when no two
# *sentences* repeat — the exact pattern the intro workbook this pipeline
# was built to avoid fell into (tip-callout + count-objects, over and over,
# in different words each time). The existing adjacent-repeat check catches
# only the most blatant case (the same pair twice in a row); this catches
# the pair showing up every third or fourth page for 80 pages straight.
#
# A flat percentage would over-constrain short books, where a small block
# whitelist (9 names at 4-6) forces reuse well before 80 pages. MIN_REPEATS
# is the floor below which a pair is never flagged regardless of book
# length or percentage; PATTERN_RATIO caps it as a share of the book once
# it is long enough for the floor to matter.
PATTERN_MIN_REPEATS = 4
PATTERN_RATIO = 0.30

BLOCK_MAX_RATIO = 0.18
BLOCK_MIN_REPEATS = 10


def _pattern_findings(pages: list[dict]) -> list[str]:
    from collections import Counter
    pair_pages: dict[tuple[str, str], list[int]] = {}
    block_pages: dict[str, list[int]] = {}
    for p in pages:
        pair = tuple(sorted(p["blocks"]))
        pair_pages.setdefault(pair, []).append(p["page"])
        for b in p["blocks"]:
            block_pages.setdefault(b, []).append(p["page"])

    problems: list[str] = []
    n = len(pages)
    limit = max(PATTERN_MIN_REPEATS, int(n * PATTERN_RATIO))
    for pair, page_nums in sorted(pair_pages.items(), key=lambda kv: -len(kv[1])):
        if len(page_nums) > limit:
            shown = ", ".join(str(x) for x in page_nums[:6])
            more = f" (+{len(page_nums) - 6} more)" if len(page_nums) > 6 else ""
            problems.append(
                f"the pair {' + '.join(pair)} is used on {len(page_nums)} "
                f"of {n} pages (max {limit}): pages {shown}{more} — spread "
                f"this skill across more block combinations so the book "
                f"does not read as one template repeated with new numbers"
            )

    block_limit = max(BLOCK_MIN_REPEATS, int(n * BLOCK_MAX_RATIO))
    for blk, page_nums in sorted(block_pages.items(), key=lambda kv: -len(kv[1])):
        if len(page_nums) > block_limit:
            problems.append(
                f"block {blk!r} appears on {len(page_nums)} of {n} pages "
                f"(max {block_limit}) — rotate through more block types"
            )
    return problems


# ------------------------------------------------------ plan constraint check
def check_plan(plan: dict, expected_pages: int, icon_names: set[str],
               whitelist: list[str], trim: str = C.DEFAULT_TRIM) -> list[str]:
    """Post-hoc checks that a schema cannot express. Returns a list of problems.

    These are checked in code rather than trusted to the prompt, because a
    plan that violates them still renders perfectly and would ship silently.
    """
    problems: list[str] = []
    pages = plan.get("pages", [])

    if len(pages) != expected_pages:
        problems.append(f"plan has {len(pages)} content pages, expected {expected_pages}")

    numbers = [p["page"] for p in pages]
    if numbers != list(range(5, 5 + len(pages))):
        problems.append("page numbers are not contiguous starting at 5")

    prev_difficulty = 0
    for i, p in enumerate(pages):
        if p["difficulty"] < prev_difficulty:
            problems.append(f"page {p['page']}: difficulty drops "
                            f"{prev_difficulty} -> {p['difficulty']}")
        prev_difficulty = p["difficulty"]

        for b in p["blocks"]:
            if b not in whitelist:
                problems.append(f"page {p['page']}: block {b!r} not allowed for band")
        for ic in p.get("icons", []):
            if ic not in icon_names:
                problems.append(f"page {p['page']}: unknown icon {ic!r}")

        if i and sorted(pages[i - 1]["blocks"]) == sorted(p["blocks"]):
            problems.append(f"page {p['page']}: repeats the block pair of the page before")

        # A page built only from prose blocks has nothing that can grow to
        # fill the sheet. On 6x9 it prints as a short page; on 8.5x11 it
        # prints as a third of a page. The renderer cannot fix this after the
        # fact, so it is rejected at plan time.
        trouble = budget.check(p["blocks"], C.get_trim(trim))
        if trouble:
            problems.append(f"page {p['page']}: {trouble}")

        # How many space-filling blocks a page needs depends on how many
        # blocks are actually on it, not on the trim's minimum: a 3-4 block
        # 8.5x11 page still needs two growers, but a solo page obviously
        # cannot have two. Keying this off trim.blocks_min silently disabled
        # the rule for the whole trim the moment the minimum was lowered to
        # let page-sized blocks stand alone.
        need_grow = 2 if len(p["blocks"]) >= 3 else 1
        grows = [b for b in p["blocks"] if b in EXPANDABLE]
        if len(grows) < need_grow:
            problems.append(
                f"page {p['page']}: {len(grows)} space-filling block(s) in "
                f"({', '.join(p['blocks'])}), needs {need_grow} — with only "
                f"one, that block absorbs the whole page and prints as a "
                f"single huge box. Space-filling blocks: "
                f"{', '.join(sorted(EXPANDABLE))}")

    first_pages = [s["first_page"] for s in plan.get("sections", [])]
    if first_pages != sorted(first_pages):
        problems.append("section first_page values are not in order")
    if first_pages and numbers and max(first_pages) > max(numbers):
        problems.append("a section starts after the last content page")

    problems.extend(_pattern_findings(pages))

    return problems


# ------------------------------------------------------------- content lint
_NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
              "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def lint_page(page: dict) -> list[str]:
    """Schema says the fields are the right shape. This says the page can be
    answered. See `logic.validate_block` for the per-block reasoning."""
    out = _lint_heuristics(page)
    n = page.get("page", "?")
    from . import logic
    for b in page.get("blocks", []):
        for problem in logic.validate_block(b):
            out.append(f"page {n}: {b.get('block')} — {problem}")
    return out


def _lint_heuristics(page: dict) -> list[str]:
    """Semantic checks a JSON schema cannot express.

    These are the errors the architecture does NOT prevent: the renderer
    guarantees it draws exactly `count` objects, but nothing guarantees `count`
    is the number the surrounding words imply. Everything here is a heuristic —
    a hit is worth a human look, not an automatic rejection.
    """
    import re
    out: list[str] = []
    n = page.get("page", "?")

    for b in page.get("blocks", []):
        kind = b.get("block")
        heading = str(b.get("heading", ""))

        # A heading that names N items but the block holds fewer.
        listed = [x for x in re.split(r"[,\s]+", heading) if len(x) == 1 and x.isalpha()]
        if kind == "trace" and len(listed) > len(b.get("lines", [])):
            out.append(f"page {n}: heading names {len(listed)} items "
                       f"({heading!r}) but the block has {len(b.get('lines', []))} lines")

        if kind == "count-objects":
            for g in b.get("groups", []):
                label = str(g.get("label", "")).lower()
                count = g.get("count")
                # "walked, played, jumped" as a label -> 3 things, so 3 icons.
                items = [x for x in label.split(",") if x.strip()]
                if len(items) > 1 and count != len(items):
                    out.append(f"page {n}: label {label!r} lists {len(items)} items "
                               f"but count is {count}")
                for word, value in _NUM_WORDS.items():
                    if re.search(rf"\b{word}\b", label) and count != value:
                        out.append(f"page {n}: label {label!r} says {word} "
                                   f"but count is {count}")
                instr = str(b.get("instruction", "")).lower()
                if "comma" in instr and len(items) > 1 and count != len(items) - 1:
                    out.append(f"page {n}: counting commas in a list of "
                               f"{len(items)} items should be {len(items) - 1}, "
                               f"not {count}")

        if kind == "match-columns":
            left, right = b.get("left", []), b.get("right", [])
            if len(left) != len(right):
                out.append(f"page {n}: match-columns has {len(left)} left "
                           f"and {len(right)} right entries")

        if kind == "spot-the-difference":
            if b.get("icon") and b.get("icon") == b.get("alt_icon"):
                out.append(f"page {n}: spot-the-difference icon and "
                           f"alt_icon are both {b.get('icon')!r} — nothing "
                           f"would visibly differ between the two grids")

        if kind == "code-breaker":
            key_values = {str(k.get("value", "")).upper() for k in b.get("key", [])}
            answer = str(b.get("answer", "")).upper()
            missing = sorted({c for c in answer if c.strip()} - key_values)
            if missing:
                out.append(f"page {n}: code-breaker answer {answer!r} uses "
                           f"{missing} which have no entry in `key` — the "
                           f"puzzle cannot be decoded")

        if kind == "build-a-story":
            n_slots = str(b.get("template", "")).count("{}")
            n_blanks = len(b.get("blanks", []))
            if n_slots != n_blanks:
                out.append(f"page {n}: build-a-story template has "
                           f"{n_slots} '{{}}' slots but {n_blanks} blanks "
                           f"were given")

    return out
