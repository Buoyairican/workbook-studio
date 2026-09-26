"""Block Lab exposes deterministic prompts and stores only checked packages."""
from __future__ import annotations

import base64
import json

import pytest

from test_workbook_webapp import request, running_app
from test_picture_library_api import _png
from workbook_studio.block_packages import validate_block_package
from workbook_studio.definitions import default_registry
from workbook_studio.guided_manager import GuidedManager
from workbook_studio.models import StudioError


def simple_package(*, version: int = 1, size: str = "one_third") -> dict:
    return {
        "schema_version": 2,
        "kind": "workbook-block",
        "id": "feeling-words",
        "version": version,
        "label": "Feeling Words",
        "order": 100,
        "size": size,
        "content_prompt": "Ask the child to write one word for the feeling.",
        "content_schema": {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "additionalProperties": False,
            "required": ["instruction"],
            "properties": {
                "instruction": {"type": "string", "minLength": 1, "maxLength": 100},
            },
        },
        "assets": {"icons": [], "fonts": []},
        "layout": {
            "type": "stack",
            "style": {"border": "none", "padding": "md", "gap": "sm"},
            "children": [
                {"type": "text", "source": "instruction",
                 "style": {"font_size": "heading"}},
                {"type": "writing_lines", "count": 3, "line_style": "solid"},
            ],
        },
        "rules": {
            "answer": {"type": "open_response", "text": "Open response."},
            "assertions": [{"type": "nonblank", "field": "instruction"}],
        },
        "fixtures": {
            "minimum": {"instruction": "Name the feeling."},
            "normal": {"instruction": "Write one word that describes this feeling."},
            "maximum": {"instruction": "W" * 100},
        },
    }


def test_block_lab_prompt_and_package_import_api(tmp_path, monkeypatch):
    monkeypatch.setattr(
        GuidedManager, "_proof_block_package",
        staticmethod(lambda package, **_: {"trims": {"6x9": {}, "8.5x11": {}},
                                      "fixture": "maximum"}),
    )
    books = tmp_path / "books"
    with running_app(books) as base:
        token = request(base, "/api/session")[1]["token"]
        status, prompt = request(
            base, "/api/library/blocks/prompt", method="POST", token=token,
            data={
                "id": "feeling-words", "label": "Feeling Words",
                "size": "one_third",
                "goal": "The child writes the emotion shown by a face.",
                "trims": ["6x9", "8.5x11"],
            },
        )
        assert status == 200
        assert prompt["version"] == 1
        assert "printable content box 5.000 x 8.200 in" in prompt["prompt"]
        assert "one_third" in prompt["prompt"]
        assert "apple@1" in prompt["prompt"]
        assert "Return only one valid JSON object" in prompt["prompt"]

        fenced = "```json\n" + json.dumps(simple_package()) + "\n```"
        status, record = request(
            base, "/api/library/blocks/import-package", method="POST", token=token,
            data={"package": fenced},
        )
        assert status == 200
        assert record["id"] == "feeling-words"
        assert record["version"] == 1
        assert record["enabled"] is False
        assert record["active"] is False
        assert record["package"]["size"] == "one_third"
        assert record["package"]["units"] == 5

        catalog = request(base, "/api/library")[1]
        saved = next(item for item in catalog["blocks"] if item["id"] == "feeling-words")
        assert saved["spec"]["schema_version"] == 2
        assert saved["enabled"] is False
        assert saved["schema"] == 2
        assert saved["proof"] == {
            "schema": 1,
            "kind": "workbook-block-private-proof",
            "package_fingerprint": record["package"]["fingerprint"],
            "implementation_sha256": saved["proof"]["implementation_sha256"],
            "report": {"trims": {"6x9": {}, "8.5x11": {}},
                       "fixture": "maximum"},
        }
        assert len(saved["proof"]["implementation_sha256"]) == 64

        # The next prompt pins the immutable next version; the AI cannot
        # accidentally overwrite version one.
        status, second = request(
            base, "/api/library/blocks/prompt", method="POST", token=token,
            data={
                "id": "feeling-words", "label": "Feeling Words",
                "size": "full", "goal": "Create a larger revision.",
                "trims": ["6x9"],
            },
        )
        assert status == 200 and second["version"] == 2

    # The evidence survives restart and is checked against both the exact
    # package bytes and the current implementation of the private proof.
    restarted = GuidedManager(books, default_registry())
    assert restarted.verified_block_package("feeling-words", 1).fingerprint == (
        saved["proof"]["package_fingerprint"]
    )
    restarted.implementation_sha256 = "0" * 64
    with pytest.raises(StudioError) as error:
        restarted.verified_block_package("feeling-words", 1)
    assert error.value.code == "block_package_needs_retest"

    restarted.implementation_sha256 = saved["proof"]["implementation_sha256"]
    definition_path = (
        restarted.store.root
        / "definitions/block/feeling-words/v00000001.json"
    )
    definition = json.loads(definition_path.read_text(encoding="utf-8"))
    definition["spec"]["content_prompt"] = "Changed after the private proof."
    definition_path.write_text(json.dumps(definition), encoding="utf-8")
    with pytest.raises(StudioError) as error:
        restarted.verified_block_package("feeling-words", 1)
    assert error.value.code == "block_package_needs_retest"


def test_block_lab_returns_field_and_package_diagnostics(tmp_path):
    with running_app(tmp_path / "books") as base:
        token = request(base, "/api/session")[1]["token"]
        status, error = request(
            base, "/api/library/blocks/prompt", method="POST", token=token,
            data={"id": "Bad ID", "label": "Bad", "size": "half",
                  "goal": "x", "trims": ["6x9"]},
        )
        assert status == 400
        assert error["error"]["code"] in {"invalid_library_id", "invalid_block_prompt_input"}

        status, error = request(
            base, "/api/library/blocks/import-package", method="POST", token=token,
            data={"package": '{"schema_version":2,"kind":"python-plugin"}'},
        )
        assert status == 400
        assert error["error"]["code"] == "invalid_block_package"
        assert any("$.kind" in detail or "$:" in detail
                   for detail in error["error"]["details"])


def test_block_lab_prompt_accepts_uploaded_picture(tmp_path):
    """Picture metadata must not leak into the prompt builder's asset schema."""
    encoded = "data:image/png;base64," + base64.b64encode(_png()).decode("ascii")
    with running_app(tmp_path / "books") as base:
        token = request(base, "/api/session")[1]["token"]
        status, uploaded = request(
            base, "/api/library/pictures/bulk", method="POST", token=token,
            data={
                "files": [{"filename": "cvc-cat.png", "png": encoded}],
                "license": "LicenseRef-UserOwned", "attribution": "", "source": "test",
            },
        )
        assert status == 200, uploaded
        assert uploaded["failed"] == []

        status, result = request(
            base, "/api/library/blocks/prompt", method="POST", token=token,
            data={
                "id": "cvc-sound-boxes", "label": "CVC Sound Boxes",
                "size": "one_third", "goal": "Say the word and write one letter per box.",
                "trims": ["6x9", "8.5x11"],
            },
        )
        assert status == 200, result
        assert result["picture_count"] == 1
        assert "cvc-cat@1" in result["prompt"]


def test_private_block_proof_catches_real_slot_overflow():
    manifest = simple_package(size="one_fifth")
    manifest["layout"]["children"][1]["count"] = 12
    package = validate_block_package(manifest, available_icons=set(), available_fonts=set())
    with pytest.raises(StudioError, match="does not print well") as error:
        GuidedManager._proof_block_package(package)
    assert error.value.code == "block_package_overflow"
    assert "any reader age" in error.value.message
    assert any(detail.startswith("Ages 7-9 on 6x9:") and "does not fit" in detail
               for detail in error.value.details)
