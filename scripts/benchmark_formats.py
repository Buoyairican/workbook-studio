"""Build the Book Format V2 benchmark: eight mixed-subject books at both trims.

Every stage of the engine work is checked against the same books.  The
script goes through the real Studio path in a temporary library:

1. nine general-purpose Block Lab packages are imported and print-proved at
   every reader age band;
2. one Book Format per book is published, which runs the whole-format
   private print test;
3. each book is planned, filled, built and preflighted at 6x9 and 8.5x11.

It then measures every activity slot in the finished HTML (blank space in the
slot, smallest printed text) and writes, under ``output/benchmark/`` unless
``--out`` says otherwise:

- ``<book>-<trim>.pdf`` and ``<book>-<trim>.png`` (a sheet of sample pages);
- ``report.json`` and ``report.md``.

``check`` exits non-zero when any book fails to build or preflight, or when a
slot prints text smaller than its reader age band allows.

    python -B scripts/benchmark_formats.py run
    python -B scripts/benchmark_formats.py check --books cvc-phonics
"""
from __future__ import annotations

import argparse
import copy
import json
import statistics
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kidsbook.fit import browser  # noqa: E402
from workbook_studio.definitions import default_registry  # noqa: E402
from workbook_studio.format_v2_catalog import BUILTIN_FONT_REF, compile_format_record  # noqa: E402
from workbook_studio.format_v2_design import tokens  # noqa: E402
from workbook_studio.format_v2_runtime import FormatV2Book  # noqa: E402
from workbook_studio.guided_manager import GuidedManager  # noqa: E402

TRIMS = ("6x9", "8.5x11")
SAMPLE_PAGES = (2, 3, 5, 6, 7, 8)       # physical pages drawn on each sheet (1-based)


# --- nine general-purpose blocks ------------------------------------------------

def _text(maximum: int, minimum: int = 1) -> dict:
    return {"type": "string", "minLength": minimum, "maxLength": maximum}


def _array(items: dict, minimum: int, maximum: int) -> dict:
    return {"type": "array", "items": items, "minItems": minimum, "maxItems": maximum}


def _package(identifier: str, label: str, size: str, properties: dict, layout: dict,
             fixtures: dict, *, icon: str, prompt: str, answer: dict | None = None) -> dict:
    return {
        "schema_version": 2, "kind": "workbook-block", "id": identifier, "version": 1,
        "label": label, "order": 10, "size": size, "content_prompt": prompt,
        "content_schema": {
            "$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object",
            "additionalProperties": False, "required": ["instruction", *properties],
            "properties": {"instruction": _text(60, 3), **properties},
        },
        "assets": {"icons": [{"id": icon, "version": 1}], "fonts": []},
        "shell": {"instruction": "instruction", "icon": icon},
        "layout": layout,
        "rules": {"answer": answer or {"type": "open_response", "text": "Answers will vary."},
                  "assertions": [{"type": "nonblank", "field": "instruction"}]},
        "fixtures": fixtures,
    }


def _fixtures(minimum: dict, normal: dict, maximum: dict) -> dict:
    return {"minimum": {"instruction": "Do it.", **minimum},
            "normal": {"instruction": "Read it, then write your answer.", **normal},
            "maximum": {"instruction": "Read each one carefully, then write your answer.",
                        **maximum}}


CELL = {"type": "box", "style": {"border": "medium", "radius": "sm"},
        "children": [{"type": "spacer", "size": "xs"}]}

PACKAGES = [
    _package(
        "word-and-line", "Word and Line", "one_fifth",
        {"prompt": _text(24)},
        {"type": "row", "style": {"gap": "md", "align": "center"}, "children": [
            {"type": "text", "source": "prompt",
             "style": {"font_size": "heading", "font_weight": "bold"}},
            {"type": "writing_lines", "count": 1, "line_style": "dashed"}]},
        _fixtures({"prompt": "cat"}, {"prompt": "hat"}, {"prompt": "wheelbarrow and a kite"}),
        icon="pencil", prompt="One word or short phrase the child copies on the line."),
    _package(
        "sound-boxes", "Sound Boxes", "one_third",
        {"word": _text(12), "sounds": _array(_text(3), 2, 6)},
        {"type": "stack", "style": {"gap": "md", "align": "center"}, "children": [
            {"type": "text", "source": "word",
             "style": {"font_size": "heading", "font_weight": "bold"}},
            {"type": "repeat", "source": "sounds", "columns": 6,
             "style": {"gap": "sm"}, "template": CELL},
            {"type": "writing_lines", "count": 1, "line_style": "solid"}]},
        _fixtures({"word": "at", "sounds": ["a", "t"]},
                  {"word": "cat", "sounds": ["c", "a", "t"]},
                  {"word": "splashes", "sounds": ["s", "p", "l", "a", "sh", "es"]}),
        icon="bell",
        prompt="A word and its sounds; the child writes one sound in each box."),
    _package(
        "choice-question", "Choice Question", "one_fifth",
        {"question": _text(70), "choices": _array(_text(18), 2, 4), "answer": {
            "type": "integer", "minimum": 0, "maximum": 3}},
        {"type": "stack", "style": {"gap": "sm"}, "children": [
            {"type": "text", "source": "question"},
            {"type": "choice_list", "source": "choices", "columns": 4, "marker": "circle"}]},
        _fixtures({"question": "Pick one.", "choices": ["a", "b"], "answer": 0},
                  {"question": "Which word rhymes with cat?", "choices": ["hat", "dog", "sun"],
                   "answer": 0},
                  {"question": "Which word names a person, place, or thing in this sentence?",
                   "choices": ["quickly moving", "beautiful", "the playground", "jumped over"],
                   "answer": 2}),
        icon="check", prompt="A question with 2 to 4 short choices and the index of the answer.",
        answer={"type": "indexed_choice", "choices_field": "choices", "index_field": "answer"}),
    _package(
        "problem-grid", "Problem Grid", "one_third",
        {"problems": _array(_text(14), 3, 6)},
        {"type": "repeat", "source": "problems", "columns": 3, "style": {"gap": "md"},
         "template": {"type": "row", "style": {"gap": "sm", "align": "center"}, "children": [
             {"type": "text", "source": "$item", "style": {"font_size": "label"}},
             {"type": "box", "style": {"border": "thin", "radius": "sm"},
              "children": [{"type": "spacer", "size": "sm"}]}]}},
        _fixtures({"problems": ["1 + 1 =", "2 + 1 =", "3 + 1 ="]},
                  {"problems": ["4 + 5 =", "7 + 2 =", "6 + 6 =", "9 + 3 =", "8 + 5 =",
                                "2 + 9 ="]},
                  {"problems": ["3/4 + 5/8 =", "12 x 11 =", "144 / 12 =", "2.5 x 4 =",
                                "7/8 - 1/4 =", "15% of 80 ="]}),
        icon="star", prompt="Three to six short problems, each followed by an answer box."),
    _package(
        "short-answer", "Short Answer", "one_third",
        {"question": _text(120)},
        {"type": "stack", "style": {"gap": "sm"}, "children": [
            {"type": "text", "source": "question"},
            {"type": "writing_lines", "count": 3, "line_style": "solid"}]},
        _fixtures({"question": "Why?"},
                  {"question": "What did Sam find at the park? Use a full sentence."},
                  {"question": "Explain why the character changed her mind at the end, "
                               "and give one clue from the text that shows it."}),
        icon="pencil", prompt="One open question the child answers in full sentences."),
    _package(
        "reading-passage", "Reading Passage", "one_third",
        {"passage": _text(420)},
        {"type": "stack", "style": {"gap": "sm"}, "children": [
            {"type": "text", "source": "passage"}]},
        _fixtures({"passage": "Sam ran."},
                  {"passage": "Sam went to the park with his dog, Max. Max ran to the pond "
                              "and barked at a duck. The duck flew away. Sam laughed and "
                              "threw a stick for Max to chase instead."},
                  {"passage": ("The water cycle moves water between the land, the oceans and "
                               "the sky. Heat from the sun turns water into vapor, which rises "
                               "and cools into clouds. When the droplets grow heavy they fall "
                               "as rain or snow, and rivers carry much of that water back to "
                               "the sea, where the cycle begins again. ") * 1
                   + "Plants also release water vapor through their leaves."}),
        icon="book-open", prompt="A short passage at the reader's level, 2 to 5 sentences."),
    _package(
        "word-sort", "Word Sort", "one_third",
        {"words": _text(80), "left": _text(16), "right": _text(16)},
        {"type": "stack", "style": {"gap": "sm"}, "children": [
            {"type": "text", "source": "words", "style": {"font_weight": "semibold",
                                                          "text_align": "center"}},
            {"type": "grid", "columns": 2, "style": {"gap": "md"}, "children": [
                {"type": "stack", "style": {"gap": "xs"}, "children": [
                    {"type": "text", "source": "left", "style": {"font_weight": "bold",
                                                                 "text_align": "center"}},
                    {"type": "box", "style": {"border": "dashed", "radius": "md"},
                     "children": [{"type": "writing_lines", "count": 3,
                                   "line_style": "dotted"}]}]},
                {"type": "stack", "style": {"gap": "xs"}, "children": [
                    {"type": "text", "source": "right", "style": {"font_weight": "bold",
                                                                  "text_align": "center"}},
                    {"type": "box", "style": {"border": "dashed", "radius": "md"},
                     "children": [{"type": "writing_lines", "count": 3,
                                   "line_style": "dotted"}]}]}]}]},
        _fixtures({"words": "cat, run", "left": "Nouns", "right": "Verbs"},
                  {"words": "dog - jump - tree - sing - ball - swim",
                   "left": "Nouns", "right": "Verbs"},
                  {"words": "evaporation, chlorophyll, condensation, stamen, "
                            "precipitation, root",
                   "left": "Plant biology", "right": "Water cycle"}),
        icon="leaf", prompt="Six words for the child to sort into two labelled groups."),
    _package(
        "match-pairs", "Match Pairs", "one_third",
        {"terms": _array(_text(18), 3, 5), "meanings": _array(_text(40), 3, 5)},
        {"type": "grid", "columns": 2, "style": {"gap": "lg"}, "children": [
            {"type": "choice_list", "source": "terms", "columns": 1, "marker": "number"},
            {"type": "choice_list", "source": "meanings", "columns": 1, "marker": "letter"}]},
        _fixtures({"terms": ["a", "b", "c"], "meanings": ["x", "y", "z"]},
                  {"terms": ["big", "fast", "happy"], "meanings": ["glad", "large", "quick"]},
                  {"terms": ["photosynthesis", "evaporation", "condensation",
                             "precipitation", "transpiration"],
                   "meanings": ["water vapor cools into droplets",
                                "plants release water through leaves",
                                "water falls as rain or snow",
                                "plants make food from sunlight",
                                "liquid water turns into vapor"]}),
        icon="sparkles", prompt="Three to five terms and their shuffled meanings to match."),
    _package(
        "draw-and-write", "Draw and Write", "full",
        {"prompt": _text(90)},
        {"type": "stack", "style": {"gap": "md"}, "children": [
            {"type": "text", "source": "prompt", "style": {"font_size": "label"}},
            {"type": "box", "style": {"border": "dashed", "radius": "md"},
             "children": [{"type": "spacer", "size": "lg"}]},
            {"type": "writing_lines", "count": 3, "line_style": "solid"}]},
        _fixtures({"prompt": "Draw it."},
                  {"prompt": "Draw a cat in a hat. Then write about your picture."},
                  {"prompt": "Draw the water cycle with arrows, then label each step and "
                             "write what happens at each one."}),
        icon="sun", prompt="A drawing prompt followed by a sentence to write."),
]
PACKAGE_UNITS = {"one_fifth": 3, "one_third": 5, "full": 15}


# --- eight books ----------------------------------------------------------------------

@dataclass(frozen=True)
class Book:
    key: str
    title: str
    audience: str
    band: str
    style: str
    sections: tuple[tuple[str, str], ...]        # (section title, block id), 3 pages each
    content: Callable[[str, int, int], dict]     # (block id, page, slot) -> content


def _cycle(values, index):
    return values[index % len(values)]


CVC = ["cat", "hat", "map", "bed", "pen", "pig", "sit", "dog", "sun", "bug", "cup", "jam"]
SIGHT = ["the", "and", "see", "look", "play", "said", "have", "come"]


def _cvc(block: str, page: int, slot: int) -> dict:
    word = _cycle(CVC, page * 5 + slot)
    if block == "sound-boxes":
        return {"instruction": "Say each sound. Write one in each box.", "word": word,
                "sounds": list(word)}
    if block == "word-and-line":
        return {"instruction": "Read the word. Write it.", "prompt": word}
    return {"instruction": "Draw and write.",
            "prompt": f"Draw a {word}. Then write the word {word}."}


def _sight(block: str, page: int, slot: int) -> dict:
    word = _cycle(SIGHT, page + slot)
    if block == "choice-question":
        others = [item for item in SIGHT if item != word][slot % 3:slot % 3 + 2]
        return {"instruction": "Circle the word.", "question": f"Find: {word}",
                "choices": [word, *others], "answer": 0}
    return {"instruction": "Trace, then write.", "prompt": word}


def _addition(block: str, page: int, slot: int) -> dict:
    if block == "problem-grid":
        return {"instruction": "Add. Write the sum.", "problems": [
            f"{(page + n) % 9 + 1} + {(slot * 3 + n) % 9 + 1} =" for n in range(6)]}
    return {"instruction": "Solve the story problem.",
            "question": f"Mia has {page % 7 + 3} shells. She finds {slot + 4} more. "
                        "How many shells does she have now?"}


def _grammar(block: str, page: int, slot: int) -> dict:
    if block == "word-sort":
        return {"instruction": "Sort the words.",
                "words": "dog - run - tree - sing - ball - jump",
                "left": "Nouns", "right": "Verbs"}
    return {"instruction": "Circle the noun.", "question": "Which word names a thing?",
            "choices": ["kite", "fly", "fast"], "answer": 0}


def _reading(block: str, page: int, slot: int) -> dict:
    if block == "reading-passage":
        return {"instruction": "Read the passage.",
                "passage": "Nora found an old map in her grandfather's attic. It showed a "
                           "path from the barn to the creek, marked with three small "
                           "stars. She folded it carefully and ran to find her brother."}
    if block == "choice-question":
        return {"instruction": "Choose the best answer.",
                "question": "Where did Nora find the map?",
                "choices": ["the attic", "the barn", "the creek"], "answer": 0}
    return {"instruction": "Answer in a full sentence.",
            "question": "What do you think the three stars on the map mean? Why?"}


def _fractions(block: str, page: int, slot: int) -> dict:
    if block == "problem-grid":
        return {"instruction": "Add the fractions.", "problems": [
            f"{n % 3 + 1}/{page % 3 + 4} + 1/{page % 3 + 4} =" for n in range(6)]}
    return {"instruction": "Explain your thinking.",
            "question": "Is 3/4 bigger or smaller than 2/3? Explain how you know."}


def _science(block: str, page: int, slot: int) -> dict:
    if block == "match-pairs":
        return {"instruction": "Match each term to its meaning.",
                "terms": ["evaporation", "condensation", "precipitation", "runoff"],
                "meanings": ["water falls as rain or snow", "liquid turns into vapor",
                             "water flows over land", "vapor cools into droplets"]}
    if block == "draw-and-write":
        return {"instruction": "Draw and label.",
                "prompt": "Draw the water cycle. Label evaporation, condensation and "
                          "precipitation."}
    return {"instruction": "Answer the question.",
            "question": "Explain how the sun drives the water cycle."}


def _algebra(block: str, page: int, slot: int) -> dict:
    if block == "problem-grid":
        return {"instruction": "Solve for x.", "problems": [
            f"{n + 2}x + {page % 5 + 1} = {3 * (n + 2) + page % 5 + 1}" for n in range(6)]}
    return {"instruction": "Solve and show your work.",
            "question": "A ticket costs $4 more than a snack. Two tickets and one snack "
                        "cost $29. What does one ticket cost?"}


BOOKS = [
    Book("cvc-phonics", "CVC Word Builders", "Ages 4-6", "4-6", "card",
         (("Short A Words", "sound-boxes"), ("Write Short A", "word-and-line"),
          ("Short E Words", "sound-boxes"), ("Short I Words", "sound-boxes"),
          ("Draw and Write", "draw-and-write"), ("Short O and U", "word-and-line")), _cvc),
    Book("sight-words", "My First Sight Words", "Preschool and kindergarten", "4-6", "outline",
         (("Find the Word", "choice-question"), ("Write the Word", "word-and-line"),
          ("Find It Again", "choice-question"), ("Words I Know", "word-and-line"),
          ("Circle and Say", "choice-question"), ("Word Review", "word-and-line")), _sight),
    Book("addition", "Addition Facts to 20", "Grade 1", "7-9", "card",
         (("Adding to 10", "problem-grid"), ("Story Problems", "short-answer"),
          ("Adding to 15", "problem-grid"), ("Adding to 20", "problem-grid"),
          ("More Story Problems", "short-answer"), ("Fact Review", "problem-grid")), _addition),
    Book("grammar", "Nouns and Verbs", "Grade 2", "7-9", "plain",
         (("Sorting Words", "word-sort"), ("Spot the Noun", "choice-question"),
          ("People and Things", "word-sort"), ("Action Words", "word-sort"),
          ("Noun Check", "choice-question"), ("Mixed Review", "word-sort")), _grammar),
    Book("reading", "Reading Detectives", "Grade 4", "10-11", "card",
         (("The Old Map", "reading-passage"), ("Details in the Text", "choice-question"),
          ("Making Inferences", "short-answer"), ("Story Clues", "reading-passage"),
          ("Check Your Reading", "choice-question"), ("Think and Explain", "short-answer")),
         _reading),
    Book("fractions", "Fraction Practice", "Grade 5", "10-11", "outline",
         (("Like Denominators", "problem-grid"), ("Explain It", "short-answer"),
          ("Adding Fractions", "problem-grid"), ("Compare and Explain", "short-answer"),
          ("Fraction Sums", "problem-grid"), ("Fraction Review", "problem-grid")), _fractions),
    Book("science", "Water Cycle Vocabulary", "Grade 7", "12-14", "card",
         (("Key Terms", "match-pairs"), ("Explain the Cycle", "short-answer"),
          ("Terms Review", "match-pairs"), ("Draw the Cycle", "draw-and-write"),
          ("Match Again", "match-pairs"), ("Final Questions", "short-answer")), _science),
    Book("algebra", "One-Step to Two-Step Equations", "Grade 8", "12-14", "plain",
         (("Solve for x", "problem-grid"), ("Word Problems", "short-answer"),
          ("Two-Step Equations", "problem-grid"), ("More Equations", "problem-grid"),
          ("Real-World Problems", "short-answer"), ("Equation Review", "problem-grid")),
         _algebra),
]


# --- building -----------------------------------------------------------------------------

class _Style:
    book_factory = FormatV2Book


class _Registry:
    @staticmethod
    def style(_identifier, _version):
        return _Style()


class _Service:
    registry = _Registry()

    def __init__(self, project: Path):
        self.project = project

    def resolve_project(self, _project):
        return self.project

    def _event(self, *_args, **_kwargs):
        return None


def _format_spec(book: Book, packages: dict) -> dict:
    used = sorted({block for _, block in book.sections})
    return {
        "schema_version": 2, "description": f"Benchmark format: {book.title}.",
        "supported_trims": list(TRIMS), "assets": [],
        "icons": sorted(({"id": icon, "version": 1} for icon in {
            ref["id"] for block in used for ref in packages[block]["assets"]["icons"]}),
            key=lambda ref: ref["id"]),
        "pictures": [],
        "fonts": {"body": {"id": BUILTIN_FONT_REF[0], "version": BUILTIN_FONT_REF[1]},
                  "heading": {"id": BUILTIN_FONT_REF[0], "version": BUILTIN_FONT_REF[1]}},
        "title_page": {"mode": "dynamic", "template": "centered", "show_author": True},
        "page_model": {"kind": "vertical-units", "units": 15, "slot_padding_pt": 6,
                       "max_slots": 5, "layout_revision": 2, "age_band": book.band},
        "blocks": [{"ref": {"id": block, "version": 1},
                    "allowed_units": [PACKAGE_UNITS[packages[block]["size"]]]}
                   for block in used],
        "progression": {"mode": "flat", "allocation": "largest-remainder", "phases": [{
            "id": "practice", "label": "Practice", "weight": 100, "difficulty": 2,
            "block_ids": used}]},
        "theme": {"heading_color": "#1d3557", "rule_color": "#457b9d",
                  "accent_color": "#e76f51", "block_style": book.style},
    }


def _plan_and_content(book: Book, packages: dict) -> tuple[dict, list[dict]]:
    plan, pages = [], []
    for index, (title, block) in enumerate(book.sections):
        units = PACKAGE_UNITS[packages[block]["size"]]
        for repeat in range(3):
            number = index * 3 + repeat + 1
            slots = [{"slot": slot, "units": units, "block": {"id": block, "version": 1}}
                     for slot in range(1, 15 // units + 1)]
            plan.append({"page": number, "phase": "practice", "title": title, "slots": slots})
            pages.append({"page": number, "slots": [
                {"slot": slot["slot"], "block": slot["block"],
                 "content": book.content(block, number, slot["slot"])} for slot in slots]})
    return {"schema_version": 2, "pages": plan}, pages


_MEASURE = """() => [...document.querySelectorAll('.fv2-content-page .format-slot')].map(slot => {
  const body = slot.querySelector('.wbp-slot-body') || slot;
  const box = body.getBoundingClientRect();
  let top = Infinity, bottom = -Infinity, smallest = Infinity;
  const marks = body.querySelectorAll('.wbp-writing-line, .wbp-answer-area, .wbp-answer-cell,'
    + ' .wbp-picture, .wbp-icon, .wbp-choice-marker');
  for (const node of marks) {
    const r = node.getBoundingClientRect();
    if (r.height > 0) { top = Math.min(top, r.top); bottom = Math.max(bottom, r.bottom); }
  }
  const walker = document.createTreeWalker(slot, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    if (!node.textContent.trim()) continue;
    const range = document.createRange(); range.selectNodeContents(node);
    const r = range.getBoundingClientRect();
    const size = parseFloat(getComputedStyle(node.parentElement).fontSize) * 0.75;
    smallest = Math.min(smallest, size);
    if (body.contains(node)) { top = Math.min(top, r.top); bottom = Math.max(bottom, r.bottom); }
  }
  const used = bottom > top ? (bottom - top) / box.height : 0;
  return {blank: Math.max(0, 1 - used), smallest_pt: smallest};
})"""


def _sheet(pdf_path: Path, target: Path) -> None:
    import pypdfium2 as pdfium
    from PIL import Image

    document = pdfium.PdfDocument(str(pdf_path))
    images = [document[number - 1].render(scale=1.0).to_pil()
              for number in SAMPLE_PAGES if number <= len(document)]
    height = 720
    images = [image.resize((round(image.width * height / image.height), height))
              for image in images]
    sheet = Image.new("RGB", (sum(image.width for image in images) + 12 * len(images),
                              height), (128, 128, 128))
    x = 0
    for image in images:
        sheet.paste(image, (x, 0))
        x += image.width + 12
    sheet.save(target)
    document.close()


def run(out: Path, selected: list[str] | None = None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    books = [book for book in BOOKS if not selected or book.key in selected]
    unknown = sorted(set(selected or ()) - {book.key for book in BOOKS})
    if unknown:
        raise SystemExit(f"unknown books: {', '.join(unknown)}")
    packages = {item["id"]: item for item in PACKAGES}
    report: dict[str, Any] = {"books": {}, "blocks": {}}
    with tempfile.TemporaryDirectory(prefix="format-benchmark-") as temporary:
        root = Path(temporary)
        manager = GuidedManager(root / "books", default_registry())
        needed = sorted({block for book in books for _, block in book.sections})
        for block in needed:
            record = manager.publish_block_package(copy.deepcopy(packages[block]))
            report["blocks"][block] = record["package"]["proof"]["age_bands"]
        for book in books:
            entry: dict[str, Any] = {"band": book.band, "style": book.style, "trims": {}}
            report["books"][book.key] = entry
            try:
                record = manager.publish_format_v2(f"bench-{book.key}", book.title,
                                                   _format_spec(book, packages))
                category, _ = compile_format_record(record, manager, manager.format_store)
            except Exception as exc:        # a format failure is a benchmark result
                entry["error"] = f"{type(exc).__name__}: {getattr(exc, 'message', exc)}"
                entry["details"] = list(getattr(exc, "details", ()) or ())
                continue
            runtime = category.runtime
            plan, pages = _plan_and_content(book, packages)
            for trim in TRIMS:
                project = root / "projects" / f"{book.key}-{trim}"
                (project / "content").mkdir(parents=True)
                meta = {"niche": book.title, "title": book.title,
                        "author": "Workbook Studio Benchmark", "audience": book.audience,
                        "pages": len(plan["pages"]), "year": 2026, "trim": trim,
                        "details": {}, "studio": {
                            "schema_version": 1, "project_id": project.name,
                            "generation_mode": "manual",
                            "engine": {"id": "format-v2", "version": 2},
                            "category": {"id": record["id"], "version": record["version"]},
                            "style": {"id": f"format-{record['id']}",
                                      "version": record["version"]},
                            "definition_fingerprints": {}}}
                intro = {"heading": "Welcome!",
                         "paragraphs": [f"This book practises {book.title.lower()}.",
                                        "Take your time and do one page a day."]}
                (project / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
                (project / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
                (project / "intro.json").write_text(json.dumps(intro), encoding="utf-8")
                for number in range(0, len(pages), runtime.batch_size):
                    batch = {"schema_version": 2,
                             "pages": pages[number:number + runtime.batch_size]}
                    (project / "content" /
                     f"batch-{number // runtime.batch_size + 1:02d}.json").write_text(
                        json.dumps(batch), encoding="utf-8")
                result_entry: dict[str, Any] = {}
                entry["trims"][trim] = result_entry
                try:
                    runtime._validate_plan(plan, meta)
                    built = runtime.build_pdf(_Service(project), project)
                except Exception as exc:
                    result_entry["error"] = f"{type(exc).__name__}: {getattr(exc, 'message', exc)}"
                    result_entry["details"] = list(getattr(exc, "details", ()) or ())
                    continue
                pdf = out / f"{book.key}-{trim}.pdf"
                pdf.write_bytes(built.pdf_path.read_bytes())
                _sheet(pdf, out / f"{book.key}-{trim}.png")
                with browser() as page:
                    page.set_content(built.html_path.read_text(encoding="utf-8"),
                                     wait_until="load")
                    page.evaluate("() => document.fonts.ready")
                    slots = page.evaluate(_MEASURE)
                manifest = json.loads((built.output_dir / "manifest.json").read_text())
                caption = tokens(book.band, trim).fonts["caption"]
                blanks = [slot["blank"] for slot in slots]
                result_entry.update({
                    "pages": manifest["preflight"]["pages"],
                    "preflight_ok": manifest["preflight"]["ok"],
                    "slots": len(slots),
                    "blank_median": round(statistics.median(blanks), 3),
                    "blank_worst": round(max(blanks), 3),
                    "smallest_text_pt": round(min(slot["smallest_pt"] for slot in slots), 1),
                    "smallest_allowed_pt": caption,
                })
    (out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (out / "report.md").write_text(_markdown(report), encoding="utf-8")
    return report


def _markdown(report: dict) -> str:
    lines = ["# Book Format benchmark", "",
             "Blank = share of a slot's box with no printed content between the first and "
             "last mark (lower is fuller).", "",
             "| Book | Ages | Trim | Pages | Preflight | Blank median | Blank worst | "
             "Smallest text |", "|---|---|---|---|---|---|---|---|"]
    for key, book in report["books"].items():
        if "error" in book:
            lines.append(f"| {key} | {book['band']} | both | – | FAILED: {book['error']} | | | |")
            continue
        for trim, row in book["trims"].items():
            if "error" in row:
                lines.append(f"| {key} | {book['band']} | {trim} | – | FAILED: {row['error']} "
                             f"{' '.join(row['details'])} | | | |")
                continue
            lines.append(
                f"| {key} | {book['band']} | {trim} | {row['pages']} | "
                f"{'pass' if row['preflight_ok'] else 'FAIL'} | {row['blank_median']:.0%} | "
                f"{row['blank_worst']:.0%} | {row['smallest_text_pt']}pt |")
    lines += ["", "## Reader ages each block fits", ""]
    lines += [f"- {block}: {', '.join(bands)}" for block, bands in report["blocks"].items()]
    return "\n".join(lines) + "\n"


def failures(report: dict) -> list[str]:
    problems = []
    for key, book in report["books"].items():
        if "error" in book:
            problems.append(f"{key}: {book['error']} {' '.join(book.get('details', []))}")
            continue
        for trim, row in book["trims"].items():
            if "error" in row:
                problems.append(f"{key} {trim}: {row['error']} {' '.join(row['details'])}")
            elif not row["preflight_ok"]:
                problems.append(f"{key} {trim}: preflight failed")
            elif row["smallest_text_pt"] < row["smallest_allowed_pt"] - 0.01:
                problems.append(f"{key} {trim}: text at {row['smallest_text_pt']}pt is below "
                                f"{row['smallest_allowed_pt']}pt")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("run", "check"))
    parser.add_argument("--out", type=Path, default=ROOT / "output" / "benchmark")
    parser.add_argument("--books", nargs="*", help="only these book keys")
    args = parser.parse_args(argv)
    report = run(args.out, args.books)
    print((args.out / "report.md").read_text(encoding="utf-8"))
    problems = failures(report)
    if args.command == "check" and problems:
        print("benchmark check failed:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
