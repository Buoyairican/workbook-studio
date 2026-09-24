"""The 62 classic blocks of the original engine, as Book Format V2 packages.

The classic engine (``kidsbook``) already knows how to validate, render and
answer each of its blocks: counting, mazes, sudoku, logic grids, coding
puzzles and the rest.  This module wraps that trusted code so a V2 Book Format
can use a classic block like any other package:

- ``classic_package(block_id)`` builds an ordinary schema-2 package whose
  layout is one ``classic_block`` component and whose content schema is the
  classic block's own schema, translated to V2 rules;
- the component renders through the classic renderer with a permissive age
  profile, inside a ``.wbp-classic`` wrapper whose stylesheet is the classic
  stylesheet scoped to that wrapper (page rules and fonts removed, so the
  format's embedded fonts are used);
- the classic schema and answerability checks (``kidsbook.logic``) still run
  on every page, and the classic answer key supplies the answer.

Nothing here edits ``kidsbook``; classic books print exactly as before.
"""
from __future__ import annotations

import html
import json
import random
import re
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from kidsbook import blocks as classic_render
from kidsbook import config as C
from kidsbook import css as classic_css
from kidsbook import icons as classic_icons
from kidsbook import logic as classic_logic
from kidsbook import mock as classic_mock
from kidsbook.density import Density
from kidsbook.profiles import ALL_BLOCKS, get_profile
from kidsbook.schema import BLOCK_SCHEMAS

CLASSIC_PREFIX = "classic-"
SIZES_FILE = Path(__file__).with_name("classic_sizes.json")
_DROP = {"description", "title", "default", "$comment", "pattern", "format", "examples",
         "uniqueItems", "exclusiveMinimum", "exclusiveMaximum"}


class ClassicSchemaError(ValueError):
    pass


def _schemas() -> dict[str, dict]:
    return {schema["properties"]["block"]["const"]: schema for schema in BLOCK_SCHEMAS}


CLASSIC_IDS: tuple[str, ...] = tuple(sorted(_schemas()))


def _translate(schema: Any) -> dict:
    """One classic JSON Schema node in the closed V2 dialect.

    The translation may be looser than the original (for example it drops
    uniqueItems); the original classic schema is still enforced on content.
    """
    if not isinstance(schema, dict):
        raise ClassicSchemaError(f"unsupported schema node {schema!r}")
    schema = {key: value for key, value in schema.items() if key not in _DROP}
    if {"oneOf", "anyOf", "allOf", "$ref"} & schema.keys():
        raise ClassicSchemaError(f"unsupported combinator in {sorted(schema)}")
    kind = schema.get("type")
    if isinstance(kind, list):
        kinds = [item for item in kind if item != "null"]
        if len(kinds) != 1:
            raise ClassicSchemaError(f"unsupported type list {kind}")
        kind = kinds[0]
    if "const" in schema:
        schema["enum"] = [schema.pop("const")]
    if kind is None and "enum" in schema:
        values = schema["enum"]
        kind = ("string" if all(isinstance(value, str) for value in values) else
                "integer" if all(type(value) is int for value in values) else None)
    if kind == "object":
        return {"type": "object", "additionalProperties": False,
                "properties": {name: _translate(child)
                               for name, child in schema.get("properties", {}).items()},
                "required": list(schema.get("required", []))}
    if kind == "array":
        return {"type": "array", "items": _translate(schema.get("items", {})),
                "minItems": schema.get("minItems", 0),
                "maxItems": min(schema.get("maxItems", 50), 100)}
    if kind == "string":
        result = {"type": "string", "minLength": schema.get("minLength", 0),
                  "maxLength": min(schema.get("maxLength", 400), 2000)}
        if "enum" in schema:
            result["enum"] = schema["enum"]
            result["maxLength"] = max([result["maxLength"] if "maxLength" in schema else 0,
                                       *(len(value) for value in schema["enum"])])
        return result
    if kind in ("integer", "number"):
        result = {"type": kind, "minimum": schema.get("minimum", -1_000_000),
                  "maximum": schema.get("maximum", 1_000_000)}
        if "enum" in schema:
            result["enum"] = schema["enum"]
        return result
    if kind == "boolean":
        return {"type": "boolean"}
    raise ClassicSchemaError(f"unsupported schema type {kind!r}")


def content_schema(block_id: str) -> dict:
    """The V2 content schema of one classic block (its fields, minus ``block``)."""
    schema = _translate(_schemas()[block_id])
    schema["properties"].pop("block")
    schema["required"] = [name for name in schema["required"] if name != "block"]
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}


@lru_cache(maxsize=None)
def _validator(block_id: str) -> Draft202012Validator:
    return Draft202012Validator(_schemas()[block_id])


def problems(block_id: str, data: dict) -> list[str]:
    """Why the classic engine would reject this content (schema, then answerability)."""
    block = {**data, "block": block_id}
    errors = sorted(_validator(block_id).iter_errors(block), key=lambda item: list(item.path))
    if errors:
        return [f"{'/'.join(str(part) for part in error.path) or 'block'}: {error.message}"
                for error in errors[:5]]
    return list(classic_logic.validate_block(block))


def answer(block_id: str, data: dict) -> str:
    value = classic_logic.answer_for({**data, "block": block_id})
    return value if value else "Answers will vary."


@lru_cache(maxsize=1)
def _profile():
    # Every classic block, one profile: the V2 age band sizes the type
    # through the wrapper's font size, so the markup itself is age-neutral.
    profile = replace(get_profile("7-9"), blocks=list(ALL_BLOCKS))
    return profile.scaled_for(C.get_trim("6x9"))


_ICON_MULT = re.compile(r' style="--icon-mult:([0-9.]+)"')
_GRID_COLS = re.compile(r' style="grid-template-columns:repeat\((\d+),1fr\)"')
_ICON_REF = re.compile(r'href="#i-([a-z0-9-]+)"')


def render(block_id: str, data: dict) -> str:
    """Classic markup for V2 pages: no inline styles, with its own icon symbols."""
    markup = classic_render.render_block({**data, "block": block_id}, _profile(), Density())
    # The only two inline styles in the classic renderers become data
    # attributes with fixed rules in ``stylesheet`` (V2 forbids style="").
    markup = _ICON_MULT.sub(lambda match: f' data-icon-mult="{_snap(float(match[1]))}"', markup)
    markup = _GRID_COLS.sub(lambda match: f' data-cols="{min(int(match[1]), 12)}"', markup)
    if "style=" in markup:
        raise ValueError(f"classic block {block_id} produced an inline style")
    used = set(_ICON_REF.findall(markup))
    sprite = classic_icons.sprite(used) if used else ""
    sprite = sprite.replace('id="sprite"', 'class="wbp-classic-sprite"')
    return f'<div class="wbp-classic">{sprite}{markup}</div>'


def _snap(value: float) -> str:
    return f"{min(2.6, max(1.0, round(value * 20) / 20)):.2f}"


@lru_cache(maxsize=1)
def stylesheet() -> str:
    """The classic stylesheet, scoped to ``.wbp-classic`` for use inside V2 pages."""
    source = classic_css.stylesheet(_profile())
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    rules = []
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", source):
        selectors = selectors.strip()
        if selectors.startswith("@"):
            continue                              # @font-face, @page: the format owns these
        scoped = []
        for selector in (item.strip() for item in selectors.split(",")):
            solo = re.match(r'\.page\[data-blocks="1"\]\s+(.+)', selector)
            if solo:
                # Classic "alone on the page" sizing applies to a full-page slot.
                scoped.append(f".format-units-15 .wbp-classic {solo[1]}")
                continue
            if re.match(r"\.page\b|\.page-inner\b", selector):
                continue                          # page geometry belongs to the V2 page
            match = re.match(r"(:root|html|body)\b(.*)", selector)
            scoped.append(f".wbp-classic{match[2]}" if match else f".wbp-classic {selector}")
        body = re.sub(r"font-family\s*:[^;]*;?", "", body)
        # Classic small print never goes below the age band's caption size.
        body = re.sub(r"font-size\s*:\s*([0-9.]+em)",
                      r"font-size:max(\1,var(--fv2-font-caption,9pt))", body)
        if scoped and body.strip():
            rules.append(f"{','.join(scoped)}{{{body.strip()}}}")
    extra = [
        # Type follows the V2 age band; text uses the format's embedded fonts.
        ".wbp-classic{font-size:var(--fv2-font-body,13pt);font-family:inherit;"
        "line-height:var(--fv2-line-height,1.3);height:100%;display:flex;flex-direction:column}",
        ".wbp-classic > .block{flex:1 1 auto;margin:0}",
        ".wbp-classic-sprite{position:absolute;width:0;height:0;overflow:hidden}",
        *(f'.wbp-classic [data-cols="{count}"]{{grid-template-columns:repeat({count},1fr)}}'
          for count in range(1, 13)),
        *(f'.wbp-classic [data-icon-mult="{step / 20:.2f}"]{{--icon-mult:{step / 20:.2f}}}'
          for step in range(20, 53)),
    ]
    return "\n".join(rules + extra)


def _fixture(block_id: str, seed: int) -> dict:
    data = classic_mock._block(block_id, seed, random.Random(seed * 7919), "animals")
    data = {key: value for key, value in data.items() if key != "block"}
    return data


def fixtures(block_id: str) -> dict[str, dict]:
    """Minimum, normal and maximum content drawn from the classic mock writer."""
    candidates = []
    v2 = Draft202012Validator(content_schema(block_id))
    for seed in range(1, 25):
        data = _fixture(block_id, seed)
        if not problems(block_id, data) and v2.is_valid(data):
            candidates.append(data)
    if not candidates:
        raise ValueError(f"no valid sample content for classic block {block_id}")
    by_size = sorted(candidates, key=lambda item: len(json.dumps(item)))
    return {"minimum": by_size[0], "normal": by_size[len(by_size) // 2],
            "maximum": by_size[-1]}


def sizes() -> dict[str, str]:
    """The measured V2 size of every classic block (scripts/classic_sizes.py)."""
    return json.loads(SIZES_FILE.read_text(encoding="utf-8"))


def classic_package(block_id: str, size: str | None = None) -> dict:
    """A complete schema-2 package for one classic block."""
    if block_id not in CLASSIC_IDS:
        raise KeyError(block_id)
    label = " ".join(part.capitalize() for part in block_id.split("-"))
    return {
        "schema_version": 2, "kind": "workbook-block", "id": f"{CLASSIC_PREFIX}{block_id}",
        "version": 1, "label": f"Classic: {label}", "order": 500,
        "size": size or sizes()[block_id],
        "content_prompt": (
            f"Content for the classic '{block_id}' activity from the original workbook "
            "engine. Fill every field the schema asks for; the classic engine checks that "
            "the page can actually be answered (counts that match, paths that stay on the "
            "grid, puzzles with one solution) and rejects content that cannot."),
        "content_schema": content_schema(block_id),
        "assets": {"icons": [], "fonts": []},
        "layout": {"type": "classic_block", "block": block_id},
        "rules": {"answer": {"type": "classic"}, "assertions": []},
        "fixtures": fixtures(block_id),
    }


def unescape(value: Any) -> Any:
    """Undo the registry's defensive escaping; the classic renderer escapes itself."""
    if isinstance(value, str):
        return html.unescape(value)
    if isinstance(value, list):
        return [unescape(item) for item in value]
    if isinstance(value, dict):
        return {key: unescape(item) for key, item in value.items()}
    return value
