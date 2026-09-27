"""Book Formats with block_fit "fill-3": pages never repeat four times in a row."""
from __future__ import annotations

import pytest

from workbook_studio import format_v2_planner as planner1
from workbook_studio import format_v2_planner2 as planner2
from workbook_studio.format_v2_fit3 import Fill3BookTitleFormatV2Runtime, Fill3FormatV2Runtime
from workbook_studio.models import StudioError

import test_block_fit as fit

B = planner2.PlannerBlock
# The 100-page CVC book that failed: seven phases, and a review phase with
# no small activities and full pages limited to one in four.
SIZES = {"draw-frame": 5, "word-search": 15, "read-passage": 15, "code-breaker": 5,
         "fill-the-blank": 5, "missing-letter": 3, "rhyme-match": 5, "choice-question": 3,
         "word-sort": 5, "picture-spell": 3, "picture-word-match": 3, "change-one-sound": 5,
         "picture-vowel-pick": 3}
EARLY = ["draw-frame", "word-search", "fill-the-blank", "picture-spell", "picture-word-match",
         "missing-letter", "rhyme-match"]
PHASES = [
    ("a", 14, EARLY), ("i", 14, ["choice-question", *EARLY]),
    ("o", 14, ["choice-question", "change-one-sound", *EARLY]),
    ("u", 14, ["choice-question", "code-breaker", "change-one-sound", *EARLY]),
    ("e", 14, ["choice-question", "code-breaker", "change-one-sound", *EARLY]),
    ("mixed", 18, ["choice-question", "code-breaker", "change-one-sound", "picture-spell",
                   "picture-word-match", "picture-vowel-pick", "word-sort"]),
    ("review", 12, ["draw-frame", "read-passage", "word-search", "fill-the-blank",
                    "change-one-sound", "rhyme-match"]),
]
OUTLINE = {"schema_version": 2, "sections": [{"title": "Short Vowel Words", "pages": 100}]}


def _plan(module, seed, outline=OUTLINE):
    return module.expand_outline(
        outline, schedule=[phase for phase, pages, _ in PHASES for _ in range(pages)],
        phase_blocks={phase: [B(block, 1, SIZES[block], block != "word-search")
                              for block in blocks] for phase, _, blocks in PHASES},
        max_slots=5, seed=seed)


def test_new_planner_never_repeats_a_page_four_times_where_the_old_one_did():
    seeds = [f"book-{number}" for number in range(10)]
    failed = [planner1.repeated_layout_problem(_plan(planner1, seed)["pages"]) for seed in seeds]
    assert "Pages 89 to 92 repeat the same blocks" in (failed[0] or "")
    for seed in seeds:
        plan = _plan(planner2, seed)
        assert planner1.repeated_layout_problem(plan["pages"]) is None
        assert plan == _plan(planner2, seed)          # still the same plan every time


def test_a_phase_that_can_make_only_one_page_is_a_format_problem():
    with pytest.raises(planner2.PhaseVarietyError) as error:
        planner2.expand_outline(OUTLINE, schedule=["only"] * 100,
                                phase_blocks={"only": [B("word-search", 1, 15)]},
                                max_slots=5, seed="x", phase_labels={"only": "Read and review"})
    assert "not a problem with the outline" in str(error.value)
    assert '"Read and review"' in str(error.value)


def test_compiled_fill_3_formats_use_the_fill_3_runtimes_and_plan_outlines(tmp_path):
    category, style = fit._publish(tmp_path / "own-title", title_page={"mode": "book-pdf"},
                                   block_fit="fill-3")
    assert type(category.runtime) is Fill3BookTitleFormatV2Runtime
    category, style = fit._publish(tmp_path / "dynamic", block_fit="fill-3")
    runtime = category.runtime
    assert type(runtime) is Fill3FormatV2Runtime
    # This format has one block, so every page would be the same: Studio says
    # the format needs more activities instead of asking the AI to try again.
    with pytest.raises(StudioError) as error:
        runtime.expand_outline(
            {"schema_version": 2, "sections": [{"title": "Counting Apples", "pages": 18}]},
            {"pages": 18, "title": "Count With Me", "studio": {"project_id": "p1"}})
    assert error.value.code == "format_phase_variety"
    assert "not a problem with the outline" in error.value.message
    result = fit.proof_format(category, style)
    assert {trim: value["pages"] for trim, value in result["trims"].items()} == {
        "6x9": 24, "8.5x11": 24}


def test_the_fill_3_planner_is_part_of_what_a_book_is_pinned_to(tmp_path, monkeypatch):
    category, _ = fit._publish(tmp_path / "pin", block_fit="fill-3")
    before = category.runtime.fingerprint()
    import workbook_studio.format_v2_fit3 as fit3
    original = fit3.Path.read_bytes
    monkeypatch.setattr(fit3.Path, "read_bytes", lambda self: original(self) + (
        b"#changed" if self.name == "format_v2_planner2.py" else b""))
    assert category.runtime.fingerprint() != before


def test_invalid_outline_still_goes_back_to_the_writing_ai(tmp_path):
    category, _ = fit._publish(tmp_path / "outline", block_fit="fill-3")
    with pytest.raises(StudioError) as error:
        category.runtime.expand_outline(
            {"schema_version": 2, "sections": [{"title": "Counting", "pages": 5}]},
            {"pages": 18, "title": "Count With Me"})
    assert error.value.code == "invalid_response"
