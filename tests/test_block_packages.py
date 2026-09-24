"""Workbook Block Packages are flexible data, never executable code."""
from __future__ import annotations

import json

import pytest

from kidsbook import config as C
from workbook_studio.block_packages import (
    BlockPackageValidationError,
    SIZE_UNITS,
    block_package_capabilities,
    validate_block_package,
)
from workbook_studio.extension_blocks import BlockRegistry


def feeling_package(**changes):
    package = {
        "schema_version": 2,
        "kind": "workbook-block",
        "id": "identify-feeling",
        "version": 1,
        "label": "Identify the Feeling",
        "order": 10,
        "size": "one_third",
        "content_prompt": "Show a face and ask the child to identify its feeling.",
        "content_schema": {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "additionalProperties": False,
            "required": ["question", "face_icon", "choices", "answer_index"],
            "properties": {
                "question": {"type": "string", "minLength": 1, "maxLength": 120},
                "face_icon": {
                    "type": "string", "minLength": 1, "maxLength": 30,
                    "enum": ["face-happy", "face-sad"],
                },
                "choices": {
                    "type": "array", "minItems": 2, "maxItems": 4,
                    "items": {"type": "string", "minLength": 1, "maxLength": 40},
                },
                "answer_index": {"type": "integer", "minimum": 0, "maximum": 3},
            },
        },
        "assets": {
            "icons": [{"id": "face-happy", "version": 1},
                      {"id": "face-sad", "version": 2}],
            "fonts": [{"id": "comic-neue", "version": 1}],
        },
        "layout": {
            "type": "stack",
            "style": {
                "border": "none", "background": "transparent", "padding": "md",
                "gap": "sm", "align": "center", "font": "comic-neue",
            },
            "children": [
                {"type": "text", "source": "question",
                 "style": {"font_size": "heading", "text_align": "center"}},
                {"type": "icon", "source": "face_icon", "label": "Face showing a feeling",
                 "style": {"icon_size": "xl"}},
                {"type": "choice_list", "source": "choices", "columns": 2,
                 "marker": "letter", "style": {"gap": "sm"}},
            ],
        },
        "rules": {
            "answer": {"type": "indexed_choice", "choices_field": "choices",
                       "index_field": "answer_index"},
            "assertions": [
                {"type": "nonblank", "field": "question"},
                {"type": "distinct", "field": "choices", "case_insensitive": True},
            ],
        },
        "fixtures": {
            "minimum": {"question": "Feeling?", "face_icon": "face-happy",
                        "choices": ["Happy", "Sad"], "answer_index": 0},
            "normal": {"question": "How does this person feel?", "face_icon": "face-sad",
                       "choices": ["Happy", "Sad", "Angry"], "answer_index": 1},
            "maximum": {"question": "Q" * 120, "face_icon": "face-happy",
                        "choices": ["A" * 40, "B" * 40, "C" * 40, "D" * 40],
                        "answer_index": 3},
        },
    }
    package.update(changes)
    return package


def inventory():
    return {
        "available_icons": {("face-happy", 1), ("face-sad", 2)},
        "available_fonts": {("comic-neue", 1)},
    }


def test_flexible_borderless_package_validates_renders_and_answers():
    package = validate_block_package(feeling_package(), **inventory())

    assert package.size == "one_third"
    assert package.units == 5
    assert package.answer(package.manifest()["fixtures"]["normal"]) == "B. Sad"
    markup = package.render(
        package.manifest()["fixtures"]["normal"],
        icon_renderer=lambda name: f'<svg><use href="#icon-{name}"/></svg>',
    )
    assert "wbp-border-none" in markup
    assert "wbp-background-transparent" in markup
    assert "#icon-face-sad" in markup
    assert "How does this person feel?" in markup
    assert package.slot_height_inches("6x9") > 0


@pytest.mark.parametrize("marker,shape_class", [
    ("circle", "wbp-choice-marker-circle"),
    ("square", "wbp-choice-marker-square"),
])
def test_choice_shapes_do_not_require_fallback_font_glyphs(marker, shape_class):
    manifest = feeling_package()
    manifest["layout"]["children"][2]["marker"] = marker
    manifest["layout"]["children"][2]["style"]["font_weight"] = "semibold"
    package = validate_block_package(manifest, **inventory())

    markup = package.render(package.manifest()["fixtures"]["normal"])
    css = package.to_block_definition(
        icon_renderer=lambda name: f'<svg data-icon="{name}"></svg>',
    ).css
    assert shape_class in markup
    assert ".wbp-choice-marker {" in css
    assert ".wbp-choice-marker-circle { border-radius:50%; }" in css
    assert "○" not in markup and "□" not in markup


@pytest.mark.parametrize("size,units", SIZE_UNITS.items())
def test_all_three_size_tokens_map_to_fifteen_unit_page(size, units):
    package = validate_block_package(feeling_package(size=size), **inventory())
    assert package.units == units
    assert package.slot_height_inches("6x9") == pytest.approx(
        C.get_trim("6x9").content_h * units / 15)


def test_package_adapts_to_existing_isolated_registry_without_changing_v1():
    package = validate_block_package(feeling_package(), **inventory())
    block = package.to_block_definition(
        lambda name: f'<svg><use href="#guided-icon-{name}"/></svg>')
    registry = BlockRegistry([block])

    normal = package.manifest()["fixtures"]["normal"]
    assert registry.ids == ("identify-feeling",)
    assert registry.answer("identify-feeling", normal) == "B. Sad"
    assert "data-columns=\"2\"" in registry.render("identify-feeling", normal)
    assert registry.budget("identify-feeling", normal, "6x9") == pytest.approx(
        package.slot_height_inches("6x9"))


def test_dynamic_text_is_escaped_and_never_interpreted_as_markup():
    package = validate_block_package(feeling_package(), **inventory())
    payload = package.manifest()["fixtures"]["normal"]
    payload["question"] = '<script src="https://evil.test/x.js">bad</script>'
    markup = package.render(payload, lambda name: '<svg><use href="#local"/></svg>')
    assert "<script" not in markup
    assert "&lt;script" in markup


@pytest.mark.parametrize("field,value,code", [
    ("size", "half", "package.size"),
    ("kind", "python-plugin", "package.kind"),
    ("schema_version", 3, "package.schema_version"),
])
def test_identity_errors_have_stable_machine_readable_diagnostics(field, value, code):
    package = feeling_package(**{field: value})
    with pytest.raises(BlockPackageValidationError) as error:
        validate_block_package(package, **inventory())
    assert any(item.code == code and item.path == f"$.{field}"
               for item in error.value.diagnostics)
    assert error.value.as_dict()["code"] == "invalid_block_package"


def test_unknown_layout_primitive_and_raw_css_or_code_fail_closed():
    package = feeling_package()
    package["layout"]["children"][0] = {
        "type": "canvas-script", "javascript": "fetch('https://evil.test')"
    }
    package["layout"]["style"]["css"] = "position:fixed"

    with pytest.raises(BlockPackageValidationError) as error:
        validate_block_package(package, **inventory())
    assert {item.code for item in error.value.diagnostics} >= {
        "layout.type", "style.property"
    }
    serialized = json.dumps(error.value.as_dict())
    assert "Unknown primitive" in serialized
    assert "Raw CSS" in serialized


def test_missing_asset_and_undeclared_icon_are_reported_before_render():
    package = feeling_package()
    package["layout"]["children"][1] = {"type": "icon", "icon": "rocket"}

    with pytest.raises(BlockPackageValidationError) as error:
        validate_block_package(
            package,
            available_icons={("face-happy", 1)},
            available_fonts={("comic-neue", 1)},
        )
    by_code = {item.code: item.message for item in error.value.diagnostics}
    assert "asset.missing" in by_code
    assert "layout.icon_asset" in by_code


def test_schema_references_patterns_unbounded_values_and_open_objects_are_rejected():
    package = feeling_package()
    package["content_schema"]["additionalProperties"] = True
    package["content_schema"]["properties"]["question"] = {
        "type": "string", "pattern": ".*", "minLength": 0
    }

    with pytest.raises(BlockPackageValidationError) as error:
        validate_block_package(package, **inventory())
    codes = {item.code for item in error.value.diagnostics}
    assert "schema.closed" in codes
    assert "schema.keyword" in codes
    assert "schema.string_bounds" in codes


def test_minimum_normal_and_maximum_fixtures_are_required_and_semantically_tested():
    missing = feeling_package()
    missing["fixtures"] = {"normal": missing["fixtures"]["normal"]}
    with pytest.raises(BlockPackageValidationError) as error:
        validate_block_package(missing, **inventory())
    assert any(item.code == "field.missing" for item in error.value.diagnostics)

    duplicate = feeling_package()
    duplicate["fixtures"]["maximum"]["choices"] = ["Same", "same", "Other", "Last"]
    with pytest.raises(BlockPackageValidationError) as error:
        validate_block_package(duplicate, **inventory())
    assert any(item.code == "content.distinct" and "maximum" in item.path
               for item in error.value.diagnostics)


def test_runtime_content_schema_and_semantic_diagnostics_are_clear():
    package = validate_block_package(feeling_package(), **inventory())
    invalid = package.manifest()["fixtures"]["normal"]
    invalid["choices"] = ["Happy", "happy"]
    with pytest.raises(BlockPackageValidationError) as error:
        package.validate_content(invalid)
    assert error.value.diagnostics[0].code == "content.distinct"


def test_fingerprint_is_deterministic_and_pins_every_package_change():
    first = validate_block_package(feeling_package(), **inventory())
    reordered = json.loads(json.dumps(feeling_package(), sort_keys=True))
    same = validate_block_package(reordered, **inventory())
    border = feeling_package()
    border["layout"]["style"]["border"] = "thin"
    changed = validate_block_package(border, **inventory())
    assert first.fingerprint == same.fingerprint
    assert first.canonical_json == same.canonical_json
    assert first.fingerprint != changed.fingerprint


def test_capability_catalog_is_prompt_builder_ready_and_contains_no_executable_escape_hatch():
    capabilities = block_package_capabilities()
    assert capabilities["sizes"] == {"one_fifth": 3, "one_third": 5, "full": 15}
    assert {"text", "icon", "grid", "repeat", "choice_list"} <= set(
        capabilities["layout_primitives"])
    assert "none" in capabilities["style_tokens"]["border"]
    restrictions = " ".join(capabilities["restrictions"])
    assert "no HTML, CSS, JavaScript, Python" in restrictions


def test_duplicate_json_fields_and_non_finite_numbers_are_rejected():
    with pytest.raises(BlockPackageValidationError, match="not valid JSON"):
        validate_block_package('{"schema_version":2,"schema_version":2}')
    package = feeling_package()
    package["version"] = float("nan")
    with pytest.raises(BlockPackageValidationError, match="not valid JSON"):
        validate_block_package(package)


@pytest.mark.parametrize("mutation", [
    lambda package: package.update(size={"not": "a token"}),
    lambda package: package["layout"].update(type=[]),
    lambda package: package["layout"].update(style={"border": []}),
    lambda package: package["layout"]["children"].append({"type": "icon", "icon": []}),
    lambda package: package["rules"]["assertions"].append({"type": []}),
])
def test_wrong_json_shapes_produce_diagnostics_instead_of_internal_errors(mutation):
    package = feeling_package()
    mutation(package)
    with pytest.raises(BlockPackageValidationError) as error:
        validate_block_package(package, **inventory())
    assert error.value.diagnostics


def test_answer_index_is_checked_against_actual_choice_count_not_only_schema_maximum():
    package = feeling_package()
    package["fixtures"]["minimum"]["answer_index"] = 3
    with pytest.raises(BlockPackageValidationError) as error:
        validate_block_package(package, **inventory())
    assert any(item.code == "content.answer_index" for item in error.value.diagnostics)
