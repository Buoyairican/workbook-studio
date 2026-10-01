"""The Component Kit: the reviewed way to add a Studio component.

A component is Studio code (``workbook_studio/block_components.py``) that a
Block Lab package can name.  Because packages and books pin the markup a
component prints, an existing component's output must never change silently.
This script guards that and scaffolds new components:

    python -B scripts/component_kit.py check    # every component still prints the same
    python -B scripts/component_kit.py record   # accept an intentional change (review it!)
    python -B scripts/component_kit.py new NAME # print the checklist for a new component

``check`` renders one example package per component (``EXAMPLES``) and compares
a hash of the markup, and of the shared component and classic stylesheets, with
``tests/fixtures/component-snapshots.json``.  See docs/COMPONENT_KIT.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from workbook_studio.block_grid import install as install_grid  # noqa: E402

install_grid()            # the dot_grid piece is registered at run time

from workbook_studio.block_components import COMPONENT_CSS, COMPONENT_TYPES  # noqa: E402
from workbook_studio.block_packages import validate_block_package  # noqa: E402
from workbook_studio.classic_blocks import classic_package, stylesheet  # noqa: E402
from workbook_studio.starter_blocks import starter_blocks  # noqa: E402

SNAPSHOTS = ROOT / "tests" / "fixtures" / "component-snapshots.json"

# One package per component that exercises it.  Add the new component's
# starter block (or a small package) here when you add a component.
STARTER_EXAMPLE = {
    "letter_boxes": "sound-boxes", "word_bank": "word-sort", "sort_columns": "word-sort",
    "match_columns": "rhyme-match", "sentence_frame": "fill-the-blank",
    "handwriting_rows": "trace-and-write", "count_group": "count-and-write",
    "table": "fact-table", "answer_box": "word-problem", "draw_box": "word-problem",
    "number_line": "number-line-hop", "clock_face": "tell-the-time",
    "ten_frame": "ten-frame-count",
}


def _picture_card_example() -> tuple[dict, dict]:
    payload = {
        "schema_version": 2, "kind": "workbook-block", "id": "kit-picture-card", "version": 1,
        "label": "Kit Picture Card", "order": 1, "size": "one_third",
        "content_prompt": "A caption for the picture.",
        "content_schema": {"$schema": "https://json-schema.org/draft/2020-12/schema",
                           "type": "object", "additionalProperties": False,
                           "required": ["caption"],
                           "properties": {"caption": {"type": "string", "minLength": 1,
                                                      "maxLength": 20}}},
        "assets": {"icons": [], "pictures": [{"id": "kit-cat", "version": 1}], "fonts": []},
        "layout": {"type": "picture_card", "picture": "kit-cat", "size": "lg",
                   "caption_source": "caption"},
        "rules": {"answer": {"type": "open_response", "text": "Answers will vary."},
                  "assertions": []},
        "fixtures": {name: {"caption": "cat"} for name in ("minimum", "normal", "maximum")},
    }
    return payload, {"available_pictures": {("kit-cat", 1)}}


def _dot_grid_example() -> tuple[dict, dict]:
    words = ["name", "gate", "vase", "rake"]
    items = [{"kind": "box", "at": [6.5, 3], "width": 12, "height": 5}]
    items += [{"kind": "line", "from": [x, 0.5], "to": [x, 5.5]} for x in (3.5, 6.5, 9.5)]
    items += [{"kind": "text", "at": [2 + 3 * index, 1.25], "width": 2.5, "source": "words",
               "index": index} for index in range(4)]
    payload = {
        "schema_version": 2, "kind": "workbook-block", "id": "kit-dot-grid", "version": 1,
        "label": "Kit Dot Grid", "order": 1, "size": "one_third",
        "content_prompt": "Four short words to draw.",
        "content_schema": {"$schema": "https://json-schema.org/draft/2020-12/schema",
                           "type": "object", "additionalProperties": False,
                           "required": ["words"],
                           "properties": {"words": {"type": "array", "minItems": 4,
                                                    "maxItems": 4,
                                                    "items": {"type": "string", "minLength": 1,
                                                              "maxLength": 8}}}},
        "assets": {"icons": [], "fonts": []},
        "layout": {"type": "dot_grid", "columns": 12, "rows": 5, "items": items},
        "rules": {"answer": {"type": "open_response", "text": "Answers will vary."},
                  "assertions": []},
        "fixtures": {name: {"words": words} for name in ("minimum", "normal", "maximum")},
    }
    return payload, {}


def examples() -> dict[str, tuple[dict, dict]]:
    """component -> (package payload, extra validate_block_package arguments)."""
    starters = {item["id"]: item for item in starter_blocks()}
    result = {name: (starters[block], {}) for name, block in STARTER_EXAMPLE.items()}
    result["picture_card"] = _picture_card_example()
    result["classic_block"] = (classic_package("maze-path"), {})
    result["dot_grid"] = _dot_grid_example()
    missing = sorted(COMPONENT_TYPES - set(result))
    if missing:
        raise SystemExit(f"no Component Kit example for: {', '.join(missing)}")
    return result


def snapshot() -> dict[str, str]:
    digests = {}
    for name, (payload, extra) in sorted(examples().items()):
        package = validate_block_package(payload, **extra)
        markup = package.render(payload["fixtures"]["normal"], layout_revision=2)
        digests[name] = hashlib.sha256(markup.encode("utf-8")).hexdigest()
    digests["css:components"] = hashlib.sha256(COMPONENT_CSS.encode("utf-8")).hexdigest()
    digests["css:classic"] = hashlib.sha256(stylesheet().encode("utf-8")).hexdigest()
    return digests


def changed() -> list[str]:
    recorded = json.loads(SNAPSHOTS.read_text(encoding="utf-8")) if SNAPSHOTS.exists() else {}
    current = snapshot()
    return sorted(name for name in set(recorded) | set(current)
                  if recorded.get(name) != current.get(name))


CHECKLIST = """New component: {name}

1. Add "{name}" to COMPONENT_FIELDS, COMPONENT_HELP and (if it prints text
   or pictures) _PRINTS in workbook_studio/block_components.py; add it to
   GROWING only if it should take a slot's spare height.
2. Validate every field in validate(): name each content field it reads and
   check its schema type and bounds; fail closed on anything else.
3. Render in render(): fixed Studio markup only, every content value through
   text(); no inline style, no URL, no script. Size everything with the
   --fv2-* design variables (with 7-9/6x9 fallbacks) in COMPONENT_CSS.
4. Add the marks it prints to MEASURE_JS in workbook_studio/block_quality.py
   if the quality checks cannot see them yet.
5. Add a starter block that uses it (workbook_studio/starter_blocks.py) and map
   it in STARTER_EXAMPLE in this script.
6. Run: python -B scripts/component_kit.py record   (adds its snapshot)
        python -m pytest tests/test_component_kit.py tests/test_block_components.py
        python -B scripts/benchmark_formats.py check
Never change an existing component's output to get a new look: add a new
component name instead (for example {name}_2) so books already built keep
printing exactly as they were proved.
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("check", "record", "new"))
    parser.add_argument("name", nargs="?")
    args = parser.parse_args(argv)
    if args.command == "new":
        if not args.name or not args.name.replace("_", "").isalnum() or not args.name.islower():
            parser.error("give a lowercase snake_case component name")
        if args.name in COMPONENT_TYPES:
            parser.error(f"{args.name} already exists; choose a new name")
        print(CHECKLIST.format(name=args.name))
        return 0
    if args.command == "record":
        SNAPSHOTS.write_text(json.dumps(snapshot(), indent=2, sort_keys=True) + "\n",
                             encoding="utf-8")
        print(f"recorded {len(snapshot())} component snapshots")
        return 0
    problems = changed()
    if problems:
        print("These components print differently from their recorded snapshot:")
        for name in problems:
            print(f"  - {name}")
        print("Books already built with them would change when rebuilt. Add a new component "
              "name instead, or, for a reviewed intentional fix, run "
              "`scripts/component_kit.py record`.")
        return 1
    print("every component prints exactly as recorded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
