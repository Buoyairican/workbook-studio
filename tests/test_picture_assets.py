"""Workbook pictures are safe, normalized, printable, and immutable."""
from __future__ import annotations

import base64
import io
from pathlib import Path

import pytest
from PIL import Image, PngImagePlugin

from workbook_studio.definitions import default_registry
from workbook_studio.format_v2_store import FormatV2Store
from workbook_studio.guided_imports import picture_identity_from_filename
from workbook_studio.guided_manager import GuidedManager
from workbook_studio.models import StudioError
from workbook_studio.picture_assets import (
    MAX_PICTURE_BYTES,
    PictureValidationError,
    normalize_picture,
)


def _png(size=(1254, 900), *, opaque_background=False, faint=False,
         metadata=False) -> bytes:
    background = (255, 255, 255, 255) if opaque_background else (0, 0, 0, 0)
    image = Image.new("RGBA", size, background)
    color = (250, 250, 250, 80) if faint else (15, 15, 15, 255)
    # A simple non-bulky spot picture with transparent space around it.
    for y in range(size[1] // 4, 3 * size[1] // 4):
        for x in range(size[0] // 3, 2 * size[0] // 3):
            image.putpixel((x, y), color)
    output = io.BytesIO()
    pnginfo = PngImagePlugin.PngInfo()
    if metadata:
        pnginfo.add_text("unsafe-user-comment", "must not survive")
    image.save(output, format="PNG", pnginfo=pnginfo)
    image.close()
    return output.getvalue()


def _assert_code(code: str, call) -> None:
    with pytest.raises(PictureValidationError) as error:
        call()
    assert error.value.code == code


def test_picture_is_trimmed_centred_filled_and_metadata_free():
    original = _png(metadata=True)
    result = normalize_picture(original)
    assert result.metadata.source_width_pixels == 1254
    assert result.metadata.source_height_pixels == 900
    # The 418 x 450 drawing loses its empty surround and fills the canvas
    # less a 16px margin, keeping its shape.
    assert result.metadata.rendered_width_pixels == 921
    assert result.metadata.rendered_height_pixels == 992
    assert result.metadata.content_bbox_pixels == (51, 16, 972, 1008)
    assert "low_resolution" in result.metadata.warnings
    assert (result.metadata.canvas_width_pixels,
            result.metadata.canvas_height_pixels) == (1024, 1024)
    assert result.png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"unsafe-user-comment" not in result.png

    decoded = Image.open(io.BytesIO(result.png))
    assert decoded.mode == "RGBA"
    assert decoded.size == (1024, 1024)
    assert decoded.info == {}
    decoded.close()

    small = normalize_picture(_png((512, 512)))
    assert (small.metadata.rendered_width_pixels,
            small.metadata.rendered_height_pixels) == (663, 992)
    left, top, right, bottom = small.metadata.content_bbox_pixels
    assert (top, 1024 - bottom) == (16, 16) and abs(left - (1024 - right)) <= 1


def test_picture_rejects_disguised_opaque_empty_faint_and_oversize_uploads():
    _assert_code("not_png", lambda: normalize_picture(b"not a png"))
    _assert_code("opaque_background", lambda: normalize_picture(_png(opaque_background=True)))

    empty = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    output = io.BytesIO()
    empty.save(output, format="PNG")
    empty.close()
    _assert_code("invisible", lambda: normalize_picture(output.getvalue()))
    _assert_code("no_printable_content", lambda: normalize_picture(_png(faint=True)))
    _assert_code(
        "too_large",
        lambda: normalize_picture(b"\x89PNG\r\n\x1a\n" + b"0" * MAX_PICTURE_BYTES),
    )

    encoded = "data:image/png;base64," + base64.b64encode(_png()).decode("ascii")
    assert normalize_picture(encoded).metadata.media_type == "image/png"
    _assert_code(
        "wrong_media_type",
        lambda: normalize_picture("data:image/jpeg;base64," + encoded.partition(",")[2]),
    )


def test_picture_filename_identity_and_store_are_versioned_with_rights(tmp_path):
    assert picture_identity_from_filename("cvc-happy_cat.PNG") == (
        "cvc-happy-cat", "Cvc Happy Cat", ("cvc", "happy", "cat"),
    )
    with pytest.raises(StudioError, match="not a PNG"):
        picture_identity_from_filename("cat.svg")

    store = FormatV2Store(tmp_path / "v2")
    first = store.import_picture(
        "cvc-cat", "CVC Cat", _png(),
        license="LicenseRef-UserOwned", source="My original drawing",
    )
    second = store.import_picture(
        "cvc-cat", "CVC Cat revised", _png((1024, 1024)),
        license="LicenseRef-UserOwned", source="My original drawing",
    )
    assert (first["version"], second["version"]) == (1, 2)
    assert first["spec"]["purpose"] == "workbook-picture"
    assert first["spec"]["media_type"] == "image/png"
    assert first["spec"]["license"] == {
        "id": "LicenseRef-UserOwned", "attribution": "",
        "source": "My original drawing",
    }
    assert Image.open(io.BytesIO(store.read_blob("asset", "cvc-cat", 1))).size == (1024, 1024)

    with pytest.raises(PictureValidationError) as attribution:
        store.import_picture(
            "other-cat", "Other cat", _png(),
            license="CC-BY-4.0", attribution="",
        )
    assert attribution.value.code == "attribution_required"


def test_manager_bulk_import_is_partial_and_catalogued_for_blocks_and_formats(tmp_path):
    manager = GuidedManager(tmp_path / "books", default_registry())
    result = manager.publish_bulk_pictures(
        [
            {"filename": "cat.png", "png": _png()},
            {"filename": "not-png.svg", "png": _png()},
        ],
        license="LicenseRef-UserOwned", source="My drawings",
    )
    assert [(item["id"], item["version"]) for item in result["imported"]] == [("cat", 1)]
    assert result["failed"][0]["code"] == "unsupported_picture_file"
    assets = manager.block_lab_assets()
    assert assets["pictures"] == [{
        "id": "cat", "version": 1, "label": "Cat", "source": "uploaded",
        "media_type": "image/png", "width_px": 1024, "height_px": 1024,
    }]
    catalog = manager.catalog()
    assert [(item["id"], item["version"]) for item in catalog["pictures"]] == [("cat", 1)]
    assert [(item["id"], item["version"])
            for item in catalog["format_v2"]["pictures"]] == [("cat", 1)]


def test_picture_disable_preserves_existing_resolution_and_remove_checks_dependencies(tmp_path):
    manager = GuidedManager(tmp_path / "books", default_registry())
    manager.publish_bulk_pictures(
        [{"filename": "cat.png", "png": _png()}],
        license="LicenseRef-UserOwned",
    )
    block = manager.store.publish("block", "cat-block", "Cat Block", {
        "schema_version": 2, "id": "cat-block", "version": 1,
        "label": "Cat Block", "assets": {
            "icons": [], "pictures": [{"id": "cat", "version": 1}], "fonts": [],
        },
    })

    disabled = manager.set_picture_enabled("cat", 1, False)
    assert disabled["enabled"] is False
    assert manager.format_store.read_blob("asset", "cat", 1).startswith(b"\x89PNG")
    assert manager.block_lab_assets()["pictures"] == []
    assert manager.block_lab_assets(include_disabled=True)["pictures"][0]["id"] == "cat"
    catalog = manager.catalog()
    assert catalog["pictures"][0]["active"] is False
    assert catalog["format_v2"]["pictures"] == []
    assert not any(item["id"] == "cat" for item in catalog["format_v2"]["assets"])

    with pytest.raises(StudioError) as used:
        manager.delete_picture("cat", 1)
    assert used.value.code == "library_definition_in_use"

    manager.store.delete("block", block["id"], block["version"], approved=True)
    assert manager.delete_picture("cat", 1) is True
    assert manager.delete_picture("cat", 1) is False
    imported = manager.publish_bulk_pictures(
        [{"filename": "cat.png", "png": _png()}],
        license="LicenseRef-UserOwned",
    )["imported"][0]
    assert imported["version"] == 2
    assert manager.set_picture_enabled("cat", 2, True)["active"] is True


def test_real_user_cat_picture_normalizes_when_fixture_is_present():
    sample = Path(__file__).resolve().parents[1] / "ChatGPT Image Sep 20, 2026, 05_17_08 PM.png"
    if not sample.is_file():
        pytest.skip("The user's local acceptance picture is not part of a clean checkout.")
    result = normalize_picture(sample.read_bytes())
    assert result.metadata.source_width_pixels == 1254
    assert result.metadata.source_height_pixels == 1254
    # The cat keeps its shape and is centred, filling the canvas height.
    assert result.metadata.rendered_width_pixels == 651
    assert result.metadata.rendered_height_pixels == 992
    assert result.metadata.content_bbox_pixels == (186, 16, 837, 1008)
    assert result.metadata.warnings == ()
