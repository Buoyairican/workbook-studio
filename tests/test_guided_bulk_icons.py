"""Bulk icon importing is filename-driven, partial, and version safe."""
from __future__ import annotations

import pytest

from test_workbook_webapp import request, running_app
from workbook_studio.definitions import default_registry
from workbook_studio.guided_imports import icon_identity_from_filename
from workbook_studio.guided_manager import GuidedManager
from workbook_studio.models import StudioError


SVG = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/></svg>'


def test_icon_identity_is_derived_from_filename():
    assert icon_identity_from_filename("apple-something.svg") == (
        "apple-something", "Apple Something", ("apple", "something"),
    )
    assert icon_identity_from_filename(r"folder\My_happy-face.SVG") == (
        "my-happy-face", "My Happy Face", ("my", "happy", "face"),
    )
    assert icon_identity_from_filename("10-stars.svg")[:2] == ("icon-10-stars", "10 Stars")
    assert icon_identity_from_filename("con.svg")[:2] == ("icon-con", "Con")
    long_id, _, long_keywords = icon_identity_from_filename("a" * 64 + ".svg")
    assert len(long_id) == 64 and len(long_keywords[0]) == 40
    with pytest.raises(StudioError, match="not an SVG"):
        icon_identity_from_filename("apple.png")


def test_bulk_api_imports_valid_files_reports_bad_files_and_versions(tmp_path, monkeypatch):
    proofs = []
    monkeypatch.setattr(
        GuidedManager, "_proof_components",
        staticmethod(lambda definitions, specs, pack, credits: proofs.append(
            (tuple(pack.ids), tuple(item["id"] for item in credits)),
        )),
    )
    with running_app(tmp_path / "books") as base:
        token = request(base, "/api/session")[1]["token"]
        payload = {
            "files": [
                {"filename": "apple-something.svg", "svg": SVG},
                {"filename": "not-an-icon.png", "svg": "not svg"},
            ],
            "license": "LicenseRef-UserOwned",
            "attribution": "",
            "source": "My drawings",
        }
        status, result = request(
            base, "/api/library/icons/bulk", method="POST", token=token, data=payload,
        )
        assert status == 200
        assert result["imported"] == [{
            "id": "apple-something", "label": "Apple Something", "version": 1,
            "active": True, "new_version": False,
        }]
        assert result["failed"][0]["filename"] == "not-an-icon.png"
        assert "not an SVG" in result["failed"][0]["message"]
        assert proofs == [(('apple-something',), ('apple-something',))]

        status, again = request(
            base, "/api/library/icons/bulk", method="POST", token=token,
            data={**payload, "files": [payload["files"][0]]},
        )
        assert status == 200
        assert again["imported"][0]["version"] == 2
        assert again["imported"][0]["new_version"] is True

        catalog = request(base, "/api/library")[1]
        versions = [(item["id"], item["version"], item["label"])
                    for item in catalog["icons"]]
        assert versions == [
            ("apple-something", 1, "Apple Something"),
            ("apple-something", 2, "Apple Something"),
        ]
        assert any(item["id"] == "apple" and item["read_only"]
                   for item in catalog["built_in_icons"])


def test_bulk_duplicate_generated_ids_are_reported_without_losing_first(tmp_path, monkeypatch):
    monkeypatch.setattr(GuidedManager, "_proof_components", staticmethod(lambda *args: None))
    with running_app(tmp_path / "books") as base:
        token = request(base, "/api/session")[1]["token"]
        status, result = request(
            base, "/api/library/icons/bulk", method="POST", token=token,
            data={
                "files": [
                    {"filename": "happy-face.svg", "svg": SVG},
                    {"filename": "happy_face.svg", "svg": SVG},
                ],
                "license": "LicenseRef-UserOwned", "attribution": "", "source": "",
            },
        )
        assert status == 200
        assert [item["id"] for item in result["imported"]] == ["happy-face"]
        assert result["failed"][0]["code"] == "duplicate_bulk_icon"


def test_uploaded_icon_cannot_shadow_a_built_in_lucide_id(tmp_path, monkeypatch):
    monkeypatch.setattr(GuidedManager, "_proof_components", staticmethod(lambda *args: None))
    books = tmp_path / "books"
    with running_app(books) as base:
        token = request(base, "/api/session")[1]["token"]
        status, result = request(
            base, "/api/library/icons/bulk", method="POST", token=token,
            data={
                "files": [
                    {"filename": "apple.svg", "svg": SVG},
                    {"filename": "my-berry.svg", "svg": SVG},
                ],
                "license": "LicenseRef-UserOwned", "attribution": "", "source": "",
            },
        )
        assert status == 200
        assert [item["id"] for item in result["imported"]] == ["my-berry"]
        assert result["failed"] == [{
            "filename": "apple.svg",
            "code": "library_name_reserved",
            "message": "'apple' is already a built-in Lucide icon.",
            "details": ["Rename the SVG file so the uploaded icon has its own name."],
        }]

    manager = GuidedManager(books, default_registry())
    colliding = {
        "id": "apple", "label": "Apple", "keywords": ["fruit"],
        "license": "LicenseRef-UserOwned", "attribution": "", "source": "",
        "svg": SVG,
    }
    with pytest.raises(StudioError) as error:
        manager.publish("icon", "apple", "Apple", colliding)
    assert error.value.code == "library_name_reserved"
