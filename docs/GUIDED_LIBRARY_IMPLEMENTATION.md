# Studio Library implementation contract

The user approved an opt-in, versioned design library. Guided V1 is the original
category path, while Block Lab V2 is the newer safe-package authoring path;
`legacy-workbook@1`, its icon index, renderers, and existing projects remain
unchanged. Definition edits create new immutable versions. Disable hides a
version from new-book choices but does not remove it from books that pin it.
An activation receipt binds every proved definition to the current renderer,
proof harness, print configuration, fonts, and dependency lock. A stale receipt
hides the definition from new work until the user retests it.

## Definition model

Studio stores Guided V1 definitions under `book/.studio-library` and V2 Book
Format definitions and assets under `book/.studio-library-v2`; both are ignored
by Git and by book discovery. Individual icons, blocks, fonts, title PDFs, and
formats are immutable and versioned. A format names exact versions of every
dependency. Existing projects pin the complete resolved definition hashes.

The **Guided V1** designer supports exactly three constrained,
one-block-per-page templates: Writing practice, Multiple choice, and Count
icons. Their schema, prompt, answer rule, height budget, CSS, and safe markup
are compiled from one declarative form. This legacy editor remains for existing
Guided V1 formats.

**Block Lab V2** instead imports declarative Workbook Block Packages. It can
compose reviewed primitives into custom layouts, including borderless layouts,
and supports one-fifth (3 units), one-third (5 units), and full-page (15 units)
blocks on a 15-unit content area. Its prompt generator includes exact trim
measurements, capabilities, and the installed asset catalog for manual use with
an external model. Packages cannot inject raw HTML, CSS, SVG paths, JavaScript,
Python, untrusted URLs, or arbitrary filesystem access. See
`docs/BLOCK_LAB_V2.md`.

The Library UI has an **Images** area with mutually exclusive **Icons** and
**Pictures** subviews. Icons use bulk filename-driven SVG import and include the
read-only Lucide catalog. Pictures use bulk filename-driven transparent PNG
import; accepted files are strictly decoded and normalized onto a transparent
1024 × 1024 canvas before immutable storage. Exact-version thumbnail endpoints
serve only validated `workbook-picture` PNG assets. The UI also offers Block
Lab and Guided V1 forms for blocks and categories. Guided V1 definitions
support clone/new-version, enable/disable,
dependency-aware remove, and clear validation status; V2 packages support
immutable new versions and dependency-aware removal. Uploaded SVGs are
sanitized and raster-checked for visible printable artwork before they can be
referenced.

Picture availability is stored outside the immutable definition. Disabling a
picture removes it from new Block Lab and Book Format inventories but keeps it
resolvable through historical exact-version pins. Re-enabling verifies the
retained content-addressed PNG. Removal uses a durable tombstone and is refused
while any block or Book Format references the picture; workbook-picture assets
never appear in the generic title-asset inventory, even while disabled.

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

V2 uses two gates. Block Lab first runs closed-schema, content, exact icon,
picture and font asset, semantic,
and maximum-fixture browser-fit checks for both trims, then saves an immutable
**Validated package**. The six-step Book Format Builder selects exact icons,
fonts, blocks, and title assets; defines a 15-unit page model and progression;
then builds and preflights representative full books for every selected trim.
Only a format with a current whole-format activation receipt is offered for a
new workbook. A block receipt alone never makes a whole format book-ready.

For both generations, static checks reject known problems immediately;
mechanical fit and print checks require Chromium layout and PDF inspection.
Proofs check bounded content, overflow, icon references and visible pixels,
page count, trim, fonts, and margins. They do not judge pedagogy or aesthetics,
and license metadata remains the uploader's claim. Scratch runs never modify a
published book.

## Existing-book changes

To use a different or newer category, Studio forks the workbook into a new
project. It copies basic book details but regenerates the plan, introduction,
and content because the category contract may differ. The source project and
its PDFs remain unchanged.

Blocks, icons and pictures are never replaced inside an existing category
version. Create a new block, icon or picture version, create a new category
version referencing it, then
create or fork a workbook onto that category. Selective page invalidation and
automatic migrations are not implemented. Pinned projects remain openable and
rebuildable while their exact definitions are installed, even if disabled;
dependency checks refuse removal while a project or category still needs them.
