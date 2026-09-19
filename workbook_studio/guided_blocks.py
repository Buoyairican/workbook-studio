"""Compile a small, reviewed palette of block layouts from JSON definitions.

No field in a guided definition is HTML, CSS, JavaScript, Python, or a path.
Only the named templates below can introduce layout or answer rules. New
mechanics require a reviewed implementation, not an untrusted template file.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

from kidsbook import config as C

from .extension_blocks import BlockDefinition


_ID = re.compile(r"[a-z][a-z0-9-]*\Z")
_LAYOUT_CSS = """
.guided-prompt { font-size: 13pt; line-height: 1.3; margin: 0 0 12pt;
  overflow-wrap: anywhere; }
.guided-writing { display: grid; gap: 12pt; }
.guided-writing.comfortable { gap: 18pt; }
.guided-writing-line { height: 28pt; border-bottom: 1px solid #222; }
.guided-writing-line.dashed { border-bottom-style: dashed; }
.guided-options { display: grid; grid-template-columns: 1fr; gap: 10pt; }
.guided-options.two-column { grid-template-columns: 1fr 1fr; }
.guided-option { display: flex; align-items: flex-start; gap: 8pt; padding: 8pt;
  border: 1px solid #333; min-height: 40pt; overflow-wrap: anywhere; }
.guided-check { flex: 0 0 13pt; width: 13pt; height: 13pt; border: 1px solid #222; }
.guided-icons { display: flex; flex-wrap: wrap; gap: 12pt; align-items: center; }
.guided-icons.grid { display: grid; grid-template-columns: repeat(4, 1fr); }
.guided-icons .icon { width: 46pt; height: 46pt; max-width: 100%; color: #111; }
""".strip()


def _object(value: Any, name: str, keys: set[str]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be an object")
    actual = set(value)
    if actual != keys:
        raise ValueError(f"{name} fields must be exactly: {', '.join(sorted(keys))}")
    try:
        data = json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must contain plain JSON values") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{name} must be an object")
    return data


def _integer(settings: dict, name: str, minimum: int, maximum: int) -> int:
    value = settings[name]
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be a whole number from {minimum} to {maximum}")
    return value


def _choice(settings: dict, name: str, choices: tuple[str, ...]) -> str:
    value = settings[name]
    if not isinstance(value, str) or value not in choices:
        raise ValueError(f"{name} must be one of: {', '.join(choices)}")
    return value


def _text(maximum: int) -> dict[str, Any]:
    return {"type": "string", "minLength": 1, "maxLength": maximum}


def _schema(properties: dict[str, Any]) -> dict[str, Any]:
    return {"$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object", "additionalProperties": False,
            "required": list(properties), "properties": properties}


def _nonblank(value: str, name: str) -> None:
    if not value.strip():
        raise ValueError(f"{name} cannot be blank")


def _check_pack(icon_pack: Any, icon_id: str) -> str:
    if icon_pack is None or not isinstance(getattr(icon_pack, "ids", None), tuple):
        raise ValueError("icon-count needs an installed icon pack")
    if icon_id not in icon_pack.ids:
        raise ValueError(f"icon '{icon_id}' is missing from the icon pack")
    if not callable(getattr(icon_pack, "use", None)) or not callable(
            getattr(icon_pack, "fingerprint", None)):
        raise ValueError("icon pack is missing its renderer or fingerprint")
    digest = icon_pack.fingerprint()
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("icon pack has an invalid fingerprint")
    # Run asset lookup before activation, not first time a book renders.
    preview = icon_pack.use(icon_id)
    if not isinstance(preview, str) or "<svg" not in preview:
        raise ValueError(f"icon '{icon_id}' cannot be rendered")
    return digest


def compile_block(spec: Mapping[str, Any], icon_pack: Any = None) -> BlockDefinition:
    """Return a complete, pinned BlockDefinition for one guided template.

    Definition JSON shape: ``{id, order, template, settings}``. Every template
    accepts only its documented settings. A caller may pass a versioned
    GuidedIconPack when compiling ``icon-count``.
    """
    item = _object(spec, "block definition", {"id", "order", "template", "settings"})
    block_id = item["id"]
    if not isinstance(block_id, str) or not _ID.fullmatch(block_id):
        raise ValueError("block id must be a lowercase ASCII slug")
    order = item["order"]
    if type(order) is not int or not 0 <= order <= 10000:
        raise ValueError("block order must be a whole number from 0 to 10000")
    template = item["template"]
    if template not in ("writing-lines", "multiple-choice", "icon-count"):
        raise ValueError(f"unknown guided block template: {template!r}")

    if template == "writing-lines":
        settings = _object(item["settings"], "writing-lines settings",
                           {"lines", "line_style", "spacing", "max_prompt_chars"})
        lines = _integer(settings, "lines", 2, 12)
        line_style = _choice(settings, "line_style", ("solid", "dashed"))
        spacing = _choice(settings, "spacing", ("compact", "comfortable"))
        max_prompt = _integer(settings, "max_prompt_chars", 20, 240)
        schema = _schema({"prompt": _text(max_prompt)})
        prompt = (f"Writing practice: provide {{\"prompt\": string}} of at most {max_prompt} "
                  f"characters. The page has {lines} {line_style} writing lines.")

        def validate(data: dict) -> None:
            _nonblank(data["prompt"], "prompt")

        def render(data: dict) -> str:
            rows = "".join(f'<div class="guided-writing-line {line_style}"></div>'
                           for _ in range(lines))
            return (f'<p class="guided-prompt">{data["prompt"]}</p>'
                    f'<div class="guided-writing {spacing}">{rows}</div>')

        def budget(data: dict, trim: str) -> float:
            # Deliberately conservative; final DOM fit and PDF preflight still run.
            return 0.6 + 0.25 * ((len(data["prompt"]) + 55) // 56) + lines * (
                0.54 if spacing == "comfortable" else 0.42)

        def answer(data: dict) -> str:
            return "Open written response."

        def mock() -> dict:
            return {"prompt": "Write a sentence."}

        maximum_sample = {"prompt": "x" * max_prompt}

    elif template == "multiple-choice":
        settings = _object(item["settings"], "multiple-choice settings",
                           {"options", "layout", "max_question_chars", "max_option_chars"})
        options = _integer(settings, "options", 2, 5)
        layout = _choice(settings, "layout", ("stacked", "two-column"))
        max_question = _integer(settings, "max_question_chars", 20, 220)
        max_option = _integer(settings, "max_option_chars", 10, 120)
        schema = _schema({
            "question": _text(max_question),
            "options": {"type": "array", "minItems": options, "maxItems": options,
                        "items": _text(max_option)},
            "answer_index": {"type": "integer", "minimum": 0, "maximum": options - 1},
        })
        prompt = (f"Multiple choice: provide question (up to {max_question} characters), "
                  f"exactly {options} distinct nonblank options (each up to {max_option} "
                  "characters), and zero-based answer_index. Exactly one answer must be correct.")

        def validate(data: dict) -> None:
            _nonblank(data["question"], "question")
            if any(not option.strip() for option in data["options"]):
                raise ValueError("options cannot be blank")
            if len({option.strip().casefold() for option in data["options"]}) != options:
                raise ValueError("options must be distinct")

        def render(data: dict) -> str:
            rows = "".join('<div class="guided-option"><span class="guided-check"></span>'
                           f'<span>{option}</span></div>' for option in data["options"])
            css_class = "two-column" if layout == "two-column" else "stacked"
            return (f'<p class="guided-prompt">{data["question"]}</p>'
                    f'<div class="guided-options {css_class}">{rows}</div>')

        def budget(data: dict, trim: str) -> float:
            rows = (options + 1) // 2 if layout == "two-column" else options
            longest = max(len(option) for option in data["options"])
            return 0.6 + 0.25 * ((len(data["question"]) + 55) // 56) + rows * (
                0.72 + 0.16 * ((longest + 32) // 33))

        def answer(data: dict) -> str:
            index = data["answer_index"]
            return f"{chr(65 + index)}. {data['options'][index]}"

        def mock() -> dict:
            samples = ["One", "Two", "Three", "Four", "Five"]
            return {"question": "Choose one.", "options": samples[:options],
                    "answer_index": 0}

        maximum_sample = {"question": "x" * max_question,
                          "options": ["x" * max_option] * options, "answer_index": 0}

    else:
        settings = _object(item["settings"], "icon-count settings",
                           {"icon", "max_icons", "layout", "max_question_chars"})
        icon_id = settings["icon"]
        if not isinstance(icon_id, str) or not _ID.fullmatch(icon_id):
            raise ValueError("icon must be a lowercase ASCII slug")
        max_icons = _integer(settings, "max_icons", 2, 12)
        layout = _choice(settings, "layout", ("row", "grid"))
        max_question = _integer(settings, "max_question_chars", 20, 180)
        asset_digest = _check_pack(icon_pack, icon_id)
        schema = _schema({"question": _text(max_question),
                          "count": {"type": "integer", "minimum": 1,
                                    "maximum": max_icons}})
        prompt = (f"Counting activity: provide question (up to {max_question} characters) "
                  f"and count (1 to {max_icons}). The print page repeats the installed "
                  f"'{icon_id}' icon count times; do not provide icon markup or an answer field.")

        def validate(data: dict) -> None:
            _nonblank(data["question"], "question")

        def render(data: dict) -> str:
            if icon_pack.fingerprint() != asset_digest:
                raise ValueError("icon pack changed after this block was compiled")
            symbols = "".join(icon_pack.use(icon_id) for _ in range(data["count"]))
            return (f'<p class="guided-prompt">{data["question"]}</p>'
                    f'<div class="guided-icons {layout}">{symbols}</div>')

        def budget(data: dict, trim: str) -> float:
            columns = 4 if layout == "grid" else 5
            rows = (data["count"] + columns - 1) // columns
            return 0.6 + 0.25 * ((len(data["question"]) + 55) // 56) + rows * 0.86

        def answer(data: dict) -> str:
            return str(data["count"])

        def mock() -> dict:
            return {"question": "Count the icons.", "count": min(3, max_icons)}

        maximum_sample = {"question": "x" * max_question, "count": max_icons}

    # Conservatively check the maximum permitted content, not only a friendly
    # mock. Reserve room for the page heading and browser measurement tolerance.
    smallest_printable = min(C.get_trim(trim).content_h for trim in ("6x9", "8.5x11"))
    for trim in ("6x9", "8.5x11"):
        if budget(maximum_sample, trim) > smallest_printable - 0.6:
            raise ValueError(f"{block_id} can overflow {trim} at its configured maximum")

    canonical = {"id": block_id, "order": order, "template": template,
                 "settings": settings}
    if template == "icon-count":
        canonical["icon_pack_fingerprint"] = asset_digest
    digest = hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":"),
                                       ensure_ascii=False).encode("utf-8")).hexdigest()
    return BlockDefinition(id=block_id, order=order, schema=schema,
                           prompt_contract=prompt, renderer=render, budget=budget,
                           semantic_validator=validate, answer=answer,
                           css=_LAYOUT_CSS, mock_factory=mock,
                           configuration_digest=digest)
