"""The V2 Book Format contract is closed, exact, and renderer-independent."""
from __future__ import annotations

import copy
import json

import pytest

from workbook_studio.format_v2_schema import (
    BLOCK_SIZE_UNITS,
    FormatV2ValidationError,
    format_v2_capabilities,
    validate_format_v2,
)


def ref(definition_id: str, version: int = 1) -> dict:
    return {"id": definition_id, "version": version}


def dynamic_format() -> dict:
    return {
        "schema_version": 2,
        "description": "A CVC workbook with varied printable activities.",
        "supported_trims": ["6x9", "8.5x11"],
        "assets": [{"key": "hero", "ref": ref("cvc-title-hero", 2)}],
        "icons": [ref("apple", 3), ref("banana", 1)],
        "fonts": {"body": ref("atkinson", 1), "heading": ref("atkinson", 1)},
        "title_page": {
            "mode": "dynamic",
            "template": "centered-hero",
            "hero_asset": "hero",
            "show_author": True,
        },
        "page_model": {
            "kind": "vertical-units",
            "units": 15,
            "slot_padding_pt": 6,
            "max_slots": 5,
        },
        "blocks": [
            {"ref": ref("picture-choice", 2), "allowed_units": [3]},
            {"ref": ref("write-word", 4), "allowed_units": [5]},
        ],
        "progression": {
            "mode": "flat",
            "allocation": "largest-remainder",
            "phases": [
                {
                    "id": "practice",
                    "label": "Practice",
                    "weight": 100,
                    "difficulty": 2,
                    "block_ids": ["picture-choice", "write-word"],
                }
            ],
        },
        "theme": {
            "heading_color": "#112233",
            "rule_color": "#334455",
            "accent_color": "#556677",
        },
    }


def inventories() -> dict:
    return {
        "available_icons": {("apple", 3), ("banana", 1)},
        "available_fonts": {
            ("atkinson", 1): {
                "spec": {
                    "faces": [
                        {"weight": 400, "style": "normal", "embedding_allowed": True},
                        {"weight": 700, "style": "normal", "embedding_allowed": True},
                    ]
                }
            }
        },
        "available_assets": {
            ("cvc-title-hero", 2): {
                "spec": {"purpose": "image", "media_type": "image/png"}
            }
        },
        "available_blocks": {
            ("picture-choice", 2): {
                "spec": {
                    "size": "one_fifth",
                    "assets": {
                        "icons": [ref("apple", 3), ref("banana", 1)],
                        "fonts": [ref("atkinson", 1)],
                    },
                }
            },
            ("write-word", 4): {
                "spec": {
                    "size": "one_third",
                    "assets": {"icons": [], "fonts": [ref("atkinson", 1)]},
                }
            },
        },
    }


def error_codes(payload: dict, **overrides) -> set[str]:
    inventory = inventories()
    inventory.update(overrides)
    with pytest.raises(FormatV2ValidationError) as error:
        validate_format_v2(payload, **inventory)
    assert error.value.as_dict()["code"] == "invalid_book_format_v2"
    return {item.code for item in error.value.diagnostics}


def test_dynamic_format_validates_to_deterministic_immutable_manifest():
    original = dynamic_format()
    validated = validate_format_v2(original, **inventories())
    reordered = json.loads(json.dumps(original, sort_keys=True))
    same = validate_format_v2(reordered, **inventories())

    assert validated.fingerprint == same.fingerprint
    assert validated.canonical_json == same.canonical_json
    assert len(validated.fingerprint) == 64
    assert validated.trims == ("6x9", "8.5x11")
    assert validated.block_units == {"picture-choice": 3, "write-word": 5}

    returned = validated.manifest()
    returned["theme"]["accent_color"] = "#000000"
    assert validated.manifest()["theme"]["accent_color"] == "#556677"


def test_pdf_title_requires_one_exact_selected_asset_ref_per_trim():
    payload = dynamic_format()
    payload["assets"] = [
        {"key": "title-small", "ref": ref("title-small", 1)},
        {"key": "title-large", "ref": ref("title-large", 2)},
    ]
    payload["title_page"] = {
        "mode": "pdf",
        "pages": {
            "6x9": ref("title-small", 1),
            "8.5x11": ref("title-large", 2),
        },
    }
    inventory = inventories()
    inventory["available_assets"] = {
        ("title-small", 1): {
            "spec": {
                "purpose": "title-page-pdf",
                "media_type": "application/pdf",
                "intrinsic": {"pages": 1, "trim": "6x9",
                              "fonts": [{"postscript_name": "A", "embedded": True}]},
            }
        },
        ("title-large", 2): {
            "spec": {
                "purpose": "title-page-pdf",
                "media_type": "application/pdf",
                "intrinsic": {"pages": 1, "trim": "8.5x11",
                              "fonts": [{"postscript_name": "A", "embedded": True}]},
            }
        },
    }

    validated = validate_format_v2(payload, **inventory)
    assert validated.manifest()["title_page"]["pages"]["6x9"] == ref("title-small", 1)


def test_pdf_title_reports_missing_trim_wrong_trim_and_unembedded_font_together():
    payload = dynamic_format()
    payload["assets"] = [{"key": "title", "ref": ref("title-small", 1)}]
    payload["title_page"] = {
        "mode": "pdf", "pages": {"6x9": ref("title-small", 1)}
    }
    assets = {
        ("title-small", 1): {
            "spec": {
                "purpose": "title-page-pdf",
                "media_type": "application/pdf",
                "intrinsic": {"pages": 2, "trim": "8.5x11",
                              "fonts": [{"postscript_name": "A", "embedded": False}]},
            }
        }
    }
    codes = error_codes(payload, available_assets=assets)
    assert {"title.pdf_trims", "title.pdf_page_count", "title.pdf_trim",
            "title.pdf_fonts"} <= codes


def test_every_reference_is_exact_installed_and_unique_before_rendering():
    payload = dynamic_format()
    payload["icons"].append(ref("apple", 4))
    payload["blocks"].append({"ref": ref("missing-block", 1), "allowed_units": [15]})
    payload["progression"]["phases"][0]["block_ids"].append("missing-block")

    codes = error_codes(payload)
    assert "icons.id_duplicate" in codes
    assert "icons.missing" in codes
    assert "block.missing" in codes


def test_asset_first_dependencies_are_checked_against_each_block_package():
    payload = dynamic_format()
    payload["icons"] = [ref("apple", 3)]
    payload["fonts"]["body"] = ref("other-font", 1)
    fonts = copy.deepcopy(inventories()["available_fonts"])
    fonts[("other-font", 1)] = {"spec": {"faces": [
        {"weight": 400, "style": "normal", "embedding_allowed": True}
    ]}}

    codes = error_codes(payload, available_fonts=fonts)
    assert "dependency.icon_not_selected" in codes
    # Heading still selects Atkinson, so the block's exact font dependency remains available.
    assert "dependency.font_not_selected" not in codes

    payload["fonts"]["heading"] = ref("other-font", 1)
    codes = error_codes(payload, available_fonts=fonts)
    assert "dependency.font_not_selected" in codes


@pytest.mark.parametrize("units", [[1], [4], [10], [3, 5], [], "3"])
def test_only_one_immutable_three_five_or_fifteen_unit_size_is_allowed(units):
    payload = dynamic_format()
    payload["blocks"][0]["allowed_units"] = units
    assert "block.units" in error_codes(payload)


def test_declared_block_units_must_match_the_immutable_package_and_fit_max_slots():
    mismatch = dynamic_format()
    mismatch["blocks"][0]["allowed_units"] = [5]
    assert "block.size_mismatch" in error_codes(mismatch)

    impossible = dynamic_format()
    impossible["page_model"]["max_slots"] = 4
    assert "block.uncomposable" in error_codes(impossible)


def test_flat_easy_to_hard_and_custom_progression_semantics():
    flat = dynamic_format()
    flat["progression"]["phases"] = [
        {"id": "one", "label": "One", "weight": 50, "difficulty": 1,
         "block_ids": ["picture-choice"]},
        {"id": "two", "label": "Two", "weight": 50, "difficulty": 2,
         "block_ids": ["write-word"]},
    ]
    assert "progression.not_flat" in error_codes(flat)

    rising = copy.deepcopy(flat)
    rising["progression"]["mode"] = "easy-to-hard"
    validate_format_v2(rising, **inventories())

    falling = copy.deepcopy(rising)
    falling["progression"]["phases"][1]["difficulty"] = 1
    falling["progression"]["phases"][0]["difficulty"] = 2
    codes = error_codes(falling)
    assert {"progression.order"} <= codes

    custom = copy.deepcopy(falling)
    custom["progression"]["mode"] = "custom"
    validate_format_v2(custom, **inventories())


def test_progression_rejects_bad_weights_unknown_blocks_and_unused_blocks():
    payload = dynamic_format()
    payload["progression"]["phases"][0]["weight"] = 99
    payload["progression"]["phases"][0]["block_ids"] = ["not-selected"]

    codes = error_codes(payload)
    assert {"phase.weight_total", "phase.block_unknown", "block.unused"} <= codes


def test_unused_assets_invalid_title_template_and_wrong_asset_purpose_fail_closed():
    payload = dynamic_format()
    payload["assets"].append({"key": "unused", "ref": ref("unused", 1)})
    payload["title_page"]["template"] = "arbitrary-html"
    assets = copy.deepcopy(inventories()["available_assets"])
    assets[("unused", 1)] = {"spec": {"purpose": "image", "media_type": "image/png"}}
    assets[("cvc-title-hero", 2)] = {
        "spec": {"purpose": "title-page-pdf", "media_type": "application/pdf"}
    }

    codes = error_codes(payload, available_assets=assets)
    assert {"asset.unused", "title.template", "title.hero_type"} <= codes


def test_closed_schema_trim_page_theme_and_font_embedding_diagnostics_are_structured():
    payload = dynamic_format()
    payload["raw_css"] = "position: fixed"
    payload["supported_trims"] = ["6x9", "6x9", "A4"]
    payload["page_model"].update(units=12, slot_padding_pt=99, extra=True)
    payload["theme"]["accent_color"] = "red"
    fonts = {("atkinson", 1): {"spec": {"faces": [
        {"weight": 400, "style": "normal", "embedding_allowed": False}
    ]}}}

    inventory = inventories()
    inventory["available_fonts"] = fonts
    with pytest.raises(FormatV2ValidationError) as error:
        validate_format_v2(payload, **inventory)
    by_code = {item.code: item.path for item in error.value.diagnostics}
    assert by_code["field.unknown"] in {"$", "$.page_model"}
    assert {"trim.duplicate", "trim.unsupported", "page_model.units",
            "page_model.padding", "theme.color", "font.embedding"} <= set(by_code)


def test_duplicate_json_fields_and_non_finite_values_are_rejected():
    with pytest.raises(FormatV2ValidationError, match="not valid JSON"):
        validate_format_v2('{"schema_version":2,"schema_version":2}')

    payload = dynamic_format()
    payload["page_model"]["slot_padding_pt"] = float("nan")
    with pytest.raises(FormatV2ValidationError, match="not valid JSON"):
        validate_format_v2(payload)


def test_capabilities_publish_the_immutable_ui_contract():
    capabilities = format_v2_capabilities()
    assert capabilities["schema_version"] == 2
    assert capabilities["page_units"] == 15
    assert capabilities["block_sizes"] == BLOCK_SIZE_UNITS == {
        "one_fifth": 3, "one_third": 5, "full": 15
    }
    assert capabilities["progression_modes"] == ["flat", "easy-to-hard", "custom"]
    assert capabilities["title_page_modes"] == ["dynamic", "pdf", "book-pdf"]
