"""PNG picture uploads and exact-version previews stay behind Studio's guard."""
from __future__ import annotations

import base64
from io import BytesIO
import json
import urllib.error
import urllib.request

from PIL import Image, ImageDraw

from test_workbook_webapp import request, running_app


def _png() -> bytes:
    stream = BytesIO()
    image = Image.new("RGBA", (1254, 1254), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((180, 150, 1074, 1110), fill=(255, 255, 255, 255),
                 outline=(0, 0, 0, 255), width=28)
    draw.polygon(((300, 300), (385, 90), (500, 300)), fill=(255, 255, 255, 255),
                 outline=(0, 0, 0, 255))
    draw.polygon(((754, 300), (869, 90), (954, 300)), fill=(255, 255, 255, 255),
                 outline=(0, 0, 0, 255))
    image.save(stream, format="PNG")
    return stream.getvalue()


def test_picture_upload_normalizes_real_png_and_preview_is_exact(tmp_path):
    encoded = "data:image/png;base64," + base64.b64encode(_png()).decode("ascii")
    payload = {
        "files": [{"filename": "cvc-cat.png", "png": encoded}],
        "license": "LicenseRef-UserOwned", "attribution": "", "source": "test",
    }
    with running_app(tmp_path / "books") as base:
        token = request(base, "/api/session")[1]["token"]
        assert request(base, "/api/library/pictures/bulk", method="POST", data=payload)[0] == 403
        status, result = request(
            base, "/api/library/pictures/bulk", method="POST", token=token, data=payload,
        )
        assert status == 200, result
        assert result["failed"] == []
        imported = result["imported"][0]
        assert (imported["id"], imported["label"], imported["version"]) == (
            "cvc-cat", "Cvc Cat", 1,
        )

        catalog = request(base, "/api/library")[1]
        assert [(item["id"], item["version"]) for item in catalog["pictures"]] == [
            ("cvc-cat", 1),
        ]
        assert any(item["id"] == "cvc-cat" for item in catalog["format_v2"]["pictures"])

        with urllib.request.urlopen(
            base + "/api/library/pictures/cvc-cat/1/preview", timeout=10,
        ) as response:
            raw = response.read()
            assert response.headers["Content-Type"].startswith("image/png")
            assert response.headers["Cache-Control"] == "no-store"
            assert response.headers["X-Content-Type-Options"] == "nosniff"
        with Image.open(BytesIO(raw)) as preview:
            assert preview.size == (1024, 1024)
            assert preview.mode == "RGBA"

        status, disabled = request(
            base, "/api/library/pictures/cvc-cat/1/enabled",
            method="POST", token=token, data={"enabled": False},
        )
        assert status == 200 and disabled["active"] is False
        catalog = request(base, "/api/library")[1]
        assert catalog["pictures"][0]["enabled"] is False
        assert catalog["format_v2"]["pictures"] == []
        assert request(
            base, "/api/library/pictures/cvc-cat/1/enabled",
            method="POST", token=token, data={"enabled": True},
        )[1]["active"] is True
        assert request(
            base, "/api/library/pictures/cvc-cat/1",
            method="DELETE", token=token,
        ) == (200, {"removed": True})
        assert request(base, "/api/library")[1]["pictures"] == []


def test_picture_preview_refuses_non_picture_asset(tmp_path):
    with running_app(tmp_path / "books") as base:
        outgoing = urllib.request.Request(
            base + "/api/library/pictures/missing/1/preview", method="GET",
        )
        try:
            urllib.request.urlopen(outgoing, timeout=10)
        except urllib.error.HTTPError as error:
            assert error.code in {400, 404}
            body = json.loads(error.read())
            assert body["error"]["code"] in {
                "format_definition_not_found", "format_store_definition_missing",
                "format_store_missing",
            }
        else:  # pragma: no cover - a missing exact version must never resolve
            raise AssertionError("missing picture unexpectedly returned a preview")
