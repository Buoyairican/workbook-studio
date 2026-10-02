"""Files for a Claude Project that plans Book Formats for a niche.

``python -m workbook_studio.project_export`` (or "Export for Claude
Project.cmd") writes three files, and a README.txt on using them, to the
"Claude Project Files" folder:

- ``paste-into-instructions.md``: paste into the Claude Project's
  instructions;
- ``studio-guide.txt``: how Studio works, generated from the code (sizes,
  reader ages, building pieces, picture rules, the print test's refusals);
- ``my-studio-library.txt``: every block, picture, icon and format in the
  user's own library, so the planner reuses what exists.

Upload the last two as project knowledge, and export again whenever the
library changes.  Nothing in the library is modified.
"""
from __future__ import annotations

import os
import sys
from datetime import date
from pathlib import Path
from typing import Any, Iterable

from kidsbook import icons as builtin_icons
from kidsbook.catalog import SPECS as CLASSIC_SPECS

from .block_checks import rules_summary
from .block_components import COMPONENT_HELP
from .block_packages import SIZE_UNITS
from .classic_blocks import CLASSIC_PREFIX, sizes as classic_sizes
from .format_v2_design import AGE_BANDS, tokens
from .format_v2_layout import CURRENT_LAYOUT_REVISION, block_box_in
from .picture_assets import LOW_RESOLUTION_PIXELS
from .starter_blocks import starter_blocks

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "Claude Project Files"
INSTRUCTIONS = Path(__file__).with_name("claude_project") / "instructions.md"

SIZE_NAMES = {"one_fifth": "1/5 page (Small)", "one_third": "1/3 page (Medium)",
              "full": "Full page"}
GRADES = {"4-6": "Pre-K to kindergarten", "7-9": "Grades 1-3", "10-11": "Grades 4-5",
          "12-14": "Grades 6-8"}


def _one_line(text: Any, limit: int = 220) -> str:
    value = " ".join(str(text or "").split())
    return value if len(value) <= limit else value[:limit - 1].rstrip() + "…"


def _classic_description(block_id: str) -> str:
    spec = CLASSIC_SPECS.get(block_id.removeprefix(CLASSIC_PREFIX))
    if spec is None:
        return ""
    return f"{spec.teaches}. Use: {spec.when}. Avoid: {spec.avoid}."


def _block_description(spec: dict, block_id: str) -> str:
    if block_id.startswith(CLASSIC_PREFIX):
        return _classic_description(block_id)
    return spec.get("content_prompt", "")


def _refs(values: Iterable[dict]) -> str:
    names = [str(item.get("id")) for item in values or ()]
    return ", ".join(names) if names else "none"


# --- the Studio guide ---------------------------------------------------------------------

def studio_guide() -> str:
    lines = [
        "# Workbook Studio — how it works",
        "",
        "Workbook Studio prints KDP activity workbooks. It works in three layers:",
        "",
        "1. **Blocks.** A block is one reusable activity, such as \"count the pictures\" or "
        "\"find the odd one out\". Studio tests every block at every reader age on both page "
        "sizes before it can be used.",
        "2. **Book Formats.** A format is a recipe for one kind of book: its blocks, its "
        "reader age, its print sizes, how difficulty rises through the book, and its colours. "
        "One format serves many books.",
        "3. **Books.** A book is made from one format. ChatGPT writes its page plan, "
        "introduction and content as JSON inside Studio, and Studio prints the PDF. Each book "
        "uploads its own title-page PDF. Studio adds a blank page after the title page and at "
        "the end.",
        "",
        "## Pages and block sizes",
        "",
        "A content page has 15 units. Every page holds either **one full-page block**, "
        "**three 1/3-page blocks**, or **five 1/5-page blocks**. Sizes never mix on one page, "
        "but different blocks of the same size can share a page. Each page prints its section "
        "title and page number at the top.",
        "",
        "The box a block prints in, in inches (width × height, ages 7-9):",
        "",
        "| Block size | 6×9 page | 8.5×11 page |",
        "|---|---|---|",
    ]
    for size, units in SIZE_UNITS.items():
        cells = []
        for trim in ("6x9", "8.5x11"):
            width, height = block_box_in(trim, units, revision=CURRENT_LAYOUT_REVISION)
            cells.append(f"{width:.2f} × {height:.2f}")
        lines.append(f"| {SIZE_NAMES[size]} | {cells[0]} | {cells[1]} |")
    lines += [
        "",
        "**Blocks grow to fill their box.** In the book, Studio measures every block and "
        "enlarges its pictures, boxes and spacing (and, a little, its text) until the block "
        "fills its box. So design every block for the smallest box, 6×9. The block frame and "
        "heading bar are drawn by Studio: every block has one short instruction line at its top.",
        "",
        "## Reader ages",
        "",
        "Each format has one reader age band. It sets every text size, writing-line height and "
        "answer-box size. A block records the bands it prints well at; a format can only use "
        "blocks that fit its band.",
        "",
        "| Band | Grades | Body text | Heading | Writing line | Letter/answer box |",
        "|---|---|---|---|---|---|",
    ]
    for band in AGE_BANDS:
        sizes = tokens(band, "6x9")
        lines.append(f"| {band} | {GRADES[band]} | {sizes.fonts['body']:g}pt | "
                     f"{sizes.fonts['heading']:g}pt | {sizes.line_min:g}pt | {sizes.cell:g}pt |")
    lines += [
        "",
        "Grade to band: pre-K and K → 4-6 · grades 1-3 → 7-9 · grades 4-5 → 10-11 · "
        "grades 6-8 (and 9) → 12-14. A series across several grades needs one format per band, "
        "and it is better to give each book its own format so books do not repeat.",
        "",
        "## Pictures (preferred) and icons",
        "",
        "- **Pictures** are the user's PNG drawings: one object, transparent background, black "
        "outlines, no text, no frame. The upload file name becomes the picture ID "
        "(`red-apple.png` → `red-apple`). Studio trims the empty space around the drawing and "
        f"fits it into a 1024×1024 square without stretching. A drawing under "
        f"{LOW_RESOLUTION_PIXELS}px may print soft.",
        "- A picture prints in a **square box** of its size. A wide drawing (a book, a map) fills "
        "the width of the box, and a tall one (a sitting cat) fills the height.",
    ]
    picture_sizes = tokens("7-9", "6x9").pictures
    lines.append("- Picture sizes: " + ", ".join(
        f"{name} {points:g}pt ({points / 72:.2f} in)" for name, points in picture_sizes.items())
        + ".")
    lines += [
        "- **Row limit.** A row never shrinks its items; if they are too wide, they break onto a "
        "second line and Studio refuses the block. With the longest content at 6×9, one "
        "full-width row holds at most 3 lg, 4 md or 5 sm pictures, and fewer when a label, text "
        "or a framed box shares the row.",
        "- For a **picture beside text**, the block must use a grid with 2 columns, not a row.",
        "- **Icons** are small line symbols. Use at most one per block, as its heading mark. "
        "Built-in icons: " + ", ".join(sorted(builtin_icons.library().get("icons", {}))) + ".",
        "",
        "## Building pieces a new block can use",
        "",
        "- **Layout:** stack (vertical), row (side by side), grid (columns), box (framed group), "
        "repeat (one item per entry of a list, in columns).",
        "- **Content:** text, picture, icon, writing lines, choice list (A/B/C or circles), "
        "divider, spacer.",
        "- **Ready-made pieces:**",
    ]
    lines += [f"  - `{name}`: {_one_line(text, 300)}" for name, text in COMPONENT_HELP.items()
              if name != "classic_block"]
    lines += [
        "- Every block has an answer for the answer key: a fixed text (\"Answers will vary\"), "
        "one field, a list of fields joined together, or the index of the right choice.",
        "- Text must use **only plain letters, numbers and everyday punctuation**. The book font "
        "cannot print emoji, arrows or stars; a symbol must be an icon.",
        "",
        "## What Studio's print test refuses",
        "",
        "A new block is refused at a reader age when:",
        "",
        "- the longest content does not fit its box;",
        "- typical content fills less than 40% of the box's height (it is too empty);",
        "- text is smaller than that age's smallest size;",
        "- a picture or icon is squeezed below 70% of its size;",
        "- marks overlap;",
        "- answer boxes differ in size;",
        "- a row breaks onto a second line;",
        "- it uses a character the book font cannot print.",
        "",
        "A block that fails every age cannot be saved. Studio names the problem, and the user "
        "pastes that message back to the AI.",
        "",
        "## Making a new block",
        "",
        "In Studio Library → Blocks → **Build a new activity with AI**, the user fills four "
        "fields (a block fill code fills them all, see Fill codes):",
        "",
        "1. Block ID (lowercase-with-dashes);",
        "2. Name;",
        "3. Block size (Small · 1/5 page, Medium · 1/3 page, or Full page);",
        "4. **What should the child do?**",
        "",
        "Studio then writes the full technical prompt, with exact sizes and every installed "
        "icon and picture, for ChatGPT or Claude. The AI returns a JSON block that the user "
        "pastes back; Studio print-tests it and shows a preview.",
        "",
        "A good \"What should the child do?\" says:",
        "",
        "- what the child does;",
        "- which pictures to use, by picture ID;",
        "- what changes from page to page, with limits (\"3 to 5 pictures\", \"words of up to 8 "
        "letters\");",
        "- the reader age;",
        "- what the answer key shows.",
        "",
        "## Making a Book Format",
        "",
        "Studio Library → Book Formats has four steps (a format fill code fills them all, see "
        "Fill codes):",
        "",
        "1. **Basics:** ID, name, description, print sizes (6×9, 8.5×11 or both), reader age.",
        "2. **Blocks:** tick the blocks. Studio adds the icons, pictures and fonts they need "
        "automatically, and hides blocks whose pictures are missing.",
        "3. **Progression:** Same level throughout, Easy to hard (Start, Practice and "
        "Challenge phases, 30%/40%/30% of pages), or Custom phases (each with a name, a share "
        "of pages, a difficulty from 1 to 5, and the blocks it uses). Every phase needs at "
        "least 2 different blocks, and 4 or more of mixed sizes keep its pages varied: Studio "
        "never prints the same page more than 3 times in a row.",
        "4. **Review:** fonts, colours (heading, rule, accent), space between blocks, and block "
        "frame (Card, Outline or Plain). Then \"Run private print test & activate\".",
        "",
        "## Fill codes",
        "",
        "Every form in Studio has a **Fill from Claude** box: Library → Blocks, Library → Book "
        "Formats and + New workbook. The user pastes a code, or the whole plan, and Studio "
        "fills the form; the user checks it and presses Studio's own buttons. Studio remembers "
        "the last pasted plan and offers each of its codes by name in the matching form. A "
        "code is one JSON object with a `studio` key:",
        "",
        "- `block`: `id`, `name`, `size` (`one_fifth`, `one_third` or `full`), `goal` (the "
        "\"What should the child do?\" text). Studio then writes the ChatGPT instructions at once.",
        "- `format`: `id`, `name`, `description`, `age` (`4-6`, `7-9`, `10-11` or `12-14`), "
        "`print_sizes` (`[\"6x9\", \"8.5x11\"]`), `blocks` (block IDs; Studio takes the newest "
        "saved version that fits the age), `progression` (`flat`, `easy-to-hard` or `custom`), "
        "`phases` (only for custom: `name`, `percent`, `difficulty` 1-5, `blocks`), `frame` "
        "(`card`, `outline` or `plain`), `colors` (`heading`, `rule`, `accent` as #rrggbb), "
        "optional `space_between_blocks` (0-18 points). A block that is not saved yet is "
        "listed as missing, so new blocks are saved before the format is filled.",
        "- `book`: `format` (the format ID; it must be active), `topic`, `title`, `author`, "
        "`age` (free text such as \"grade 2 (ages 7-8)\"), `print_size` (`6x9` or `8.5x11`), "
        "`pages` (even, 18-822), and `promises` (see Book promises). Studio has no subtitle "
        "field; the subtitle goes on the cover and the Amazon listing.",
        "",
        "## Book promises and content checks",
        "",
        "For Book Formats made after the content-quality update, each book can list what its "
        "listing promises, one line each: `10 x Choice Question: one real CVC word and two "
        "made-up words`, or with a phase: `8 x Classic: Read Passage [Read and review]: a short "
        "story of 3 to 5 sentences`. The activity name is a block name in that format. Studio "
        "reserves that many slots of the activity, spread through the book (or the phase), "
        "tells the writer exactly which slots must deliver it, and shows a shortfall before "
        "any writing when the format has too few slots. Every listing promise that needs "
        "specific content (real vs silly words, stories, a word family) belongs here.",
        "",
        "Studio also checks every content batch, for any block, including new ones: no page "
        "repeats an earlier page's items; rhyme pairs rhyme only with their own partner; a "
        "choice question never contains its answer; a blank has exactly one answer word; "
        "stories are real sentences; instructions only ask for what the block prints (no "
        "\"Draw...\" on writing lines). Answers are written in order and Studio mixes them "
        "itself, so matching columns, word banks, sorts and choices never print answers in "
        "order, and the answer key keeps the true pairs. Plan blocks with this in mind: a "
        "phase needs enough different activities and items to fill its pages without "
        "repeating.",
        "",
        "## Changing a finished book",
        "",
        "Books made with a Book Format have an Edit pages card on the book page. The user "
        "searches for words or a PDF page number, opens the batch that holds it, edits the "
        "words in a form, or copies a prompt that asks ChatGPT to change only what they "
        "describe. Studio checks the change like any answer, keeps the old version (Undo last "
        "saved change puts it back), and Save and make new PDF builds a PDF that replaces the "
        "old one. Pages, activities and page numbers cannot change there; a different page "
        "layout needs a new Book Format version and a fork.",
        "",
        "## Ready-made blocks (one click: Blocks → Add starter blocks / Add classic blocks)",
        "",
        "These can be added to any library. my-studio-library.txt shows which ones the user "
        "already has, and the ages they print well at.",
        "",
        "### Starter blocks",
        "",
    ]
    for package in starter_blocks():
        lines.append(f"- `{package['id']}` — {package['label']} · {SIZE_NAMES[package['size']]}"
                     f" · {_one_line(package['content_prompt'], 160)}")
    lines += ["", "### Classic blocks (the original engine's activities)", ""]
    for block_id, size in sorted(classic_sizes().items()):
        lines.append(f"- `{CLASSIC_PREFIX}{block_id}` · {SIZE_NAMES[size]} · "
                     f"{_one_line(_classic_description(CLASSIC_PREFIX + block_id), 200)}")
    lines += [
        "",
        "## Page rules: what Studio checks on every page",
        "",
        "ChatGPT writes every page, and ChatGPT makes mistakes. So each new block carries page "
        "rules, and Studio enforces them on every page before it is saved:",
        "",
        "- **Studio checks** anything that can be counted, compared or spelled out: totals, how "
        "many items, word lengths, no repeats, the answer being one of the choices, and also "
        "real English words, how common a word is (everyday words for young readers), "
        "syllables, rhymes (by sound), vowel sounds (short a, long e, ...), and whether a word "
        "names a picture by its picture ID. A page that breaks a rule is refused with the "
        "rule's own message. Studio refuses a block whose rule cannot catch a broken example.",
        "- **Studio works out** any value that follows from other values: totals, every "
        "answer, which choice is right, the letter to hide, a mixed-up order. ChatGPT never "
        "writes these, so they are never wrong.",
        "- **A person checks** what needs judgement: fun, kind, suits the age, the picture "
        "shows what the words say. Studio lists these for the user and tells ChatGPT to take "
        "extra care.",
        "",
        "Made-up practice words (zab, mip) are allowed where a block asks for them; they are not "
        "real words, so do not ask for a real-word check there. Names of people and places are "
        "not in Studio's word list.",
        "",
        "## Print facts",
        "",
        "- Trims: 6×9 and 8.5×11 inches, no bleed. A book has an even number of content "
        "pages from 18 to 822 (80 by default); Studio adds the front matter and blank pages.",
        "- Everything prints in black and white.",
    ]
    return "\n".join(lines) + "\n"


# --- the user's own library ---------------------------------------------------------------

def _block_line(record: dict) -> str:
    spec = record.get("spec") or {}
    ages = record.get("age_bands")
    if ages is None:
        report = (record.get("proof") or {}).get("report") or {}
        ages = report.get("age_bands")
    # A saved block's print test is what lets a format use it; "active" only
    # describes the old Guided blocks and is false for every block package.
    ready = record.get("available_for_formats", record.get("active"))
    status = "active" if ready else "needs Retest & activate"
    size = SIZE_NAMES.get(spec.get("size"), "classic/other")
    assets = spec.get("assets") or {}
    line = (f"- `{record['id']}` v{record['version']} — {record.get('label', '')} · {size} · "
            f"ages {', '.join(ages) if ages else 'not tested yet'} · {status} · pictures: "
            f"{_refs(assets.get('pictures'))} · icons: {_refs(assets.get('icons'))}\n"
            f"  {_one_line(_block_description(spec, record['id']), 260)}")
    rules = rules_summary(spec)
    if rules["checked"]:
        line += f"\n  Studio checks: {_one_line(' '.join(rules['checked']), 400)}"
    if rules["calculated"]:
        line += f"\n  Studio works out: {', '.join(rules['calculated'])}"
    if len(rules["review"]) > 1:
        line += f"\n  A person checks: {_one_line(' '.join(rules['review'][:-1]), 300)}"
    return line


def library_markdown(manager) -> str:
    """The user's library as planner knowledge; read-only."""
    catalog = manager.catalog()
    blocks = [record for record in catalog.get("blocks", [])
              if (record.get("spec") or {}).get("schema_version") == 2]
    starter_ids = {package["id"] for package in starter_blocks()}
    groups = {"Your own blocks (made with AI)": [], "Starter blocks": [], "Classic blocks": []}
    for record in sorted(blocks, key=lambda item: (item["id"], item["version"])):
        if record["id"].startswith(CLASSIC_PREFIX):
            groups["Classic blocks"].append(record)
        elif record["id"] in starter_ids:
            groups["Starter blocks"].append(record)
        else:
            groups["Your own blocks (made with AI)"].append(record)
    v2 = catalog.get("format_v2") or {}
    pictures = catalog.get("pictures") or []
    own_icons = [item for item in v2.get("icons") or [] if item.get("source") != "built-in"]
    formats = v2.get("formats") or []
    lines = [
        "# My Studio library",
        "",
        f"Exported {date.today().isoformat()} from Workbook Studio. It lists "
        f"{len(blocks)} blocks, {len(pictures)} pictures, {len(own_icons)} of the user's own "
        f"icons and {len(formats)} Book Formats. Blocks marked \"needs Retest & activate\" "
        "exist but must be retested in Studio before a new format can use them.",
        "",
    ]
    for title, records in groups.items():
        lines += [f"## {title} ({len(records)})", ""]
        lines += [_block_line(record) for record in records] or ["- none"]
        lines.append("")
    block_ids = {record["id"] for record in blocks}
    missing_starters = sorted(starter_ids - block_ids)
    missing_classics = sorted(f"{CLASSIC_PREFIX}{name}" for name in classic_sizes()
                              if f"{CLASSIC_PREFIX}{name}" not in block_ids)
    if missing_starters or missing_classics:
        lines += ["## Not added yet (one click in Studio Library → Blocks)", ""]
        if missing_starters:
            lines.append(f"- Starter: {', '.join(missing_starters)}")
        if missing_classics:
            lines.append(f"- Classic: {', '.join(missing_classics)}")
        lines.append("")
    lines += [f"## Pictures ({len(pictures)})", ""]
    lines += [f"- `{item.get('id')}` v{item.get('version')} — {item.get('label', '')}"
              + ("" if item.get("active", True) else " · switched off")
              for item in sorted(pictures, key=lambda value: (value.get("id"), value.get("version")))]
    if not pictures:
        lines.append("- none yet")
    lines += ["", f"## My own icons ({len(own_icons)})", ""]
    lines += [f"- `{item.get('id')}` — {item.get('label', '')}" for item in own_icons] or ["- none"]
    lines += ["", "Built-in icons are listed in studio-guide.txt.", "",
              f"## Book Formats ({len(formats)})", ""]
    for record in sorted(formats, key=lambda value: (value.get("id"), value.get("version"))):
        spec = record.get("spec") or {}
        page = spec.get("page_model") or {}
        lines.append(
            f"- `{record.get('id')}` v{record.get('version')} — {record.get('label', '')} · "
            f"ages {page.get('age_band', '7-9')} · {', '.join(spec.get('supported_trims') or [])}"
            f" · blocks: {_refs(item.get('ref') for item in spec.get('blocks') or [])}")
    if not formats:
        lines.append("- none yet")
    return "\n".join(lines) + "\n"


def export(projects_root: Path | None = None, output: Path | None = None,
           manager=None) -> Path:
    """Write the three files and README.txt next to the books folder; returns the folder."""
    from .definitions import default_registry
    from .guided_manager import GuidedManager

    projects = Path(manager.projects_root if manager is not None
                    else projects_root or ROOT / "book")
    if manager is None:
        projects.mkdir(parents=True, exist_ok=True)
        manager = GuidedManager(projects, default_registry())
    output = output or projects.parent / OUTPUT.name
    output.mkdir(parents=True, exist_ok=True)
    (output / "paste-into-instructions.md").write_text(INSTRUCTIONS.read_text(encoding="utf-8"),
                                              encoding="utf-8")
    (output / "studio-guide.txt").write_text(studio_guide(), encoding="utf-8")
    (output / "my-studio-library.txt").write_text(library_markdown(manager), encoding="utf-8")
    (output / "README.txt").write_text(
        "How to use these files in a Claude Project (claude.ai → Projects → New project):\n"
        "1. Open paste-into-instructions.md, copy everything, and paste it into the "
        "project's instructions.\n"
        "2. Upload studio-guide.txt and my-studio-library.txt to the project's knowledge.\n"
        "3. Turn on web search in the chat.\n"
        "4. In a new chat, give the niche and paste the competitor data.\n"
        "After you add blocks or pictures in Studio, export again and replace "
        "my-studio-library.txt in the project.\n", encoding="utf-8")
    return output


def main() -> None:
    folder = export()
    print(f"Claude Project files written to: {folder}")
    if sys.platform.startswith("win"):
        os.startfile(folder)  # noqa: S606 - opens the folder for the user


if __name__ == "__main__":
    main()
