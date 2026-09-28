"""What each block can do, worked out from the block itself.

A Book Format pins its blocks, and many of them are written by an AI in Block
Lab.  To write good content for a block (and to check it), Studio needs to
know what the child does in it, which instructions make sense, and where its
answers live.  None of that has to be declared: it is read from the block's
own layout, content schema and answer rule, so any block, including one made
in Block Lab today, gets a profile automatically.

A profile names:

- ``does``: what the child does, in plain words, for the writing prompt;
- ``can``: capabilities (draw, match, sort, trace, grid, maze, pictures ...),
  used to refuse instructions a block cannot carry out;
- ``arrangement``: how Studio arranges answers.  The writer gives answers in
  order (each pair side by side, each blank's word in its sentence's place,
  words listed group by group, the correct choice anywhere) and Studio mixes
  them itself, so the true answer is never lost and never printed in order;
- ``prose_fields`` and ``ask_fields``: long text that must read as sentences,
  and the instruction-like text whose verbs are checked.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .classic_blocks import CLASSIC_PREFIX

# Classic activities, by what the child does in them.
_CLASSIC_CAN = {
    "draw": {"draw-frame", "mirror-draw"},
    "match": {"match-columns", "match-action-result", "analogy-pairs"},
    "sort": {"sort-boxes", "sort-by-rule", "venn-sort", "condition-sort"},
    "trace": {"trace"},
    "grid": {"word-search", "logic-grid", "mini-sudoku", "problem-grid", "magic-square",
             "number-pyramid"},
    "maze": {"maze-arrows", "maze-path", "debug-the-path", "compare-paths",
             "follow-the-arrows", "path-choice"},
}
# Classic activities that print only words: no picture to look at.
_CLASSIC_TEXT_ONLY = {"read-passage", "code-breaker", "word-search", "logic-story",
                      "true-or-false", "tip-callout", "build-a-story", "mini-review",
                      "write-the-code", "predict-output", "if-then-rule"}
_CLASSIC_DOES = {
    "read-passage": "reads a short story, then writes answers to its questions on lines",
    "code-breaker": "uses a symbol key to decode one hidden word",
    "word-search": "finds listed words in a letter grid",
    "draw-frame": "draws a picture in a large frame",
    "mirror-draw": "copies a drawing on a grid",
}

_KIND_DOES = (
    ("match_columns", "draws lines to join each item with its partner"),
    ("sort_columns", "writes each word from the bank under the right group heading"),
    ("choice_list", "circles the one right choice"),
    ("sentence_frame", "fills each blank"),
    ("letter_boxes", "writes letters in boxes"),
    ("handwriting_rows", "writes (or traces) on handwriting rows"),
    ("writing_lines", "writes answers on lines"),
    ("answer_box", "writes an answer in a box"),
    ("draw_box", "draws in a drawing area"),
    ("count_group", "counts pictures"),
    ("ten_frame", "counts on a ten frame"),
    ("table", "fills in a table"),
    ("number_line", "uses a number line"),
    ("clock_face", "reads or draws a clock time"),
    ("word_bank", "uses a word bank"),
    ("picture", "looks at pictures"),
    ("picture_card", "looks at pictures"),
)


@dataclass(frozen=True)
class BlockProfile:
    id: str
    label: str
    classic: str | None
    kinds: frozenset[str]
    can: frozenset[str]
    does: str
    pictures: frozenset[str]
    arrangement: Mapping[str, Any] | None = None
    prose_fields: tuple[str, ...] = ()
    ask_fields: tuple[str, ...] = ()
    skip_fields: frozenset[str] = field(default_factory=frozenset)

    def arrangement_note(self) -> str:
        """The one sentence that tells the writer how to give answers."""
        rule = self.arrangement or {}
        kind = rule.get("type")
        if kind == "pairs":
            relation = {"rhyme": " (its rhyme)", "names": " (the word for that picture)"}.get(
                rule.get("relation"), "")
            return (f"Write {rule['right']}[i] as the partner{relation} of {rule['left']}[i], "
                    f"side by side in the same order; Studio mixes the {rule['right']} column "
                    "itself.")
        if kind == "bank":
            return (f"Write {rule['bank']}[i] as the answer to {rule['items']}[i] (one blank "
                    f"each), in the same order; extra {rule['bank']} words are distractors. "
                    "Studio mixes the bank itself.")
        if kind == "sort":
            return (f"List {rule['items']} group by group, the same number of words for each "
                    f"of the {rule['groups']} in their order; Studio mixes the words itself.")
        if kind == "choice":
            return (f"Put the correct choice in {rule['choices']} and its position in "
                    f"{rule['index']}; Studio mixes the choices itself. Never write the answer "
                    "in the question.")
        if kind == "code":
            return ("Give the hidden word in answer; Studio builds the symbol key itself "
                    "(with extra letters), so any key you write is replaced.")
        return ""


def _walk(node: Any, found: list[dict]) -> None:
    if isinstance(node, dict):
        if isinstance(node.get("type"), str):
            found.append(node)
        for key in ("children", "template"):
            child = node.get(key)
            if isinstance(child, list):
                for item in child:
                    _walk(item, found)
            elif isinstance(child, dict):
                _walk(child, found)


def _top_field(source: Any) -> str | None:
    """A top-level content field named by a layout source ("$item" is not one)."""
    if isinstance(source, str) and source and not source.startswith("$"):
        return source.split(".")[0]
    return None


def _string_array(schema: Mapping[str, Any], name: str | None) -> bool:
    prop = (schema.get("properties") or {}).get(name) if name else None
    return (isinstance(prop, Mapping) and prop.get("type") == "array"
            and isinstance(prop.get("items"), Mapping)
            and prop["items"].get("type") == "string")


def profile_for(manifest: Mapping[str, Any], block_id: str | None = None,
                label: str | None = None) -> BlockProfile:
    """Read a block package's manifest and describe what the block does."""
    block_id = block_id or str(manifest.get("id", ""))
    label = label or str(manifest.get("label", block_id))
    schema = manifest.get("content_schema") or {}
    props: Mapping[str, Any] = schema.get("properties") or {}
    layout = manifest.get("layout") or {}
    rules = manifest.get("rules") or {}
    words = f"{label} {manifest.get('content_prompt', '')}".lower()
    assets = manifest.get("assets") or {}
    pictures = frozenset(str(item.get("id")) for item in assets.get("pictures", [])
                         if isinstance(item, Mapping))

    nodes: list[dict] = []
    _walk(layout, nodes)
    kinds = frozenset(node["type"] for node in nodes)
    classic = layout.get("block") if layout.get("type") == "classic_block" else None
    if classic is None and block_id.startswith(CLASSIC_PREFIX):
        classic = block_id[len(CLASSIC_PREFIX):]

    can: set[str] = set()
    if classic:
        can |= {name for name, ids in _CLASSIC_CAN.items() if classic in ids}
        if classic not in _CLASSIC_TEXT_ONLY:
            can.add("pictures")      # unknown classic art: never refuse a picture mention
        can.add("write")
    if "draw_box" in kinds:
        can.add("draw")
    if "match_columns" in kinds:
        can.add("match")
    if "sort_columns" in kinds:
        can.add("sort")
    if any(node.get("type") == "handwriting_rows" and node.get("trace_source") for node in nodes):
        can.add("trace")
    if kinds & {"picture", "picture_card", "count_group", "icon", "ten_frame"} or pictures:
        can.add("pictures")
    if "table" in kinds:
        can.add("grid")
    if "choice_list" in kinds:
        can.add("choose")
    if kinds & {"writing_lines", "handwriting_rows", "answer_box", "letter_boxes",
                "sentence_frame", "table", "sort_columns"}:
        can.add("write")

    # --- how answers are arranged ----------------------------------------------------
    arrangement: dict[str, Any] | None = None
    match = next((node for node in nodes if node["type"] == "match_columns"), None)
    left, right = (_top_field(match.get("left")), _top_field(match.get("right"))) if match else (None, None)
    if not (left and right) and any(term in words for term in ("match", "join", "connect")):
        # An AI block that matches two equal-length lists without the component.
        arrays = [name for name in props if _string_array(schema, name)]
        if len(arrays) == 2:
            first, second = (props[name] for name in arrays)
            if (first.get("minItems"), first.get("maxItems")) == (
                    second.get("minItems"), second.get("maxItems")):
                left, right = arrays
    if left and right and _string_array(schema, left) and _string_array(schema, right):
        relation = "any"
        if "rhym" in words:
            relation = "rhyme"
        elif pictures and any(set((props[side].get("items") or {}).get("enum") or []) <= pictures
                              and (props[side].get("items") or {}).get("enum")
                              for side in (left, right)):
            relation = "names"
            if set(((props[right].get("items") or {}).get("enum")) or []) <= pictures \
                    and ((props[right].get("items") or {}).get("enum")):
                left, right = right, left          # pictures on the left, words to mix
        arrangement = {"type": "pairs", "left": left, "right": right, "relation": relation}
        can.add("match")

    bank = next((node for node in nodes if node["type"] == "word_bank"), None)
    bank_field = _top_field(bank.get("source")) if bank else None
    if arrangement is None and bank_field and _string_array(schema, bank_field):
        sort = next((node for node in nodes if node["type"] == "sort_columns"), None)
        repeat = next((node for node in nodes if node["type"] == "repeat"
                       and isinstance(node.get("template"), dict)
                       and node["template"].get("type") == "sentence_frame"
                       and node["template"].get("source") == "$item"), None)
        if sort and _string_array(schema, _top_field(sort.get("source"))):
            arrangement = {"type": "sort", "items": bank_field,
                           "groups": _top_field(sort.get("source"))}
        elif repeat and _string_array(schema, _top_field(repeat.get("source"))):
            arrangement = {"type": "bank", "bank": bank_field,
                           "items": _top_field(repeat.get("source"))}

    answer = rules.get("answer") or {}
    if (arrangement is None and answer.get("type") == "indexed_choice"
            and _string_array(schema, answer.get("choices_field"))
            and answer.get("index_field") in props):
        arrangement = {"type": "choice", "choices": answer["choices_field"],
                       "index": answer["index_field"]}
    if arrangement is None and classic == "code-breaker":
        arrangement = {"type": "code"}

    # --- text that is checked ------------------------------------------------------------
    ask_fields = tuple(name for name in props
                       if name == "instruction" or any(
                           term in name for term in ("question", "instruction", "direction", "task")))
    prose_fields = tuple(
        name for name, prop in props.items()
        if isinstance(prop, Mapping) and prop.get("type") == "string"
        and int(prop.get("maxLength") or 0) >= 150 and name not in ask_fields)

    if classic in _CLASSIC_DOES:
        does = _CLASSIC_DOES[classic]
    elif classic:
        does = f"does the classic '{classic.replace('-', ' ')}' activity"
    else:
        seen: list[str] = []
        for kind, phrase in _KIND_DOES:
            if kind in kinds and phrase not in seen:
                seen.append(phrase)
        if arrangement and arrangement["type"] == "pairs" and _KIND_DOES[0][1] not in seen:
            seen.insert(0, _KIND_DOES[0][1])
        does = ", then ".join(seen[:3]) or "reads the activity"
    skip = frozenset({"instruction", "heading", "label", "frame_label", "seed", "size",
                      "answer_lines"})
    return BlockProfile(
        id=block_id, label=label, classic=classic, kinds=kinds, can=frozenset(can),
        does=does, pictures=pictures, arrangement=arrangement,
        prose_fields=prose_fields, ask_fields=ask_fields, skip_fields=skip,
    )
