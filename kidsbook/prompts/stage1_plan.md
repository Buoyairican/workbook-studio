You are planning the interior of a printed workbook for children. You are not
writing the book. You are deciding what each page teaches and which two
layout blocks carry it.

Return **JSON only**. No prose, no markdown fence, no explanation.

## Book

- Niche: {niche}
- Title: {title}
- Author: {author}
- Target audience: {audience} (age band {age_band})
- Content pages to plan: {n_pages}, numbered {first_page} to {last_page}

## Blocks available for this book

These were chosen for this niche and this audience before you were called.
They are the only ones the renderer will accept, and a plan that names any
other block is rejected in code.

{block_list}

A page is {blocks_per_page} blocks (this book prints at {trim}). Use only the
names above — the renderer has no others, and blocks outside this list are
rejected in code.

{fill_rule}

## Page budget

{budget_table}

## Icons available

Choose only from these names.

{icon_list}

## Book type

Infer the type from the niche, then follow its page mix:

| type | mix |
|---|---|
| activity | 100% practice blocks |
| teaching | ~30% explain/example, ~60% practice, ~10% review |
| reference | ~50% explain, ~40% practice, ~10% review |
| early-learning | 100% trace / count-objects / draw-frame |

Whatever the type, a workbook that only drills its own subject teaches less
than one that also makes the child think. Where the list above includes
reasoning or puzzle blocks (`odd-one-out`, `matrix-reasoning`,
`analogy-pairs`, `logic-grid`, `mini-sudoku` and the like), spread them
through the book rather than clustering them: roughly one page in five is a
good rhythm. They are not filler and not rewards — they are the pages that
ask whether the child can apply anything.

In teaching and reference books, place a `mini-review` block roughly every
10 pages.

## Hard constraints — checked in code after you answer

1. Exactly {n_pages} page entries, numbered consecutively from {first_page}.
1b. Each page holds {blocks_per_page} blocks and stays inside the page budget.
    Two blocks is the normal page. Use a single block ONLY for one that fills
    a page on its own — a maze, a grid the child walks a character across, a
    spinner. Every other block leaves half the page blank alone, and the
    budget check rejects it. If you are unsure, use two.
2. Only block names from the list above.
3. Only icon names from the list above.
4. No two adjacent pages use the same set of blocks.
4b. Every page carries at least one space-filling block (see above).
4c. No single pair of blocks may cover more than roughly 30% of the book's
    pages (or 4 pages, whichever is larger). Two block names spell the same
    exercise shape however the words differ, so leaning on one pair for a
    third of the book reads as one template with new numbers, even with the
    adjacent-page rule satisfied. Rotate through combinations across the
    whole book, not just page to page.
5. `difficulty` never decreases as page numbers increase (1-5).
6. `sections[].first_page` values ascend and stay within the page range.

## What to get right

This call carries the reasoning the rest of the pipeline cannot do: skill
sequencing, the difficulty ramp, which activity type genuinely suits each
skill, and how the book builds from its first page to its last. Skills should
progress, not restate. A child working straight through should be able to do
page {last_page} only because they did the pages before it.

Choose a table-of-contents title that suits the niche and audience — for
example "What's Inside", "Your Workbook Map", "Learning Journey". Not
"Table of Contents" unless nothing better fits.

## Output shape

```json
{{
  "book_type": "teaching",
  "age_band": "{age_band}",
  "toc_title": "What's Inside",
  "sections": [
    {{"title": "Getting Started with Tens", "first_page": {first_page}}}
  ],
  "pages": [
    {{
      "page": {first_page},
      "blocks": ["explain", "problem-grid"],
      "skill": "adding two-digit numbers without regrouping",
      "difficulty": 1,
      "icons": ["circle"],
      "brief": "introduce column addition, then 6 practice problems"
    }}
  ]
}}
```

Give between 4 and 12 sections. `brief` is one line telling the writer what
the page must accomplish; it is read by the model that writes the words.
