"""Stage 5: Studio's page planner, mixed-size pages and variety rules."""
from __future__ import annotations

import copy
import json
from collections import Counter

import pytest

from workbook_studio import format_v2_planner as planner
from workbook_studio.models import Stage, StudioError

import test_format_v2_layout_revision as rev2
import test_format_v2_runtime as base


def blocks():
    return [planner.PlannerBlock("quick", 1, 3, grows=True),
            planner.PlannerBlock("quiz", 1, 3),
            planner.PlannerBlock("guided", 1, 5, grows=True),
            planner.PlannerBlock("passage", 1, 5),
            planner.PlannerBlock("project", 1, 15, grows=True)]


def outline(*sections):
    return {"schema_version": 2,
            "sections": [{"title": title, "pages": pages} for title, pages in sections]}


def expand(sections=(("Short A Words", 6), ("Short E Words", 6), ("Short I Words", 6)),
           seed="book", phase_blocks=None, max_slots=5):
    count = sum(pages for _, pages in sections)
    return planner.expand_outline(
        outline(*sections), schedule=["practice"] * count,
        phase_blocks=phase_blocks or {"practice": blocks()}, max_slots=max_slots, seed=seed)


def test_every_recipe_fills_exactly_fifteen_units_with_legal_slot_heights():
    for _, slots in planner.RECIPES:
        assert sum(units for _, units in slots) == 15
        assert all(units in planner.SLOT_UNITS[size] for size, units in slots)


def test_outline_expands_to_a_varied_deterministic_plan():
    plan = expand()
    assert plan == expand()                               # same outline, same plan
    assert expand(seed="other") != plan                   # another project varies
    pages = plan["pages"]
    assert [entry["title"] for entry in pages[:7]] == ["Short A Words"] * 6 + ["Short E Words"]
    layouts = [tuple(slot["units"] for slot in entry["slots"]) for entry in pages]
    assert len(set(tuple(sorted(item)) for item in layouts)) >= 3      # mixed recipes
    assert all(a != b for a, b in zip(layouts, layouts[1:]))           # no layout twice in a row
    full = [index for index, entry in enumerate(pages) if entry["slots"][0]["units"] == 15]
    assert all(b - a >= 4 for a, b in zip(full, full[1:]))             # full pages spread out
    usage = Counter(slot["block"]["id"] for entry in pages for slot in entry["slots"])
    assert set(usage) == {"quick", "quiz", "guided", "passage", "project"}
    assert planner.repeated_layout_problem(pages) is None


def test_taller_slots_go_to_blocks_that_can_use_them():
    for entry in expand()["pages"]:
        for slot in entry["slots"]:
            size = {"quick": 3, "quiz": 3, "guided": 5, "passage": 5, "project": 15}[
                slot["block"]["id"]]
            if slot["units"] > size:
                assert slot["block"]["id"] in {"quick", "guided"}


def test_max_slots_and_missing_sizes_limit_the_recipes():
    plan = expand(max_slots=3)
    assert all(len(entry["slots"]) <= 3 for entry in plan["pages"])
    only_thirds = {"practice": [planner.PlannerBlock("guided", 1, 5)]}
    plan = expand(phase_blocks=only_thirds)
    assert {len(entry["slots"]) for entry in plan["pages"]} == {3}
    with pytest.raises(planner.OutlineError, match="no block sizes"):
        expand(phase_blocks={"practice": [planner.PlannerBlock("quick", 1, 3)]}, max_slots=3)


@pytest.mark.parametrize("bad, message", [
    ({"schema_version": 2, "sections": []}, "between 1 and 18 sections"),
    (outline(("Short A Words", 10), ("Short E Words", 5)), "add up to 15"),
    (outline(("Short A Words", 0), ("Short E Words", 18)), "whole number of pages"),
    ({"sections": [{"title": "A", "pages": 18}]}, "schema_version 2"),
])
def test_bad_outlines_are_explained(bad, message):
    with pytest.raises(planner.OutlineError, match=message):
        planner.expand_outline(bad, schedule=["practice"] * 18,
                               phase_blocks={"practice": blocks()}, max_slots=5, seed="x")


def test_full_plans_may_not_repeat_one_layout_more_than_three_pages_running():
    plan = rev2.titled_plan()          # the fixture repeats a layout every third page
    pages = copy.deepcopy(plan["pages"])
    for entry in pages[:4]:
        entry["slots"] = copy.deepcopy(pages[0]["slots"])
    assert "Pages 1 to 4 repeat the same blocks" in planner.repeated_layout_problem(pages)
    book = rev2.revision_2_runtime()
    with pytest.raises(StudioError, match="repeat the same blocks"):
        book._validate_plan({"schema_version": 2, "pages": pages}, base.meta())


def test_revision_2_accepts_stretched_slots_but_revision_1_does_not():
    plan = rev2.titled_plan()
    mixed = [{"slot": 1, "units": 7, "block": base.ref("guided-practice")},
             {"slot": 2, "units": 4, "block": base.ref("quick-practice")},
             {"slot": 3, "units": 4, "block": base.ref("quick-practice")}]
    plan["pages"][0]["slots"] = mixed
    assert rev2.revision_2_runtime()._validate_plan(plan, base.meta()) is plan
    old = base.complete_plan()
    old["pages"][0]["slots"] = mixed
    with pytest.raises(StudioError, match="unavailable block or version"):
        base.runtime()._validate_plan(old, base.meta())
    plan["pages"][0]["slots"][0]["units"] = 8
    plan["pages"][0]["slots"][1]["units"] = 3
    with pytest.raises(StudioError, match="unavailable block or version"):
        rev2.revision_2_runtime()._validate_plan(plan, base.meta())


def test_plan_stage_asks_for_an_outline_and_saves_studios_full_plan(tmp_path):
    book = rev2.revision_2_runtime()
    project = tmp_path / "words"
    project.mkdir()
    (project / "meta.json").write_text(json.dumps(base.meta()), encoding="utf-8")

    class Service:
        @staticmethod
        def resolve_project(_project):
            return project

        @staticmethod
        def snapshot(path):
            return path

        @staticmethod
        def _event(*_args, **_kwargs):
            return None

    prompt = book.get_prompt(Service(), project, Stage.PLAN)
    assert '"sections"' in prompt and "Studio then lays out every page itself" in prompt
    assert "Quick Practice" in prompt
    answer = outline(("Short A Words", 6), ("Short E Words", 6), ("Short I Words", 6))
    book.accept_response(Service(), project, Stage.PLAN, json.dumps(answer))
    saved = json.loads((project / "plan.json").read_text(encoding="utf-8"))
    assert len(saved["pages"]) == 18 and saved["pages"][0]["title"] == "Short A Words"
    assert book._validate_plan(saved, base.meta()) == saved
    # Studio built the plan, so the content prompt is ready at once.
    assert "Page levels" in book.get_prompt(Service(), project, Stage.CONTENT, batch_number=1)

    generic = outline(("Activity 1", 18))
    (project / "plan.json").unlink()
    with pytest.raises(StudioError, match="real section title"):
        book.accept_response(Service(), project, Stage.PLAN, json.dumps(generic))
