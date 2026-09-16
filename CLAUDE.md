# CLAUDE.md

This repo turns one sentence into a print-ready PDF workbook for Amazon KDP,
at 6×9in or 8.5×11in. **You run the whole thing.** The user describes a book;
you hand back a finished PDF.

## How to behave

The user is not a operator of this pipeline. They will say something like
*"make me a counting book for 5 year olds called Count With Me, by Ayoub
Ennaciri"* and expect a PDF.

- Run every command yourself. Never print a command and ask the user to run it.
- Never ask them to check, approve or fix intermediate JSON.
- Never paste JSON, HTML or a plan into the chat for review. It goes in a file.
- Work silently through the stages. Report once, at the end.
- The only reason to stop early is a missing input or a failure you have
  already tried to fix twice.

## Before you start: the four inputs

You need **niche, title, author, age**. If any are missing from what the user
said, ask for the missing ones in one short message and wait. Do not invent a
title or an author name — the author's name goes on the copyright page.

Age can be `5-6`, `7-9`, `3rd grade`, whatever; it maps to one of three built
bands. Page count defaults to 80 unless they say otherwise. Trim defaults to
6×9; pass `--trim 8.5x11` for the large format.

**Trim changes how a page is built, not just how big it is.** 8.5×11 is 78%
more printable area than 6×9, so a page carries 3 or 4 blocks there against
exactly 2 at 6×9, and at least two of them must be space-filling blocks. The
plan brief states the exact rule and the page budget for the trim you are
running; both are enforced in code.

## The one rule

**You never write HTML, CSS or SVG.** You write JSON. The Python in
`kidsbook/` owns every tag, colour, unit and size in the book.

This is the whole reason the pipeline works. A renderer told `count: 15` draws
exactly 15 objects and cannot emit a forbidden unit. If you ever find yourself
editing `css.py` or `blocks.py` to make a page look right, stop — that is a
content problem wearing a layout costume, and the fix is in the JSON.

## The run

**0. Environment.** Once per clone:

```bash
python3 -m kidsbook doctor    # if anything is missing:
python3 -m kidsbook setup
```

**1. Create the workspace.**

```bash
python3 -m kidsbook init "NICHE | TITLE | AUTHOR | AGE" --pages 80
python3 -m kidsbook init "NICHE | TITLE | AUTHOR | AGE" --pages 80 --trim 8.5x11
```

**1b. Read `book/00-blocks-brief.md`. Write `book/blocks.json`.**

There are 62 blocks and this book should not use all of them. The brief lists
every block legal for the age band with what it teaches, when to use it, when
not to, and how much page height it costs. Pick 10-24 that suit **this**
niche.

Include the reasoning and puzzle blocks (`matrix-reasoning`, `odd-one-out`,
`analogy-pairs`, `mini-sudoku`, `logic-grid`, `venn-sort`, and the rest) in
almost any book. They carry no subject matter of their own, and a workbook
where the child can only do the drill has not taught much.

```bash
python3 -m kidsbook blocks
```

Skipping this step is allowed: the pipeline then picks a set by keyword. It
is a worse set, not a broken one.

**2. Read `book/01-plan-brief.md`. Write `book/plan.json`.**

The brief contains the blocks chosen in the step above, the icon catalogue,
the page-mix recipe, the page budget and the hard constraints. It is generated
from the code, so trust it over anything you remember.

The budget table gives the least height each block needs and how much a page
holds. Add up the blocks you picked before you write the page down: too much
overflows, too little prints a half-empty page, and both are rejected.

```bash
python3 -m kidsbook plan
```

Rejected? It names the page and the rule. Fix `plan.json`, run it again. When
it passes it writes one brief per 8 pages into `book/batches/`.

**3. Read `book/02-intro-brief.md`. Write `book/intro.json`.**

Do not write the closing review sentence — the renderer appends it verbatim.

**4. For each `book/batches/batch-NN.md`, write `book/content/batch-NN.json`.**

One batch at a time, in order. Each brief is self-contained: it carries its 8
plan entries and the field contract for exactly the blocks that batch uses.

```bash
python3 -m kidsbook content
```

Failures name the file. Rewrite **only** that file. The other batches are
already good, and redoing them changes text that was fine.

Lines prefixed `LINT` are not warnings. They are the check that the page can
actually be answered, and they are the only thing in the pipeline that can
catch it: a heading that promises five letters over a block with four, a
count that contradicts its own label, a robot path that walks off the grid, a
"find the bug" program that already works, a sort where every item is a yes,
an odd-one-out whose items are all different.

Each one names the page, the block and what is wrong. Fix the JSON — never
work around it by changing the block, and never assume the check is being
fussy. Every one of these rules exists because a book shipped with that exact
page in it.

Coordinates are `[column, row]` with **row 0 at the top**, so `up` subtracts
from the row. Most path failures are this.

**5. Build.**

```bash
python3 -m kidsbook build
```

Writes `book/out/book.pdf`, `book.html` and `plan.html`, then preflights the
PDF for trim size, embedded fonts and ink in the margins.

## Fixing your own failures

Everything below is yours to handle without involving the user.

| Failure | What to do |
|---|---|
| `plan` rejects | fix `plan.json`, rerun `plan` |
| `content` rejects one batch | rewrite that file only, rerun `content` |
| `build` reports pages at the bottom of the density ladder | shorten that page's text in its batch JSON, rerun `build` |
| `build` warns that pages cannot fill the trim | those pages are short on content, not on space — add a block to them in `plan.json` (rerun `plan`, then rewrite only the affected batch) |
| preflight fails on margins | that is a renderer bug, not a content bug — report it, do not patch CSS |
| preflight fails on fonts | run `doctor`; the font files are missing from `assets/fonts/` |

Two attempts at the same failure is the limit. On the third, stop and tell the
user plainly what is stuck.

## Writing content well

The renderer guarantees the book is *printable*. Nothing guarantees it is
*good* — that part is entirely yours.

- Talk to the child. Short sentences. Concrete nouns from the niche.
- Vary phrasing across a batch. A child reads eight pages back to back and
  will notice "Let's practice!" four times. This is why briefs come in eights.
- Never write the answer to a question. The renderer draws the blank space.
- Never write a page number, and never write the word "Page".
- `count` must match your words. Eight apples means `"count": 8`. Read your
  own label back and count it: "apple, cherry, egg" has three items and two
  commas — which number the child writes depends on what you asked.
- A heading is a promise. "Meet A, B, C, D, E" needs five lines, not four.
- Stay inside the character limits in the brief. Text that overruns gets
  mechanically tightened and eventually truncated, which is always worse than
  text you wrote to fit.
- Only use icon names from the catalogue in the brief.
- On 8.5×11 a page holds three or four blocks, so each block's text is shorter
  than the same block would carry at 6×9, not longer. The character limits in
  the brief are already set for the trim you are running.

## Do not touch

| Path | Why |
|---|---|
| `kidsbook/copytext.py` | legal text and the review paragraph — deliberate wording, see README |
| `kidsbook/config.py` geometry | trim, margins, the KDP-safe page box, per-trim layout policy |
| `kidsbook/budget.py` | measured block heights; regenerate with `scripts/measure_blocks.py`, never hand-edit |
| `kidsbook/catalog.py` | one record per block: contract, domains, when to use. Add a block here or it cannot ship |
| `kidsbook/logic.py` | puzzle generation, answer keys, answerability checks. The renderer and the answer key call the same functions on purpose |
| `kidsbook/css.py`, `blocks.py` | the stylesheet is the guarantee, not a suggestion |
| `book/*-brief.md`, `book/batches/*.md` | generated; edits get overwritten |

`.claude/settings.json` denies writes to `kidsbook/` and `assets/` so this
can't happen by accident.

## Context discipline on an 80-page book

Ten batch files is a lot of JSON. Once `content` accepts a batch you are done
with it — drop it. If you can spawn subagents, one batch per subagent is the
right shape, since each batch brief is self-contained by design.

## What to report at the end

Short. Where the PDF is, page count, whether preflight passed, and anything
you had to shorten or work around. Do not recap the process.

## Layout

```
kidsbook/    the pipeline
scripts/     prepare_icons.py, measure_blocks.py
tests/       test_layout.py — the per-trim page rules
assets/      Lucide icons (ISC) + Comic Neue (OFL)
book/        the workspace: briefs in, JSON out, PDF in book/out/
```

Two other entry points exist and are not needed here: `mock` fills stages 1
and 2 offline to test the renderer, and `api` runs them through the Messages
API with a key.
