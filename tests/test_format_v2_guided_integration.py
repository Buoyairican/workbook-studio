"""Book Format V2 is exposed only through its proved Guided/API lifecycle."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from test_workbook_webapp import request, running_app
from workbook_studio.block_packages import validate_block_package
from workbook_studio.definitions import default_registry
from workbook_studio.format_v2_catalog import (
    format_v2_inventories, format_v2_proof_implementation_fingerprint,
)
from workbook_studio.guided_manager import GuidedManager
from workbook_studio.models import StudioError


def _ref(identifier: str, version: int = 1) -> dict:
    return {"id": identifier, "version": version}


def _block_payload() -> dict:
    return {
        "schema_version": 2,
        "kind": "workbook-block",
        "id": "quick-write",
        "version": 1,
        "label": "Quick Write",
        "order": 10,
        "size": "full",
        "content_prompt": "Write one child-friendly instruction.",
        "content_schema": {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "additionalProperties": False,
            "required": ["instruction"],
            "properties": {
                "instruction": {
                    "type": "string", "minLength": 1, "maxLength": 80,
                },
            },
        },
        "assets": {"icons": [], "fonts": []},
        "layout": {
            "type": "stack",
            "style": {"border": "none", "padding": "sm", "gap": "sm"},
            "children": [
                {"type": "text", "source": "instruction",
                 "style": {"font_size": "body"}},
                {"type": "writing_lines", "count": 3, "line_style": "solid"},
            ],
        },
        "rules": {
            "answer": {"type": "open_response", "text": "Answers will vary."},
            "assertions": [{"type": "nonblank", "field": "instruction"}],
        },
        "fixtures": {
            "minimum": {"instruction": "Write."},
            "normal": {"instruction": "Write one word."},
            "maximum": {"instruction": "W" * 80},
        },
    }


def _format_payload() -> dict:
    return {
        "schema_version": 2,
        "description": "A pinned writing practice format.",
        "supported_trims": ["6x9"],
        "assets": [],
        "icons": [_ref("apple")],
        "fonts": {
            "body": _ref("comic-neue"),
            "heading": _ref("comic-neue"),
        },
        "title_page": {
            "mode": "dynamic", "template": "centered", "show_author": True,
        },
        "page_model": {
            "kind": "vertical-units", "units": 15,
            "slot_padding_pt": 6, "max_slots": 1,
        },
        "blocks": [{"ref": _ref("quick-write"), "allowed_units": [15]}],
        "progression": {
            "mode": "flat", "allocation": "largest-remainder",
            "phases": [{
                "id": "practice", "label": "Practice", "weight": 100,
                "difficulty": 2, "block_ids": ["quick-write"],
            }],
        },
        "theme": {
            "heading_color": "#112233", "rule_color": "#334455",
            "accent_color": "#556677",
        },
    }


def _manager_with_proved_block(root: Path) -> GuidedManager:
    manager = GuidedManager(root, default_registry())
    package = validate_block_package(
        _block_payload(), available_icons=set(), available_fonts=set(),
    )
    manager.store.publish(
        "block", package.id, package.label, package.manifest(),
        proof={
            "schema": 1,
            "kind": "workbook-block-private-proof",
            "package_fingerprint": package.fingerprint,
            "implementation_sha256": manager.implementation_sha256,
            "report": {"trims": {"6x9": {"ok": True}}},
        },
    )
    manager.store.set_enabled("block", package.id, package.version, False)
    return manager


def _publish_unproved_format(manager: GuidedManager) -> dict:
    inventory = format_v2_inventories(manager, manager.format_store)
    return manager.format_store.publish_format(
        "writing-format", "Writing Format", _format_payload(),
        available_icons=inventory["available_icons"],
        available_blocks=inventory["available_blocks"],
        additional_fonts=inventory["available_fonts"],
        additional_assets=inventory["available_assets"],
    )


def _manager_with_uploaded_icon_block(root: Path) -> GuidedManager:
    manager = GuidedManager(root, default_registry())
    icon = {
        "id": "custom-dot", "label": "Custom Dot", "keywords": ["shape"],
        "license": "LicenseRef-UserOwned", "attribution": "", "source": "test",
        "svg": '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/></svg>',
    }
    icon_record = manager.store.publish("icon", "custom-dot", "Custom Dot", icon)
    manager.store.write_activation(
        "icon", "custom-dot", 1,
        definition_sha256=icon_record["sha256"],
        implementation_sha256=manager.implementation_sha256,
    )

    block = _block_payload()
    block["assets"]["icons"] = [_ref("custom-dot")]
    block["layout"]["children"].insert(
        1, {"type": "icon", "icon": "custom-dot", "label": "Custom dot"},
    )
    package = validate_block_package(
        block, available_icons={("custom-dot", 1)}, available_fonts=set(),
    )
    manager.store.publish(
        "block", package.id, package.label, package.manifest(),
        proof={
            "schema": 1,
            "kind": "workbook-block-private-proof",
            "package_fingerprint": package.fingerprint,
            "implementation_sha256": manager.implementation_sha256,
            "report": {"trims": {"6x9": {"ok": True}}},
        },
    )
    manager.store.set_enabled("block", package.id, package.version, False)
    return manager


@pytest.fixture
def fake_format_proof(monkeypatch):
    calls = []

    def prove(category, style):
        calls.append((category.key, style.key))
        return {
            "schema": 1,
            "kind": "book-format-v2-private-proof",
            "category": {"id": category.id, "version": category.version},
            "format_fingerprint": category.runtime.definition.fingerprint,
            "runtime_fingerprint": category.runtime.fingerprint(),
            "proof_implementation_sha256": format_v2_proof_implementation_fingerprint(),
            "fixture": "maximum",
            "trims": {"6x9": {"pages": 2, "summary": "ok"}},
        }

    monkeypatch.setattr("workbook_studio.format_v2_catalog.proof_format", prove)
    return calls


def test_catalog_lists_v2_resources_but_unproved_format_is_not_public(tmp_path):
    manager = _manager_with_proved_block(tmp_path / "books")
    record = _publish_unproved_format(manager)

    library = manager.catalog()
    assert set(library["format_v2"]) == {
        "capabilities", "icons", "pictures", "fonts", "assets", "blocks", "formats",
    }
    assert any(item["id"] == "apple" for item in library["format_v2"]["icons"])
    assert any(item["id"] == "comic-neue" for item in library["format_v2"]["fonts"])
    assert any(item["id"] == "quick-write" for item in library["format_v2"]["blocks"])
    listed = next(item for item in library["format_v2"]["formats"]
                  if item["id"] == record["id"])
    assert listed["enabled"] is False
    assert listed["active"] is False

    registry = manager.registry()
    assert ("writing-format", 1) in registry.categories
    public = manager.public_catalog(registry)
    assert not any(item["id"] == "writing-format" for item in public["categories"])
    assert not any(item["id"] == "format-writing-format" for item in public["styles"])


def test_publish_activates_format_and_disable_only_changes_visibility(
        tmp_path, fake_format_proof):
    manager = _manager_with_proved_block(tmp_path / "books")

    published = manager.publish_format_v2(
        "writing-format", "Writing Format", _format_payload(),
    )

    assert published["enabled"] is True
    assert published["active"] is True
    assert fake_format_proof == [
        (("writing-format", 1), ("format-writing-format", 1)),
    ]
    activation = manager.format_store.activation("writing-format", 1)
    assert activation is not None
    assert activation["enabled"] is True
    assert activation["definition_sha256"] == published["sha256"]
    assert activation["format_fingerprint"] == published["format_fingerprint"]
    assert (activation["report"]["proof_implementation_sha256"]
            == activation["implementation_sha256"])
    registry = manager.registry()
    public = manager.public_catalog(registry)
    assert any(item["id"] == "writing-format" for item in public["categories"])
    assert any(item["id"] == "format-writing-format" for item in public["styles"])
    manager.ensure_available("writing-format", 1)

    definition_path = (
        manager.format_store.root / "definitions" / "format"
        / "writing-format" / "v00000001.json"
    )
    definition_before = definition_path.read_bytes()
    stored_before = manager.format_store.get("format", "writing-format", 1)

    disabled = manager.set_format_v2_enabled("writing-format", 1, False)

    assert disabled["enabled"] is False
    assert disabled["active"] is False
    assert definition_path.read_bytes() == definition_before
    assert manager.format_store.get("format", "writing-format", 1) == stored_before
    hidden = manager.public_catalog(manager.registry())
    assert not any(item["id"] == "writing-format" for item in hidden["categories"])
    assert not any(item["id"] == "format-writing-format" for item in hidden["styles"])


def test_v2_format_api_rejects_bad_payloads_and_controls_public_visibility(
        tmp_path, fake_format_proof):
    root = tmp_path / "books"
    _manager_with_proved_block(root)

    with running_app(root) as base:
        token = request(base, "/api/session")[1]["token"]
        status, library = request(base, "/api/library")
        assert status == 200
        assert "format_v2" in library
        assert any(item["id"] == "quick-write"
                   for item in library["format_v2"]["blocks"])

        for payload in (
            None,
            {"id": "writing-format", "label": "Writing Format"},
            {"id": "writing-format", "label": "Writing Format", "spec": []},
        ):
            status, error = request(
                base, "/api/library/v2/formats", method="POST",
                token=token, data=payload,
            )
            assert status == 400
            assert error["error"]["code"] == "invalid_book_format_v2"

        status, error = request(
            base, "/api/library/v2/formats", method="POST", token=token,
            data={"id": "writing-format", "label": "Writing Format", "spec": {}},
        )
        assert status == 400
        assert error["error"]["code"] == "invalid_book_format_v2"
        assert error["error"]["details"]

        status, published = request(
            base, "/api/library/v2/formats", method="POST", token=token,
            data={
                "id": "writing-format", "label": "Writing Format",
                "spec": _format_payload(),
            },
        )
        assert status == 200, published
        assert published["enabled"] is True and published["active"] is True
        assert any(item["id"] == "writing-format"
                   for item in request(base, "/api/definitions")[1]["categories"])

        for payload in (None, {}, {"enabled": "yes"}, {"enabled": True, "extra": 1}):
            status, error = request(
                base, "/api/library/v2/formats/writing-format/1/enabled",
                method="POST", token=token, data=payload,
            )
            assert status == 400
            assert error["error"]["code"] == "invalid_library_state"

        status, disabled = request(
            base, "/api/library/v2/formats/writing-format/1/enabled",
            method="POST", token=token, data={"enabled": False},
        )
        assert status == 200
        assert disabled["enabled"] is False and disabled["active"] is False
        assert not any(item["id"] == "writing-format"
                       for item in request(base, "/api/definitions")[1]["categories"])

        status, enabled = request(
            base, "/api/library/v2/formats/writing-format/1/enabled",
            method="POST", token=token, data={"enabled": True},
        )
        assert status == 200
        assert enabled["enabled"] is True and enabled["active"] is True
        assert any(item["id"] == "writing-format"
                   for item in request(base, "/api/definitions")[1]["categories"])

    assert fake_format_proof == [
        (("writing-format", 1), ("format-writing-format", 1)),
        (("writing-format", 1), ("format-writing-format", 1)),
    ]


def test_v2_pins_block_deletion_and_resolves_historical_proof_for_existing_book(tmp_path):
    manager = _manager_with_proved_block(tmp_path / "books")
    record = manager.store.get("block", "quick-write", 1)
    # Simulate a package proved by the preceding proof implementation.  New
    # formats must retest it; an already-pinned format must remain resolvable.
    stale = {**record["proof"], "implementation_sha256": "f" * 64}
    path = (manager.store.root / "definitions" / "block" / "quick-write"
            / "v00000001.json")
    payload = {key: value for key, value in record.items()
               if key in {"schema", "kind", "id", "version", "label", "spec", "proof"}}
    payload["proof"] = stale
    from workbook_studio.storage import atomic_write_json
    atomic_write_json(path, payload)

    with pytest.raises(StudioError) as current:
        manager.verified_block_package("quick-write", 1)
    assert getattr(current.value, "code", None) == "block_package_needs_retest"
    assert manager.verified_block_package(
        "quick-write", 1, for_existing=True,
    ).id == "quick-write"

    inventory = format_v2_inventories(
        manager, manager.format_store, include_disabled=True,
    )
    format_record = manager.format_store.publish_format(
        "writing-format", "Writing Format", _format_payload(),
        available_icons=inventory["available_icons"],
        available_blocks=inventory["available_blocks"],
        additional_fonts=inventory["available_fonts"],
        additional_assets=inventory["available_assets"],
    )
    assert format_record["version"] == 1
    with pytest.raises(StudioError) as used:
        manager.delete("block", "quick-write", 1)
    assert getattr(used.value, "code", None) == "library_definition_in_use"


def test_stale_block_can_be_retested_without_changing_its_saved_version(tmp_path, monkeypatch):
    manager = _manager_with_proved_block(tmp_path / "books")
    path = (manager.store.root / "definitions" / "block" / "quick-write"
            / "v00000001.json")
    original = path.read_bytes()
    original_record = manager.store.get("block", "quick-write", 1)

    # A Studio renderer update invalidates the old proof for new formats, but
    # an existing pinned book remains resolvable from the immutable package.
    manager.implementation_sha256 = "0" * 64
    with pytest.raises(StudioError) as stale:
        manager.verified_block_package("quick-write", 1)
    assert stale.value.code == "block_package_needs_retest"
    assert manager.verified_block_package(
        "quick-write", 1, for_existing=True,
    ).id == "quick-write"

    proofs = []
    monkeypatch.setattr(
        manager, "_proof_block_package",
        lambda package, **_: proofs.append(package.id) or {
            "trims": {"6x9": {}, "8.5x11": {}}, "fixture": "maximum",
        },
    )
    retested = manager.retest_block_package("quick-write", 1)

    assert proofs == ["quick-write"]
    assert retested["version"] == 1
    assert retested["active"] is True
    assert retested["available_for_formats"] is True
    assert path.read_bytes() == original
    assert manager.store.get("block", "quick-write", 1)["sha256"] == original_record["sha256"]
    assert manager.store.next_version("block", "quick-write") == 2
    assert manager.verified_block_package("quick-write", 1).id == "quick-write"
    inventory = format_v2_inventories(manager, manager.format_store)
    assert ("quick-write", 1) in inventory["block_packages"]


def test_retest_keeps_exact_older_uploaded_icon_version_resolvable(tmp_path, monkeypatch):
    manager = _manager_with_uploaded_icon_block(tmp_path / "books")
    original = manager.store.get("icon", "custom-dot", 1)
    newer_spec = {**original["spec"], "label": "Custom Dot Updated"}
    newer = manager.store.publish(
        "icon", "custom-dot", "Custom Dot Updated", newer_spec,
    )
    manager.store.write_activation(
        "icon", "custom-dot", newer["version"],
        definition_sha256=newer["sha256"],
        implementation_sha256=manager.implementation_sha256,
    )

    # The prompt catalogue shows only the newest icon version, but the proof
    # boundary must retain the exact v1 dependency pinned by the old block.
    shown = [item for item in manager.block_lab_assets()["icons"]
             if item["id"] == "custom-dot"]
    assert [item["version"] for item in shown] == [2]
    assert ("custom-dot", 1) in manager._block_package_inventory()[0]

    block_path = (manager.store.root / "definitions" / "block" / "quick-write"
                  / "v00000001.json")
    block_document = json.loads(block_path.read_text(encoding="utf-8"))
    block_document["proof"]["implementation_sha256"] = "0" * 64
    from workbook_studio.storage import atomic_write_json
    atomic_write_json(block_path, block_document)
    monkeypatch.setattr(
        manager, "_proof_block_package",
        lambda package, **_: {
            "trims": {"6x9": {}, "8.5x11": {}}, "fixture": "maximum",
        },
    )
    retested = manager.retest_block_package("quick-write", 1)

    assert retested["available_for_formats"] is True
    assert manager.verified_block_package("quick-write", 1).id == "quick-write"


def test_block_retest_api_restores_book_format_picker_eligibility(tmp_path, monkeypatch):
    books = tmp_path / "books"
    manager = _manager_with_proved_block(books)
    path = (manager.store.root / "definitions" / "block" / "quick-write"
            / "v00000001.json")
    document = json.loads(path.read_text(encoding="utf-8"))
    document["proof"]["implementation_sha256"] = "0" * 64
    from workbook_studio.storage import atomic_write_json
    atomic_write_json(path, document)
    monkeypatch.setattr(
        GuidedManager, "_proof_block_package",
        staticmethod(lambda package, **_: {
            "trims": {"6x9": {}, "8.5x11": {}}, "fixture": "maximum",
        }),
    )

    with running_app(books) as base:
        before = request(base, "/api/library")[1]
        assert before["format_v2"]["blocks"] == []
        saved = next(item for item in before["blocks"] if item["id"] == "quick-write")
        assert saved["available_for_formats"] is False

        assert request(
            base, "/api/library/blocks/quick-write/1/retest", method="POST",
        )[0] == 403
        token = request(base, "/api/session")[1]["token"]
        status, result = request(
            base, "/api/library/blocks/quick-write/1/retest",
            method="POST", token=token,
        )
        assert status == 200, result
        assert result["active"] is True
        after = request(base, "/api/library")[1]
        assert [(item["id"], item["version"])
                for item in after["format_v2"]["blocks"]] == [("quick-write", 1)]
        saved = next(item for item in after["blocks"] if item["id"] == "quick-write")
        assert saved["available_for_formats"] is True


def test_v1_category_cannot_shadow_an_installed_v2_format(tmp_path):
    manager = _manager_with_proved_block(tmp_path / "books")
    _publish_unproved_format(manager)
    with pytest.raises(StudioError) as collision:
        manager.publish("category", "writing-format", "Wrong format", {})
    assert getattr(collision.value, "code", None) == "library_name_reserved"


def test_disabled_uploaded_icon_is_historical_only_and_cannot_be_deleted(tmp_path):
    manager = _manager_with_uploaded_icon_block(tmp_path / "books")
    payload = _format_payload()
    payload["icons"] = [_ref("custom-dot")]
    inventory = format_v2_inventories(manager, manager.format_store)
    record = manager.format_store.publish_format(
        "writing-format", "Writing Format", payload,
        available_icons=inventory["available_icons"],
        available_blocks=inventory["available_blocks"],
        additional_fonts=inventory["available_fonts"],
        additional_assets=inventory["available_assets"],
    )

    disabled = manager.set_enabled("icon", "custom-dot", 1, False)

    assert disabled["enabled"] is False
    new_format_inventory = format_v2_inventories(manager, manager.format_store)
    assert ("custom-dot", 1) not in new_format_inventory["available_icons"]
    assert ("quick-write", 1) not in new_format_inventory["available_blocks"]

    # Exact installed dependencies remain resolvable for already-pinned
    # formats, even though neither the icon nor its package is offered anew.
    from workbook_studio.format_v2_catalog import compile_format_record
    category, style = compile_format_record(record, manager, manager.format_store)
    assert category.runtime.icon_versions == {"custom-dot": 1}
    assert category.runtime.packages["quick-write"].id == "quick-write"
    assert style.key == ("format-writing-format", 1)

    with pytest.raises(StudioError) as used:
        manager.delete("icon", "custom-dot", 1)
    assert used.value.code == "library_definition_in_use"
    assert manager.store.get("icon", "custom-dot", 1)["id"] == "custom-dot"


def test_v2_format_cannot_shadow_an_installed_v1_category(tmp_path):
    manager = _manager_with_proved_block(tmp_path / "books")
    manager.store.publish(
        "category", "writing-format", "Existing V1 category", {},
    )

    with pytest.raises(StudioError) as collision:
        manager.publish_format_v2(
            "writing-format", "Wrong format", _format_payload(),
        )

    assert collision.value.code == "library_name_reserved"
    assert manager.format_store.list("format") == []


def test_v2_format_delete_api_removes_definition_and_reserves_version(
        tmp_path, fake_format_proof):
    root = tmp_path / "books"
    manager = _manager_with_proved_block(root)
    first = _publish_unproved_format(manager)
    assert first["version"] == 1

    with running_app(root) as base:
        token = request(base, "/api/session")[1]["token"]
        status, result = request(
            base, "/api/library/v2/formats/writing-format/1",
            method="DELETE", token=token,
        )
        assert status == 200
        assert result == {"removed": True}
        assert not any(
            item["id"] == "writing-format"
            for item in request(base, "/api/library")[1]["format_v2"]["formats"]
        )

        status, retry = request(
            base, "/api/library/v2/formats/writing-format/1",
            method="DELETE", token=token,
        )
        assert status == 200
        assert retry == {"removed": False}

        status, second = request(
            base, "/api/library/v2/formats", method="POST", token=token,
            data={
                "id": "writing-format", "label": "Writing Format revised",
                "spec": _format_payload(),
            },
        )
        assert status == 200, second
        assert second["version"] == 2
        assert second["enabled"] is True and second["active"] is True

    tombstone = (
        manager.format_store.root / "tombstones" / "format"
        / "writing-format" / "v00000001.json"
    )
    assert tombstone.is_file()
    assert manager.format_store.next_version("format", "writing-format") == 3


def test_v2_manager_resumes_hash_matched_interrupted_delete(tmp_path):
    manager = _manager_with_proved_block(tmp_path / "books")
    record = _publish_unproved_format(manager)
    marker = (
        manager.format_store.root / "tombstones" / "format"
        / "writing-format" / "v00000001.json"
    )
    marker.parent.mkdir(parents=True)
    marker.write_text(json.dumps({
        "schema": 1, "kind": "format", "id": "writing-format",
        "version": 1, "definition_sha256": record["sha256"],
    }), encoding="utf-8")

    assert manager.format_store.list("format") == []
    assert manager.delete_format_v2("writing-format", 1) is True
    assert manager.delete_format_v2("writing-format", 1) is False
    assert manager.format_store.next_version("format", "writing-format") == 2
