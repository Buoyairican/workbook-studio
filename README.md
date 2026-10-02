# kidsbook

## Workbook Studio — local graphical interface

On Windows, double-click [Install Workbook Studio.cmd](Install%20Workbook%20Studio.cmd)
once, then double-click [Launch Workbook Studio.cmd](Launch%20Workbook%20Studio.cmd)
whenever you want to make a book. The installer needs Python 3 and Node.js;
it installs pinned dependencies into this project's `.venv` and installs
Chromium without changing your global Python packages. The launcher opens a private
browser interface on `127.0.0.1`. Use **Quit Studio** in the sidebar when done.

**Studio updates itself.** Each time you open it from the desktop icon, it
checks GitHub and, if there is a newer version, downloads it (like `git pull`),
installs any new packages it needs, and opens the new version. Your books in
`book/` are never touched. Without internet it simply opens as it is. If some
of Studio's own files were changed on this PC, it does not overwrite them: it
opens the current version and says so. To switch this off, put an empty file
called `no-auto-update.txt` next to the launcher.

The installer also puts a **Workbook Studio** icon on your desktop; double-click
it to open Studio. If the icon is missing (or you installed before it existed),
double-click [Create Desktop Icon.cmd](Create%20Desktop%20Icon.cmd) once.

### Content checks and book promises

Book Formats made or re-saved after this update (block fit "fill-4") check every
content batch before saving it: no page may repeat an earlier page's items, rhyme
pairs must rhyme only with their own partner, a choice question may not contain its
answer, stories must be real sentences, and instructions may only ask for what the
activity prints. ChatGPT writes answers in order and Studio mixes them for print, so
columns, word banks, sorts and choices never show answers in order, and the answer
key keeps the true pairs. Each book can also list its **promises** (for example
`10 x Choice Question: one real CVC word and two made-up words`); Studio reserves
those pages and tells ChatGPT exactly which items must deliver them. All of this is
read from each block itself, so blocks made in Block Lab get it too.

### Automatic books with any AI

Books created with **Automatic with an AI API key** are written by the AI you
choose when the key box opens: Anthropic (Claude, best results), NVIDIA, Google
Gemini, OpenRouter, Groq, OpenAI, a free local Ollama, or any other
OpenAI-compatible service. The model name is editable. Keys stay in Windows
Credential Manager, one per provider, and every answer passes the same checks as
a pasted one; free or smaller models simply fail those checks more often.

### Edit a finished book's pages

Every book made with a Book Format has an **Edit pages** card on its page once
any batch is written. Search for words or a PDF page number, click a result, and
the batch that holds it opens as a form: change the words (pictures and other
fixed choices are drop-downs, and a pick-one question's answer is chosen from its
choices). Or describe the change, copy the prompt for ChatGPT, and put its answer
in the form to check before saving. Saving runs the same checks as a pasted
answer and keeps the old version in `content/history`; **Undo last saved change**
puts it back. **Save and make new PDF** builds a new PDF, which replaces the old
one only after it passes every print check. On "fill-4" formats the form shows
answers in order and Studio mixes the changed items again for print.

### Plan a niche's Book Format with a Claude Project

Double-click [Export for Claude Project.cmd](Export%20for%20Claude%20Project.cmd).
It writes the **Claude Project Files** folder (kept out of git). In claude.ai,
create a Project, then:

1. Paste `paste-into-instructions.md` into the project's instructions.
2. Upload `studio-guide.txt` and `my-studio-library.txt` as project knowledge.

Give that project a niche and competitor data, and it returns:

- the blocks to reuse and the new blocks to build;
- the pictures to make, with image prompts;
- the Book Format settings;
- titles and subtitles, for one book or a grade series;
- KDP checks.

The blocks, Book Format and book come as small fill codes. Paste Claude's whole
answer into any **Fill from Claude** box (Library → Blocks, Library → Book
Formats, or + New workbook) and Studio fills that form. It remembers the plan,
so each form then offers its codes by name.

Export again after changing your library, and replace the library file.

Choose a book category and visual style, topic, age or grade, title, author,
trim size, and page count. The current built-in choice is the classic activity
workbook; installed versioned extensions appear in the same form.
For the manual route, each step gives you a prompt to copy into ChatGPT. Paste
the JSON answer (or load a JSON file), and Studio validates and saves it before
unlocking the next step. The optional block-selection step can be skipped. At
the end, **Make print-ready PDF** produces a verified, versioned output; older
PDF versions are never overwritten. Existing books under `book/` appear
read-only. For automatic generation, choose **Automatic via Anthropic API**
when creating the book, save your own API key in the app, then start the whole
book or generate one stage at a time. Accepted answers are saved after every
stage and batch; you can stop and resume, or use the manual prompts in the
same book. The key stays in Windows Credential Manager, while prompts are sent
to Anthropic and may incur provider charges. The key is never saved in a book
project.

If a content page is still too full during PDF layout, Studio identifies its
workbook page number, content batch, and exact saved JSON filename. Open that
batch in the PDF step, shorten or simplify the affected page's JSON (or copy
the repair request into ChatGPT), and choose **Check & save revised JSON**.
Studio validates the whole batch, preserves the previous answer in a versioned
repair copy, and lets you try the PDF again without starting the book over.
Front-matter overflow is identified separately; it is not a content batch.

Open **Studio Library** to create versioned icons, blocks, and whole-book
formats without editing Python. Import up to 50 SVG icons at once; filenames
such as `apple-something.svg` become **Apple Something** automatically. Block
Lab generates a complete prompt for ChatGPT or another model and accepts the
returned declarative package in one-fifth, one-third, or full-page size. It can
compose reviewed primitives into custom and borderless layouts without running
model-generated code.

The six-step **Book Format Builder** then selects exact icons, fonts and blocks;
chooses a trusted title layout or validated first-page PDF; defines difficulty
progression; and privately builds and preflights every selected print size
before activation. Enabled, currently proved formats appear in the New
Workbook form. Disable affects only new books, and removal is refused while a
book or format depends on that exact version. **Fork with another category**
regenerates a copy while leaving the source book unchanged. The older
three-template Guided V1 tool remains only for maintaining earlier formats.
See [Block Lab V2](docs/BLOCK_LAB_V2.md) for daily use and
[Extending Workbook Studio](docs/EXTENDING.md) for the architecture boundary.

For convenience, right-click the launcher and choose **Create shortcut**; you
can move that shortcut to your desktop. Initial installation may take several
minutes. Routine use does not require a command line or code editor.

Generates print-ready 6×9in or 8.5×11in PDF workbooks for children aged 4–12,
sized for Amazon KDP, from structured book details.

No language model in this pipeline writes HTML, CSS or SVG. Models produce
structured JSON; a deterministic Python renderer owns every tag and every
declaration in the book.

```
INPUT: niche, title, author, age
  [0] blocks   -> which of the 62 blocks    1 small call (optional)
                  this niche should use
  [1] plan     -> book plan JSON            1 call  (or one agent turn)
  [2] content  -> page content JSON         N/8 calls
  [3] python   -> HTML                      0 tokens
  [4] python   -> fit + PDF + preflight     0 tokens
OUTPUT: book.pdf + plan.html + answers.md
```

## Use with Claude Code (no API key, no commands)

Open this folder in Claude Code and say what you want:

> make me a counting book for 5 year olds called Count With Me, by Ayoub Ennaciri

Claude Code reads `CLAUDE.md`, installs what it needs, runs all four stages,
fixes its own validation failures, and hands back `book/out/book.pdf`. There
is also a `/book` slash command if you prefer to be explicit.

`.claude/settings.json` pre-approves the pipeline commands so you are not
asked to confirm each one, and denies writes to `kidsbook/` and `assets/` so
the renderer cannot be edited to make a page fit.

## Install manually

```bash
python3 -m kidsbook setup     # npm, pip, chromium, icon library
python3 -m kidsbook doctor    # check it worked
```

`anthropic` is only needed for the `api` subcommand.

## Run it by hand

```bash
python3 -m kidsbook init "counting to 20 | Count With Me | A. Ennaciri | 5-6" --pages 80
# answer book/00-blocks-brief.md -> book/blocks.json   (optional)
python3 -m kidsbook blocks
# answer book/01-plan-brief.md -> book/plan.json
python3 -m kidsbook plan
# answer book/batches/*.md -> book/content/*.json, and 02-intro-brief.md
python3 -m kidsbook content
python3 -m kidsbook build
```

**Offline, for testing the renderer:**

```bash
python3 -m kidsbook mock "counting to 20 | Count With Me | A. E. | 5-6" --pages 20
```

**Through the Messages API:**

```bash
export ANTHROPIC_API_KEY=...
python3 -m kidsbook api "2nd grade grammar | Grammar Heroes | A. E. | 7-9" --pages 80
```

## Stage 0: which blocks this book may use

There are 62 blocks. A book should not be offered all of them.

Stage 0 is one small call that reads the niche and picks a working set of
10-24 blocks out of the catalogue, with a sentence saying why. Stage 1 then
plans every page from that set and nothing else. Skipping the call is fine —
`select.auto` picks by keyword instead, and always returns a set the planner
can work with.

Whatever chooses, the choice is checked in code: inside the age band, enough
space-filling blocks, and enough range of heights that at least twelve legal
page combinations exist. A set that cannot fill a page is rejected before the
expensive planning call, not after it.

```
"times tables"        -> number-pyramid, magic-square, symbol-equation, ...
"2nd grade grammar"   -> analogy-pairs, word-search, venn-sort, read-passage, ...
"coding for kids"     -> follow-the-arrows, debug-the-path, loop-count, ...
```

None of the three gets `nested-loop` unless it earns its place.

## Every question has an answer, and the answer is computed

`logic.py` computes the answer to every block that has one, from the same
JSON the renderer draws. Three things follow:

- **Unanswerable pages are rejected.** A path that walks off the grid, a
  "find the bug" program that already works, a sort where every item is a
  yes, an odd-one-out whose three items are all different — each fails
  content lint with the reason, before anything is printed.
- **Generated puzzles are proven.** The sudoku is solved by search to confirm
  it has exactly one solution; the magic square is built by transformation so
  it cannot fail to add up; the logic-grid clues are added one at a time
  until brute force leaves one candidate. A model asked to invent any of the
  three produces something with no solution or four.
- **`kidsbook answers` writes an answer key.** Its real value is not the key.
  A block that cannot state its own answer is usually a block that never
  asked a question.

## What is enforced in code

For `legacy-workbook@1`, page geometry, margins, grayscale palette, `em`-only
typography below one `in`-anchored root, two blocks per page, no page numbers,
blank answer space, bounded icons, book structure, copyright text, one
self-contained HTML output, and the no-adjacent-repeat rule are enforced in
code. Guided Library categories use a separate one-block-per-content-page
runtime with exact version pins, reviewed templates, and no missing-icon
fallback. These rules do not cost tokens and cannot be changed by model output.

## Deviations from the original prompt document

**Page box.** `@page { margin: .4in .3in .4in .5in }` combined with
`.page { width:6in; height:9in }` puts a 6×9 box inside a 5.2×8.2 printable
area, so every page spills onto a second sheet. Margins live in `.page`
padding with `@page { margin: 0 }` instead — same trim, same margins, one
`.page` per sheet. The inside/outside margins mirror recto/verso
(`MIRROR_MARGINS`).

**Typography hierarchy.** The original forces every element to `1em` for an
app font-size slider that does not exist here. One root size per age band plus
a fixed three-step hierarchy (body 1, label 1.15, heading 1.4), defined in
`config.py`, never by a model.

**Layout uniqueness.** "No two pages share a layout" is replaced by "no two
*adjacent* pages share a block pair". Demanding 80 unique compositions reads
as chaotic; real classroom workbooks are template-driven.

**Emoji.** Replaced with Lucide SVG. Emoji are colour and often fail font
embedding, which KDP rejects.

**Icon licence.** Lucide is ISC, not MIT — `package.json` and `LICENSE` both
say so. The attribution line on the copyright page is generated from
`assets/icons/index.json`, not typed.

**Front-matter fitting.** The five-rung density ladder cannot help the
copyright page, which is fixed legal text. Front matter gets a separate
uniform em step-down.

## Review paragraph and KDP policy

The introduction ends with a request for a review. Amazon permits asking; what
it prohibits is asking for a *positive* review or offering anything in return.
Wording that conditions the ask on enjoyment ("if you enjoyed this book...")
solicits selectively from satisfied readers, so `copytext.py` uses neutral
wording that asks everyone for an honest review. Change it there, in one place,
for every future book. Confirm current policy in the KDP Help Center before
publishing.

## The v4 correction: pages that validated and still asked nothing

The first coding release shipped pages like "Put these cards in order" above
four cards already numbered 1, 2, 3, 4 with no destination drawn, and "Which
does not belong?" above three identical empty circles. Every one of them
passed the schema, the budget and the fitter.

The cause was not the model. `content.py` carried a hand-written contract
dict covering the original seventeen blocks and none of the thirty coding
blocks added later, and the filter that picks "only the contracts this batch
needs" quietly resolved to none of them. The writing model was handed a block
name and no field list, and invented the rest of the page from the name.

What changed:

- **Contracts come from `catalog.py`,** one record per block, and
  `catalog.selftest()` fails on import if any block is missing from the
  renderer, the schema, the height table, a band whitelist or a contract. A
  block that cannot be described cannot ship.
- **Icon names are a closed enum.** `icons.resolve()` falls back to `circle`
  for an unknown name, which is right for a renderer and was catastrophic
  upstream: a batch of invented names printed as a puzzle with no
  distinguishable pieces and nothing reported it. The whole 57-icon sprite is
  now always emitted, so `icons_used` cannot drift out of date either.
- **Answers left the questions.** `debug-the-path` and `bug-hunt` drew a
  dashed border round the step the child was asked to find;
  `flowchart-fill` printed its answer hint under the gap; `debug-the-loop`
  and `code-review` printed their explanations. Those fields are now
  `answer_note` / `answer_index` and reach the answer key only.
- **Grid blocks got the grid they needed.** `sequence-cards` and `bug-hunt`
  had no goal drawn anywhere, so neither could be checked by a child or by
  code. `same-or-different-path` had the opposite problem: it shaded both
  routes onto the grid, which is the answer, and let them run off the paper.
- **Coordinates are stated and enforced.** `[column, row]`, row 0 at the top.
  Every path is checked against the grid it is drawn on.

`tests/test_answerable.py` reproduces each printed page and asserts the
pipeline now rejects it.

## Licensing of the built-in legacy assets

The built-in legacy assets below are redistributable and sellable. They do not
need a separate commercial licence bought for each book.

| Asset | Licence | What it allows |
|---|---|---|
| Comic Neue (`assets/fonts/ComicNeue-*.ttf`) | SIL OFL 1.1 (`ComicNeue-OFL.txt`) | Embed in a PDF, sell the PDF. The only bar is selling the font files on their own, which nobody is doing here |
| Lucide icons (`assets/icons/*.svg`) | ISC (`LUCIDE-LICENSE.txt`) | Use, modify, redistribute, commercially. The copyright line must stay in the repo — it does not have to appear in the book |

Keep both licence files in the repo. That is the whole obligation.

Uploaded Guided Library icons and V2 workbook pictures are separate. Studio accepts only a fixed list
of license identifiers and prints supplied license, attribution, and source
metadata on the copyright page, but it cannot establish ownership or legal
permission. You remain responsible for having the right to use and sell every
uploaded asset. CC-BY and CC-BY-SA entries require attribution.

The one thing to guard is **font substitution**. Comic Neue covers Latin-1 and
common punctuation and nothing else. A star, a heart or a `→` in any text
field does not print as that character: Chromium quietly substitutes a
fallback face for the single glyph and embeds a second font in the interior.
The preflight line `one interior font` catches it, `code-breaker` symbols are
restricted to typed ASCII in the schema, and a test asserts no renderer emits
a glyph the font lacks. Legacy symbol pictures come from the icon sprite, never
from a character. V2 activity artwork comes from exact-version transparent PNG
pictures in **Studio Library → Images → Pictures**; Studio normalizes each
accepted upload to a safe 1024 × 1024 canvas and embeds its bytes directly in
the print document.

## The dashed guide lines

The dashes on `trace` are CSS, not a font: a `dashed` border for the midline
and a solid one top and bottom. There is nothing to license and nothing to
install.

The **guide letters themselves are solid grey**, not dotted outlines. That is
a deliberate difference from the handwriting workbooks that use a dotted-
outline face (KG Primary Dots and similar). Solid grey traces cleanly and
needs no extra font; dotted outlines look more like a classroom worksheet and
are what many buyers in that niche expect. Swapping to one means licensing a
font that permits PDF embedding for resale — most of the popular dotted faces
are free for personal use only, so read the licence before buying the look.
Comic Neue cannot be made dotted; `-webkit-text-stroke` gives an outline, not
a dotted one.

## Known risks

- **Stroke weight on paper.** `ICON_STROKE = 2.75` is a guess. Print a test
  sheet at actual size before committing to it.
- **8.5x11 heights for the new blocks are not measured.** The fifteen
  reasoning blocks were measured at 6x9 across every band that whitelists
  them; the big trim still scales them by `root_scale`, which understates
  anything built around a square graphic. Run
  `scripts/measure_blocks.py --trim 8.5x11` before publishing one there.
- **Lint proves a puzzle is solvable, not that it is good.** It can tell that
  exactly one item in an odd-one-out row differs; it cannot tell that a cat
  next to a dog is hard to tell apart at 0.3in in black and white. The block
  contracts say so; nothing enforces it.
- **No human gate.** A bad plan renders perfectly. `plan.html` is the
  mitigation; it costs nothing.
- **This does not help the book sell.** Cover, niche and keywords do that.

## Licences

Interior font: Comic Neue, SIL OFL 1.1 (`assets/fonts/ComicNeue-OFL.txt`).
Icons: Lucide, ISC (`assets/icons/LUCIDE-LICENSE.txt`); the notice is printed
on the copyright page of every legacy book. Uploaded Guided Library icon
licenses are user-supplied claims and remain the uploader's responsibility.
