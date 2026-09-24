"""Build the Book Format V2 benchmark: nine mixed-subject books at both trims.

Every stage of the engine work is checked against the same books.  The
script goes through the real Studio path in a temporary library:

1. the Studio starter blocks each book uses are imported and print-proved at
   every reader age band;
2. one Book Format per book is published, which runs the whole-format
   private print test;
3. each book gives Studio only a section outline; Studio's planner lays out
   every page, and the book is filled, built and preflighted at 6x9 and 8.5x11.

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
from workbook_studio.block_quality import MIN_FILL  # noqa: E402
from workbook_studio.format_v2_design import tokens  # noqa: E402
from workbook_studio.format_v2_runtime import FormatV2Book  # noqa: E402
from workbook_studio.guided_manager import GuidedManager  # noqa: E402
from workbook_studio.classic_blocks import _fixture, classic_package, problems  # noqa: E402
from workbook_studio.starter_blocks import starter_blocks  # noqa: E402

TRIMS = ("6x9", "8.5x11")
SAMPLE_PAGES = (2, 3, 5, 6, 7, 8)       # physical pages drawn on each sheet (1-based)


CLASSIC_USED = ("maze-path", "odd-one-out", "mini-sudoku", "what-comes-next",
                "analogy-pairs", "code-breaker")
PACKAGES = starter_blocks() + [classic_package(block_id) for block_id in CLASSIC_USED]
PACKAGE_UNITS = {"one_fifth": 3, "one_third": 5, "full": 15}


# --- nine books -----------------------------------------------------------------------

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
COUNT = ["apple", "star", "fish", "flower", "heart", "bird", "cat", "dog", "sun", "leaf"]


def _common(block: str, page: int, slot: int) -> dict | None:
    """Content for blocks whose sample text does not depend on the subject."""
    if block == "count-and-write":
        return {"instruction": "Count. Write how many.", "thing": _cycle(COUNT, page + slot),
                "count": (page * 3 + slot) % 8 + 3}
    if block == "number-line-hop":
        return {"instruction": "Hop on the number line.",
                "question": f"Start at {page % 8 + 2}. Hop {slot + 3} more. Where do you land?"}
    if block == "pattern-next":
        step = slot + 1
        return {"instruction": "What comes next?",
                "patterns": [", ".join(str(step * n) for n in range(1, 5)) + ", ___",
                             "red, blue, red, blue, ___"],
                "answers": [str(step * 5), "red"]}
    if block == "compare-numbers":
        return {"instruction": "Write <, >, or =.",
                "pairs": [f"{page * 3 + slot} ___ {slot * 7 + 2}", "45 ___ 54", "20 ___ 20",
                          "61 ___ 16", "9 ___ 19", "33 ___ 30"]}
    return None


def _cvc(block: str, page: int, slot: int) -> dict:
    word = _cycle(CVC, page * 5 + slot)
    if block == "sound-boxes":
        return {"instruction": "Say each sound. Write one in each box.", "word": word,
                "sounds": list(word)}
    if block == "missing-letter":
        return {"instruction": "Write the missing letter.",
                "word": f"{word[0]}___{word[2]}", "answer": word[1]}
    if block == "rhyme-match":
        return {"instruction": "Draw a line to the rhyme.",
                "left": ["cat", "pig", "sun", "bed"], "right": ["red", "run", "hat", "wig"]}
    if block == "trace-and-write":
        return {"instruction": "Trace, then write.", "trace": f"{word} {word}"}
    return {"instruction": "Draw and write.", "prompt": f"Draw a {word}. Then write the word."}


def _early(block: str, page: int, slot: int) -> dict:
    word = _cycle(SIGHT, page + slot)
    if block == "choice-question":
        others = [item for item in SIGHT if item != word][slot % 3:slot % 3 + 2]
        return {"instruction": "Circle the word.", "question": f"Find: {word}",
                "choices": [word, *others], "answer": 0}
    if block == "letter-trace":
        letter = "ABCDEFGHIJKLMNOP"[(page * 5 + slot) % 16]
        return {"instruction": "Trace the letters.", "trace": f"{letter}{letter.lower()} {letter}{letter.lower()}"}
    if block == "word-and-line":
        return {"instruction": "Read the word. Write it.", "prompt": word}
    if block == "trace-and-write":
        return {"instruction": "Trace, then write.", "trace": f"{word} {word}"[:9]}
    if block == "draw-and-write":
        return {"instruction": "Draw and write.", "prompt": f"Draw something you {word}."}
    return _common(block, page, slot)


def _addition(block: str, page: int, slot: int) -> dict:
    if block == "problem-grid":
        return {"instruction": "Add. Write the sum.", "problems": [
            f"{(page + n) % 9 + 1} + {(slot * 3 + n) % 9 + 1} =" for n in range(6)]}
    if block == "fact-table":
        return {"instruction": "Fill in the table.", "header": ["+", "1", "2", "3", "4"],
                "rows": [[str(n), *["" if (n + m) % 2 else str(n + m) for m in range(1, 5)]]
                         for n in range(1, 4)]}
    if block == "word-problem":
        return {"instruction": "Solve the story problem.",
                "question": f"Mia has {page % 7 + 3} shells. She finds {slot + 4} more. "
                            "How many shells does she have now?"}
    return _common(block, page, slot)


def _grammar(block: str, page: int, slot: int) -> dict:
    if block == "word-sort":
        return {"instruction": "Sort the words.",
                "words": ["dog", "run", "tree", "sing", "ball", "jump"],
                "groups": ["Nouns", "Verbs"]}
    if block == "fill-the-blank":
        return {"instruction": "Use a word from the bank.",
                "sentences": ["The cat ___ on the mat.", "The bird ___ a song."],
                "words": ["sat", "sang", "blue"]}
    if block == "short-answer":
        return {"instruction": "Write a sentence.",
                "question": "Write a sentence with one noun and one verb."}
    return {"instruction": "Circle the noun.", "question": "Which word names a thing?",
            "choices": ["kite", "fly", "fast"], "answer": 0}


def _reading(block: str, page: int, slot: int) -> dict:
    if block == "long-reading-passage":
        return {"instruction": "Read the passage.",
                "passage": "Nora found an old map folded inside a book in her grandfather's "
                           "attic. It showed a path from the red barn to the creek, marked "
                           "with three small stars and a drawing of a crooked oak. Beside the "
                           "last star someone had written one word: 'Wait.' Nora folded the "
                           "map carefully, tucked it into her pocket, and ran down the "
                           "stairs to find her brother before supper."}
    if block == "sequence-events":
        return {"instruction": "Number the events in order.",
                "events": ["Nora ran to find her brother.", "Nora found a map in the attic.",
                           "She folded the map.", "She saw three stars on the map."]}
    if block == "vocabulary-match":
        return {"instruction": "Match each word to its meaning.",
                "terms": ["attic", "creek", "carefully"],
                "meanings": ["with great care", "a room under the roof", "a small stream"]}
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
    if block == "compare-numbers":
        return {"instruction": "Write <, >, or =.",
                "pairs": ["3/4 ___ 2/3", "1/2 ___ 2/4", "5/8 ___ 3/4", "2/5 ___ 1/2",
                          "7/10 ___ 0.7", "1/3 ___ 0.3"]}
    if block == "place-value":
        return {"instruction": "Split each number.",
                "numbers": [[str(100 * (page % 9 + 1) + 10 * slot + 7), "", "", ""],
                            ["508", "", "", ""], ["91", "", "", ""]],
                "places": ["Number", "Hundreds", "Tens", "Ones"]}
    return {"instruction": "Explain your thinking.",
            "question": "Is 3/4 bigger or smaller than 2/3? Explain how you know."}


def _science(block: str, page: int, slot: int) -> dict:
    if block == "vocabulary-match":
        return {"instruction": "Match each term to its meaning.",
                "terms": ["evaporation", "condensation", "precipitation", "runoff"],
                "meanings": ["water falls as rain or snow", "liquid turns into vapor",
                             "water flows over land", "vapor cools into droplets"]}
    if block == "true-or-false":
        return {"instruction": "Write T for true or F for false.",
                "tf_header": ["Statement", "T or F"],
                "statements": [["The sun drives the water cycle.", ""],
                               ["Clouds are made of smoke.", ""],
                               ["Rain is a kind of precipitation.", ""]]}
    if block == "compare-organizer":
        return {"instruction": "Compare the two processes.",
                "groups": ["Evaporation", "Both", "Condensation"]}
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
    if block == "fact-table":
        return {"instruction": "Complete the input-output table.",
                "header": ["x", "2x + 3"], "rows": [["1", "5"], ["2", ""], ["5", ""],
                                                    ["10", ""]]}
    if block == "word-problem":
        return {"instruction": "Solve and show your work.",
                "question": "A ticket costs $4 more than a snack. Two tickets and one snack "
                            "cost $29. What does one ticket cost?"}
    if block == "true-or-false":
        return {"instruction": "Write T for true or F for false.",
                "tf_header": ["Statement", "T or F"],
                "statements": [["x = 5 solves 2x + 3 = 13.", ""], ["3(x + 2) = 3x + 2", ""],
                               ["If 4x = 20, then x = 5.", ""]]}
    return {"instruction": "Explain your steps.",
            "question": "Explain the steps you use to solve 3x + 7 = 22."}


def _classic(block: str, page: int, slot: int) -> dict:
    """Fresh, answerable content from the classic engine's own sample writer."""
    classic_id = block.removeprefix("classic-")
    for seed in range(page * 11 + slot, page * 11 + slot + 60):
        data = _fixture(classic_id, seed)
        if not problems(classic_id, data):
            return data
    raise ValueError(f"no sample content for {classic_id}")


BOOKS = [
    Book("cvc-phonics", "CVC Word Builders", "Ages 4-6", "4-6", "card",
         (("Short A Sounds", "sound-boxes"), ("Missing Letters", "missing-letter"),
          ("Rhyming Words", "rhyme-match"), ("Trace Short Words", "trace-and-write"),
          ("Short E and I", "sound-boxes"), ("Draw and Write", "draw-and-write")), _cvc),
    Book("early-skills", "Letters, Words and Numbers", "Preschool and kindergarten", "4-6",
         "outline",
         (("Letter Tracing", "letter-trace"), ("Trace Sight Words", "trace-and-write"),
          ("Count the Pictures", "count-and-write"), ("Write the Word", "word-and-line"),
          ("Draw a Word", "draw-and-write"), ("Count Again", "count-and-write")), _early),
    Book("addition", "Addition Facts to 20", "Grade 1", "7-9", "card",
         (("Adding to 10", "problem-grid"), ("Number Line Hops", "number-line-hop"),
          ("Addition Tables", "fact-table"), ("Story Problems", "word-problem"),
          ("Bigger or Smaller", "compare-numbers"), ("Fact Review", "problem-grid")), _addition),
    Book("grammar", "Nouns and Verbs", "Grade 2", "7-9", "plain",
         (("Sorting Words", "word-sort"), ("Spot the Noun", "choice-question"),
          ("Fill the Blank", "fill-the-blank"), ("Action Words", "word-sort"),
          ("Write Sentences", "short-answer"), ("Mixed Review", "fill-the-blank")), _grammar),
    Book("reading", "Reading Detectives", "Grade 4", "10-11", "card",
         (("The Old Map", "long-reading-passage"), ("Story Order", "sequence-events"),
          ("Word Meanings", "vocabulary-match"), ("Details in the Text", "choice-question"),
          ("Making Inferences", "short-answer"), ("Story Clues", "long-reading-passage")),
         _reading),
    Book("fractions", "Fractions and Place Value", "Grade 5", "10-11", "outline",
         (("Like Denominators", "problem-grid"), ("Compare Fractions", "compare-numbers"),
          ("Place Value", "place-value"), ("Explain It", "short-answer"),
          ("Fraction Sums", "problem-grid"), ("Place Value Review", "place-value")), _fractions),
    Book("science", "Water Cycle Vocabulary", "Grade 7", "12-14", "card",
         (("Key Terms", "vocabulary-match"), ("True or False", "true-or-false"),
          ("Compare Processes", "compare-organizer"), ("Draw the Cycle", "draw-and-write"),
          ("Explain the Cycle", "short-answer"), ("Terms Review", "vocabulary-match")), _science),
    Book("algebra", "One-Step to Two-Step Equations", "Grade 8", "12-14", "plain",
         (("Input and Output", "fact-table"), ("Word Problems", "word-problem"),
          ("True or False", "true-or-false"), ("More Tables", "fact-table"),
          ("Explain Your Steps", "short-answer"), ("Equation Stories", "word-problem")),
         _algebra),
    Book("logic-puzzles", "Puzzle Power", "Grade 2", "7-9", "card",
         (("Maze Runner", "classic-maze-path"), ("Odd One Out", "classic-odd-one-out"),
          ("Sudoku Starters", "classic-mini-sudoku"), ("What Comes Next", "classic-what-comes-next"),
          ("Word Analogies", "classic-analogy-pairs"), ("Secret Codes", "classic-code-breaker")),
         _classic),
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
        # A format needs one icon at least; classic blocks carry their own.
        "icons": sorted(({"id": icon, "version": 1} for icon in {
            ref["id"] for block in used for ref in packages[block]["assets"]["icons"]}
            or {"star"}), key=lambda ref: ref["id"]),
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


def _outline(book: Book) -> dict:
    """The only planning input a writing model gives Studio: titled sections."""
    return {"schema_version": 2,
            "sections": [{"title": title, "pages": 3} for title, _ in book.sections]}


def _content(book: Book, plan: dict) -> list[dict]:
    return [{"page": entry["page"], "slots": [
        {"slot": slot["slot"], "block": slot["block"],
         "content": book.content(slot["block"]["id"], entry["page"], slot["slot"])}
        for slot in entry["slots"]]} for entry in plan["pages"]]


def _recipes(plan: dict) -> set[tuple[int, ...]]:
    return {tuple(sorted((slot["units"] for slot in entry["slots"]), reverse=True))
            for entry in plan["pages"]}


_MEASURE = """() => [...document.querySelectorAll('.fv2-content-page .format-slot')].map(slot => {
  const body = slot.querySelector('.wbp-slot-body') || slot;
  const box = body.getBoundingClientRect();
  let top = Infinity, bottom = -Infinity, smallest = Infinity;
  const marks = body.querySelectorAll('.wbp-writing-line, .wbp-answer-area, .wbp-answer-cell,'
    + ' .wbp-picture, .wbp-icon, .wbp-choice-marker, .wbp-letter-box, .wbp-hand-row,'
    + ' .wbp-count-item, .wbp-count-answer, .wbp-table, .wbp-sort-area, .wbp-match-dot,'
    + ' .wbp-answer-box, .wbp-draw-box, .wbp-number-line, .wbp-tick, .wbp-blank, .wbp-word-bank');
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
            page_count = 3 * len(book.sections)
            for trim in TRIMS:
                project = root / "projects" / f"{book.key}-{trim}"
                (project / "content").mkdir(parents=True)
                meta = {"niche": book.title, "title": book.title,
                        "author": "Workbook Studio Benchmark", "audience": book.audience,
                        "pages": page_count, "year": 2026, "trim": trim,
                        "details": {}, "studio": {
                            "schema_version": 1, "project_id": project.name,
                            "generation_mode": "manual",
                            "engine": {"id": "format-v2", "version": 2},
                            "category": {"id": record["id"], "version": record["version"]},
                            "style": {"id": f"format-{record['id']}",
                                      "version": record["version"]},
                            "definition_fingerprints": {}}}
                # Studio lays out every page from the outline (stage 5 planner).
                plan = runtime.expand_outline(_outline(book), meta)
                pages = _content(book, plan)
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
                    "recipes": len(_recipes(plan)),
                    "blocks_used": len({slot["block"]["id"] for entry in plan["pages"]
                                        for slot in entry["slots"]}),
                    "blank_median": round(statistics.median(blanks), 3),
                    "blank_worst": round(max(blanks), 3),
                    "too_empty": sum(blank > 1 - MIN_FILL for blank in blanks),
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
             f"Slots under {MIN_FILL:.0%} filled | Page layouts | Activities | Smallest text |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for key, book in report["books"].items():
        if "error" in book:
            lines.append(f"| {key} | {book['band']} | both | – | FAILED: {book['error']} | | | | | | |")
            continue
        for trim, row in book["trims"].items():
            if "error" in row:
                lines.append(f"| {key} | {book['band']} | {trim} | – | FAILED: {row['error']} "
                             f"{' '.join(row['details'])} | | | | | | |")
                continue
            lines.append(
                f"| {key} | {book['band']} | {trim} | {row['pages']} | "
                f"{'pass' if row['preflight_ok'] else 'FAIL'} | {row['blank_median']:.0%} | "
                f"{row['blank_worst']:.0%} | {row['too_empty']} of {row['slots']} | "
                f"{row['recipes']} | {row['blocks_used']} | {row['smallest_text_pt']}pt |")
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
