# Legacy and current-engine baselines

## Why there are two baselines

The six saved books are published/user-owned artifacts. Their inputs, fitted
HTML, plan preview, and PDF are protected by
`tests/fixtures/legacy-manifest.json`. The check reads and hashes those files;
it never rebuilds or writes inside `book/`.

The saved books do not all reproduce exactly with the renderer source currently
in this repository. Treating a fresh rebuild as their expected output would
silently replace history. Instead, `current-engine-baseline.json` captures a
separate fixed-seed synthetic book at both supported trim sizes. It records:

- the exact fitted HTML hash;
- fit/fill reports;
- physical page count;
- compressed grayscale fingerprints for representative PDF pages;
- Python, Chromium, rendering-library, font, icon, and package-lock identity.

PDF bytes are not hashed because browser metadata and PDF object serialization
may change without changing a printed page.

## Saved-book preflight observations

These observations were recorded with the current preflight implementation on
2026-09-16. They describe the already-saved PDFs; they are not permission to
modify them.

| Workspace | Recorded trim | Current preflight observation |
|---|---:|---|
| `1st_and_2nd_Grade_Grammar_Workbook` | legacy default 6x9 | Trim/page count/fonts pass; the current margin scanner flags widespread existing pages. |
| `3rd_and_4th_Grade_Grammar_Workbook` | legacy default 6x9 | Trim/page count/fonts pass; the current margin scanner flags widespread existing pages. |
| `5th_and_6th_Grade_Grammar_Workbook` | 6x9 | The stored PDF does not match the recorded 6x9 trim; page count and font embedding pass. |
| `Coding_Workbook_for_Kids_5-7` | 8.5x11 | Current trim, page-count, font, and margin checks pass. |
| `Estimation_Math_Workbook_for_Grades_3-5` | 8.5x11 | Core checks pass; Arial Bold and Trebuchet MS Bold are also embedded, so the one-interior-font warning remains. |
| `Grammar_Scope_and_Sequence_1-2_Grade` | legacy default 6x9 | Trim/page count/fonts pass; the current margin scanner flags widespread existing pages. |

All six PDFs contain 86 physical pages. A legacy failure is recorded as
historical state, not “fixed” by changing its metadata, HTML, or PDF.

## Commands

Verify saved artifacts:

```powershell
python -B scripts\snapshot_legacy.py check
```

Verify the current deterministic engine:

```powershell
python -B scripts\current_engine_baseline.py check
```

Recapturing either baseline requires explicit `--force` and should happen only
after the corresponding changes have been reviewed.

