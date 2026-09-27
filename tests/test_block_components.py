"""Stage 3: Studio components and the starter block pack."""
from __future__ import annotations

import copy

import pytest

from kidsbook.fit import browser
from test_workbook_webapp import request, running_app
from workbook_studio import format_v2_layout as layout
from workbook_studio.block_components import COMPONENT_CSS, COMPONENT_TYPES
from workbook_studio.block_lab import build_block_ai_prompt
from workbook_studio.block_packages import (
    BlockPackageValidationError, package_css, validate_block_package,
)
from workbook_studio.definitions import default_registry
from workbook_studio.guided_manager import GuidedManager
from workbook_studio.starter_blocks import starter_blocks

import test_format_v2_runtime as base


def starter(identifier: str) -> dict:
    return next(item for item in starter_blocks() if item["id"] == identifier)


def validated(payload: dict):
    return validate_block_package(payload)


def test_every_starter_block_is_a_valid_package_with_a_shell():
    blocks = starter_blocks()
    assert len(blocks) >= 25 and len({item["id"] for item in blocks}) == len(blocks)
    used = set()
    for payload in blocks:
        package = validated(payload)
        assert package.manifest()["shell"]["instruction"] == "instruction"
        stack = [payload["layout"]]
        while stack:
            node = stack.pop()
            used.add(node["type"])
            stack.extend(node.get("children", []))
            stack.extend([node["template"]] if "template" in node else [])
    # The pack exercises every component except picture_card, which needs a
    # picture the user uploads (tested below), and classic_block, which only
    # Studio's classic packages use (tests/test_component_kit.py).
    assert COMPONENT_TYPES - {"picture_card", "classic_block"} <= used


def test_picture_card_uses_an_exact_declared_picture():
    payload = base.package_payload("picture-word", "one_third", 1)
    payload["assets"]["pictures"] = [{"id": "cvc-cat", "version": 1}]
    payload["layout"] = {"type": "picture_card", "picture": "cvc-cat", "size": "lg",
                         "caption_source": "instruction"}
    package = validate_block_package(payload, available_pictures={("cvc-cat", 1)},
                                     available_icons=set(), available_fonts=set())
    html = package.render({"instruction": "cat"}, picture_renderer=lambda _id: "<img alt=\"\">",
                          layout_revision=2)
    assert '<figure class="wbp-picture-card' in html and "<figcaption>cat</figcaption>" in html
    payload["layout"]["picture"] = "cvc-dog"
    with pytest.raises(BlockPackageValidationError, match="not declared in assets.pictures"):
        validate_block_package(payload, available_pictures={("cvc-cat", 1)})


@pytest.mark.parametrize("mutate, message", [
    (lambda p: p["layout"].update(count_source="thing"), "count_source must name an integer"),
    (lambda p: p["content_schema"]["properties"]["count"].update(maximum=50), "maximum 20"),
    (lambda p: p["layout"].update(answer_box="yes"), "answer_box must be true or false"),
    (lambda p: p["layout"].update(extra=1), "Unsupported fields: extra"),
])
def test_components_are_checked_against_the_content_schema(mutate, message):
    payload = starter("count-and-write")
    mutate(payload)
    with pytest.raises(BlockPackageValidationError, match=message):
        validated(payload)


def test_number_line_and_table_limits_fail_closed():
    payload = starter("number-line-hop")
    payload["layout"]["children"][1].update(start=0, end=100, step=1)
    with pytest.raises(BlockPackageValidationError, match="at most 21 ticks"):
        validated(payload)
    payload = starter("fact-table")
    payload["content_schema"]["properties"]["rows"]["items"]["maxItems"] = 9
    with pytest.raises(BlockPackageValidationError, match="at most 12 rows of at most 6"):
        validated(payload)


def test_components_render_escaped_studio_markup():
    package = validated(starter("fill-the-blank"))
    html = package.render({"instruction": "Fill it.", "sentences": ["A <b> ___ and ___.", "Go."],
                           "words": ["x&y", "cat"]}, layout_revision=2)
    assert "A &lt;b&gt; " in html and html.count('<span class="wbp-blank"></span>') == 2
    assert '<span class="wbp-word">x&amp;y</span>' in html
    table = validated(starter("fact-table")).render(
        {"instruction": "Fill.", "header": ["+", "1"], "rows": [["1", ""], ["2", "3"]]},
        layout_revision=2)
    assert table.count('<td class="wbp-table-blank"></td>') == 1
    count = validated(starter("count-and-write")).render(
        {"instruction": "Count.", "thing": "fish", "count": 7}, layout_revision=2)
    assert count.count('class="wbp-count-item"') == 7 and "wbp-count-answer" in count


def test_component_css_is_added_only_for_packages_that_use_components():
    plain = validate_block_package(base.package_payload("plain", "one_third", 1))
    assert plain.to_block_definition(layout_revision=1).css == package_css(1)
    uses = validated(starter("sound-boxes")).to_block_definition(
        lambda _icon: "", layout_revision=2)
    assert uses.css.endswith(COMPONENT_CSS)


def test_growing_components_take_spare_height_in_the_slot():
    package = validated(starter("compare-organizer"))
    rendered = package.render({"instruction": "Compare.", "groups": ["A", "Both", "B"]},
                              layout_revision=2)
    css = package.to_block_definition(lambda _icon: "", layout_revision=2).css
    width, height = layout.block_box_in("6x9", 5, revision=2)
    document = f"""<!doctype html><html><head><style>
    * {{ box-sizing:border-box; }} html,body {{ margin:0; }}
    #slot {{ width:{width}in; height:{height}in; }} #slot > .wbp-root {{ height:100%; }}
    {css}</style></head><body class="fv2-r2 fv2-style-card"><div id="slot">{rendered}</div></body></html>"""
    with browser() as page:
        page.set_content(document)
        slot, area = page.evaluate("""() => [document.getElementById('slot'),
            document.querySelector('.wbp-sort-area')].map(n => n.getBoundingClientRect().bottom)""")
    assert area == pytest.approx(slot, abs=16)      # only frame padding below the areas


def test_block_lab_prompt_lists_every_component():
    text = build_block_ai_prompt(block_id="demo", label="Demo", size="one_third",
                                 goal="Count apples.", trims=["6x9"])
    assert "STUDIO COMPONENTS" in text
    for name in COMPONENT_TYPES:
        assert f"- {name}:" in text


def test_starter_pack_installs_once_and_keeps_existing_blocks(tmp_path, monkeypatch):
    monkeypatch.setattr(GuidedManager, "_proof_block_package", staticmethod(
        lambda package, **_: {"trims": {}, "fixture": "maximum", "age_bands": ["7-9"]}))
    with running_app(tmp_path / "books") as app:
        token = request(app, "/api/session")[1]["token"]
        status, first = request(app, "/api/library/blocks/starter-pack", method="POST",
                                token=token, data={})
        assert status == 200 and len(first["installed"]) == len(starter_blocks())
        status, second = request(app, "/api/library/blocks/starter-pack", method="POST",
                                 token=token, data={})
        assert status == 200 and second["installed"] == []
        assert sorted(second["skipped"]) == sorted(item["id"] for item in starter_blocks())


def test_real_proof_matches_the_book_font_and_never_hides_overflow():
    """A frame must not clip: too much content has to fail, not print cut off."""
    payload = copy.deepcopy(starter("letter-trace"))
    payload["content_schema"]["properties"]["trace"]["maxLength"] = 40
    payload["fixtures"]["maximum"]["trace"] = "Mm " * 13
    with pytest.raises(Exception) as error:
        GuidedManager._proof_block_package(validated(payload))
    assert error.value.code == "block_package_overflow"
    assert any("does not fit" in detail for detail in error.value.details)


def test_library_button_adds_the_starter_pack(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright

    monkeypatch.setattr(GuidedManager, "_proof_block_package", staticmethod(
        lambda package, **_: {"trims": {}, "fixture": "maximum", "age_bands": ["7-9", "10-11"]}))
    with running_app(tmp_path / "books") as app, sync_playwright() as playwright:
        chromium = playwright.chromium.launch()
        try:
            page = chromium.new_page()
            page.goto(app, wait_until="networkidle")
            page.locator("#open-library").click()
            page.locator('[data-library-tab="blocks"]').click()
            page.locator("#block-starter-pack").click()
            # The result appears next to the button that was clicked.
            page.locator(".inline-message").get_by_text("Added").wait_for()
            assert f"Added {len(starter_blocks())} starter blocks" in page.locator(
                ".inline-message").inner_text()
            page.get_by_text("Sound Boxes", exact=False).first.wait_for()
        finally:
            chromium.close()


def test_removed_ready_made_block_can_be_added_again(tmp_path, monkeypatch):
    monkeypatch.setattr(GuidedManager, "_proof_block_package", staticmethod(
        lambda package, **_: {"trims": {}, "fixture": "maximum", "age_bands": ["7-9"]}))
    manager = GuidedManager(tmp_path / "books", default_registry())
    first = starter_blocks()[0]["id"]
    manager.install_starter_blocks()
    assert manager.delete("block", first, 1) is True
    result = manager.install_starter_blocks()
    assert result["installed"] == [first]
    assert [item["version"] for item in manager.store.list("block")
            if item["id"] == first] == [2]
