"""Rescue section outlines that an older Book Format's planner cannot vary.

Books made with Book Formats before "fill-3" use the first page planner
(``format_v2_planner``).  When a progression phase has few activities, that
planner can choose a fourth identical page in a row; its own check then
refuses the plan and asks the writing AI to change an outline that never
decides the blocks, so the book can never get past the plan step.

Studio now tries the book's own planner first.  Only when that plan would be
refused for repeated pages does it plan the same outline with
``format_v2_planner2`` and hand the book a complete plan instead.  Any outline
the old planner accepted still gets exactly the same plan, and saved plans are
never touched, so no existing book changes.
"""
from __future__ import annotations

from .models import Stage, StudioError


def rescue_outline(runtime, service, project, stage, payload):
    """Return the payload to accept: a varied full plan, or ``payload`` unchanged."""
    from . import format_v2_planner as planner
    from .format_v2_fit3 import _Fill3
    from .format_v2_runtime import FormatV2Runtime
    from .stages import _parse_response

    if (not isinstance(runtime, FormatV2Runtime) or isinstance(runtime, _Fill3)
            or getattr(runtime, "layout_revision", 1) < 2
            or runtime._stage(stage) != Stage.PLAN):
        return payload
    try:
        data = _parse_response(payload, Stage.PLAN)
        if not planner.is_outline(data):
            return payload
        meta = runtime._meta(service.resolve_project(project))
        plan = runtime.expand_outline(data, meta)
    except (StudioError, KeyError, TypeError, ValueError):
        return payload           # the book's own checks explain the problem
    if not planner.repeated_layout_problem(plan["pages"]):
        return payload
    # The same planning inputs, with the planner that never repeats a page
    # more than three times in a row.
    return _Fill3.expand_outline(runtime, data, meta)
