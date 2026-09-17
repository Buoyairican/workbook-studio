"""An extension block is self-contained and cannot alter legacy blocks."""
from __future__ import annotations

from dataclasses import replace

import pytest

from kidsbook.blocks import REGISTRY as LEGACY_RENDERERS
from workbook_studio.extension_blocks import BlockDefinition, BlockRegistry
from workbook_studio.models import StudioError


def _question() -> BlockDefinition:
    return BlockDefinition(
        id="short-question",
        order=20,
        schema={
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "required": ["question", "answer"],
            "additionalProperties": False,
            "properties": {
                "question": {"type": "string", "minLength": 1},
                "answer": {"type": "string", "minLength": 1},
            },
        },
        prompt_contract="Write one question and its short answer.",
        renderer=lambda data: (
            f'<div title="{data["question"]}">{data["question"]}</div>'
            '<div class="answer-space"></div>'
        ),
        budget=lambda data, trim: 2.0 if trim == "6x9" else 2.5,
        semantic_validator=lambda data: (
            None if data["question"] != data["answer"]
            else (_ for _ in ()).throw(ValueError("Question repeats the answer"))
        ),
        answer=lambda data: data["answer"],
        css=".answer-space { min-height: 1in; }",
        mock_factory=lambda: {"question": "What is 2 + 2?", "answer": "4"},
    )


def test_registry_orders_blocks_and_exposes_all_capabilities():
    first = replace(_question(), id="first-question", order=1)
    registry = BlockRegistry([_question(), first])
    assert registry.ids == ("first-question", "short-question")
    assert registry.definition("short-question").id == "short-question"
    assert registry.mock("short-question") == {"question": "What is 2 + 2?", "answer": "4"}
    assert registry.budget("short-question", registry.mock("short-question"), "6x9") == 2.0
    assert registry.answer("short-question", registry.mock("short-question")) == "4"
    assert registry.prompt_contracts.startswith("first-question: ")
    assert registry.css.count(".answer-space") == 2
    assert "short-question" not in LEGACY_RENDERERS


@pytest.mark.parametrize("field,value", [
    ("prompt_contract", ""),
    ("renderer", None),
    ("budget", None),
    ("semantic_validator", None),
    ("answer", None),
    ("css", ""),
    ("mock_factory", None),
    ("schema", {}),
])
def test_missing_capability_is_rejected_at_registry_construction(field, value):
    with pytest.raises(ValueError):
        BlockRegistry([replace(_question(), **{field: value})])


def test_duplicate_id_and_order_are_rejected():
    block = _question()
    with pytest.raises(ValueError, match="duplicate block ID"):
        BlockRegistry([block, replace(block, order=21)])
    with pytest.raises(ValueError, match="duplicate block order"):
        BlockRegistry([block, replace(block, id="other-question")])


def test_invalid_schema_is_rejected_at_registry_construction():
    with pytest.raises(ValueError, match="invalid JSON schema"):
        BlockRegistry([replace(_question(), schema={"type": "object", "properties": {
            "question": {"type": "not-a-json-type"},
        }})])


@pytest.mark.parametrize("payload", [
    "{not json}",
    '["not", "an", "object"]',
    '{"question":"one","question":"two","answer":"2"}',
    '{"question":"one","answer":NaN}',
])
def test_invalid_json_and_duplicate_fields_are_rejected(payload):
    registry = BlockRegistry([_question()])
    with pytest.raises(StudioError) as caught:
        registry.validate("short-question", payload)
    assert caught.value.code == "invalid_block_json"


def test_schema_and_semantics_both_run_before_rendering():
    registry = BlockRegistry([_question()])
    with pytest.raises(StudioError) as missing:
        registry.render("short-question", {"question": "What?"})
    assert missing.value.code == "block_schema_error"
    with pytest.raises(StudioError) as repeated:
        registry.render("short-question", {"question": "Same", "answer": "Same"})
    assert repeated.value.code == "block_semantics_error"


def test_render_escapes_untrusted_strings_even_in_attributes():
    registry = BlockRegistry([_question()])
    markup = registry.render("short-question", {
        "question": '<script>alert("x")</script> " onload="evil()',
        "answer": "Nothing",
    })
    assert "<script>" not in markup
    assert "onload=\"evil()" not in markup
    assert "&lt;script&gt;" in markup
    assert "&quot; onload=&quot;" in markup
    assert markup.startswith('<section data-extension-block="short-question">')


@pytest.mark.parametrize("renderer", [
    lambda data: "<script>alert(1)</script>",
    lambda data: '<div onclick="evil()">Click</div>',
    lambda data: '<a href="javascript:evil()">Click</a>',
    lambda data: '<div style="color:red">Text</div>',
])
def test_render_rejects_active_html(renderer):
    with pytest.raises(ValueError, match="startup self-test"):
        BlockRegistry([replace(_question(), renderer=renderer)])


def test_invalid_page_budget_is_rejected():
    with pytest.raises(ValueError, match="startup self-test"):
        BlockRegistry([replace(_question(), budget=lambda data, trim: float("nan"))])


def test_fingerprint_is_stable_and_changes_with_contract_or_css():
    original = BlockRegistry([_question()])
    same = BlockRegistry([_question()])
    changed_css = BlockRegistry([replace(_question(), css=".answer-space { min-height: 2in; }")])
    changed_prompt = BlockRegistry([replace(_question(), prompt_contract="Ask one short question.")])
    assert original.fingerprint() == same.fingerprint()
    assert original.fingerprint() != changed_css.fingerprint()
    assert original.fingerprint() != changed_prompt.fingerprint()


def test_startup_self_test_checks_each_supported_trim():
    def budget(data, trim):
        if trim != "6x9":
            raise ValueError("No measurement for trim")
        return 2.0

    with pytest.raises(ValueError, match="startup self-test"):
        BlockRegistry([replace(_question(), budget=budget)])
    assert BlockRegistry([replace(_question(), budget=budget)], supported_trims=("6x9",)).ids
