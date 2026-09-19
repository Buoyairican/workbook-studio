# Guided Library implementation contract

The user approved a guided block designer. This is a new, opt-in category path;
`legacy-workbook@1`, its icon index, renderers, and existing projects remain
unchanged. Definition edits create new immutable versions. Disable hides a
version from new-book choices but does not remove it from books that pin it.
An activation receipt binds every proved definition to the current renderer,
proof harness, print configuration, fonts, and dependency lock. A stale receipt
hides the definition from new work until the user retests it.

## Definition model

Studio stores user definitions under `book/.studio-library`, which is ignored by
Git and by book discovery. Individual icon, block, and category definitions are
versioned. A category names exact block and icon versions plus constrained
heading and rule colors. Studio generates its style, and every guided category
supports both 6×9 and 8.5×11. Existing projects pin the complete resolved
definition hashes.

The designer supports exactly three constrained, one-block-per-page templates:
Writing practice, Multiple choice, and Count icons. Their schema, prompt, answer rule,
height budget, CSS, and safe markup are compiled from one declarative form.
Definitions cannot inject raw HTML, CSS, JavaScript, or untrusted URLs. Truly
novel puzzle mechanics remain a separately reviewed plugin extension.

The Library UI offers guided forms for icons, blocks, and categories, with
clone/new-version, enable/disable, dependency-aware remove, and clear
validation status. Uploaded SVGs are sanitized and raster-checked for visible
printable artwork before they can be referenced.

## Gates

1. **Validate, test & activate:** validate identity, bounded settings,
   dependencies, SVG safety, visible icon pixels, and license metadata; compile
   every required block capability; exercise boundary content; render private
   24-page books for both trims; and run PDF preflight. Only then publish the
   immutable version and its activation receipt. Failure publishes nothing.
2. **Enable or disable:** re-enabling repeats validation and private proof.
   Disabling hides a version from new designs. An enabled category must be
   disabled before one of its referenced blocks or icons can be disabled.
3. **Build:** revalidate the book against pinned definitions, measure every page,
   then inspect the final PDF's pages, trim, fonts, and margins before atomic
   versioned publication. No icon fallback or partial print file is offered.

Static checks reject known problems immediately; mechanical fit and print
checks require Chromium layout and PDF inspection. Proofs check bounded content,
overflow, icon references and visible pixels, page count, trim, fonts, and
margins. They do not judge pedagogy or aesthetics, and license metadata remains
the uploader's claim. Scratch runs never modify a published book.

## Existing-book changes

To use a different or newer category, Studio forks the workbook into a new
project. It copies basic book details but regenerates the plan, introduction,
and content because the category contract may differ. The source project and
its PDFs remain unchanged.

Blocks and icons are never replaced inside an existing category version. Create
a new block or icon version, create a new category version referencing it, then
create or fork a workbook onto that category. Selective page invalidation and
automatic migrations are not implemented. Pinned projects remain openable and
rebuildable while their exact definitions are installed, even if disabled;
dependency checks refuse removal while a project or category still needs them.
