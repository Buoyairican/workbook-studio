# Block Lab V2

Block Lab is the safe, copy/paste authoring path for new printable activity
blocks. It does not call an LLM and it does not execute code returned by one.
Studio generates exact instructions; you can paste them into ChatGPT or another
model, then paste the returned Workbook Block Package back into Studio.

Block Lab is connected to the V2 **Book Format Builder**. A saved block is shown
as a **Validated package** and can be selected in a new format once all of its
exact icon and picture dependencies are selected. A complete format is activated only after
Studio privately builds and preflights representative books for every selected
trim. Guided V1 remains available only to maintain older constrained formats.

## Import images

Open **Studio Library**, then **Images**. Choose exactly one of its two
subviews:

- **Icons** is for small, simple SVG symbols used for instructions and compact
  marks. The built-in Lucide catalog also lives here.
- **Pictures** is for larger object artwork such as a cat, hat, book, or apple.
  These are transparent PNG files used by activity blocks.

The two catalogs are deliberately separate and Studio displays only the chosen
subview.

### Import icons

1. Open **Studio Library**, then **Icons**.
2. Under **Upload many icons**, choose up to 50 SVG files. Each file may be up
   to 64 KiB.
3. Choose the shared license and enter attribution/source information when
   required.
4. Select **Validate and import**.

Studio derives identity from each filename. For example,
`apple-something.svg` becomes ID `apple-something`, display name **Apple
Something**, and search keywords `apple` and `something`. Spaces, underscores,
and other separators are normalized. A name beginning with a number receives
an `icon-` prefix.

Every SVG is sanitized and checked for visible printable artwork. Good files
are still imported when another selected file fails; Studio lists each failure
with its filename and reason. Selecting a filename whose derived ID already
exists creates the next immutable version. Two files in the same import that
derive the same ID are reported as a collision instead of overwriting one
another.

The **Built-in Lucide icons** section lists the installed read-only catalog.
Both those icons and active uploaded icons are included in Block Lab's generated
instructions. The built-in Lucide catalog is part of the application; do not
copy or edit it inside the Studio Library.

### Import pictures

1. Open **Images**, then **Pictures**.
2. Choose up to 50 transparent PNG files and state their license/source.
3. Select **Validate and import**.

Studio derives the ID and display name from the filename in the same way as an
icon: `apple-something.png` becomes `apple-something` and **Apple Something**.
The upload must be a genuine, single-frame PNG with real transparency and
visible printable content. It must be at least 256 × 256 pixels, no larger than
16 MiB, no side longer than 8192 pixels, and no more than 25 million source
pixels. An opaque background, invisible image, damaged file, animation, or
disguised non-PNG is rejected before any book renders.

Every accepted picture is re-encoded as a metadata-free RGBA PNG on a
transparent 1024 × 1024 canvas. Larger artwork is reduced proportionally and
centered; smaller artwork is centered without being enlarged. Studio never
stretches or crops it. Quality warnings identify unusually heavy ink, a very
small subject, excessive translucency, or artwork too near an edge. A thumbnail
shows the exact stored version.

Use **Disable for new designs** to hide one exact picture version from future
Block Lab prompts and Book Formats; already-pinned blocks, formats, and books
still resolve it. **Enable for new designs** verifies the retained PNG before
offering it again. **Remove** is dependency-aware and is refused while any
block or Book Format references that exact version. A removed version number is
permanently reserved and is never reused.

## Create a block without an API

1. Open **Studio Library**, then **Blocks**.
2. Enter a lowercase ID such as `identify-feeling` and a name shown in Studio.
3. Choose **Small · 1/5 page**, **Medium · 1/3 page**, or **Full page**.
4. Describe what the child should do. Describe the activity, not JSON or code.
5. Select **Create instructions for ChatGPT**.
6. Copy the generated instructions into ChatGPT or another model.
7. Ask that model to return only the requested JSON object.
8. Paste the complete answer under **Paste the block package returned by the
   AI**, then select **Test and preview**.
9. Look at the preview: Studio prints the block at every reader age on both
   page sizes, marks each one **Prints well** or **Needs work**, and lists the
   reasons. Select **Approve and save block** to save exactly that package. If
   it prints well at no age, copy the listed problems back to the AI.

The generated prompt contains the exact 6x9 and 8.5x11 content boxes, margins,
slot height, font/icon/picture/spacing tokens, supported layout primitives,
installed icons, pictures and fonts, content-schema rules, answer rules, and required minimum,
normal, and maximum fixtures. It is deterministic and requires no API key.

Block Lab includes the complete active icon and picture catalogue; it never
silently samples or drops assets. Each asset type supports up to 4,096 entries,
with a final 4,000,000-character prompt safety bound. If an unusually verbose
catalogue reaches that resource bound, Studio stops before creating the prompt
and asks you to disable unused assets. Exact ID and version validation remains
unchanged when the generated package is imported.

Studio accepts a plain JSON object or a single fenced JSON answer. If validation
fails, the diagnostic names the exact JSON path, what is wrong, and a correction
hint when one is available. Generate a fresh prompt before importing a revised
version so its immutable version number is current.

## Sizes and page units

The printable content area is divided into 15 vertical units:

- `one_fifth` is 3 units.
- `one_third` is 5 units.
- `full` is 15 units.

These are shares of the usable content box after print margins and after the
page title band at the top of every activity page, not shares of the raw paper
height. The prompt supplies the resulting physical dimensions for both trims:
the exact box a block prints in, including Studio's default 6pt of space around
each block. On import, Studio validates the package and its fixtures, checks
all asset references and semantic rules, renders the maximum fixture in that
box in a real browser, and rejects horizontal or vertical overflow on either
trim.

### How a block fills its box

A block always fills its whole slot. Spare height goes to the places a child
writes or draws:

- `writing_lines` spread out evenly, up to 40pt apart;
- framed answer areas (a box, stack, or row with a border or a soft/accent
  background that contains no text, icon, picture, or choice list) take the
  rest.

A framed empty box inside a row, or in a grid of three or more columns, is an
answer cell such as a letter box: it keeps at least 28pt square and never
stretches. Text, icons, and pictures keep their token size. A block with no
writing lines or answer areas is centred vertically in its slot. Writing
lines, dividers, grids, repeats, and choice lists always span the full width,
even inside a centre-aligned stack. Text starts at the 13pt body size with no
extra paragraph margins, so the Block Lab proof and the printed page space text
identically.

The block-level proof is intentionally only the first gate. It proves the block
package and its maximum fixture. The Book Format Builder then runs the second,
whole-book gate: it composes 15-unit pages, renders the selected title path,
embeds the exact fonts and assets, builds representative PDFs for every trim,
and checks page size, page count, fonts, margins, missing assets, and overflow.
Only a format that passes that complete proof is available for a new workbook.

## Build a whole Book Format

1. Open **Studio Library**, then **Book Formats**.
2. Enter the format's name, ID, description, supported print sizes, and page
   count range.
3. Select the exact icon and picture versions and choose a body and heading
   font. You can upload a static TTF or OTF font from this step.
4. Select compatible V2 blocks. Studio hides blocks whose exact dependencies
   were not selected.
5. Choose a trusted Studio title layout, or upload one exact one-page PDF for
   each selected trim. Uploaded title PDFs must match the trim and have all
   fonts embedded.
6. Choose flat, easy-to-hard, or custom progression. A custom progression can
   assign blocks, difficulty, and page weight to each phase.
7. Review the theme and spacing, then choose **Run private print test &
   activate**.

Changing a format creates a new immutable version. Disable hides a version from
new books. Remove is refused while any book or other stored definition still
needs the exact version.

## Reader ages and the Studio block frame

A Book Format made with the current design names one reader age band:
ages 4-6, 7-9 (grades 1-3), 10-11 (grades 4-5), or 12-14 (grades 6-8). The
band and the page size decide what every size token measures: text by role
(caption, body, label, heading, the block instruction, the page title),
writing-line height and spacing, answer-cell and answer-area size, and
picture, icon and spacing sizes on the larger page. Ages 7-9 on 6x9 keep the
sizes used before age bands existed.

Block Lab tests a block's maximum content at every age band on both page sizes
and records the ages it fits ("fits ages 7-9, 10-11, 12-14" in the Library).
A block that fits no age is refused. A Book Format cannot use a block that was
tested and found too full for its readers; the message names the block and the
ages it fits.

A block may give Studio its instruction with a `shell`:
`{"instruction": "<content field>", "icon": "<icon id>"}`. Studio then draws the
block's frame and a heading bar with the icon and that sentence, so every block
in a book looks consistent. The Book Format chooses the frame: **card** (frame
with a tinted heading bar), **outline**, or **plain**. Blocks without a shell
print as before.

## Print-quality checks

Fitting is only the first check. For every reader age and both page sizes,
Studio prints the block's longest content (maximum fixture) and its typical
content (normal fixture) and refuses an age when:

- the longest content does not fit the box;
- typical content leaves the box mostly blank (printed marks must span at
  least 40% of its height);
- any text is smaller than the age band's caption size;
- a picture or icon is squeezed below 70% of its size token;
- two printed marks overlap (which also catches content out of reading order);
- the block's letter boxes or answer cells are not all the same size.

A block is saved only if it passes at one age or more, and the Library records
which ages. The Block Lab proof measures with the embedded Comic Neue font and
real icon shapes, so it matches the printed book.

## Studio components

Besides boxes, text and lines, a package can use components that Studio draws
completely and sizes for the reader's age. They are ordinary layout nodes that
point at content fields, so a model's package still cannot contain code:

- `answer_box`: {type, size, label?}: a framed answer box sm/md/lg high with an optional small literal label such as 'Answer'.
- `count_group`: {type, icon|source, count_source, answer_box}: count_source is an integer field (maximum 20); prints that many icons, then an answer box if answer_box is true.
- `draw_box`: {type, label?}: a dashed drawing area that takes the slot's spare height.
- `handwriting_rows`: {type, count, trace_source?}: 1-6 handwriting rows with a top line, dashed midline and baseline sized for the reader's age; the first row shows the trace_source text in light grey to trace.
- `letter_boxes`: {type, count} or {type, source}: a centred row of empty letter boxes; count 1-12, or one box per item of an array field.
- `match_columns`: {type, left, right}: two array fields printed as columns with dots to join with a line; spreads over spare height.
- `number_line`: {type, start, end, step, labels}: literal whole numbers, at most 21 ticks; labels is all, ends, or none.
- `picture_card`: {type, picture|source, size, caption_source?}: a framed picture with an optional caption from a string field; size xs-xl.
- `sentence_frame`: {type, source}: a sentence from a string field; every run of three or more underscores prints as a blank to write in.
- `sort_columns`: {type, source, lines}: 2-4 labelled columns from an array field of headings, each a framed area that fills spare height; lines 0-8 writing lines inside each column.
- `table`: {type, header_source, rows_source}: header is an array of 1-6 strings; rows is an array of arrays of strings; an empty string prints as a blank cell to fill in.
- `word_bank`: {type, source, label?}: a framed bank of words from an array field; label is optional literal text such as 'Word bank'.

Drawing boxes, sort columns and match columns take a slot's spare height; the
others keep their size. Frames never clip: content that is too tall always
fails the print test instead of printing cut off.

## Starter blocks

**Studio Library → Blocks → Add starter blocks** adds 28 ready-made
activities: Word and Line, Sound Boxes, Trace and Write, Letter Trace, Missing Letter, Choice Question, Rhyme Match, Count and Write, Problem Grid, Number Line Hop, Fact Table, Place Value, Word Problem, Compare Numbers, What Comes Next, Word Sort, Fill the Blank, Short Answer, Writing Prompt, Reading Passage, Vocabulary Match, Put It in Order, True or False, Draw and Write, Compare and Contrast. Each one goes through the same validation and
every-age print test as a pasted package, and an ID you already have is left
unchanged. Early-literacy starters fit ages 4-6 (most also 7-9); Long Reading
Passage is for ages 10-14; the rest fit ages 7-9 and older. The Library shows
the exact ages each one fits.

## Studio page planner and mixed pages

For a Book Format with the current design, the plan stage asks the writing
model only for a section outline:

```json
{"schema_version": 2, "sections": [{"title": "Short A Words", "pages": 3}]}
```

The section pages must add up to the book's page count, and every title must
be a real section title. Studio then lays out every page itself and saves the
complete plan; the content stage is unchanged. A complete page-by-page plan is
still accepted.

Pages can mix block sizes because a slot may be a little taller than its
block: a 1/5 block can print in 3 or 4 of the page's 15 units, a 1/3 block in
5, 6 or 7. The planner's page layouts are three 1/3 blocks, five 1/5 blocks,
one full page, a 1/3 block with two 1/5 blocks, two 1/3 blocks with one 1/5
block, and a 1/3 block with three 1/5 blocks. It chooses them with variety
rules:

- every allowed activity is used about equally often;
- the same page layout and the same activities are not repeated on the next
  page, and one activity is not repeated within a page when another exists;
- at most one full-page activity in any four pages;
- a taller slot goes to a block with writing, drawing or answer space that
  uses it, never to one that would only gain blank space.

The same outline always gives the same plan for a book. A complete plan written
by the model may not repeat one page layout more than three pages in a row.

## Classic blocks

**Add classic blocks** adds the original engine's activities (mazes, mini
sudoku, logic grids, word search, coding puzzles, counting, spinners and more)
as ordinary Book Format blocks named `classic-...`. Each is drawn and checked
by the original engine's own code, sized for the reader's age with the
format's fonts, and print-tested like any other block. 59 of the 62 classic
activities fit the current design. See `docs/COMPONENT_KIT.md`.

## New components

Components are added only through the Component Kit (`docs/COMPONENT_KIT.md`),
never by pasting AI output: an existing component's printed output never
changes, and each new one needs validation, escaping, a snapshot and a passing
print proof.

## Benchmark

`python -B scripts/benchmark_formats.py run` builds nine sample books from the starter and classic blocks (phonics,
early skills, addition, grammar, reading, fractions, science, algebra) for all
four reader ages at both page sizes through the real Block Lab and Book Format
tests, then writes PDFs, page sheets and a report to `output/benchmark/`.
`check` exits with an error if a book fails to build or print-check, or prints
text smaller than its age band allows.

## Page design (layout revisions)

Every Book Format pins its page design in `page_model.layout_revision`. The
builder writes the current design, revision 2, into every new version:

- each activity page prints its section title and page number in a band at the
  top, and the fifteen slot units share the height below it;
- the book opens with the title page, the full copyright page (the same fixed
  legal text as the classic engine, with the author and year), a table of
  contents that lists each section with its first page number and continues
  onto more pages when needed, and the introduction;
- blocks use the fill rules above;
- every page has a real section title of 3 to 40 characters
  that fits on one line. Generic titles such as "Activity 3" or "Page 3" are
  rejected. Consecutive pages that practise the same skill share a title and
  become one contents entry;
- the answer key uses the printed page numbers.

Formats saved before revisions existed have no `layout_revision` and keep
revision 1: their pages print exactly as before. To move a format to the
current design, open it in **Book Formats**, choose **Create new version**, and
run the private print test. A block whose maximum fixture no longer fits the
slightly shorter slots fails that test by name; make a new version of that
block in Block Lab.

Whenever Studio's renderer changes, saved blocks show **Retest for Book
Formats** and saved formats show **Retest & activate**. The retest re-proves
the unchanged saved definition; it does not create a new version.

Content prompts for every format state each page's phase and difficulty (1 to
5), so the writing model can make early pages easier and later pages harder.

## Borderless and custom layouts

V2 is not a three-template system. A package may compose the approved layout
primitives—stacks, rows, grids, boxes, text, icons, pictures, writing lines, choices,
repeaters, dividers, and spacers—in different arrangements. For example, a
layout can use `border: "none"` and `background: "transparent"` for a
borderless activity. The generated instructions contain the complete current
component and style-token catalog.

The safe `picture` primitive references an exact installed picture ID; block
JSON cannot contain a filename, path, URL, data URL, or raw PNG bytes. Its fit
mode is always `contain`, and its size is one of `xs`, `sm`, `md`, `lg`, or
`xl` (36, 54, 72, 96, or 144 points). This keeps model-generated packages from
cropping artwork or bypassing the versioned asset library.

Packages may not contain raw HTML, CSS, SVG paths, JavaScript, Python, external
URLs, filesystem paths, or arbitrary measurements. Unknown fields,
capabilities, and assets fail closed. If a future activity needs a genuinely
new primitive, that primitive must be implemented and tested once in the Block
Package SDK; older packages remain pinned to their existing contract.

This boundary prevents pasted model output from reading files, accessing the
network, changing the renderer, or silently affecting another block.

## Storage and version protection

Studio stores Guided V1 definitions beneath:

```text
book/.studio-library/
  definitions/icon/<id>/v00000001.json
  definitions/block/<id>/v00000001.json
  state/...
  receipts/...
```

V2 blocks, fonts, title PDFs, Book Formats, proof receipts, and retained asset
blobs live separately beneath:

```text
book/.studio-library-v2/
  definitions/...
  assets/...
  receipts/...
  state/...
```

Treat these as Studio-owned files; use the UI rather than editing them by hand.
Published definitions are immutable. Reusing an ID creates version 2, version
3, and so on. Existing books keep their exact pinned definitions, and the
classic renderer and Guided V1 formats are not modified by importing a V2
package.

The older **three-template block tool** remains visible only for existing
Guided V1 Book Formats. Use Block Lab and the V2 Book Format Builder for new
designs. The V2 boundary remains declarative: it does not execute Python,
JavaScript, HTML, CSS, or SVG paths returned by an AI. A genuinely new layout
primitive still requires one reviewed SDK implementation and tests.
