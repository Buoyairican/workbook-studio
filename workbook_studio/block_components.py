"""Studio-drawn components for Workbook Block Packages.

A component is one layout node that Studio renders completely: a row of
letter boxes, a word bank, a table, a number line.  The package only names
the component and points it at content fields; every measurement comes from
the reader-age design tokens (``format_v2_design``) through CSS variables with
7-9/6x9 fallbacks, so a component prints correctly in any Book Format.

Components are data, like every other package node.  This module validates
their fields against the package's content schema and renders them to fixed,
escaped markup.  ``block_packages`` calls into it and owns everything else.
"""
from __future__ import annotations

import html
import re
from collections.abc import Callable, Mapping
from typing import Any

# Fields a component may have (besides ``type`` and ``style``) and which are
# required.  "a|b" means exactly one of a and b.
COMPONENT_FIELDS: dict[str, tuple[set[str], set[str]]] = {
    "letter_boxes": ({"count", "source"}, set()),
    "word_bank": ({"source", "label"}, {"source"}),
    "picture_card": ({"picture", "source", "caption_source", "size"}, {"size"}),
    "sort_columns": ({"source", "lines"}, {"source", "lines"}),
    "match_columns": ({"left", "right"}, {"left", "right"}),
    "sentence_frame": ({"source"}, {"source"}),
    "handwriting_rows": ({"count", "trace_source"}, {"count"}),
    "count_group": ({"icon", "source", "count_source", "answer_box"},
                    {"count_source", "answer_box"}),
    "table": ({"header_source", "rows_source"}, {"header_source", "rows_source"}),
    "answer_box": ({"label", "size"}, {"size"}),
    "draw_box": ({"label"}, set()),
    "number_line": ({"start", "end", "step", "labels"}, {"start", "end", "step", "labels"}),
    "classic_block": ({"block"}, {"block"}),
    "clock_face": ({"hour_source", "minute_source", "hands"},
                   {"hour_source", "minute_source", "hands"}),
    "ten_frame": ({"count_source"}, {"count_source"}),
}
COMPONENT_TYPES = frozenset(COMPONENT_FIELDS)

# Components that print something the child reads; the rest are answer space.
_PRINTS = frozenset({"word_bank", "picture_card", "sort_columns", "match_columns",
                     "sentence_frame", "count_group", "table", "number_line", "classic_block",
                     "clock_face", "ten_frame"})
# Components that take a slot's spare height.
GROWING = frozenset({"draw_box", "sort_columns", "match_columns"})

COMPONENT_HELP = {
    "letter_boxes": "{type, count} or {type, source}: a centred row of empty letter boxes; "
                    "count 1-12, or one box per item of an array field.",
    "word_bank": "{type, source, label?}: a framed bank of words from an array field; "
                 "label is optional literal text such as 'Word bank'.",
    "picture_card": "{type, picture|source, size, caption_source?}: a framed picture with an "
                    "optional caption from a string field; size xs-xl.",
    "sort_columns": "{type, source, lines}: 2-4 labelled columns from an array field of "
                    "headings, each a framed area that fills spare height; lines 0-8 "
                    "writing lines inside each column.",
    "match_columns": "{type, left, right}: two array fields printed as columns with dots to "
                     "join with a line; spreads over spare height.",
    "sentence_frame": "{type, source}: a sentence from a string field; every run of three or "
                      "more underscores prints as a blank to write in.",
    "handwriting_rows": "{type, count, trace_source?}: 1-6 handwriting rows with a top line, "
                        "dashed midline and baseline sized for the reader's age; the first "
                        "row shows the trace_source text in light grey to trace.",
    "count_group": "{type, icon|source, count_source, answer_box}: count_source is an integer "
                   "field (maximum 20; 10 fits a one-third block); prints that many icons, then an answer box if "
                   "answer_box is true.",
    "table": "{type, header_source, rows_source}: header is an array of 1-6 strings; rows is "
             "an array of arrays of strings; an empty string prints as a blank cell to fill in.",
    "answer_box": "{type, size, label?}: a framed answer box sm/md/lg high with an optional "
                  "small literal label such as 'Answer'.",
    "draw_box": "{type, label?}: a dashed drawing area that takes the slot's spare height.",
    "number_line": "{type, start, end, step, labels}: literal whole numbers, at most 21 "
                   "ticks; labels is all, ends, or none.",
    "clock_face": "{type, hour_source, minute_source, hands}: an analog clock with 1-12 and "
                  "minute ticks. hour_source (integer 1-12) and minute_source (integer 0-59) "
                  "name content fields; hands true draws the time to read, false leaves the "
                  "hands for the child to draw.",
    "ten_frame": "{type, count_source}: a 2 x 5 ten frame (two frames above 10) with that "
                 "many filled counters; count_source names an integer field, 0 to 20.",
    "classic_block": "{type, block}: one of the original engine's classic activities, drawn "
                     "and checked by its trusted code. Only Studio's classic packages use it: "
                     "it must be the whole layout and its content schema is the classic one.",
}

_BLANK = re.compile(r"_{3,}")


class _Context:
    """What component validation needs from the package validator."""

    def __init__(self, resolve: Callable[[str], dict | None], add: Callable[..., None],
                 icons: set[str], pictures: set[str]):
        self.resolve = resolve
        self.add = add
        self.icons = icons
        self.pictures = pictures


def _type(schema: Any) -> str | None:
    return schema.get("type") if isinstance(schema, dict) else None


def _field(ctx: _Context, node: dict, name: str, path: str, expected: set[str],
           message: str) -> dict | None:
    source = node.get(name)
    schema = ctx.resolve(source) if isinstance(source, str) else None
    if _type(schema) not in expected:
        ctx.add("component.source", f"{path}.{name}", message)
        return None
    return schema


def _array_of(ctx: _Context, node: dict, name: str, path: str, item_types: set[str],
              what: str, maximum: int | None = None) -> None:
    schema = _field(ctx, node, name, path, {"array"}, f"{name} must name an array of {what}.")
    if schema is None:
        return
    if _type(schema.get("items")) not in item_types:
        ctx.add("component.items", f"{path}.{name}", f"{name} must name an array of {what}.")
    if maximum is not None and (type(schema.get("maxItems")) is not int
                                or schema["maxItems"] > maximum):
        ctx.add("component.max_items", f"{path}.{name}",
                f"{name} may hold at most {maximum} items; set maxItems to {maximum} or less.")


def validate(node: dict, path: str, ctx: _Context) -> None:
    """Report every problem with one component node (fields already checked)."""
    kind = node["type"]
    if kind == "letter_boxes":
        if ("count" in node) == ("source" in node):
            ctx.add("component.value", path, "letter_boxes needs exactly one of count or source.")
        elif "count" in node and (type(node["count"]) is not int or not 1 <= node["count"] <= 12):
            ctx.add("component.count", f"{path}.count", "count must be a whole number from 1 to 12.")
        elif "source" in node:
            _array_of(ctx, node, "source", path, {"string", "integer"}, "strings", 12)
    elif kind == "word_bank":
        _array_of(ctx, node, "source", path, {"string", "integer", "number"}, "words", 24)
        if "label" in node and (not isinstance(node["label"], str) or len(node["label"]) > 30):
            ctx.add("component.label", f"{path}.label", "label must be text of at most 30 characters.")
    elif kind == "picture_card":
        has_picture, has_source = "picture" in node, "source" in node
        if has_picture == has_source:
            ctx.add("component.value", path, "picture_card needs exactly one of picture or source.")
        elif has_picture and node["picture"] not in ctx.pictures:
            ctx.add("component.picture", f"{path}.picture",
                    f"Picture '{node['picture']}' is not declared in assets.pictures.")
        elif has_source:
            schema = _field(ctx, node, "source", path, {"string"},
                            "source must name a string enum of declared pictures.")
            enum = schema.get("enum") if schema else None
            if schema is not None and (not isinstance(enum, list)
                                       or any(value not in ctx.pictures for value in enum)):
                ctx.add("component.picture", f"{path}.source",
                        "source must name a string enum of declared pictures.")
        if node.get("size") not in {"xs", "sm", "md", "lg", "xl"}:
            ctx.add("component.size", f"{path}.size", "size must be xs, sm, md, lg, or xl.")
        if "caption_source" in node:
            _field(ctx, node, "caption_source", path, {"string"},
                   "caption_source must name a string field.")
    elif kind == "sort_columns":
        _array_of(ctx, node, "source", path, {"string"}, "headings", 4)
        if type(node.get("lines")) is not int or not 0 <= node["lines"] <= 8:
            ctx.add("component.lines", f"{path}.lines", "lines must be a whole number from 0 to 8.")
    elif kind == "match_columns":
        for side in ("left", "right"):
            _array_of(ctx, node, side, path, {"string", "integer", "number"}, "strings", 8)
    elif kind == "sentence_frame":
        _field(ctx, node, "source", path, {"string"}, "source must name a string field.")
    elif kind == "handwriting_rows":
        if type(node.get("count")) is not int or not 1 <= node["count"] <= 6:
            ctx.add("component.count", f"{path}.count", "count must be a whole number from 1 to 6.")
        if "trace_source" in node:
            schema = _field(ctx, node, "trace_source", path, {"string"},
                            "trace_source must name a string field.")
            if schema is not None and (type(schema.get("maxLength")) is not int
                                       or schema["maxLength"] > 40):
                ctx.add("component.trace_length", f"{path}.trace_source",
                        "Trace text must have maxLength 40 or less so it fits one row.")
    elif kind == "count_group":
        has_icon, has_source = "icon" in node, "source" in node
        if has_icon == has_source:
            ctx.add("component.value", path, "count_group needs exactly one of icon or source.")
        elif has_icon and node["icon"] not in ctx.icons:
            ctx.add("component.icon", f"{path}.icon",
                    f"Icon '{node['icon']}' is not declared in assets.icons.")
        elif has_source:
            schema = _field(ctx, node, "source", path, {"string"},
                            "source must name a string enum of declared icons.")
            enum = schema.get("enum") if schema else None
            if schema is not None and (not isinstance(enum, list)
                                       or any(value not in ctx.icons for value in enum)):
                ctx.add("component.icon", f"{path}.source",
                        "source must name a string enum of declared icons.")
        schema = _field(ctx, node, "count_source", path, {"integer"},
                        "count_source must name an integer field.")
        if schema is not None and (not isinstance(schema.get("maximum"), int)
                                   or not 1 <= schema["maximum"] <= 20
                                   or not isinstance(schema.get("minimum"), int)
                                   or schema["minimum"] < 0):
            ctx.add("component.count_range", f"{path}.count_source",
                    "The count field needs minimum 0 or more and maximum 20 or less.")
        if type(node.get("answer_box")) is not bool:
            ctx.add("component.answer_box", f"{path}.answer_box", "answer_box must be true or false.")
    elif kind == "table":
        _array_of(ctx, node, "header_source", path, {"string"}, "headings", 6)
        rows = _field(ctx, node, "rows_source", path, {"array"},
                      "rows_source must name an array of rows (arrays of strings).")
        if rows is not None:
            row = rows.get("items")
            if (_type(row) != "array" or _type(row.get("items")) != "string"
                    or type(row.get("maxItems")) is not int or row["maxItems"] > 6
                    or type(rows.get("maxItems")) is not int or rows["maxItems"] > 12):
                ctx.add("component.rows", f"{path}.rows_source",
                        "rows_source must be at most 12 rows of at most 6 strings each.")
    elif kind == "answer_box":
        if node.get("size") not in {"sm", "md", "lg"}:
            ctx.add("component.size", f"{path}.size", "size must be sm, md, or lg.")
        if "label" in node and (not isinstance(node["label"], str) or len(node["label"]) > 30):
            ctx.add("component.label", f"{path}.label", "label must be text of at most 30 characters.")
    elif kind == "draw_box":
        if "label" in node and (not isinstance(node["label"], str) or len(node["label"]) > 30):
            ctx.add("component.label", f"{path}.label", "label must be text of at most 30 characters.")
    elif kind == "clock_face":
        for name, low, high in (("hour_source", 1, 12), ("minute_source", 0, 59)):
            schema = _field(ctx, node, name, path, {"integer"}, f"{name} must name an integer field.")
            if schema is not None and (not isinstance(schema.get("minimum"), int)
                                       or not isinstance(schema.get("maximum"), int)
                                       or schema["minimum"] < low or schema["maximum"] > high):
                ctx.add("component.clock_range", f"{path}.{name}",
                        f"{name} must allow only {low} to {high}.")
        if type(node.get("hands")) is not bool:
            ctx.add("component.hands", f"{path}.hands", "hands must be true or false.")
    elif kind == "ten_frame":
        schema = _field(ctx, node, "count_source", path, {"integer"},
                        "count_source must name an integer field.")
        if schema is not None and (not isinstance(schema.get("minimum"), int)
                                   or not isinstance(schema.get("maximum"), int)
                                   or schema["minimum"] < 0 or schema["maximum"] > 20):
            ctx.add("component.count_range", f"{path}.count_source",
                    "The count field needs minimum 0 or more and maximum 20 or less.")
    elif kind == "classic_block":
        from .classic_blocks import CLASSIC_IDS

        if node.get("block") not in CLASSIC_IDS:
            ctx.add("component.classic", f"{path}.block",
                    f"'{node.get('block')}' is not a classic block.")
        if path != "$.layout":
            ctx.add("component.classic_root", path,
                    "classic_block must be the whole layout, not part of one.")
    elif kind == "number_line":
        values = [node.get(name) for name in ("start", "end", "step")]
        if any(type(value) is not int or abs(value) > 10_000 for value in values):
            ctx.add("component.numbers", path, "start, end and step must be whole numbers.")
        else:
            start, end, step = values
            if step <= 0 or end <= start or (end - start) % step or (end - start) // step > 20:
                ctx.add("component.ticks", path,
                        "end must be above start, step must divide the range, and there may "
                        "be at most 21 ticks.")
        if node.get("labels") not in {"all", "ends", "none"}:
            ctx.add("component.labels", f"{path}.labels", "labels must be all, ends, or none.")


def prints_content(node: dict) -> bool:
    kind = node["type"]
    if kind == "handwriting_rows":
        return "trace_source" in node
    return kind in _PRINTS


Lookup = Callable[[str], Any]
Text = Callable[[Any], str]


def render(node: dict, classes: str, lookup: Lookup, text: Text,
           icon_renderer: Callable[[str], str] | None,
           picture_renderer: Callable[[str], str] | None) -> str:
    """Markup for one component; ``text`` turns a content value into safe text."""
    kind = node["type"]
    attr = html.escape(classes, quote=True)
    if kind == "letter_boxes":
        count = node["count"] if "count" in node else len(lookup(node["source"]))
        boxes = '<span class="wbp-letter-box"></span>' * count
        return f'<div class="{attr}" role="group" aria-label="{count} letter boxes">{boxes}</div>'
    if kind == "word_bank":
        label = (f'<p class="wbp-word-bank-label">{html.escape(node["label"])}</p>'
                 if node.get("label") else "")
        words = "".join(f'<span class="wbp-word">{text(value)}</span>'
                        for value in lookup(node["source"]))
        return f'<div class="{attr}">{label}<div class="wbp-word-bank-words">{words}</div></div>'
    if kind == "picture_card":
        identifier = str(node.get("picture") or lookup(node["source"]))
        art = (picture_renderer(identifier) if picture_renderer else
               f'<span class="wbp-picture-placeholder" data-picture="{html.escape(identifier, quote=True)}"></span>')
        caption = (f'<figcaption>{text(lookup(node["caption_source"]))}</figcaption>'
                   if "caption_source" in node else "")
        return (f'<figure class="{attr}"><div class="wbp-picture wbp-picture-size-{node["size"]}" '
                f'role="img" aria-label="{html.escape(identifier.replace("-", " "), quote=True)}">'
                f'{art}</div>{caption}</figure>')
    if kind == "sort_columns":
        lines = "".join('<span class="wbp-writing-line wbp-line-dotted"></span>'
                        for _ in range(node["lines"]))
        columns = "".join(
            f'<div class="wbp-sort-column"><p class="wbp-sort-heading">{text(value)}</p>'
            f'<div class="wbp-sort-area">{lines}</div></div>'
            for value in lookup(node["source"]))
        count = len(lookup(node["source"]))
        return f'<div class="{attr}" data-columns="{count}">{columns}</div>'
    if kind == "match_columns":
        left = "".join(f'<li><span>{text(value)}</span><i class="wbp-match-dot"></i></li>'
                       for value in lookup(node["left"]))
        right = "".join(f'<li><i class="wbp-match-dot"></i><span>{text(value)}</span></li>'
                        for value in lookup(node["right"]))
        return (f'<div class="{attr}"><ul class="wbp-match-left">{left}</ul>'
                f'<ul class="wbp-match-right">{right}</ul></div>')
    if kind == "sentence_frame":
        parts = _BLANK.split(str(lookup(node["source"])))
        # ``text`` escapes (or accepts pre-escaped) text; blanks are Studio markup.
        body = '<span class="wbp-blank"></span>'.join(text(part) for part in parts)
        return f'<p class="{attr}">{body}</p>'
    if kind == "handwriting_rows":
        trace = text(lookup(node["trace_source"])) if "trace_source" in node else ""
        rows = []
        for index in range(node["count"]):
            guide = (f'<span class="wbp-trace">{trace}</span>' if index == 0 and trace else "")
            rows.append(f'<div class="wbp-hand-row"><i class="wbp-hand-top"></i>'
                        f'<i class="wbp-hand-mid"></i><i class="wbp-hand-base"></i>{guide}</div>')
        return f'<div class="{attr}">{"".join(rows)}</div>'
    if kind == "count_group":
        identifier = str(node.get("icon") or lookup(node["source"]))
        mark = (icon_renderer(identifier) if icon_renderer else
                f'<span class="wbp-icon-placeholder" data-icon="{html.escape(identifier, quote=True)}"></span>')
        count = int(lookup(node["count_source"]))
        items = f'<span class="wbp-count-item">{mark}</span>' * count
        answer = '<span class="wbp-count-answer"></span>' if node["answer_box"] else ""
        return (f'<div class="{attr}"><div class="wbp-count-items" role="img" '
                f'aria-label="{count} {html.escape(identifier.replace("-", " "), quote=True)}">'
                f'{items}</div>{answer}</div>')
    if kind == "table":
        header = "".join(f"<th>{text(value)}</th>" for value in lookup(node["header_source"]))
        body = "".join(
            "<tr>" + "".join(
                (f"<td>{text(value)}</td>" if str(value).strip() else
                 '<td class="wbp-table-blank"></td>') for value in row) + "</tr>"
            for row in lookup(node["rows_source"]))
        return f'<table class="{attr}"><thead><tr>{header}</tr></thead><tbody>{body}</tbody></table>'
    if kind == "answer_box":
        label = (f'<span class="wbp-answer-label">{html.escape(node["label"])}</span>'
                 if node.get("label") else "")
        return f'<div class="{attr} wbp-answer-box-{node["size"]}">{label}</div>'
    if kind == "draw_box":
        label = (f'<span class="wbp-answer-label">{html.escape(node["label"])}</span>'
                 if node.get("label") else "")
        return f'<div class="{attr}">{label}</div>'
    if kind == "clock_face":
        return _clock(attr, int(lookup(node["hour_source"])), int(lookup(node["minute_source"])),
                      node["hands"])
    if kind == "ten_frame":
        count = max(0, min(20, int(lookup(node["count_source"]))))
        frames = []
        for frame in range(2 if count > 10 else 1):
            filled = max(0, min(10, count - frame * 10))
            cells = "".join(f'<span class="wbp-ten-cell">{"<i></i>" if cell < filled else ""}</span>'
                            for cell in range(10))
            frames.append(f'<div class="wbp-ten-grid">{cells}</div>')
        return (f'<div class="{attr}" role="img" aria-label="Ten frame showing {count}">'
                f'{"".join(frames)}</div>')
    # number_line
    start, end, step, labels = node["start"], node["end"], node["step"], node["labels"]
    values = list(range(start, end + 1, step))
    ticks = "".join(
        f'<span class="wbp-tick"><i></i><b>'
        f'{value if labels == "all" or (labels == "ends" and value in (start, end)) else ""}'
        f"</b></span>" for value in values)
    return f'<div class="{attr}" role="img" aria-label="Number line from {start} to {end}">{ticks}</div>'


# Every size reads a design variable with the 7-9/6x9 value as fallback, so a
# component prints sensibly in either layout revision.
COMPONENT_CSS = """
.wbp-letter-boxes { display:flex; flex-wrap:wrap; justify-content:center; gap:var(--fv2-space-sm,6pt); }
.wbp-letter-box { display:block; width:var(--fv2-cell,28pt); height:calc(var(--fv2-cell,28pt) * 1.15);
  border:1.5pt solid currentColor; border-radius:4pt; }
.wbp-word-bank { align-self:stretch; border:1.25pt solid currentColor; border-radius:8pt;
  padding:var(--fv2-space-xs,3pt) var(--fv2-space-sm,6pt); }
.wbp-word-bank-label { margin:0 0 var(--fv2-space-xs,3pt); font-size:var(--fv2-font-caption,9pt);
  font-weight:700; text-transform:uppercase; letter-spacing:.06em; }
.wbp-word-bank-words { display:flex; flex-wrap:wrap; justify-content:center;
  gap:var(--fv2-space-xs,3pt) var(--fv2-space-lg,16pt); font-weight:700; }
.wbp-picture-card { margin:0; display:flex; flex-direction:column; align-items:center;
  gap:var(--fv2-space-xs,3pt); padding:var(--fv2-space-xs,3pt); border:1pt solid currentColor;
  border-radius:8pt; }
.wbp-picture-card figcaption { font-weight:700; text-align:center; }
.wbp-sort-columns { align-self:stretch; display:grid; gap:var(--fv2-space-md,10pt);
  grid-template-columns:repeat(var(--wbp-sort,2),minmax(0,1fr)); min-height:calc(var(--fv2-area,36pt) * 1.5); }
.wbp-sort-columns[data-columns="3"] { --wbp-sort:3; } .wbp-sort-columns[data-columns="4"] { --wbp-sort:4; }
.wbp-sort-column { display:flex; flex-direction:column; gap:var(--fv2-space-xs,3pt); }
.wbp-sort-heading { margin:0; text-align:center; font-weight:700; }
.wbp-sort-area { flex:1 1 auto; display:flex; flex-direction:column; justify-content:space-evenly;
  gap:var(--fv2-space-xs,3pt); padding:0 var(--fv2-space-sm,6pt); min-height:var(--fv2-area,36pt);
  border:1.25pt dashed currentColor; border-radius:8pt; }
.wbp-match-columns { align-self:stretch; display:grid; grid-template-columns:1fr 1fr;
  column-gap:calc(var(--fv2-space-lg,16pt) * 3); }
.wbp-match-columns ul { list-style:none; margin:0; padding:0; display:flex; flex-direction:column;
  justify-content:space-around; gap:var(--fv2-space-sm,6pt); }
.wbp-match-columns li { display:flex; align-items:center; gap:var(--fv2-space-sm,6pt); }
.wbp-match-left li { justify-content:flex-end; text-align:right; }
.wbp-match-dot { flex:none; width:7pt; height:7pt; border-radius:50%; background:currentColor; }
.wbp-sentence-frame { margin:0; line-height:1.7; }
.wbp-blank { display:inline-block; width:calc(var(--fv2-cell,28pt) * 1.5); height:1em;
  border-bottom:1.25pt solid currentColor; vertical-align:baseline; margin:0 .2em; }
.wbp-handwriting-rows { align-self:stretch; display:flex; flex-direction:column;
  gap:calc(var(--fv2-line-min,22pt) * .35); }
.wbp-row > .wbp-handwriting-rows { flex:1 1 50%; min-width:40%; }
.wbp-hand-row { position:relative; height:calc(var(--fv2-line-min,22pt) * 1.6); }
.wbp-hand-row i { position:absolute; left:0; right:0; border-top:1pt solid #555; }
.wbp-hand-top { top:0; } .wbp-hand-mid { top:50%; border-top-style:dashed !important;
  border-top-color:#999 !important; } .wbp-hand-base { bottom:0; border-top-width:1.5pt !important; }
.wbp-trace { position:absolute; left:.2em; bottom:0; line-height:1; color:#b8b8b8;
  font-size:calc(var(--fv2-line-min,22pt) * 1.45); letter-spacing:.12em; white-space:nowrap; }
.wbp-count-group { display:flex; align-items:center; justify-content:center; flex-wrap:wrap;
  gap:var(--fv2-space-md,10pt); }
.wbp-count-items { display:flex; flex-wrap:wrap; justify-content:center; gap:var(--fv2-space-sm,6pt);
  max-width:calc(var(--fv2-icon-md,42pt) * 5 + var(--fv2-space-sm,6pt) * 4); }
.wbp-count-item { display:block; width:var(--fv2-icon-md,42pt); height:var(--fv2-icon-md,42pt); }
.wbp-count-item svg { width:100%; height:100%; }
.wbp-count-answer { display:block; width:var(--fv2-cell,28pt); height:var(--fv2-cell,28pt);
  border:1.5pt solid currentColor; border-radius:4pt; }
.wbp-table { align-self:stretch; border-collapse:collapse; width:100%; }
.wbp-table th,.wbp-table td { border:1pt solid currentColor; padding:var(--fv2-space-xs,3pt) var(--fv2-space-sm,6pt);
  text-align:center; height:var(--fv2-line-min,22pt); }
.wbp-table th { font-weight:700; background:var(--fv2-accent-soft,#eee); }
.wbp-answer-box,.wbp-draw-box { position:relative; align-self:stretch; border:1.25pt solid currentColor;
  border-radius:8pt; }
.wbp-answer-box-sm { height:calc(var(--fv2-line-min,22pt) * 1.5); }
.wbp-answer-box-md { height:calc(var(--fv2-area,36pt) * 1.5); }
.wbp-answer-box-lg { height:calc(var(--fv2-area,36pt) * 3); }
.wbp-draw-box { border-style:dashed; min-height:calc(var(--fv2-area,36pt) * 1.5); }
.wbp-answer-label { position:absolute; top:var(--fv2-space-xs,3pt); left:var(--fv2-space-sm,6pt);
  font-size:var(--fv2-font-caption,9pt); color:#555; }
.wbp-number-line { align-self:stretch; display:flex; justify-content:space-between;
  border-top:1.5pt solid currentColor; margin:var(--fv2-space-sm,6pt) 4pt 0; }
.wbp-tick { width:0; display:flex; flex-direction:column; align-items:center; }
.wbp-tick i { display:block; width:0; height:8pt; margin-top:-4.75pt; border-left:1.5pt solid currentColor; }
.wbp-tick b { font-weight:400; white-space:nowrap; margin-top:2pt; }
.wbp-clock-face { display:block; flex:none; align-self:center; width:var(--fv2-picture-lg,96pt);
  height:var(--fv2-picture-lg,96pt); }
.wbp-clock-rim { fill:none; stroke:currentColor; stroke-width:2.5; }
.wbp-clock-tick { stroke:currentColor; stroke-width:.8; } .wbp-clock-hour-tick { stroke-width:2; }
.wbp-clock-number { font-size:11px; font-weight:700; text-anchor:middle; dominant-baseline:central;
  fill:currentColor; }
.wbp-clock-hour { stroke:currentColor; stroke-width:4; stroke-linecap:round; }
.wbp-clock-minute { stroke:currentColor; stroke-width:2.5; stroke-linecap:round; }
.wbp-clock-hub { fill:currentColor; }
.wbp-ten-frame { display:flex; flex-direction:column; align-items:center; gap:var(--fv2-space-sm,6pt); }
.wbp-ten-grid { display:grid; grid-template-columns:repeat(5,calc(var(--fv2-cell,28pt) * .85));
  grid-auto-rows:calc(var(--fv2-cell,28pt) * .85); border:1.5pt solid currentColor; }
.wbp-ten-cell { display:flex; align-items:center; justify-content:center; border:.75pt solid currentColor; }
.wbp-ten-cell i { display:block; width:70%; height:70%; border-radius:50%; background:currentColor; }
.fv2-r2 .wbp-slot-body > .wbp-grow.wbp-draw-box,.fv2-r2 .wbp-stack > .wbp-grow.wbp-draw-box { flex:1 1 auto; }
""".strip()


def _clock(attr: str, hour: int, minute: int, hands: bool) -> str:
    """A 100 x 100 analog clock face; every coordinate is computed by Studio."""
    import math

    parts = ['<circle cx="50" cy="50" r="47" class="wbp-clock-rim"/>']
    for tick in range(60):
        angle = math.radians(tick * 6)
        inner = 41 if tick % 5 == 0 else 44
        parts.append(
            f'<line x1="{50 + inner * math.sin(angle):.2f}" y1="{50 - inner * math.cos(angle):.2f}" '
            f'x2="{50 + 46 * math.sin(angle):.2f}" y2="{50 - 46 * math.cos(angle):.2f}" '
            f'class="wbp-clock-tick{" wbp-clock-hour-tick" if tick % 5 == 0 else ""}"/>')
    for number in range(1, 13):
        angle = math.radians(number * 30)
        parts.append(f'<text x="{50 + 33 * math.sin(angle):.2f}" y="{50 - 33 * math.cos(angle):.2f}" '
                     f'class="wbp-clock-number">{number}</text>')
    if hands:
        for length, angle, name in (
                (22, (hour % 12 + minute / 60) * 30, "hour"), (34, minute * 6, "minute")):
            radians = math.radians(angle)
            parts.append(f'<line x1="50" y1="50" x2="{50 + length * math.sin(radians):.2f}" '
                         f'y2="{50 - length * math.cos(radians):.2f}" class="wbp-clock-{name}"/>')
    parts.append('<circle cx="50" cy="50" r="2.5" class="wbp-clock-hub"/>')
    label = f"Clock showing {hour}:{minute:02d}" if hands else "Clock with no hands"
    return (f'<svg class="{attr}" viewBox="0 0 100 100" role="img" aria-label="{label}">'
            f'{"".join(parts)}</svg>')


def uses_components(layout: Mapping[str, Any]) -> bool:
    """Whether a (validated) layout tree contains any component node."""
    stack = [layout]
    while stack:
        node = stack.pop()
        if node.get("type") in COMPONENT_TYPES:
            return True
        stack.extend(node.get("children", []))
        if "template" in node:
            stack.append(node["template"])
    return False
