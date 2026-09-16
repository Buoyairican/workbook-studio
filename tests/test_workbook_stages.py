"""Manual/API answer acceptance shares one safe, resumable service boundary."""
from __future__ import annotations

import copy
import json

import pytest

from kidsbook import mock
from kidsbook.workspace import Workspace
from workbook_studio import BookSpec, Stage, StageState, StudioError, WorkbookService
from workbook_studio.stages import ManagedStages


@pytest.fixture
def project(tmp_path):
    service = WorkbookService(tmp_path / "books")
    created = service.create_project(BookSpec(
        niche="number sense", title="My Number Book", author="A. Author",
        audience="ages 7-9", pages=16, year=2026,
    ))
    return service, created


def _selection(created):
    return {
        "blocks": Workspace(created.path).selection(),
        "reasoning": "These blocks support a varied number-sense workbook.",
    }


def _plan(created):
    return mock.make_plan(
        "number sense", "7-9", 16, seed=37,
        blocks=Workspace(created.path).selection(),
    )


def test_prompt_and_manual_acceptance_produce_resumable_batches(project):
    service, created = project
    assert "number sense" in service.get_prompt(created.path, Stage.BLOCKS)
    selection = _selection(created)
    saved = service.accept_response(
        created.path, Stage.BLOCKS,
        "Here is the answer:\n```json\n" + json.dumps(selection) + "\n```\nDone."
    )
    assert saved.stages[1].state is StageState.COMPLETE
    assert selection["blocks"][0] in service.get_prompt(created.path, Stage.PLAN)
    assert str(created.path) in (created.path / "01-plan-brief.md").read_text(
        encoding="utf-8"
    )

    plan = _plan(created)
    saved = service.accept_response(created.path, Stage.PLAN, plan)
    assert saved.stages[2].state is StageState.COMPLETE
    assert saved.stages[4].total == 2
    assert "number sense" in service.get_prompt(created.path, Stage.INTRO)
    assert "number sense" in service.get_prompt(
        created.path, Stage.CONTENT, batch_number=1
    )
    assert (created.path / "batches" / "batch-02.md").is_file()

    intro = mock.write_intro("number sense", "My Number Book")
    service.accept_response(created.path, Stage.INTRO, json.dumps(intro))
    pages = mock.write_pages(plan, "number sense", seed=41)
    first = service.accept_response(
        created.path, Stage.CONTENT, {"pages": pages[:8]}, batch_number=1,
    )
    assert first.stages[4].completed == 1
    resumed = WorkbookService(service.projects_root)
    final = resumed.accept_response(
        created.project_id, Stage.CONTENT, {"pages": pages[8:]}, batch_number=2,
    )
    assert final.stages[4].state is StageState.COMPLETE
    assert final.stages[4].completed == 2
    assert final.stages[5].state is StageState.READY
    assert len((created.path / ".studio" / "events.jsonl").read_text(
        encoding="utf-8"
    ).splitlines()) == 6


def test_windows_line_endings_in_pasted_fence(project):
    service, created = project
    pasted = "Sure:\r\n```json\r\n" + json.dumps(_selection(created)) + "\r\n```\r\n"
    saved = service.accept_response(created.path, Stage.BLOCKS, pasted)
    assert saved.stages[1].state is StageState.COMPLETE


def test_invalid_json_and_selection_do_not_create_artifacts(project):
    service, created = project
    with pytest.raises(StudioError) as caught:
        service.accept_response(created.path, Stage.BLOCKS, "not JSON")
    assert caught.value.code == "invalid_json"
    bad = _selection(created)
    bad["blocks"] = ["unknown-block"] * 10
    with pytest.raises(StudioError) as caught:
        service.accept_response(created.path, Stage.BLOCKS, bad)
    assert caught.value.code == "invalid_response"
    assert not (created.path / "blocks.json").exists()


def test_plan_checks_semantics_and_does_not_overwrite(project):
    service, created = project
    plan = _plan(created)
    invalid = copy.deepcopy(plan)
    invalid["pages"][0]["page"] = 99
    with pytest.raises(StudioError) as caught:
        service.accept_response(created.path, Stage.PLAN, invalid)
    assert caught.value.code == "invalid_response"
    assert not (created.path / "plan.json").exists()

    service.accept_response(created.path, Stage.PLAN, plan)
    assert service.snapshot(created.path).stages[1].state is StageState.SKIPPED
    before = (created.path / "plan.json").read_bytes()
    service.accept_response(created.path, Stage.PLAN, json.dumps(plan))
    assert (created.path / "plan.json").read_bytes() == before
    changed = copy.deepcopy(plan)
    changed["pages"][0]["skill"] = "Changed after acceptance"
    with pytest.raises(StudioError) as caught:
        service.accept_response(created.path, Stage.PLAN, changed)
    assert caught.value.code == "already_accepted"
    assert (created.path / "plan.json").read_bytes() == before


def test_batch_alignment_and_prerequisites(project):
    service, created = project
    with pytest.raises(StudioError) as caught:
        service.get_prompt(created.path, Stage.CONTENT, batch_number=1)
    assert caught.value.code == "invalid_plan"
    plan = _plan(created)
    service.accept_response(created.path, Stage.PLAN, plan)
    pages = mock.write_pages(plan, "number sense", seed=41)
    wrong = {"pages": pages[8:]}
    with pytest.raises(StudioError) as caught:
        service.accept_response(created.path, Stage.CONTENT, wrong, batch_number=1)
    assert caught.value.code == "invalid_response"
    assert not (created.path / "content" / "batch-01.json").exists()
    with pytest.raises(StudioError) as caught:
        service.accept_response(
            created.path, Stage.CONTENT, {"pages": pages[:8]}, batch_number=True
        )
    assert caught.value.code == "invalid_batch"


def test_content_lint_rejects_before_save(project, monkeypatch):
    service, created = project
    plan = _plan(created)
    service.accept_response(created.path, Stage.PLAN, plan)
    pages = mock.write_pages(plan, "number sense", seed=41)
    monkeypatch.setattr(
        "workbook_studio.stages.lint_page", lambda page: ["sample semantic error"]
    )
    with pytest.raises(StudioError) as caught:
        service.accept_response(
            created.path, Stage.CONTENT, {"pages": pages[:8]}, batch_number=1,
        )
    assert caught.value.code == "invalid_response"
    assert "sample semantic error" in caught.value.details[0]
    assert not (created.path / "content" / "batch-01.json").exists()


def test_optional_block_choice_closes_after_plan(project):
    service, created = project
    service.accept_response(created.path, Stage.PLAN, _plan(created))
    with pytest.raises(StudioError) as caught:
        service.accept_response(created.path, Stage.BLOCKS, _selection(created))
    assert caught.value.code == "stage_locked"


def test_legacy_project_is_read_only(tmp_path):
    root = tmp_path / "books"
    legacy = root / "Old"
    legacy.mkdir(parents=True)
    (legacy / "meta.json").write_text('{"title":"Old"}', encoding="utf-8")
    service = WorkbookService(root)
    with pytest.raises(StudioError) as caught:
        service.accept_response(legacy, Stage.INTRO, {})
    assert caught.value.code == "read_only_project"
    assert not (legacy / "intro.json").exists()


def test_unknown_managed_version_is_not_mutated(project):
    service, created = project
    meta_path = created.path / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["studio"]["style"]["version"] = 2
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(StudioError) as caught:
        service.accept_response(created.path, Stage.BLOCKS, _selection(created))
    assert caught.value.code == "unsupported_project_version"
    assert not (created.path / "blocks.json").exists()


def test_redirected_artifact_is_not_written(project, tmp_path):
    service, created = project
    outside = tmp_path / "outside-intro.json"
    outside.write_text("keep", encoding="utf-8")
    service.accept_response(created.path, Stage.PLAN, _plan(created))
    try:
        (created.path / "intro.json").symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"symlink creation is unavailable on this system: {exc}")
    with pytest.raises(StudioError) as caught:
        service.accept_response(
            created.path, Stage.INTRO,
            mock.write_intro("number sense", "My Number Book"),
        )
    assert caught.value.code == "invalid_artifact_path"
    assert outside.read_text(encoding="utf-8") == "keep"


def test_saved_answer_survives_progress_log_failure(project, monkeypatch):
    service, created = project

    def cannot_record(*args, **kwargs):
        raise OSError("simulated full disk")

    monkeypatch.setattr(service, "_event", cannot_record)
    with pytest.raises(StudioError) as caught:
        service.accept_response(created.path, Stage.BLOCKS, _selection(created))
    assert caught.value.code == "saved_followup_failed"
    assert service.snapshot(created.path).stages[1].state is StageState.COMPLETE


def test_identical_retry_repairs_missing_briefs(project, monkeypatch):
    service, created = project
    plan = _plan(created)
    original = ManagedStages._write_brief

    def broken_brief(*args, **kwargs):
        raise OSError("simulated interrupted prompt write")

    monkeypatch.setattr("workbook_studio.stages.ManagedStages._write_brief", broken_brief)
    with pytest.raises(StudioError) as caught:
        service.accept_response(created.path, Stage.PLAN, plan)
    assert caught.value.code == "saved_followup_failed"
    assert (created.path / "plan.json").is_file()
    monkeypatch.setattr("workbook_studio.stages.ManagedStages._write_brief", original)
    service.accept_response(created.path, Stage.PLAN, plan)
    assert (created.path / "batches" / "batch-02.md").is_file()
    assert "What this book actually covers" in (
        created.path / "02-intro-brief.md"
    ).read_text(encoding="utf-8")


def test_damaged_selection_blocks_later_stage(project):
    service, created = project
    (created.path / "blocks.json").write_text(
        json.dumps({"blocks": _selection(created)["blocks"]}), encoding="utf-8"
    )
    with pytest.raises(StudioError) as caught:
        service.accept_response(created.path, Stage.PLAN, _plan(created))
    assert caught.value.code == "invalid_selection"
    assert not (created.path / "plan.json").exists()
