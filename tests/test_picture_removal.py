"""Pictures can be removed one by one or many at once, never while in use."""
from __future__ import annotations

from workbook_studio.definitions import default_registry
from workbook_studio.guided_manager import GuidedManager

import test_picture_assets as pictures
from test_workbook_webapp import request, running_app


def _library(root):
    manager = GuidedManager(root, default_registry())
    manager.publish_bulk_pictures(
        [{"filename": f"{name}.png", "png": pictures._png()} for name in ("bag", "cat", "hat")],
        license="LicenseRef-UserOwned")
    # An old-style block with no picture list, and one that uses the cat.
    manager.store.publish("block", "old-block", "Old Block", {
        "schema_version": 1, "id": "old-block", "version": 1, "label": "Old Block",
        "assets": {"icons": [], "fonts": []}})
    manager.store.publish("block", "cat-block", "Cat Block", {
        "schema_version": 2, "id": "cat-block", "version": 1, "label": "Cat Block",
        "assets": {"icons": [], "pictures": [{"id": "cat", "version": 1}], "fonts": []}})
    return manager


def test_old_blocks_without_pictures_do_not_block_removal(tmp_path):
    manager = _library(tmp_path / "books")
    assert manager.delete_picture("bag", 1) is True


def test_bulk_removal_removes_free_pictures_and_keeps_those_in_use(tmp_path):
    _library(tmp_path / "books")
    with running_app(tmp_path / "books") as app:
        token = request(app, "/api/session")[1]["token"]
        status, result = request(app, "/api/library/pictures/bulk-delete", method="POST",
                                 token=token, data={"items": [
                                     {"id": "bag", "version": 1}, {"id": "cat", "version": 1},
                                     {"id": "hat", "version": 1}]})
        assert status == 200
        assert [item["id"] for item in result["removed"]] == ["bag", "hat"]
        assert [item["id"] for item in result["failed"]] == ["cat"]
        assert "Cat Block" in result["failed"][0]["message"]
        status, library = request(app, "/api/library", token=token)
        assert [item["id"] for item in library["pictures"]] == ["cat"]
        status, _ = request(app, "/api/library/pictures/bulk-delete", method="POST",
                            token=token, data={"items": "all"})
        assert status == 400


def test_bulk_removal_works_for_blocks_and_icons(tmp_path):
    manager = _library(tmp_path / "books")
    manager.store.publish("block", "spare-block", "Spare Block", {
        "schema_version": 2, "id": "spare-block", "version": 1, "label": "Spare Block",
        "assets": {"icons": [], "pictures": [], "fonts": []}})
    with running_app(tmp_path / "books") as app:
        token = request(app, "/api/session")[1]["token"]
        status, result = request(app, "/api/library/blocks/bulk-delete", method="POST",
                                 token=token, data={"items": [
                                     {"id": "spare-block", "version": 1},
                                     {"id": "old-block", "version": 1}]})
        assert status == 200
        assert sorted(item["id"] for item in result["removed"]) == ["old-block", "spare-block"]
        status, library = request(app, "/api/library", token=token)
        assert [item["id"] for item in library["blocks"]] == ["cat-block"]
        status, result = request(app, "/api/library/icons/bulk-delete", method="POST",
                                 token=token, data={"items": [{"id": "nope", "version": 1}]})
        assert status == 200 and [item["id"] for item in result["failed"]] == ["nope"]
        status, _ = request(app, "/api/library/formats/bulk-delete", method="POST",
                            token=token, data={"items": [{"id": "x", "version": 1}]})
        assert status == 400
