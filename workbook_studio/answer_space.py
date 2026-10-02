"""Room to write on full-page activities, worked out by Studio when a batch is saved.

The classic "Read and Answer" block fills a whole page in a Book Format, and
each question's answer space stretches over that page, but only the number of
writing lines the writer asked for is drawn, at the bottom of that space.  One
line under a big empty frame looks unfinished, so Studio gives every question
the most lines the block allows; the lines then share the space evenly.

It runs only when a batch is saved (pasted, written by the AI, or edited), so
books already saved print exactly as before until their pages are changed.
"""
from __future__ import annotations

from typing import Any

# block id -> (field, value Studio writes)
FULL_PAGE_LINES = {"classic-read-passage": ("answer_lines", 3)}


def give_room(data: Any) -> Any:
    """Set the answer lines of every full-page activity in a batch; ``data`` is changed in place."""
    pages = data.get("pages") if isinstance(data, dict) else None
    for page in pages if isinstance(pages, list) else ():
        slots = page.get("slots") if isinstance(page, dict) else None
        for slot in slots if isinstance(slots, list) else ():
            block = slot.get("block") if isinstance(slot, dict) else None
            content = slot.get("content") if isinstance(slot, dict) else None
            rule = FULL_PAGE_LINES.get(block.get("id")) if isinstance(block, dict) else None
            if rule and isinstance(content, dict):
                content[rule[0]] = rule[1]
    return data


def for_format_book(runtime: Any, stage: Any, payload: Any) -> Any:
    """``payload`` with room to write, for a content batch of a Book Format book."""
    from .format_v2_runtime import FormatV2Runtime
    from .models import Stage, StudioError
    from .stages import _parse_response

    if not isinstance(runtime, FormatV2Runtime) or str(getattr(stage, "value", stage)) != "content":
        return payload
    try:
        data = _parse_response(payload, Stage.CONTENT)
    except StudioError:
        return payload                  # the book's own checks explain unreadable answers
    return give_room(data) if isinstance(data, dict) else payload
