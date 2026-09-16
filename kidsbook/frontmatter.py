"""Front matter: cover, copyright, table of contents, introduction.

Fixed structure, generated from the plan. The only model-written words on
these four pages are the TOC title (stage 1) and the introduction body
(stage 2). Everything else is a template.
"""
from __future__ import annotations

from . import icons
from .blocks import e
from .copytext import REVIEW_SENTENCE, copyright_paragraphs
from .profiles import AgeProfile


def cover(title: str, author: str, decor: list[str], p: AgeProfile) -> str:
    picks = [icons.resolve(x) for x in (decor or ["star"])][:3] or ["star"]
    row = "".join(icons.use(x) for x in picks)
    return (
        '<div class="cover">'
        f'<div class="cover-icons">{row}</div>'
        '<div class="cover-band">'
        f'<div class="cover-title">{e(title)}</div>'
        '<div class="cover-rule"></div>'
        f'<div class="cover-by">by {e(author)}</div>'
        "</div>"
        f'<div class="cover-icons">{icons.use("sparkles")}</div>'
        "</div>"
    )


def copyright_page(author: str, year: int) -> str:
    paras = "".join(f"<p>{e(t)}</p>" for t in copyright_paragraphs(author, year))
    return (
        f'<div class="legal">{paras}'
        f'<p class="attrib">{e(icons.attribution())}</p>'
        "</div>"
    )


def toc(toc_title: str, sections: list[dict]) -> str:
    rows = "".join(
        f'<div class="toc-row">{icons.use("check", "icon icon--xs")}'
        f'<span class="t-body">{e(s["title"])}</span>'
        f'<span class="dots"></span></div>'
        for s in sections
    )
    return (f'<div class="toc-title">{e(toc_title)}</div>'
            f'<div class="toc-list">{rows}</div>')


def intro(heading: str, paragraphs: list[str]) -> str:
    body = "".join(f"<p>{e(t)}</p>" for t in paragraphs)
    return (
        '<div class="intro">'
        f'<div class="intro-title">{e(heading)}</div>'
        f"{body}"
        f'<p class="review-note">{e(REVIEW_SENTENCE)}</p>'
        "</div>"
    )

def blank() -> str: return ""