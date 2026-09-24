"""Book Format V2 storage is validated, immutable, and content addressed."""
from __future__ import annotations

import io
import json
from pathlib import Path

import pikepdf
import pytest

from workbook_studio.format_v2_assets import AssetValidationError
from workbook_studio.format_v2_store import FormatV2Store
from workbook_studio.models import StudioError


ROOT = Path(__file__).resolve().parents[1]


def _title_pdf() -> bytes:
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(432, 648))
    char_procs = pikepdf.Dictionary()
    char_procs[pikepdf.Name("/.notdef")] = pdf.make_stream(b"q Q")
    font = pdf.make_indirect(pikepdf.Dictionary(
        Type=pikepdf.Name.Font,
        Subtype=pikepdf.Name.Type3,
        Name=pikepdf.Name.F1,
        FontBBox=pikepdf.Array([0, 0, 1, 1]),
        FontMatrix=pikepdf.Array([0.001, 0, 0, 0.001, 0, 0]),
        CharProcs=char_procs,
        Encoding=pikepdf.Dictionary(
            Type=pikepdf.Name.Encoding,
            Differences=pikepdf.Array([0, pikepdf.Name("/.notdef")]),
        ),
        FirstChar=0,
        LastChar=0,
        Widths=pikepdf.Array([0]),
        Resources=pikepdf.Dictionary(),
    ))
    fonts = pikepdf.Dictionary()
    fonts[pikepdf.Name.F1] = font
    page.Resources = pikepdf.Dictionary(Font=fonts)
    output = io.BytesIO()
    pdf.save(output)
    return output.getvalue()


def _format(font_version: int, asset_version: int) -> dict:
    ref = lambda item, version: {"id": item, "version": version}
    return {
        "schema_version": 2,
        "description": "An isolated CVC workbook format.",
        "supported_trims": ["6x9"],
        "assets": [{"key": "title", "ref": ref("cvc-title", asset_version)}],
        "icons": [ref("apple", 1)],
        "fonts": {
            "body": ref("comic-neue", font_version),
            "heading": ref("comic-neue", font_version),
        },
        "title_page": {
            "mode": "pdf",
            "pages": {"6x9": ref("cvc-title", asset_version)},
        },
        "page_model": {
            "kind": "vertical-units",
            "units": 15,
            "slot_padding_pt": 6,
            "max_slots": 1,
        },
        "blocks": [{"ref": ref("sound-map", 1), "allowed_units": [15]}],
        "progression": {
            "mode": "flat",
            "allocation": "largest-remainder",
            "phases": [{
                "id": "practice",
                "label": "Practice",
                "weight": 100,
                "difficulty": 2,
                "block_ids": ["sound-map"],
            }],
        },
        "theme": {
            "heading_color": "#111111",
            "rule_color": "#222222",
            "accent_color": "#333333",
        },
    }


def test_uploads_are_strictly_validated_versioned_and_content_addressed(tmp_path):
    store = FormatV2Store(tmp_path / "library" / "v2")
    font_bytes = (ROOT / "assets" / "fonts" / "ComicNeue-Regular.ttf").read_bytes()

    first = store.import_font("comic-neue", "Comic Neue", font_bytes)
    second = store.import_font("comic-neue", "Comic Neue again", font_bytes)

    assert (first["version"], second["version"]) == (1, 2)
    assert first["spec"]["blob"] == second["spec"]["blob"]
    assert first["spec"]["faces"][0]["embedding_allowed"] is True
    assert first["spec"]["faces"][0]["family_name"] == "Comic Neue"
    assert store.read_blob("font", "comic-neue", 1) == font_bytes
    assert len(list((tmp_path / "library" / "v2" / "blobs").rglob("[0-9a-f]*"))) >= 1

    with pytest.raises(AssetValidationError):
        store.import_title_pdf("bad-title", "Bad title", "6x9", b"not a pdf")
    assert store.list("asset") == []


def test_pdf_metadata_feeds_closed_format_validation_and_publish(tmp_path):
    store = FormatV2Store(tmp_path / "v2")
    font = store.import_font(
        "comic-neue", "Comic Neue",
        (ROOT / "assets" / "fonts" / "ComicNeue-Regular.ttf").read_bytes(),
    )
    title = store.import_title_pdf("cvc-title", "CVC title", "6x9", _title_pdf())
    icons = {("apple", 1)}
    blocks = {
        ("sound-map", 1): {
            "spec": {
                "size": "full",
                "assets": {
                    "icons": [{"id": "apple", "version": 1}],
                    "fonts": [{"id": "comic-neue", "version": font["version"]}],
                },
            }
        }
    }

    result = store.publish_format(
        "cvc-interior", "CVC Interior",
        _format(font["version"], title["version"]),
        available_icons=icons,
        available_blocks=blocks,
    )

    assert result["kind"] == "format"
    assert result["version"] == 1
    assert len(result["format_fingerprint"]) == 64
    assert "fingerprint" not in result["spec"]
    assert store.next_version("format", "cvc-interior") == 2
    assert store.inventory("asset")[("cvc-title", 1)]["spec"]["intrinsic"] == {
        "pages": 1,
        "trim": "6x9",
        "width_points": 432.0,
        "height_points": 648.0,
        "crop_box_explicit": False,
        "fonts": [{"postscript_name": "F1", "embedded": True}],
    }


def test_definition_versions_never_overwrite_and_blob_corruption_fails_closed(tmp_path):
    store = FormatV2Store(tmp_path / "v2")
    raw = (ROOT / "assets" / "fonts" / "ComicNeue-Regular.ttf").read_bytes()
    one = store.import_font("body-font", "Body one", raw)
    first_path = tmp_path / "v2" / "definitions" / "font" / "body-font" / "v00000001.json"
    original_definition = first_path.read_bytes()

    two = store.import_font("body-font", "Body two", raw)
    assert two["version"] == 2
    assert first_path.read_bytes() == original_definition
    assert store.get("font", "body-font", 1)["label"] == "Body one"

    blob_path = store.blob_path("font", "body-font", one["version"])
    blob_path.write_bytes(b"damaged")
    with pytest.raises(StudioError) as error:
        store.read_blob("font", "body-font", one["version"])
    assert error.value.code == "format_store_corrupt"


def test_store_rejects_unsafe_ids_and_missing_versions(tmp_path):
    store = FormatV2Store(tmp_path / "v2")
    raw = (ROOT / "assets" / "fonts" / "ComicNeue-Regular.ttf").read_bytes()
    with pytest.raises(StudioError) as unsafe:
        store.import_font("../font", "Unsafe", raw)
    assert unsafe.value.code == "invalid_format_store_id"

    with pytest.raises(StudioError) as missing:
        store.get("font", "missing", 1)
    assert missing.value.code == "format_store_missing"


def test_format_activation_is_separate_version_bound_and_reversible(tmp_path):
    store = FormatV2Store(tmp_path / "v2")
    font = store.import_font(
        "comic-neue", "Comic Neue",
        (ROOT / "assets" / "fonts" / "ComicNeue-Regular.ttf").read_bytes(),
    )
    title = store.import_title_pdf("cvc-title", "CVC title", "6x9", _title_pdf())
    block = {
        ("sound-map", 1): {"spec": {
            "size": "full",
            "assets": {
                "icons": [{"id": "apple", "version": 1}],
                "fonts": [{"id": "comic-neue", "version": font["version"]}],
            },
        }}
    }
    record = store.publish_format(
        "cvc-interior", "CVC Interior",
        _format(font["version"], title["version"]),
        available_icons={("apple", 1)}, available_blocks=block,
    )

    assert store.activation("cvc-interior", 1) is None
    with pytest.raises(StudioError) as unproved:
        store.set_enabled("cvc-interior", 1, True)
    assert unproved.value.code == "format_needs_proof"

    receipt = store.write_activation(
        "cvc-interior", 1,
        definition_sha256=record["sha256"],
        format_fingerprint=record["format_fingerprint"],
        implementation_sha256="a" * 64,
        report={"trims": {"6x9": {"pages": 24, "ok": True}}},
    )
    assert receipt["enabled"] is True
    assert store.set_enabled("cvc-interior", 1, False)["enabled"] is False
    assert store.set_enabled("cvc-interior", 1, True)["enabled"] is True
    assert store.get("format", "cvc-interior", 1)["sha256"] == record["sha256"]

    with pytest.raises(StudioError) as changed:
        store.write_activation(
            "cvc-interior", 1,
            definition_sha256="b" * 64,
            format_fingerprint=record["format_fingerprint"],
            implementation_sha256="a" * 64,
            report={},
        )
    assert changed.value.code == "invalid_format_activation"


def test_removed_format_version_is_never_reused(tmp_path):
    store = FormatV2Store(tmp_path / "v2")
    font = store.import_font(
        "comic-neue", "Comic Neue",
        (ROOT / "assets" / "fonts" / "ComicNeue-Regular.ttf").read_bytes(),
    )
    title = store.import_title_pdf("cvc-title", "CVC title", "6x9", _title_pdf())
    blocks = {("sound-map", 1): {"spec": {
        "size": "full", "assets": {
            "icons": [{"id": "apple", "version": 1}],
            "fonts": [{"id": "comic-neue", "version": font["version"]}],
        },
    }}}
    first = store.publish_format(
        "cvc-interior", "CVC Interior", _format(font["version"], title["version"]),
        available_icons={("apple", 1)}, available_blocks=blocks,
    )
    with pytest.raises(StudioError) as not_approved:
        store.delete_format("cvc-interior", 1)
    assert not_approved.value.code == "format_delete_not_approved"
    assert store.delete_format("cvc-interior", 1, approved=True) is True
    assert store.delete_format("cvc-interior", 1, approved=True) is False
    assert store.next_version("format", "cvc-interior") == 2

    second = store.publish_format(
        "cvc-interior", "CVC Interior revised",
        _format(font["version"], title["version"]),
        available_icons={("apple", 1)}, available_blocks=blocks,
    )
    assert (first["version"], second["version"]) == (1, 2)


def test_interrupted_format_delete_fails_closed_and_resumes(tmp_path):
    store = FormatV2Store(tmp_path / "v2")
    font = store.import_font(
        "comic-neue", "Comic Neue",
        (ROOT / "assets" / "fonts" / "ComicNeue-Regular.ttf").read_bytes(),
    )
    title = store.import_title_pdf("cvc-title", "CVC title", "6x9", _title_pdf())
    blocks = {("sound-map", 1): {"spec": {
        "size": "full", "assets": {
            "icons": [{"id": "apple", "version": 1}],
            "fonts": [{"id": "comic-neue", "version": font["version"]}],
        },
    }}}
    record = store.publish_format(
        "cvc-interior", "CVC Interior",
        _format(font["version"], title["version"]),
        available_icons={("apple", 1)}, available_blocks=blocks,
    )
    store.write_activation(
        "cvc-interior", 1,
        definition_sha256=record["sha256"],
        format_fingerprint=record["format_fingerprint"],
        implementation_sha256="a" * 64,
        report={},
    )
    other = store.publish_format(
        "other-interior", "Other Interior",
        _format(font["version"], title["version"]),
        available_icons={("apple", 1)}, available_blocks=blocks,
    )

    marker = store.root / "tombstones/format/cvc-interior/v00000001.json"
    marker.parent.mkdir(parents=True)
    marker.write_text(json.dumps({
        "schema": 1, "kind": "format", "id": "cvc-interior",
        "version": 1, "definition_sha256": "f" * 64,
    }), encoding="utf-8")
    with pytest.raises(StudioError) as mismatched:
        store.list("format")
    assert mismatched.value.code == "format_store_corrupt"
    marker.write_text(json.dumps({
        "schema": 1, "kind": "format", "id": "cvc-interior",
        "version": 1, "definition_sha256": record["sha256"],
    }), encoding="utf-8")

    assert [item["id"] for item in store.list("format")] == [other["id"]]
    for read in (
        lambda: store.get("format", "cvc-interior", 1),
        lambda: store.activation("cvc-interior", 1),
    ):
        with pytest.raises(StudioError) as hidden:
            read()
        assert hidden.value.code == "format_store_missing"

    assert store.deletion_interrupted("cvc-interior", 1) is True
    assert store.delete_format("cvc-interior", 1, approved=True) is True
    assert store.delete_format("cvc-interior", 1, approved=True) is False
    assert [item["id"] for item in store.list("format")] == [other["id"]]
    assert store.next_version("format", "cvc-interior") == 2
    assert not (store.root / "activations/format/cvc-interior/v00000001.json").exists()

    replacement = store.publish_format(
        "cvc-interior", "CVC Interior revised",
        _format(font["version"], title["version"]),
        available_icons={("apple", 1)}, available_blocks=blocks,
    )
    assert replacement["version"] == 2
