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

## Add a category or block type

Create a new module in `workbook_studio/extensions` exporting a `CATEGORIES`
tuple and, if needed, a `STYLES` tuple. A category definition supplies its
label, exact version, engine ID/version, compatible styles, optional custom
form fields, and a complete runtime adapter. The adapter methods are
`validate_spec`, `create_project`, `snapshot`, `get_prompt`,
`accept_response`, `validate_build`, `build_pdf`, and
`generation_settings`; see `CategoryRuntime` in `definitions.py`. The common
API/manual runner calls `get_prompt` and `accept_response` for every answer,
so the adapter must validate JSON and semantics before saving a stage or batch.
Use `service.studio_metadata(spec, project_id)` when creating metadata to pin
the exact definition identities and fingerprints. Store accepted answers
immediately, never overwrite an accepted answer, and publish PDFs under new
versioned output directories.

A new block type inside an existing category is a **new category version**,
not a mutation of that category's old block set. Keep that block's prompt
contract, JSON schema, semantic checks, renderer, sizing budget, CSS, answer
logic, mock data, and tests together in that new extension module/package.
The category runtime must verify that every declared block has all of those
capabilities before offering it to the planner. The original category remains
installed and unchanged for existing books.

Run `python -B -m pytest -p no:cacheprovider -q`,
`python -B scripts/snapshot_legacy.py check`, and
`python -B scripts/current_engine_baseline.py check` before releasing a new
definition. Add a visual fixture and an end-to-end PDF test for the new
category/style. A new extension is code, not an untrusted JSON theme: review it
before installing it.
