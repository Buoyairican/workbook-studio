from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

from test_workbook_webapp import request, running_app


ROOT = Path(__file__).resolve().parents[1]


def _raw(base, path, content, *, token=None, content_type="application/octet-stream"):
    headers = {"Content-Type": content_type}
    if token:
        headers["X-Studio-Token"] = token
    outgoing = urllib.request.Request(
        base + path, data=content, method="POST", headers=headers,
    )
    try:
        with urllib.request.urlopen(outgoing, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_font_upload_uses_raw_bytes_and_returns_immutable_version(tmp_path):
    raw = (ROOT / "assets" / "fonts" / "ComicNeue-Regular.ttf").read_bytes()
    with running_app(tmp_path / "books") as base:
        token = request(base, "/api/session")[1]["token"]
        path = "/api/library/v2/fonts?id=my-body-font&label=My%20Body%20Font"
        first_status, first = _raw(base, path, raw, token=token, content_type="font/ttf")
        second_status, second = _raw(base, path, raw, token=token, content_type="font/ttf")

    assert first_status == second_status == 200
    assert (first["version"], second["version"]) == (1, 2)
    assert first["spec"]["blob"] == second["spec"]["blob"]


def test_binary_uploads_keep_csrf_and_asset_validation_boundaries(tmp_path):
    raw = (ROOT / "assets" / "fonts" / "ComicNeue-Regular.ttf").read_bytes()
    with running_app(tmp_path / "books") as base:
        token = request(base, "/api/session")[1]["token"]
        denied_status, _ = _raw(
            base, "/api/library/v2/fonts?id=font&label=Font", raw,
            content_type="font/ttf",
        )
        invalid_status, invalid = _raw(
            base, "/api/library/v2/title-pdfs?id=title&label=Title&trim=6x9",
            b"not a pdf", token=token, content_type="application/pdf",
        )
    assert denied_status == 403
    assert invalid_status == 400
    assert invalid["error"]["code"] == "invalid_title_pdf"
