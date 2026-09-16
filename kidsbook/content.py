"""Stage 2 — the words. Batches of 8 pages, one call each.

Batching gives the writer enough local context to avoid repeating phrasing on
neighbouring pages without carrying the whole book. A schema failure retries
that one batch; it never invalidates work already done.
"""
from __future__ import annotations

import json

from . import config as C
from . import icons
from .copytext import REVIEW_SENTENCE
from .profiles import get_profile


def _contracts(lim) -> dict[str, str]:
    """Field contract per block, sourced from the block catalog.

    This used to be a dict literal maintained by hand. It covered the
    original seventeen blocks and none of the thirty coding blocks added
    later, and `_contracts_for` silently filtered to "the ones I know about"
    — so a batch made entirely of coding blocks arrived at the writing model
    with an EMPTY contract section. The model was told the block was called
    `pattern-repeat` and had to guess the rest, which is where headings like
    "Continue the Pattern / Follow the star-heart pattern path" over four
    already-ordered arrows came from.

    Sourcing it from `catalog.SPECS` means a block with no contract cannot
    exist: `catalog.selftest()` fails at import.
    """
    from . import catalog
    return {name: catalog.contract(name, lim) for name in catalog.SPECS}


# Default contracts for backward compat
from .schema import BlockLimits as _BL
CONTRACTS = _contracts(_BL())


def _contracts_for(entries: list[dict], trim: str = C.DEFAULT_TRIM) -> str:
    """Only the blocks this batch actually uses — and all of them.

    A missing contract is now an error rather than an empty line, because
    the failure it caused was invisible: a perfectly valid, perfectly
    formatted, completely nonsensical page.
    """
    from .schema import limits_for_trim
    ct = _contracts(limits_for_trim(trim))
    used = [b for e in entries for b in e["blocks"]]
    missing = sorted({b for b in used if b not in ct})
    if missing:
        raise ValueError(
            f"no field contract for {missing} — add them to catalog.SPECS "
            f"before planning a page with them")
    seen, out = set(), []
    for b in used:
        if b not in seen:
            seen.add(b)
            out.append(ct[b])
    return "\n".join(out)


def _entries_block(entries: list[dict]) -> str:
    return "\n".join(
        json.dumps(
            {k: e[k] for k in ("page", "blocks", "skill", "difficulty", "brief")
             if k in e},
            ensure_ascii=False,
        )
        for e in entries
    )


def build_batch_prompt(plan: dict, entries: list[dict], niche: str, title: str,
                       audience: str, trim: str = C.DEFAULT_TRIM) -> str:
    profile = get_profile(plan["age_band"])
    template = (C.PROMPT_DIR / "stage2_content.md").read_text(encoding="utf-8")
    spec = C.get_trim(trim)
    widest = max((len(e["blocks"]) for e in entries), default=spec.blocks_min)
    return template.format(
        trim=trim,
        blocks_per_page=C.blocks_label(trim),
        slot_in=f"{spec.content_h / max(1, widest):.1f}",
        niche=niche,
        title=title,
        audience=audience,
        age_band=plan["age_band"],
        book_type=plan["book_type"],
        words_per_page=profile.words_per_page,
        batch_size=len(entries),
        block_contracts=_contracts_for(entries, trim=trim),
        icon_list=icons.catalogue(),
        entries=_entries_block(entries),
    )


def write_pages(client, plan: dict, niche: str, title: str, audience: str,
                progress=None, trim: str = C.DEFAULT_TRIM) -> list[dict]:
    entries = plan["pages"]
    out: list[dict] = []
    for i in range(0, len(entries), C.CONTENT_BATCH):
        batch = entries[i:i + C.CONTENT_BATCH]
        prompt = build_batch_prompt(plan, batch, niche, title, audience, trim=trim)
        data = client.json_call(C.MODEL_CONTENT, prompt, "batch",
                                max_tokens=8000, trim=trim)
        pages = data["pages"]
        _align(pages, batch)
        out.extend(pages)
        if progress:
            progress(len(out), len(entries))
    return out


def _align(pages: list[dict], batch: list[dict]) -> None:
    """The writer must return the pages it was given, in order, with the
    planned blocks. Anything else is a batch failure, not something to patch
    around silently."""
    if len(pages) != len(batch):
        raise ValueError(f"batch returned {len(pages)} pages, expected {len(batch)}")
    for page, entry in zip(pages, batch):
        if page["page"] != entry["page"]:
            raise ValueError(f"batch page {page['page']} != planned {entry['page']}")
        got = [b["block"] for b in page["blocks"]]
        if got != entry["blocks"]:
            raise ValueError(
                f"page {entry['page']}: blocks {got} != planned {entry['blocks']}"
            )


INTRO_PROMPT = """Write the introduction page of a children's workbook.

- Niche: {niche}
- Title: {title}
- Audience: {audience}

Cover, briefly and warmly: what is inside the book, how it will help, why the
topic matters, and what makes it enjoyable. Talk to the child (and the adult
reading over their shoulder). Two or three short paragraphs, no more.

{review}

Return JSON only:

{{"heading": "Welcome!", "paragraphs": ["...", "..."]}}
"""


def review_note() -> str:
    """What to tell the writer about the closing review paragraph.

    `copytext.REVIEW_SENTENCE = None` means the renderer appends nothing; the
    brief used to interpolate that None and instruct the writer not to repeat
    the sentence "None".
    """
    if REVIEW_SENTENCE:
        return ("Do not write a closing line about reviews — the renderer "
                f"appends this one verbatim:\n\n\"{REVIEW_SENTENCE}\"")
    return "Do not write a closing line asking for reviews or ratings."


def write_intro(client, niche: str, title: str, audience: str) -> dict:
    prompt = INTRO_PROMPT.format(niche=niche, title=title, audience=audience,
                                 review=review_note())
    return client.json_call(C.MODEL_CONTENT, prompt, "intro", max_tokens=1500)
