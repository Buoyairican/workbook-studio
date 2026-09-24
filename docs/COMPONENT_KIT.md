# Component Kit

Block Lab packages are data: an AI can only arrange what Studio already knows
how to draw. When an activity needs something no component can express (a
clock face, a ten frame, a real maze), the answer is a new **component**:
reviewed Studio code that every package can then name. The Component Kit is
the checklist and the checks that make adding one safe.

## The rules

1. **Never change what an existing component prints.** Books and block proofs
   pin the markup a component produces. A new look is a new component name
   (for example `letter_boxes_2`). `scripts/component_kit.py check` and
   `tests/test_component_kit.py` fail when any component's output changes.
2. **Validate everything, fail closed.** A component names the content fields
   it reads; validation checks each field's type and bounds against the
   package's content schema. Unknown fields are rejected.
3. **Studio markup only.** Every content value goes through the escaping
   `text()` helper; no inline `style`, URLs, scripts or event attributes (the
   registry's HTML check refuses them anyway).
4. **Size with design variables.** Use the `--fv2-*` variables from
   `format_v2_design` (with ages 7-9 on 6x9 as the fallback) so the component
   scales with the reader's age and the page size.
5. **Prove it.** The component needs an example package (normally a starter
   block), a snapshot, and a passing print proof at one reader age or more.

## Adding a component

```text
python -B scripts/component_kit.py new speech_bubble   # prints the checklist
```

The checklist names each place to edit: `COMPONENT_FIELDS`, `COMPONENT_HELP`,
`validate()` and `render()` in `workbook_studio/block_components.py`, its CSS in
`COMPONENT_CSS`, the quality measurement in `block_quality.py` if needed, a
starter block in `starter_blocks.py`, and its example in
`scripts/component_kit.py`. Then:

```text
python -B scripts/component_kit.py record
python -m pytest tests/test_component_kit.py tests/test_block_components.py
python -B scripts/benchmark_formats.py check
```

Changing component code changes Studio's proof fingerprint, so saved blocks
and formats ask for a retest after an update; that retest re-proves them with
the new code without changing their saved versions.

## Built with the kit

`clock_face` (an analog clock drawn from an hour and minute field, with or
without hands) and `ten_frame` (one or two ten frames with that many counters)
were added through this checklist, with the starter blocks **Tell the Time**
and **Ten Frame Count**.

## Classic blocks

`classic_block` is a bridge component: it draws one of the original engine's
62 activities with the original engine's trusted renderer, schema checks,
answerability checks and answer key. Studio builds a complete package for each
(`workbook_studio/classic_blocks.py`); a package cannot use `classic_block`
except as its whole layout with the `classic` answer type. The classic
stylesheet is scoped to the block, uses the Book Format's fonts, and never
prints text below the reader's caption size. `scripts/classic_sizes.py`
measures which block size each classic activity prints well at and records it
in `workbook_studio/classic_sizes.json`; 59 of the 62 pass today (Explain,
Same or Different Path and Sequence Fill do not).
