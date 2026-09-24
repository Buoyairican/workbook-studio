# Extending Workbook Studio without changing published book formats

Studio treats a category and a visual style as an exact `(id, version)` pair.
Each new project saves that pair and a fingerprint of the extension source.
If a definition disappears or changes without a new version, Studio opens the
project read-only instead of silently rendering it with a different engine.
Older workspaces without Studio metadata are also read-only.

The original `legacy-workbook@1` and
`legacy-monochrome-comic-neue@1` are built in. Never add block names to
`kidsbook.profiles.ALL_BLOCKS`, `kidsbook.catalog.SPECS`, or
`kidsbook.blocks.REGISTRY` for that version: those shared tables affect its
prompts, validation, and layout. The artifact and visual-baseline tests protect
the current implementation; the existing published PDFs are never rewritten.

## Use Guided V1 for existing constrained no-code formats

Guided V1 is the original no-code path for versioned icons, blocks, and
whole-book categories. It is intentionally not a general layout editor and is
kept for existing V1 formats.

- **Icons:** upload a simple static SVG with a `viewBox`, up to 64 KiB, plus
  keywords and license metadata. Scripts, styles, text, external references,
  invisible artwork, and unsupported SVG features are rejected. License
  metadata records the uploader's claim; Studio cannot verify ownership.
- **Blocks:** choose exactly one reviewed template: Writing practice, Multiple
  choice, or Count icons. Only bounded settings for that template are editable.
- **Categories:** select exact active block and icon versions, supply a
  description, and choose heading and rule colors. A category contains 1–18
  block definitions and at most one version of each ID. Studio generates its
  print style and supports both 6×9 and 8.5×11.

**Validate, test & activate** compiles the definition, exercises maximum-size
content, raster-checks uploaded icons, renders private 24-page scratch books for
both trims, and runs PDF preflight before publishing an active immutable
version. The saved proof receipt is tied to the definition and renderer. After
relevant code, print settings, or font assets change, the version displays
**Needs retest** and cannot be used for a new book until it passes again.

Clone creates a new version. Disable affects new designs only. Removal is
dependency-aware. To use a different category for an existing workbook, fork
it: basic book details are copied, but its plan and content are regenerated.

## Use Block Lab V2 for new block layouts

Block Lab V2 is the preferred UI path for authoring new activity layouts. It
generates a deterministic, copyable prompt containing both trim geometries, the
installed icon/picture/font catalog, allowed primitives and tokens, and the complete
Workbook Block Package contract. The returned JSON is validated without
executing model-generated code. A package may compose custom and borderless
layouts and declares one of three slot sizes: one-fifth (3 units), one-third (5
units), or full-page (15 units).

On import, Studio checks the closed content schema, layout and style tokens,
asset versions, answer rules, semantic fixtures, and maximum-content browser
fit on 6x9 and 8.5x11. It saves an immutable version as a **Validated package**.
The Images library keeps small SVG icons and larger transparent PNG pictures in
separate subviews. Pictures are strictly decoded, normalized to a transparent
1024 × 1024 PNG canvas, stored as immutable exact versions, and exposed to
packages only through the bounded contain-only `picture` primitive. Bulk icon
import and the read-only built-in Lucide catalog support the same authoring
flow. See `docs/BLOCK_LAB_V2.md` for day-to-day instructions.

The V2 Book Format Builder composes those packages without changing the V1
renderer. It supports exact icon and picture selection, validated TTF/OTF fonts, trusted
dynamic title layouts or an exact one-page PDF per trim, 15-unit page packing,
flat/easy-to-hard/custom progression, full manual and API generation stages,
and final PDF preflight. Activation privately proves a representative complete
book on every selected trim. Existing books keep their exact pinned dependency
versions even when a version is later hidden from new work.

V2 deliberately does not run raw model-generated Python, JavaScript, HTML,
CSS, or SVG paths. If a layout needs a primitive outside the published Block
Package SDK, add and test that primitive once in code; older package contracts
and formats remain unchanged.

## Add a visual style

Create one new module, for example
`workbook_studio/extensions/my_style.py`, exporting a `STYLES` tuple of
`StyleDefinition` objects. A style can opt into an existing category without
editing that category's definition. For the classic category, the
`book_factory` must return a book compatible with `kidsbook.fit.fit` and
`kidsbook.export.export_pdf`. A subclass of `kidsbook.render.Book` can change
HTML/CSS while preserving the accepted JSON contract. Give the style a new ID
or increment its version whenever its output can change. It appears
automatically in the New Workbook form for compatible categories.

```python
from kidsbook.render import Book
from workbook_studio.definitions import StyleDefinition

class MyBook(Book):
    def to_html(self):
        html = super().to_html()
        return html.replace("</style>", "/* your tested CSS */</style>", 1)

STYLES = (StyleDefinition(
    id="my-style", version=1, label="My style",
    compatible_categories=(("legacy-workbook", 1),),
    book_factory=MyBook,
),)
```

The example only shows the registration seam; a real style also needs print
preflight and visual-fixture tests. Avoid loading remote fonts or assets into a
print build.

## Add a structured category or block type

For a one-block-per-content-page workbook, use `BlockDefinition`,
`BlockRegistry`, `StructuredRuntime`, and a `StructuredBook` style subclass.
Keep the declarations and callbacks in one new module under
`workbook_studio/extensions`, exporting `CATEGORIES` and `STYLES` tuples.
The registry checks every block's schema, prompt contract, semantic validator,
renderer, height budget, CSS, answer-key function, and mock example at startup
for both supported page sizes. The runtime supplies manual prompts, validated
JSON acceptance, resumable API stages, rendering, print preflight, and
versioned PDF output without modifying `kidsbook`.

The working test-only example is in `tests/test_structured_runtime.py`. It
installs its category only in the test registry, not in the everyday form. Its
two blocks, style, manual and fake-API flows, and real 24-page PDF build are
covered by tests. For a category with novel mechanics or custom renderer code,
add its module to `workbook_studio/extensions` after supplying book-specific
blocks, design, and visual fixtures. The local form discovers its category,
compatible style, and any `FieldDefinition` inputs automatically. Constrained
Guided Library categories already appear without a Python module.

Categories with multi-block pages or other page models need their own complete
`CategoryRuntime` adapter (`validate_spec`, `create_project`, `snapshot`,
`get_prompt`, `accept_response`, `validate_build`, `build_pdf`,
`generation_settings`, and `fingerprint`). The common manual/API runner still
uses the same validated acceptance boundary. See `definitions.py` for the
contract and `structured_runtime.py` for a concrete implementation.

A new block type inside an existing category is a **new category version**,
not a mutation of that category's old block set. Add its full
`BlockDefinition` in that category's new versioned module. The original
category remains installed and unchanged for existing books. Source and
contract fingerprints make an unversioned edit fail closed for saved books.

Run `python -B -m pytest -p no:cacheprovider -q`,
`python -B scripts/snapshot_legacy.py check`, and
`python -B scripts/current_engine_baseline.py check` before releasing a new
definition. Add a visual fixture and an end-to-end PDF test for the new
category/style. A new Python extension is code, not an untrusted JSON theme:
review it before installing it.
