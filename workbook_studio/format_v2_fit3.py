"""Book Formats with ``page_model.block_fit: "fill-3"``.

Everything "fill-2" does (``format_v2_fit2``), and Studio's page plan comes
from ``format_v2_planner2``: a page is never repeated more than three times in
a row, and a progression phase with too few activities is reported as a Book
Format problem instead of a request for the writing AI to change its outline.

This lives in its own file on purpose: a book is pinned to the source file of
its runtime class, so books made with "fill-2" formats keep their plans.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from . import format_v2_planner2 as planner2
from .block_packages import layout_grows
from .format_v2_fit2 import Fill2BookTitleFormatV2Runtime, Fill2FormatV2Runtime
from .models import Stage, StudioError

BLOCK_FIT = "fill-3"


class _Fill3:
    """Mixin: the page planner that never repeats a page four times in a row."""

    block_fit = BLOCK_FIT

    def fingerprint(self) -> str:
        # The planner decides every page of the saved plan, so it is pinned too.
        digest = hashlib.sha256(super().fingerprint().encode("ascii"))
        digest.update(Path(planner2.__file__).read_bytes())
        return digest.hexdigest()

    def expand_outline(self, outline: dict, meta: dict) -> dict:
        phases = self.manifest["progression"]["phases"]
        phase_blocks = {
            phase["id"]: [planner2.PlannerBlock(
                block_id, self.packages[block_id].version, self.packages[block_id].units,
                layout_grows(self.packages[block_id].manifest()["layout"]))
                for block_id in phase["block_ids"]]
            for phase in phases
        }
        try:
            return planner2.expand_outline(
                outline, schedule=self.phase_schedule(meta["pages"]), phase_blocks=phase_blocks,
                max_slots=self.manifest["page_model"]["max_slots"],
                seed=str(meta.get("studio", {}).get("project_id", meta["title"])),
                phase_labels={phase["id"]: phase.get("label", phase["id"]) for phase in phases},
            )
        except planner2.PhaseVarietyError as exc:
            raise StudioError("format_phase_variety", str(exc), stage=Stage.PLAN) from None
        except planner2.OutlineError as exc:
            raise StudioError("invalid_response", str(exc), stage=Stage.PLAN) from None


class Fill3FormatV2Runtime(_Fill3, Fill2FormatV2Runtime):
    """As Fill2FormatV2Runtime, with the no-repeat page planner."""


class Fill3BookTitleFormatV2Runtime(_Fill3, Fill2BookTitleFormatV2Runtime):
    """As Fill3FormatV2Runtime, for books that upload their own title page."""
