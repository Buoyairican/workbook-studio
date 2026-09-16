"""Stage 0 — choosing which blocks this book is allowed to use.

Before this stage the block list was a constant: every 7-9 book was offered
all fifty blocks in the catalogue, so a phonics workbook could be planned
with `nested-loop` and a coding workbook with `trace`. The planner was told
to use good judgement about it in prose, which is not a constraint.

Stage 0 makes the choice explicit and cheap: one call, before the plan, that
picks a working set of blocks for *this* niche out of the catalogue and says
why. The plan is then built from that set only. It costs one small call per
book and it is the difference between "the pipeline supports 62 blocks" and
"this book uses the 16 that suit it".

Everything the model chooses is checked here afterwards:

    in the band whitelist   a 4-6 book cannot be handed `logic-grid`
    big enough              a set that is too small repeats itself for 80 pages
    enough space-fillers    every page needs one, so the set needs several
    actually pageable       at least N legal two-block pages must exist under
                            the height budget, or stage 1 cannot satisfy its
                            own constraints and fails after the expensive call

The deterministic fallback (`auto`) does the same job by keyword when there
is no model in the loop — the offline `mock` path uses it, and so does any
book whose author would rather not spend the call.
"""
from __future__ import annotations

import itertools
import json
import re

from . import budget, catalog
from . import config as C
from .profiles import EXPANDABLE, get_profile

MIN_BLOCKS = 10
MAX_BLOCKS = 24
MIN_EXPANDABLE = 4
MIN_PAGE_SHAPES = 12


SELECTION_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["blocks", "reasoning"],
    "additionalProperties": False,
    "properties": {
        "blocks": {
            "type": "array",
            "minItems": MIN_BLOCKS,
            "maxItems": MAX_BLOCKS,
            "uniqueItems": True,
            "items": {"type": "string"},
        },
        "reasoning": {"type": "string", "minLength": 20, "maxLength": 1200},
        "avoided": {"type": "string", "maxLength": 600},
    },
}


# ------------------------------------------------------------------ prompt
def build_prompt(niche: str, title: str, audience: str, age_band: str,
                 n_pages: int, trim: str = C.DEFAULT_TRIM) -> str:
    profile = get_profile(age_band)
    template = (C.PROMPT_DIR / "stage0_blocks.md").read_text(encoding="utf-8")
    spec = C.get_trim(trim)
    floor, ceiling = budget.limits(spec)
    return template.format(
        niche=niche, title=title, audience=audience, age_band=age_band,
        n_pages=n_pages, trim=trim,
        min_blocks=MIN_BLOCKS, max_blocks=MAX_BLOCKS,
        min_expandable=MIN_EXPANDABLE,
        floor=f"{floor:.1f}", ceiling=f"{ceiling:.1f}",
        expandable=", ".join(f"`{b}`" for b in sorted(EXPANDABLE)
                             if b in profile.blocks),
        catalog_table=catalog.selection_table(profile.blocks, spec),
    )


# -------------------------------------------------------------- validation
def page_shapes(selected: list[str], trim: C.TrimSpec) -> list[tuple[str, ...]]:
    """Every block combination that would pass the page budget.

    Stage 1 has to produce eighty pages that each clear the height floor,
    stay under the ceiling, carry a space-filling block and do not repeat
    the previous page's pair. If the chosen set cannot even form a dozen
    legal shapes, the planner will fail after the expensive call — so it is
    checked here, before it.
    """
    lo, hi = trim.blocks_min, trim.blocks_max
    shapes: list[tuple[str, ...]] = []
    for size in range(lo, hi + 1):
        for combo in itertools.combinations(sorted(selected), size):
            if budget.check(list(combo), trim) is not None:
                continue
            need = 2 if size >= 3 else 1
            if sum(1 for b in combo if b in EXPANDABLE) < need:
                continue
            shapes.append(combo)
    return shapes


def check(selected: list[str], age_band: str,
          trim: str = C.DEFAULT_TRIM) -> list[str]:
    """Problems with a chosen set. Empty list means stage 1 can use it."""
    profile = get_profile(age_band)
    allowed = set(profile.blocks)
    spec = C.get_trim(trim)
    problems: list[str] = []

    unknown = [b for b in selected if b not in catalog.SPECS]
    if unknown:
        problems.append(f"not blocks in this pipeline: {unknown}")
    off_band = [b for b in selected if b in catalog.SPECS and b not in allowed]
    if off_band:
        problems.append(
            f"not available for the {age_band} band: {off_band} — the band "
            f"whitelist is decided in code and cannot be widened from here")
    if len(set(selected)) < MIN_BLOCKS:
        problems.append(
            f"only {len(set(selected))} blocks chosen; a book needs at least "
            f"{MIN_BLOCKS} or it prints as one template repeated")

    usable = [b for b in selected if b in allowed]
    grows = [b for b in usable if b in EXPANDABLE]
    if len(grows) < MIN_EXPANDABLE:
        problems.append(
            f"only {len(grows)} space-filling block(s) chosen "
            f"({', '.join(grows) or 'none'}); every page needs at least one, "
            f"so a set with fewer than {MIN_EXPANDABLE} forces the same few "
            f"blocks onto every page")

    if not problems:
        shapes = page_shapes(usable, spec)
        if len(shapes) < MIN_PAGE_SHAPES:
            problems.append(
                f"these blocks can only form {len(shapes)} legal page "
                f"combination(s) at {trim} (need {MIN_PAGE_SHAPES}) — they are "
                f"too similar in height. Add some light blocks to pair with "
                f"the heavy ones")
    return problems


# ------------------------------------------------------------- the choice
def choose(client, niche: str, title: str, audience: str, age_band: str,
           n_pages: int, trim: str = C.DEFAULT_TRIM) -> dict:
    """One model call, validated, with one repair attempt, then a fallback."""
    prompt = build_prompt(niche, title, audience, age_band, n_pages, trim)
    data = client.json_call(C.MODEL_PLAN, prompt, "selection",
                            max_tokens=2000, temperature=0.6)
    problems = check(data.get("blocks", []), age_band, trim)
    if problems:
        repair = (prompt + "\n\n## Your previous choice broke these rules\n\n"
                  + "\n".join(f"- {p}" for p in problems)
                  + "\n\nReturn a corrected selection. JSON only.")
        data = client.json_call(C.MODEL_PLAN, repair, "selection",
                                max_tokens=2000, temperature=0.4)
        problems = check(data.get("blocks", []), age_band, trim)
    if problems:
        # A bad selection is not worth failing a book over: the deterministic
        # chooser is always legal, just less tailored.
        data = {"blocks": auto(niche, age_band, trim),
                "reasoning": "fell back to keyword selection: "
                             + "; ".join(problems)}
    return data


# ------------------------------------------------------ offline fallback
_DOMAIN_HINTS: dict[str, tuple[str, ...]] = {
    "coding": ("cod", "program", "robot", "algorithm", "scratch", "python",
               "computational", "stem", "logic gate"),
    "math": ("math", "number", "count", "add", "subtract", "multipl",
             "divi", "fraction", "times table", "arithmetic", "money",
             "telling time", "shape", "geometry"),
    "literacy": ("read", "phonic", "spell", "vocab", "word", "grammar",
                 "letter", "alphabet", "writ", "sight", "story", "handwrit"),
    "science": ("scien", "nature", "animal", "space", "planet", "body",
                "weather", "plant", "experiment"),
    "logic": ("logic", "puzzle", "brain", "reason", "iq", "riddle",
              "critical think", "problem solv"),
    "life-skills": ("habit", "chore", "routine", "social", "emotion",
                    "mindful", "money sense", "safety"),
    "motor": ("trace", "handwrit", "fine motor", "pencil", "colour", "color"),
}


def domains_for(niche: str) -> list[str]:
    text = niche.lower()
    hit = [d for d, keys in _DOMAIN_HINTS.items()
           if any(k in text for k in keys)]
    return hit or ["any"]


def auto(niche: str, age_band: str, trim: str = C.DEFAULT_TRIM) -> list[str]:
    """Deterministic selection: score by domain fit, then fix the shortfalls.

    Not as good as the model at reading a niche, but it never produces a set
    stage 1 cannot plan with, and it costs nothing. `mock` uses it, so the
    offline path exercises the same narrowing the real path does.
    """
    profile = get_profile(age_band)
    spec = C.get_trim(trim)
    wanted = set(domains_for(niche))

    def score(name: str) -> tuple[int, int]:
        s = catalog.SPECS[name]
        fit = len(wanted & set(s.domains)) * 2
        if "any" in s.domains:
            fit += 1
        if "reasoning" == s.family or "puzzle" == s.family:
            fit += 1          # every book benefits from thinking pages
        return (-fit, s.demand)

    ranked = sorted(profile.blocks, key=score)
    chosen = ranked[:18]

    # Guarantee the structural properties rather than hoping the ranking has
    # them: enough growers, and enough legal page shapes.
    growers = [b for b in profile.blocks if b in EXPANDABLE]
    for g in growers:
        if sum(1 for b in chosen if b in EXPANDABLE) >= MIN_EXPANDABLE:
            break
        if g not in chosen:
            chosen.append(g)
    light = sorted(profile.blocks, key=lambda b: budget.block_min_in(b, spec))
    while len(page_shapes(chosen, spec)) < MIN_PAGE_SHAPES and light:
        nxt = light.pop(0)
        if nxt not in chosen:
            chosen.append(nxt)
        if len(chosen) >= MAX_BLOCKS:
            break
    return chosen[:MAX_BLOCKS]


# ------------------------------------------------------------------- misc
def summary(selection: dict, age_band: str, trim: str) -> str:
    """One line per chosen block, for the log and for `plan.html`."""
    blocks = selection.get("blocks", [])
    spec = C.get_trim(trim)
    shapes = page_shapes([b for b in blocks
                          if b in get_profile(age_band).blocks], spec)
    fams: dict[str, int] = {}
    for b in blocks:
        if b in catalog.SPECS:
            fams[catalog.SPECS[b].family] = fams.get(catalog.SPECS[b].family, 0) + 1
    fam = ", ".join(f"{k} x{v}" for k, v in sorted(fams.items()))
    return (f"{len(blocks)} blocks ({fam}); {len(shapes)} legal page "
            f"combinations at {trim}")
