# Workbook Studio project plan

## Goal

Turn the existing `kidsbook` pipeline into a reliable local application that:

- runs without a terminal;
- supports both automatic LLM API generation and guided ChatGPT copy/paste;
- exposes every stage independently with resumable progress and plain-language errors;
- preserves existing books and the legacy renderer;
- makes future categories, styles, and blocks isolated, versioned additions.

## Non-negotiable invariants

1. Existing files under `book/` are user artifacts. Development and tests never
   rebuild or overwrite them in place.
2. A workspace is always addressed by its exact path. The application never
   guesses from the most recently modified directory.
3. Manual and API generation feed the same validation and persistence service.
4. JSON is accepted only after schema, alignment, and semantic lint checks pass.
5. Accepted stages are saved atomically and can be resumed without regenerating
   completed work.
6. Workspaces with no engine version remain on the unchanged legacy engine.
7. Renderer changes require both deterministic HTML checks and rasterized PDF
   comparisons. PDF byte hashes alone are not a visual test.
8. New architecture surrounds the legacy implementation with adapters before
   any legacy code is moved or rewritten.

## Audit baseline

- The current machine passes all 31 existing tests.
- Six complete 80-page workspaces are present under `book/`.
- The manual workflow already emits self-contained prompts and accepts JSON
  responses; the GUI can reuse this contract directly.
- The automatic workflow is Anthropic-specific, non-resumable, and does not run
  the complete semantic content gate before building.
- There is one global visual system and no category/style registry.
- Adding a block currently spans renderer, schema, catalogue, profiles, budget,
  semantic logic, CSS, mock data, and tests.
- Stored published outputs do not exactly reproduce with the current renderer.
  Therefore stored artifacts and current-engine behavior are separate baselines.

## Milestones

### M0 — Safety baseline

Status: complete

- [x] Initialize local Git history and commit the received source tree.
- [x] Run the existing environment check and test suite.
- [x] Record an immutable manifest for existing book inputs and outputs.
- [x] Add a test that reports missing or changed legacy artifacts.
- [x] Add a fixed-seed current-engine fixture for both trim sizes.
- [x] Record fitted HTML hashes and selected raster-page fingerprints.
- [x] Pin the dependency set used to establish the current-engine baseline.
- [x] Document the known legacy preflight findings without modifying old PDFs.

Exit gate: the received source is recoverable, stored book artifacts are
integrity-verifiable, and a future renderer change cannot silently alter either
recorded baseline. Publishing files such as covers remain outside this renderer
baseline.

### M1 — Stable application service

- [x] Introduce a UI-independent service around `Workspace`.
- [x] Define typed project/stage/status/error/result objects.
- [x] Use exact workspace paths and Windows-safe, collision-safe project IDs.
- [x] Add atomic JSON writes and a small append-only event journal.
- [x] Add project creation, discovery, stage-status, corruption, and
  overwrite-protection tests.
- [x] Add shared manual/API acceptance for blocks, plan, intro, and each
  content batch, with prewrite validation and immutable accepted JSON.
- [x] Regenerate prompts after accepted dependencies and reconstruct batch
  progress from disk for resume.
- [x] Expose validated build, rendering/export, answer key, and preflight
  through the service, with versioned immutable output bundles.
- [x] Enforce plan and content checks before every build.
- [x] Add build progress callbacks and friendly stage errors.
- [x] Test acceptance, resume, failed preflight, versioned builds, and stale
  output detection with a real PDF integration case.

Current slices: safe managed-project creation, read-only legacy discovery,
shared validated answer acceptance, and staged/versioned PDF builds are
implemented. Legacy book artifacts and renderer code remain untouched.

Exit gate: the entire pipeline can be driven safely through Python calls without
CLI parsing, and no renderer output changes.

### M2 — Guided manual-generation UI

- [x] Add a local-only FastAPI application bound to `127.0.0.1` with a per-run
  write token and Host/Origin checks.
- [x] Add a new-book form for the pinned legacy category. Category-defined
  custom fields were completed in M5.
- [x] Add the stage timeline and exact progress/status display.
- [x] Show each generated prompt with Copy, Save, and Open ChatGPT actions.
- [x] Accept pasted text or a locally loaded JSON file, extract the JSON,
  validate it, and save it
  only after all checks pass.
- [x] Generate copyable correction requests from validation errors.
- [x] Support per-batch progress, retry, and resume.
- [x] Add verified HTML preview, PDF download, and Open Output Folder actions.
- [x] Provide a `pythonw` launcher, one-click venv installer, and desktop
  shortcut instructions.

Browser acceptance test: a 24-content-page book is created through the form,
all manual answers are pasted through the interface, the PDF is built and
downloaded, and existing books remain untouched.

Exit gate: a complete book can be produced through copy/paste without touching a
terminal or editing JSON files manually.

### M3 — Automatic API generation

- [x] Define a provider-neutral generation adapter.
- [x] Keep manual copy/paste as an equal adapter, not a fallback.
- [x] Adapt Anthropic first; other providers remain future extensions.
- [x] Store API secrets in Windows Credential Manager, never project files.
- [x] Persist each accepted response immediately.
- [x] Resume at the failed stage or batch, leaving accepted work immutable.
- [x] Add cancellation between calls, timeouts, usage reporting, and friendly
  network errors.
- [x] Prove API/manual parity at the validator and persistence boundary with
  fake-provider tests; browser-test API controls without spending a key.

The live provider call and Windows Credential Manager backend still need a
user-machine acceptance check with a real key; the test suite never sends a
billable request. M3 is code-complete with that external integration caveat.

Exit gate: automatic generation is resumable and produces the same accepted
workspace format as manual mode.

### M4 — Daily-use reliability

- [x] Add a recoverable overflow workflow: map failed content pages to saved
  JSON batches, validate and version revised batches, and retry PDF creation
  without overwriting earlier output. Browser-test the full manual repair path.
- Add recent projects, duplicate project, presets, search, and filters.
- Add safe output versioning instead of silent overwrite.
- Add environment diagnostics and an exportable diagnostic report.
- [x] Package the one-click Windows installer/launcher; verify a clean virtual
  environment resolves the combined Studio requirements, the real Anthropic SDK
  initializes without a network call, Windows Credential Manager is selected,
  `pip check` passes, and the renderer baseline still passes in that venv.
- [x] Fix Windows reinstall behavior, Node CLI detection, icon preparation,
  and deterministic icon-index line endings; rerun the complete installer
  successfully on this PC.
- [ ] Test the full double-click installation and launch on a fresh Windows
  account, including a real provider call only with the user's own key.
- Add end-to-end tests for new, interrupted, resumed, failed, and completed runs.

Exit gate: routine book production no longer requires development tools.

### M5 — Versioned extension architecture

- [x] Register the existing implementation unchanged as `legacy-workbook@1`.
- [x] Register the current appearance unchanged as
  `legacy-monochrome-comic-neue@1`.
- [x] Keep old workspaces with no version fields read-only on the legacy path.
- [x] Add exact-version registry, compatible category/style selection in the
  form, custom form-field metadata, plugin discovery, source fingerprints,
  fail-closed resolution, and a complete category workflow adapter seam.
- [x] Prove a new style can register and render through the legacy category
  without changing its definition or output.
- [x] Implement an isolated structured runtime and one-place block definitions;
  prove a test-only category with two block types, custom style, manual and
  fake-API flows, and a real preflight-verified 24-page PDF.
- [x] Add startup consistency checks across each block's schema, prompt,
  semantics, renderer, budget, answer key, CSS, and mock example.
- [ ] Provide a production-ready second category or version with its own
  book-specific design, content contracts, sample content, and visual fixture.
  This requires a decision about the next real book type; the test category is
  deliberately not listed in the everyday interface. Guided Library categories
  do not satisfy this item because they share the constrained guided runtime,
  generated style, and three reviewed templates rather than a bespoke renderer.

Exit gate: a new definition cannot change legacy resolution or output, and a new
category/style/block is discovered without editing unrelated registries.

### M6 — Studio Library and safe declarative extension editor

Status: complete for Guided V1 maintenance and the V2 Block Lab/Book Format
workflow; arbitrary executable renderer editing remains intentionally excluded.

- [x] List Guided Library icons, blocks, and categories in the UI.
- [x] Create immutable versions, clone, enable/disable, and perform
  dependency-aware removal.
- [x] Configure Writing practice, Multiple choice, and Count icons through
  bounded forms.
- [x] Upload and sanitize static SVG icons with license and attribution data.
- [x] Assemble exact block/icon versions into categories with a generated print
  style and constrained colors.
- [x] Run private boundary-content and PDF proofs for both trims before publish
  and re-enable.
- [x] Persist proof receipts tied to definition, renderer, proof harness, print
  configuration, fonts, and locked dependencies; require retesting when stale.
- [x] Offer active categories for new books and support safe project forks.
- [x] Bulk-import filename-driven SVG icons and expose the read-only Lucide
  inventory to block authors.
- [x] Generate an offline AI authoring prompt and safely import declarative,
  borderless-capable V2 blocks in one-fifth, one-third, or full-page sizes.
- [x] Build immutable V2 Book Formats from exact icon, font, block, and title
  asset versions with flat, easy-to-hard, or custom progression.
- [x] Support trusted dynamic title pages or exact one-page PDFs per trim, and
  validate uploaded static fonts before they enter a format.
- [x] Run complete private multi-trim book/PDF proof before activation, keep
  disabled pins resolvable for old books, and reserve deleted version numbers.
- [ ] Add a user-visible sample preview or draft phase only if later product
  work requires it.
- [x] Keep raw Python, JavaScript, HTML, CSS, SVG paths, and genuinely new
  renderer primitives in reviewed code extensions rather than executing AI
  output.

Exit gate: common constrained extensions are manageable through the interface,
their print proof cannot silently go stale, and custom rendering remains
explicit and testable.

## Working method

- Implement one milestone slice at a time.
- Keep each commit focused and leave the test suite green.
- Do not mix UI work with renderer refactors.
- Update this file after each completed slice so a new session can resume from
  disk without relying on chat history.
- Stop and request a product decision only when it changes stored compatibility,
  user-visible workflow, or data handling.
