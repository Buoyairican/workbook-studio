"""Automatic mode saves only through the manual answer acceptance boundary."""
from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

from kidsbook import mock
from kidsbook.workspace import Workspace
from workbook_studio import BookSpec, Stage, StudioError, WorkbookService
from workbook_studio.generation import ProviderReply, run_generation


def setup_api_project(tmp_path):
    service = WorkbookService(tmp_path / "books")
    created = service.create_project(BookSpec(
        niche="number sense", title="API Test", author="A. Author",
        audience="ages 7-9", pages=16, year=2026,
        generation_mode="api",
    ))
    blocks = Workspace(created.path).selection()
    plan = mock.make_plan("number sense", "7-9", 16, seed=37, blocks=blocks)
    pages = mock.write_pages(plan, "number sense", seed=41)
    answers = [
        {"blocks": blocks, "reasoning": "A varied set for number sense."},
        plan,
        mock.write_intro("number sense", "API Test"),
        {"pages": pages[:8]},
        {"pages": pages[8:]},
    ]
    return service, created, answers


class FakeProvider:
    def __init__(self, answers):
        self.answers = iter(answers)
        self.calls = []

    def generate(self, prompt, *, model, max_tokens, temperature):
        self.calls.append((prompt, model, max_tokens, temperature))
        return ProviderReply(json.dumps(next(self.answers)), 100, 200)


def test_api_stages_resume_without_rewriting_accepted_answers(tmp_path, monkeypatch):
    service, created, answers = setup_api_project(tmp_path)
    provider = FakeProvider(answers)
    stop = threading.Event()

    def stop_after_batch(step, message, completed, total, in_tokens, out_tokens):
        if step == "content" and message == "Saved content batch 1 of 2.":
            stop.set()

    with pytest.raises(StudioError) as caught:
        run_generation(
            service, created.project_id, "all", provider,
            cancel=stop, progress=stop_after_batch,
        )
    assert caught.value.code == "generation_cancelled"
    assert len(provider.calls) == 4
    assert service.snapshot(created.project_id).completed_batches == (1,)
    saved = (created.path / "content" / "batch-01.json").read_bytes()

    monkeypatch.setattr(service, "validate_build", lambda project: None)
    monkeypatch.setattr(service, "build_pdf", lambda project, progress=None: SimpleNamespace())
    run_generation(service, created.project_id, "all", provider)
    assert len(provider.calls) == 5
    assert service.snapshot(created.project_id).completed_batches == (1, 2)
    assert (created.path / "content" / "batch-01.json").read_bytes() == saved


def test_api_invalid_answer_retries_then_accepts(tmp_path):
    service, created, answers = setup_api_project(tmp_path)
    provider = FakeProvider([{"wrong": True}, answers[1]])
    run_generation(service, created.project_id, "plan", provider)
    assert len(provider.calls) == 2
    assert "failed these checks" in provider.calls[1][0]
    assert (created.path / "plan.json").is_file()


def test_api_invalid_answer_exhaustion_leaves_no_artifact(tmp_path):
    service, created, _ = setup_api_project(tmp_path)
    provider = FakeProvider([{"wrong": True}] * 3)
    with pytest.raises(StudioError) as caught:
        run_generation(service, created.project_id, "plan", provider)
    assert caught.value.code == "api_answer_invalid"
    assert not (created.path / "plan.json").exists()


def test_api_generation_rejects_manual_project(tmp_path):
    service = WorkbookService(tmp_path / "books")
    created = service.create_project(BookSpec(
        niche="number sense", title="Manual", author="A. Author",
        audience="ages 7-9", pages=16, year=2026,
    ))
    with pytest.raises(StudioError) as caught:
        run_generation(service, created.project_id, "plan", FakeProvider([]))
    assert caught.value.code == "api_mode_required"
