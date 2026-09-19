"""Guided blocks accept only reviewed layouts and pin every setting."""
from __future__ import annotations

from dataclasses import replace

import pytest

from workbook_studio.extension_blocks import BlockRegistry
from workbook_studio.guided_blocks import compile_block
from workbook_studio.models import StudioError


class Pack:
    ids = ("star",)

    def fingerprint(self):
        return "1" * 64

    def use(self, icon_id):
        assert icon_id == "star"
        return '<svg class="icon"><use href="#guided-icon-star"/></svg>'


def writing(**changes):
    settings = {"lines": 4, "line_style": "solid", "spacing": "compact",
                "max_prompt_chars": 100}
    settings.update(changes)
    return {"id": "writing", "order": 1, "template": "writing-lines",
            "settings": settings}


def choice(**changes):
    settings = {"options": 3, "layout": "stacked", "max_question_chars": 100,
                "max_option_chars": 40}
    settings.update(changes)
    return {"id": "choice", "order": 2, "template": "multiple-choice",
            "settings": settings}


def counting(**changes):
    settings = {"icon": "star", "max_icons": 8, "layout": "grid",
                "max_question_chars": 100}
    settings.update(changes)
    return {"id": "counting", "order": 3, "template": "icon-count",
            "settings": settings}


def test_three_templates_compile_all_capabilities_and_escape_content():
    registry = BlockRegistry([compile_block(writing()), compile_block(choice()),
                              compile_block(counting(), Pack())])
    assert registry.ids == ("writing", "choice", "counting")
    for block_id in registry.ids:
        sample = registry.mock(block_id)
        assert registry.render(block_id, sample).startswith('<section data-extension-block=')
        assert registry.answer(block_id, sample)
        assert 0 < registry.budget(block_id, sample, "6x9") < 7.6
    assert registry.answer("choice", {"question": "Pick one", "options": ["A", "B", "C"],
                                      "answer_index": 1}) == "B. B"
    assert registry.answer("counting", {"question": "Count", "count": 7}) == "7"
    markup = registry.render("writing", {"prompt": '<script>"evil"</script>'})
    assert "<script>" not in markup and "&lt;script&gt;" in markup
    assert '<use href="#guided-icon-star"' in registry.render(
        "counting", {"question": "Count", "count": 2})


@pytest.mark.parametrize("spec,reason", [
    ({**writing(), "html": "<div>"}, "fields must be exactly"),
    ({**writing(), "template": "free-html"}, "unknown guided"),
    ({**writing(), "settings": {**writing()["settings"], "css": "body{}"}}, "fields must be exactly"),
    (writing(lines=True), "whole number"),
    (writing(line_style="wavy"), "one of"),
    (writing(lines=12, spacing="comfortable", max_prompt_chars=240), "overflow"),
    (choice(layout="columns-3"), "one of"),
    (choice(options=6), "whole number"),
    (counting(icon="missing"), "missing"),
])
def test_malformed_or_unprintable_specs_fail_before_activation(spec, reason):
    with pytest.raises(ValueError, match=reason):
        compile_block(spec, Pack())


def test_generated_schema_and_semantics_reject_bad_content():
    registry = BlockRegistry([compile_block(choice()), compile_block(counting(), Pack())])
    with pytest.raises(StudioError, match="invalid content"):
        registry.validate("choice", {"question": "Pick", "options": ["A", "B"],
                                     "answer_index": 0})
    with pytest.raises(StudioError, match="not answerable"):
        registry.validate("choice", {"question": "Pick", "options": ["A", "a", "C"],
                                     "answer_index": 0})
    with pytest.raises(StudioError, match="not answerable"):
        registry.validate("choice", {"question": " ", "options": ["A", "B", "C"],
                                     "answer_index": 0})
    with pytest.raises(StudioError, match="invalid content"):
        registry.validate("choice", {"question": "Pick", "options": ["A", "B", "C"],
                                     "answer_index": 7})
    with pytest.raises(StudioError, match="invalid content"):
        registry.validate("counting", {"question": "Count", "count": 9})


def test_settings_and_icon_pack_change_registry_fingerprint():
    base = BlockRegistry([compile_block(writing())]).fingerprint()
    assert base == BlockRegistry([compile_block(writing())]).fingerprint()
    assert base != BlockRegistry([compile_block(writing(lines=5))]).fingerprint()
    pack_block = compile_block(counting(), Pack())
    changed = replace(pack_block, configuration_digest="2" * 64)
    assert BlockRegistry([pack_block]).fingerprint() != BlockRegistry([changed]).fingerprint()


def test_local_svg_fragment_is_only_href_exception():
    block = compile_block(writing())
    for markup in ('<svg><use href="https://example.test/icon"/></svg>',
                   '<svg><use href="javascript:alert(1)"/></svg>',
                   '<a href="#guided-icon-star">x</a>'):
        with pytest.raises(ValueError, match="startup self-test"):
            BlockRegistry([replace(block, renderer=lambda data, m=markup: m)])
