"""Stage 1 — the plan. One call per book, fixed cost regardless of length."""
from __future__ import annotations

from . import budget
from . import catalog
from . import config as C
from . import icons
from .profiles import EXPANDABLE, get_profile
from .render import FRONT_MATTER_PAGES
from .schema import check_plan

FIRST_CONTENT_PAGE = FRONT_MATTER_PAGES + 1


def build_prompt(niche: str, title: str, author: str, audience: str,
                 age_band: str, n_pages: int,
                 trim: str = C.DEFAULT_TRIM,
                 blocks: list[str] | None = None) -> str:
    """`blocks` is the stage-0 working set. Falling back to the whole band
    whitelist is supported but is the old behaviour: it hands a phonics book
    every coding block in the catalogue and relies on the prose above to stop
    it using them."""
    profile = get_profile(age_band)
    allowed = [b for b in (blocks or profile.blocks) if b in profile.blocks]
    template = (C.PROMPT_DIR / "stage1_plan.md").read_text(encoding="utf-8")
    return template.format(
        niche=niche,
        title=title,
        author=author,
        audience=audience,
        age_band=age_band,
        n_pages=n_pages,
        first_page=FIRST_CONTENT_PAGE,
        last_page=FIRST_CONTENT_PAGE + n_pages - 1,
        blocks_per_page=C.blocks_label(trim),
        trim=trim,
        fill_rule=_fill_rule(trim),
        budget_table=budget.table(C.get_trim(trim), allowed),
        block_list=catalog.planner_lines(allowed),
        icon_list=icons.catalogue(),
    )


_EXPANDABLE_LIST = ", ".join(sorted(EXPANDABLE))


def _fill_rule(trim: str) -> str:
    lo, hi = C.blocks_per_page(trim)
    t = C.get_trim(trim)
    floor, ceiling = budget.limits(t)
    count = (f"exactly {lo} blocks" if lo == hi else
             f"{lo} to {hi} blocks — more when they are light, fewer when one "
             f"of them is heavy. A single block only when that block fills a "
             f"page on its own (a maze, a grid the child walks a character "
             f"across, a spinner); anything else leaves half the sheet blank")
    return (
        f"Every page carries {count}. A page of 3 or more blocks needs at "
        f"least 2 space-filling blocks; a page of 1 or 2 needs at least 1. "
        f"Space-filling blocks: {_EXPANDABLE_LIST}. A page made only of "
        f"`explain`, `example`, `tip-callout` or `mini-review` has nothing "
        f"that can grow and prints with the bottom of the sheet blank — and a "
        f"page with only one of them hands that block the entire remainder of "
        f"the sheet, which prints as one enormous box.\n\n"
        f"Budget every page against the table below: the blocks you pick must "
        f"add up to between {floor:.1f}in and {ceiling:.1f}in. Both edges are "
        f"checked in code and rejected — too much overflows, too little "
        f"prints a half-empty page."
    )


def make_plan(client, niche: str, title: str, author: str, audience: str,
              age_band: str, n_pages: int, trim: str = C.DEFAULT_TRIM,
              blocks: list[str] | None = None) -> dict:
    prompt = build_prompt(niche, title, author, audience, age_band, n_pages,
                          trim=trim, blocks=blocks)
    plan = client.json_call(C.MODEL_PLAN, prompt, "plan",
                            max_tokens=16000, temperature=0.7)
    plan["age_band"] = age_band  # the band is decided by code, not inferred

    problems = _check(plan, n_pages, age_band, trim, blocks)
    if problems:
        repair = (prompt + "\n\n## Your previous plan broke these rules\n\n"
                  + "\n".join(f"- {p}" for p in problems)
                  + "\n\nReturn a corrected plan. JSON only.")
        plan = client.json_call(C.MODEL_PLAN, repair, "plan",
                                max_tokens=16000, temperature=0.4)
        plan["age_band"] = age_band
        problems = _check(plan, n_pages, age_band, trim)
        if problems:
            raise RuntimeError(
                "plan still violates constraints after one repair:\n"
                + "\n".join(f"  - {p}" for p in problems)
            )
    return plan


def _check(plan: dict, n_pages: int, age_band: str,
           trim: str = C.DEFAULT_TRIM,
           blocks: list[str] | None = None) -> list[str]:
    profile = get_profile(age_band)
    allowed = [b for b in (blocks or profile.blocks) if b in profile.blocks]
    return check_plan(
        plan,
        expected_pages=n_pages,
        icon_names=set(icons.names()),
        whitelist=allowed,
        trim=trim,
    )
