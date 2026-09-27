"""Books on older Book Formats get a varied plan instead of an endless correction loop."""
from __future__ import annotations

import json

import pytest

from workbook_studio import format_v2_planner as planner
from workbook_studio.format_v2_fit3 import _Fill3
from workbook_studio.models import Stage, StudioError
from workbook_studio.plan_variety import rescue_outline

import test_format_v2_layout_revision as rev2
import test_format_v2_runtime as base

OUTLINE = {"schema_version": 2, "sections": [{"title": "Short A Words", "pages": 18}]}


def _book(tmp_path):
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

    return project, Service()


def _accept(book, service, project, answer):
    """What service.accept_response does for a Book Format runtime."""
    payload = rescue_outline(book, service, project, Stage.PLAN, answer)
    return book.accept_response(service, project, Stage.PLAN, payload)


def test_an_outline_the_old_planner_accepts_keeps_exactly_its_plan(tmp_path):
    book = rev2.revision_2_runtime()
    project, service = _book(tmp_path)
    answer = json.dumps(OUTLINE)
    assert rescue_outline(book, service, project, Stage.PLAN, answer) is answer
    _accept(book, service, project, answer)
    saved = json.loads((project / "plan.json").read_text(encoding="utf-8"))
    assert saved == book.expand_outline(OUTLINE, base.meta())


def test_an_outline_the_old_planner_would_repeat_gets_the_new_planners_plan(tmp_path, monkeypatch):
    book = rev2.revision_2_runtime()
    project, service = _book(tmp_path)
    good = _Fill3.expand_outline(book, OUTLINE, base.meta())
    # The old planner's plan repeats one page four times (pages 1 to 4).
    repeating = json.loads(json.dumps(good))
    for page in repeating["pages"][1:4]:
        page["slots"] = json.loads(json.dumps(repeating["pages"][0]["slots"]))
    monkeypatch.setattr(book, "expand_outline", lambda outline, meta: repeating)
    with pytest.raises(StudioError, match="repeat the same blocks"):
        book.accept_response(service, project, Stage.PLAN, json.dumps(OUTLINE))
    _accept(book, service, project, json.dumps(OUTLINE))
    saved = json.loads((project / "plan.json").read_text(encoding="utf-8"))
    assert saved == good
    assert planner.repeated_layout_problem(saved["pages"]) is None


def test_a_phase_with_one_activity_says_the_format_must_change(tmp_path):
    book = rev2.revision_2_runtime()
    book.manifest["progression"]["phases"][0]["block_ids"] = ["guided-practice"]
    project, service = _book(tmp_path)
    with pytest.raises(StudioError) as error:
        _accept(book, service, project, json.dumps(OUTLINE))
    assert error.value.code == "format_phase_variety"
    assert "not a problem with the outline" in error.value.message


def test_other_stages_and_full_plans_pass_through_untouched(tmp_path):
    book = rev2.revision_2_runtime()
    project, service = _book(tmp_path)
    plan = json.dumps(rev2.titled_plan())
    assert rescue_outline(book, service, project, Stage.PLAN, plan) is plan
    assert rescue_outline(book, service, project, Stage.INTRO, "{}") == "{}"
    assert rescue_outline(base.runtime(), service, project, Stage.PLAN, plan) is plan
