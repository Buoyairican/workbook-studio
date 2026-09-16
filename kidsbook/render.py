"""Stage 3 — deterministic render. Zero tokens.

JSON in, HTML out. This module and the ones it calls own the entire
stylesheet, every SVG symbol, and every tag in the document. No model output
reaches the page except as escaped text or as an integer count.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import date

from . import config as C
from .config import TrimSpec
from . import blocks as B
from . import budget
from . import css, frontmatter, icons
from .density import Density, apply_truncation
from .fill import Fill
from dataclasses import replace as _replace

from .profiles import EXPANDABLE, AgeProfile, get_profile

FRONT_MATTER_PAGES = 4  # cover, copyright, toc, intro

BLANK_AFTER_FRONT = 1
BLANK_AT_END = 1
@dataclass
class Book:
    title: str
    author: str
    niche: str
    plan: dict
    pages: list[dict]                      # stage-2 content, one per content page
    intro: dict
    year: int = field(default_factory=lambda: date.today().year)
    trim: TrimSpec = field(default_factory=lambda: C.get_trim(C.DEFAULT_TRIM))
    density: dict[int, Density] = field(default_factory=dict)  # keyed by page number
    fill: dict[int, Fill] = field(default_factory=dict)        # keyed by page number
    shrink: dict[int, int] = field(default_factory=dict)       # front matter, by index

    @property
    def profile(self) -> AgeProfile:
        """Trim-scaled, always.

        This used to hand block renderers the raw 6x9 profile while css.py
        scaled its own copy, so `trace_chars` (how many times a phrase repeats
        across a writing line) stayed at its 6x9 value on a 45% longer line.
        `scaled_for` is idempotent, so css.py scaling it again is a no-op.
        """
        return get_profile(self.plan["age_band"]).scaled_for(self.trim)

    def density_for(self, page_no: int) -> Density:
        return self.density.get(page_no, Density())

    def fill_for(self, page_no: int) -> Fill:
        return self.fill.get(page_no, Fill())

    # ------------------------------------------------------------------ html
    def page_shell(self, index: int, inner: str, *, page_no: int | None = None,
                   blank: bool = False, n_blocks: int | None = None) -> str:
        """`index` is 1-based physical sheet order; it decides the gutter side.

        No page number is ever emitted — this only picks which margin is the
        inside one.

        `n_blocks` is emitted as data-blocks so CSS can tell a solo page from
        a shared one. A block that draws a square graphic (mazes, walkable
        grids) has to cap its height on a shared page or it pushes its
        partner off the sheet, but that same cap leaves a solo page ~3in
        empty — the cap has to know which page it is on.
        """
        side = "recto" if index % 2 else "verso"
        if blank:
            return f'<div class="page page--{side}" data-blank="1">' \
                   f'<div class="page-inner"></div></div>'
        d = self.density_for(page_no) if page_no else Density()
        f = self.fill_for(page_no) if page_no else Fill()
        attrs = (f' data-spacing="{d.spacing}" data-icon-step="{d.icon_step}"'
                 f' data-fill="{f.rung}"')
        if n_blocks is not None:
            attrs += f' data-blocks="{n_blocks}"'
        if page_no is None:
            attrs += f' data-shrink="{self.shrink.get(index, 0)}"'
        key = f' data-page="{page_no}"' if page_no else f' data-front="{index}"'
        return (f'<div class="page page--{side}"{attrs}{key}>'
                f'<div class="page-inner">{inner}</div></div>')

    def slot_heights(self, names: list[str]) -> list[float]:
        """Estimated printed height, in inches, of each block on one page.

        A renderer that has to size something to fill space — the counting
        tray is the only one today — needs to know how much space it will
        actually get. That is not `content_h / blocks_per_page`: on a page of
        four blocks the fixed ones take their natural height and the growable
        ones share what is left. Estimated from the same measured table the
        plan budget uses, so both halves of the pipeline agree about what a
        block costs.
        """
        p = self.profile
        gaps = p.block_gap_in * max(0, len(names) - 1)
        mins = [budget.block_min_in(n, self.trim) for n in names]
        slack = max(0.0, self.trim.content_h - sum(mins) - gaps)
        growable = [i for i, n in enumerate(names) if n in EXPANDABLE]
        share = slack / len(growable) if growable else 0.0
        return [m + (share if i in growable else 0.0)
                for i, m in enumerate(mins)]

    def render_content_page(self, entry: dict, content: dict) -> str:
        d = self.density_for(entry["page"])
        page = copy.deepcopy(content)
        if d.truncate:
            page = apply_truncation(page)
        names = [b.get("block") for b in page["blocks"]]
        slots = self.slot_heights(names)
        html = "".join(
            B.render_block(b, _replace(self.profile, slot_h_in=round(h, 3)), d)
            for b, h in zip(page["blocks"], slots)
        )
        index = entry["page"]  + BLANK_AFTER_FRONT  # content page numbers already follow front matter
        return self.page_shell(index, html, page_no=entry["page"],
                               n_blocks=len(names))

    def used_icons(self) -> set[str]:
        used: set[str] = {"check", "sparkles", "star", "award", "lightbulb",
                          "pencil", "book-open", "circle"}
        for pg in self.pages:
            used |= B.icons_used(pg)
        for name in self.cover_icons():
            used.add(icons.resolve(name))
        return used

    def cover_icons(self) -> list[str]:
        counts: dict[str, int] = {}
        for entry in self.plan["pages"]:
            for name in entry.get("icons", []):
                counts[name] = counts.get(name, 0) + 1
        ranked = [n for n, _ in sorted(counts.items(), key=lambda kv: -kv[1])]
        return (ranked or ["star", "book-open", "sparkles"])[:3]

    def to_html(self) -> str:
        p = self.profile
        by_number = {c["page"]: c for c in self.pages}

        front = [
            frontmatter.cover(self.title, self.author, self.cover_icons(), p),
            frontmatter.copyright_page(self.author, self.year),
            frontmatter.toc(self.plan["toc_title"], self.plan["sections"]),
            frontmatter.intro(self.intro["heading"], self.intro["paragraphs"]),
        ]
        pages_html = [self.page_shell(i, html) for i, html in enumerate(front, 1)]

        for i in range(BLANK_AFTER_FRONT):
            pages_html.append(self.page_shell(FRONT_MATTER_PAGES + 1 + i,
                                              frontmatter.blank(), blank=True))
            
        for entry in self.plan["pages"]:
            content = by_number.get(entry["page"])
            if content is None:
                raise ValueError(f"no stage-2 content for page {entry['page']}")
            pages_html.append(self.render_content_page(entry, content))


        for i in range(BLANK_AT_END):
            pages_html.append(self.page_shell(len(pages_html) + 1,
                                              frontmatter.blank(), blank=True))
        return (
            "<!DOCTYPE html>\n"
            '<html lang="en"><head><meta charset="utf-8">'
            f"<title>{B.e(self.title)}</title>"
            f"<style>{css.stylesheet(p, self.trim)}</style></head><body>"
            f"{icons.sprite(self.used_icons())}"
            f"{''.join(pages_html)}"
            "</body></html>"
        )

    @property
    def total_pages(self) -> int:
        return (FRONT_MATTER_PAGES + BLANK_AFTER_FRONT
                + len(self.plan["pages"]) + BLANK_AT_END)
