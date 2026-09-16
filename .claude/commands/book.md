---
description: Generate a complete print-ready children's workbook PDF for KDP
argument-hint: what the book is about, its title, the author, and the age
allowed-tools: Bash(python3 -m kidsbook:*), Read, Write, Edit
---

Make a children's workbook. The user's request: $ARGUMENTS

Follow `CLAUDE.md` in this repository. In short:

1. Work out the niche, title, author and age from the request above. If any of
   those four is missing, ask for the missing ones in a single message and stop
   there. Do not guess a title or an author name. Page count defaults to 80.
2. Run the whole pipeline yourself: `setup` if needed, then `init`, write
   `plan.json`, `plan`, write the intro and every content batch, `content`,
   `build`.
3. Fix your own rejections and rebuild. Do not ask the user to run anything or
   to approve intermediate JSON.
4. Report only at the end: where the PDF is, how many pages, whether preflight
   passed, and anything you had to shorten.
