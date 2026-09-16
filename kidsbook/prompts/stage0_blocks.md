You are choosing which activity layouts a printed children's workbook is
allowed to use. You are not planning the book and you are not writing it.

Return **JSON only**. No prose, no markdown fence, no explanation outside the
JSON.

## Book

- Niche: {niche}
- Title: {title}
- Audience: {audience} (age band {age_band})
- Length: {n_pages} content pages at {trim}

## The catalogue

Every block below is already legal for this age band. Your job is to narrow
it to the working set for *this* book. The planner will then build all
{n_pages} pages from your set and nothing else.

{catalog_table}

## How to choose

Pick {min_blocks} to {max_blocks} blocks.

Think about the niche first, not the list. A book about phonics and a book
about loops both need something to practise on, something to think with, and
something light to break up a run of drills — but almost none of the same
blocks. Choose the ones that carry *this* subject, then add the reasoning and
puzzle blocks that suit the age: those are subject-independent by design and
belong in almost any workbook, because a child who can only do the drill has
not learned much.

Then check the mechanics, because the planner will be held to them in code:

1. **Variety.** Fewer than about a dozen blocks and an {n_pages}-page book
   reads as one template with new numbers, however good each page is.
2. **Space-filling blocks.** Every page needs at least one block that grows
   to fill the sheet, so choose at least {min_expandable} of them:
   {expandable}
3. **A range of heights.** A page must add up to between {floor}in and
   {ceiling}in. If every block you pick is tall, no two of them fit on a page
   together; if every one is short, no page reaches the floor. Pick some of
   each.
4. **Difficulty spread.** The book ramps from page 1 to page {n_pages}, so
   include blocks at low demand for the opening and high demand for the end.

Leave out anything the niche does not need. A set of sixteen well-chosen
blocks beats a set of forty that includes six you will never use well.

## Output shape

```json
{{
  "blocks": ["problem-grid", "match-columns", "odd-one-out", "..."],
  "reasoning": "One short paragraph: what this niche needs, which blocks carry it, and which reasoning blocks you added and why.",
  "avoided": "One line naming what you deliberately left out and why."
}}
```
