"""A test-only category proves the new extension path without changing legacy."""
from __future__ import annotations

from dataclasses import replace
import json

import pytest
from playwright.sync_api import sync_playwright

from kidsbook.blocks import REGISTRY as LEGACY_RENDERERS
from kidsbook.render import Book as LegacyBook
from workbook_studio import BookSpec, Stage, StudioError, WorkbookService
from workbook_studio.definitions import (
    CategoryDefinition, DefinitionRegistry, FieldDefinition, StyleDefinition,
)
from workbook_studio.extension_blocks import BlockDefinition, BlockRegistry
from workbook_studio.generation import ProviderReply, run_generation
from workbook_studio.models import StageState
from workbook_studio.structured_runtime import StructuredBook, StructuredRuntime
from test_workbook_webapp import running_app


class SampleStyle(StructuredBook):
    def extra_css(self):
        return ".page { background: #fff; }"


def _validate_trace(data):
    if data["letter"].upper() != data["letter"]:
        raise ValueError("Use a capital letter for tracing")


def _render_trace(data):
    return f'<div class="trace-row">Trace: {data["letter"]}</div>'


def _trace_budget(data, trim):
    return 0.8


def _trace_answer(data):
    return data["letter"]


def _trace_mock():
    return {"letter": "A"}


def _trace_block():
    return BlockDefinition(
        id="trace-row", order=1,
        schema={"type": "object", "additionalProperties": False,
                "required": ["letter"],
                "properties": {"letter": {"type": "string", "minLength": 1,
                                           "maxLength": 1}}},
        prompt_contract="Provide one capital letter to trace.",
        renderer=_render_trace, budget=_trace_budget,
        semantic_validator=_validate_trace, answer=_trace_answer,
        css=".trace-row { font-size: 22pt; border-bottom: 1px solid #222; padding: 4pt; }",
        mock_factory=_trace_mock,
    )


def _validate_word(data):
    if data["word"].casefold() == data["clue"].casefold():
        raise ValueError("The clue cannot be the answer")


def _render_word(data):
    return f'<p class="word-box">{data["clue"]}</p><p>Write: __________</p>'


def _word_budget(data, trim):
    return 1.2


def _word_answer(data):
    return data["word"]


def _word_mock():
    return {"clue": "A red fruit", "word": "apple"}


def _word_block():
    return BlockDefinition(
        id="word-box", order=2,
        schema={"type": "object", "additionalProperties": False,
                "required": ["clue", "word"],
                "properties": {"clue": {"type": "string", "minLength": 1},
                               "word": {"type": "string", "minLength": 1}}},
        prompt_contract="Provide a clue and its one-word answer.",
        renderer=_render_word, budget=_word_budget,
        semantic_validator=_validate_word, answer=_word_answer,
        css=".word-box { border: 1px solid #222; padding: 8pt; }",
        mock_factory=_word_mock,
    )


def _make_service(root, *, blocks=None):
    blocks = BlockRegistry(blocks or (_trace_block(), _word_block()))
    runtime = StructuredRuntime(blocks)
    category = CategoryDefinition(
        id="test-early-learning", version=1, label="Test early learning",
        engine_id="structured", engine_version=1,
        compatible_styles=(("test-simple-style", 1),), runtime=runtime,
        fields=(FieldDefinition("theme", "Theme", required=True),),
    )
    style = StyleDefinition(
        id="test-simple-style", version=1, label="Test simple style",
        compatible_categories=(category.key,),
        book_factory=SampleStyle,
    )
    return WorkbookService(
        root, registry=DefinitionRegistry(categories=(category,), styles=(style,)),
    )


def _spec(*, mode="manual"):
    return BookSpec(
        niche="letters and words", title="Extension Proof", author="A. Author",
        audience="ages 6-8", pages=18, year=2026, trim="6x9",
        generation_mode=mode,
        category_id="test-early-learning", category_version=1,
        style_id="test-simple-style", style_version=1,
        details={"theme": "garden"},
    )


def _plan():
    return {"pages": [
        {"page": number,
         "block": "trace-row" if number % 2 else "word-box",
         "title": f"Practice page {number}"}
        for number in range(1, 19)
    ]}


def _batch(plan, number):
    entries = plan["pages"][(number - 1) * 8:number * 8]
    return {"pages": [
        {"page": entry["page"], "block": entry["block"],
         "content": ({"letter": "A"} if entry["block"] == "trace-row"
                     else {"clue": "A red fruit", "word": "apple"})}
        for entry in entries
    ]}


def test_new_block_category_full_manual_build_isolated_from_legacy(tmp_path):
    legacy_keys = tuple(LEGACY_RENDERERS)
    service = _make_service(tmp_path / "books")
    created = service.create_project(_spec())
    assert created.generation_mode.value == "manual"
    assert next(s.state for s in created.stages if s.stage == Stage.BLOCKS) == StageState.SKIPPED
    assert service.registry.public_catalog()["categories"][-1]["id"] == "test-early-learning"
    assert service.get_prompt(created.project_id, Stage.PLAN).count("trace-row") >= 1

    plan = _plan()
    service.accept_response(created.project_id, Stage.PLAN, json.dumps(plan))
    service.accept_response(created.project_id, Stage.INTRO, {
        "heading": "Welcome", "paragraphs": ["Practice each page carefully."],
    })
    for number in (1, 2, 3):
        assert "word-box" in service.get_prompt(
            created.project_id, Stage.CONTENT, batch_number=number,
        )
        service.accept_response(
            created.project_id, Stage.CONTENT, _batch(plan, number),
            batch_number=number,
        )
    assert service.snapshot(created.project_id).completed_batches == (1, 2, 3)
    ready = service.validate_build(created.project_id)
    assert (ready.content_pages, ready.physical_pages, ready.batches) == (18, 24, 3)
    built = service.build_pdf(created.project_id)
    assert built.pdf_path.is_file()
    assert service.latest_pdf(created.project_id) == built.pdf_path
    assert "trace-row" in built.html_path.read_text(encoding="utf-8")
    assert ".page { background: #fff; }" in built.html_path.read_text(encoding="utf-8")
    assert "Page 2" in built.answers_path.read_text(encoding="utf-8")
    assert tuple(LEGACY_RENDERERS) == legacy_keys
    assert service.registry.style("legacy-monochrome-comic-neue", 1).book_factory is LegacyBook


def test_new_category_rejects_invalid_content_and_keeps_accepted_json(tmp_path):
    service = _make_service(tmp_path / "books")
    created = service.create_project(_spec())
    plan = _plan()
    service.accept_response(created.project_id, Stage.PLAN, plan)
    bad = _batch(plan, 1)
    bad["pages"][0]["content"] = {"letter": "a"}
    with pytest.raises(StudioError) as invalid:
        service.accept_response(created.project_id, Stage.CONTENT, bad, batch_number=1)
    assert invalid.value.code == "invalid_response"
    assert not (created.path / "content" / "batch-01.json").exists()

    good = _batch(plan, 1)
    service.accept_response(created.project_id, Stage.CONTENT, good, batch_number=1)
    saved = (created.path / "content" / "batch-01.json").read_bytes()
    changed = _batch(plan, 1)
    changed["pages"][0]["content"] = {"letter": "B"}
    with pytest.raises(StudioError) as immutable:
        service.accept_response(created.project_id, Stage.CONTENT, changed, batch_number=1)
    assert immutable.value.code == "already_accepted"
    assert (created.path / "content" / "batch-01.json").read_bytes() == saved


def test_definition_changes_or_absence_make_existing_book_read_only(tmp_path):
    root = tmp_path / "books"
    original = _make_service(root)
    created = original.create_project(_spec())
    changed = _make_service(root, blocks=(
        replace(_trace_block(), prompt_contract="Use a different prompt."),
        _word_block(),
    ))
    with pytest.raises(StudioError) as changed_error:
        changed.get_prompt(created.project_id, Stage.PLAN)
    assert changed_error.value.code == "definition_changed"
    missing = WorkbookService(root)
    with pytest.raises(StudioError) as absent_error:
        missing.get_prompt(created.project_id, Stage.PLAN)
    assert absent_error.value.code == "unsupported_project_version"
    assert not (created.path / "plan.json").exists()


def test_new_category_automatic_mode_resumes_through_same_acceptance_boundary(tmp_path):
    class FakeProvider:
        def __init__(self, responses):
            self.responses = iter(responses)
            self.calls = 0

        def generate(self, prompt, *, model, max_tokens, temperature):
            self.calls += 1
            return ProviderReply(json.dumps(next(self.responses)), 2, 3)

    service = _make_service(tmp_path / "books")
    created = service.create_project(_spec(mode="api"))
    plan = _plan()
    provider = FakeProvider([
        plan,
        {"heading": "Welcome", "paragraphs": ["Practice each page carefully."]},
        *(_batch(plan, number) for number in (1, 2, 3)),
    ])
    events = []
    run_generation(service, created.project_id, "all", provider,
                   progress=lambda *event: events.append(event))
    assert provider.calls == 5
    assert events[-1][0] == "build"
    assert service.latest_pdf(created.project_id).is_file()
    # Rerunning the whole job performs no new model calls or rewrite.
    run_generation(service, created.project_id, "all", provider)
    assert provider.calls == 5


def test_test_only_category_and_custom_field_appear_in_local_form(tmp_path):
    service = _make_service(tmp_path / "books")
    with running_app(service.projects_root, registry=service.registry) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(base)
            page.locator("#new-book").click()
            page.locator("#category-select").select_option("test-early-learning@1")
            assert page.locator("#style-select").input_value() == "test-simple-style@1"
            page.locator('[data-detail-field="theme"]').fill("garden")
            page.locator('input[name="niche"]').fill("letters and words")
            page.locator('input[name="title"]').fill("UI Extension Proof")
            page.locator('input[name="author"]').fill("A. Author")
            page.locator('input[name="audience"]').fill("ages 6-8")
            page.locator('#book-form button[type="submit"]').click()
            page.locator("#stage-plan").wait_for()
            meta = json.loads((service.projects_root / "UI_Extension_Proof" / "meta.json")
                              .read_text(encoding="utf-8"))
            assert meta["details"] == {"theme": "garden"}
            assert meta["studio"]["category"] == {"id": "test-early-learning", "version": 1}
        finally:
            browser.close()


def test_corrupt_structured_metadata_is_reported_without_crashing(tmp_path):
    service = _make_service(tmp_path / "books")
    created = service.create_project(_spec())
    meta_file = created.path / "meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    meta["pages"] = "broken"
    meta_file.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(StudioError) as corrupt:
        service.snapshot(created.project_id)
    assert corrupt.value.code == "invalid_project"
    assert service.list_projects()[0].managed is False
