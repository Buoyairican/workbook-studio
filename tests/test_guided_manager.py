"""Safety boundaries across the Guided Library, projects, and saved pins."""
from __future__ import annotations

import json
import multiprocessing
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from workbook_studio import BookSpec, WorkbookService
from workbook_studio import guided_manager as guided_manager_module
from workbook_studio.definitions import default_registry
from workbook_studio.guided_manager import GuidedManager
from workbook_studio.guided_store import GuidedStore
from workbook_studio.models import StudioError


_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def _hold_lifecycle_lock(root: str, entered, release) -> None:
    """Process target: hold the same on-disk lock used by GuidedManager."""
    with GuidedStore(Path(root) / ".studio-library").lifecycle_lock():
        entered.set()
        if not release.wait(10):
            raise RuntimeError("test did not release the lifecycle lock")


def _receipt_path(manager: GuidedManager, kind: str, definition_id: str,
                  version: int = 1) -> Path:
    """The intentionally tiny durable contract for a successful proof."""
    return (manager.store.root / "receipts" / kind / definition_id
            / f"v{version:08d}.json")


def _assert_receipt(manager: GuidedManager, kind: str, definition_id: str,
                    version: int = 1) -> dict:
    record = manager.store.get(kind, definition_id, version)
    receipt = json.loads(
        _receipt_path(manager, kind, definition_id, version).read_text(encoding="utf-8")
    )
    assert set(receipt) == {
        "schema", "kind", "id", "version",
        "definition_sha256", "implementation_sha256",
    }
    assert receipt == {
        "schema": 1,
        "kind": kind,
        "id": definition_id,
        "version": version,
        "definition_sha256": record["sha256"],
        "implementation_sha256": receipt["implementation_sha256"],
    }
    assert _SHA256.fullmatch(receipt["implementation_sha256"])
    return receipt


def _block():
    return {
        "id": "write", "order": 1, "template": "writing-lines",
        "settings": {"lines": 4, "line_style": "solid", "spacing": "compact",
                     "max_prompt_chars": 80},
    }


def _icon():
    return {
        "id": "dot", "label": "Dot", "keywords": ["shape", "count"],
        "license": "LicenseRef-UserOwned", "attribution": "", "source": "",
        "svg": '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/></svg>',
    }


def _category():
    return {
        "description": "A guided writing workbook.",
        "blocks": [{"id": "write", "version": 1}],
        "icons": [],
        "theme": {"heading_color": "#111111", "rule_color": "#333333"},
    }


def _library(root, monkeypatch) -> GuidedManager:
    manager = GuidedManager(root, default_registry())
    monkeypatch.setattr(manager, "_proof_components", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        "workbook_studio.guided_catalog.proof_category",
        lambda category, style: {"trims": {}},
    )
    manager.publish("block", "write", "Writing lines", _block())
    manager.publish("category", "guided-writing", "Guided writing", _category())
    return manager


def _spec(title="Guided book") -> BookSpec:
    return BookSpec(
        niche="writing", title=title, author="A. Author", audience="ages 7-9",
        pages=24, year=2026, category_id="guided-writing", category_version=1,
        style_id="guided-guided-writing", style_version=1,
    )


def test_deleted_category_cannot_be_created_from_a_stale_registry(tmp_path, monkeypatch):
    root = tmp_path / "books"
    _library(root, monkeypatch)
    stale_service = WorkbookService(root)
    other_process = GuidedManager(root, default_registry())
    assert other_process.delete("category", "guided-writing", 1) is True

    with pytest.raises(StudioError) as error:
        stale_service.create_project(_spec())
    assert error.value.code in {
        "library_missing", "category_unavailable", "unsupported_category_version",
    }
    assert not any(path.name.startswith("Guided_book") for path in root.iterdir())


def test_disable_hides_category_but_existing_pinned_book_stays_usable(tmp_path, monkeypatch):
    root = tmp_path / "books"
    manager = _library(root, monkeypatch)
    service = WorkbookService(root)
    created = service.create_project(_spec())

    manager.set_enabled("category", "guided-writing", 1, False)
    service.reload_guided_registry()
    assert service.snapshot(created.project_id).project_id == created.project_id
    assert not any(category["id"] == "guided-writing"
                   for category in service.public_definitions()["categories"])
    with pytest.raises(StudioError) as error:
        service.create_project(_spec("Hidden category"))
    assert error.value.code == "category_disabled"


def test_project_dependency_check_accepts_future_pin_fields(tmp_path, monkeypatch):
    root = tmp_path / "books"
    manager = _library(root, monkeypatch)
    service = WorkbookService(root)
    created = service.create_project(_spec())
    meta_path = created.path / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["studio"]["category"]["future_field"] = "kept for compatibility"
    meta_path.write_text(json.dumps(meta), encoding="utf-8")

    with pytest.raises(StudioError) as error:
        manager.delete("category", "guided-writing", 1)
    assert error.value.code == "library_definition_in_use"
    assert manager.store.get("category", "guided-writing", 1)["version"] == 1


def test_manager_resumes_its_exact_interrupted_delete(tmp_path, monkeypatch):
    root = tmp_path / "books"
    manager = GuidedManager(root, default_registry())
    monkeypatch.setattr(manager, "_proof_components", lambda *args, **kwargs: None)
    manager.publish("block", "write", "Writing lines", _block())
    marker = (manager.store.root
              / "tombstones/block/write/v00000001.json")
    marker.parent.mkdir(parents=True)
    marker.write_text(json.dumps({
        "schema": 1, "kind": "block", "id": "write", "version": 1,
    }), encoding="utf-8")

    assert manager.delete("block", "write", 1) is True
    assert manager.store.list("block") == []


def test_create_and_delete_share_one_cross_instance_lifecycle_lock(tmp_path, monkeypatch):
    root = tmp_path / "books"
    _library(root, monkeypatch)
    service = WorkbookService(root)
    other_process = GuidedManager(root, default_registry())
    entered_create = threading.Event()
    release_create = threading.Event()
    entered_delete = threading.Event()
    original_validate = service._validate_spec

    def paused_validate(spec):
        entered_create.set()
        assert release_create.wait(5), "test did not release project creation"
        return original_validate(spec)

    monkeypatch.setattr(service, "_validate_spec", paused_validate)

    def remove_category():
        entered_delete.set()
        return other_process.delete("category", "guided-writing", 1)

    with ThreadPoolExecutor(max_workers=2) as executor:
        creating = executor.submit(service.create_project, _spec())
        assert entered_create.wait(5), "project creation did not reach validation"
        deleting = executor.submit(remove_category)
        assert entered_delete.wait(5), "category deletion did not start"
        try:
            time.sleep(0.2)
            assert not deleting.done(), "deletion passed the in-flight project lifecycle lock"
        finally:
            release_create.set()
        created = creating.result(timeout=5)
        with pytest.raises(StudioError) as error:
            deleting.result(timeout=5)
        assert error.value.code == "library_definition_in_use"
    assert service.snapshot(created.project_id).project_id == created.project_id


def test_corrupt_optional_library_does_not_hide_legacy_books(tmp_path):
    root = tmp_path / "books"
    corrupt = root / ".studio-library/definitions/block/broken/v00000001.json"
    corrupt.parent.mkdir(parents=True)
    corrupt.write_text('{"schema": 1, "schema": 1}', encoding="utf-8")

    service = WorkbookService(root)
    definitions = service.public_definitions()
    assert any(category["id"] == "legacy-workbook"
               for category in definitions["categories"])
    created = service.create_project(BookSpec(
        niche="writing", title="Legacy remains available", author="A. Author",
        audience="ages 7-9", pages=24, year=2026,
    ))
    assert service.snapshot(created.project_id).project_id == created.project_id


def test_successful_proofs_write_minimal_receipts_for_every_definition_kind(
        tmp_path, monkeypatch):
    root = tmp_path / "books"
    manager = _library(root, monkeypatch)
    manager.publish("icon", "dot", "Dot", _icon())

    _assert_receipt(manager, "block", "write")
    _assert_receipt(manager, "category", "guided-writing")
    _assert_receipt(manager, "icon", "dot")


def test_proof_fingerprint_pins_the_proof_harness_and_print_configuration():
    # Trim geometry and the exact proof method affect fit.  Unrelated manager
    # edits must not invalidate every immutable package, so the whole manager
    # module is intentionally not part of the file list.
    assert "kidsbook/config.py" in guided_manager_module._PROOF_IMPLEMENTATION_FILES
    assert "workbook_studio/guided_manager.py" not in guided_manager_module._PROOF_IMPLEMENTATION_FILES
    assert "_proof_block_package" in guided_manager_module.inspect.getsource(
        guided_manager_module.GuidedManager._proof_block_package,
    )


@pytest.mark.parametrize("receipt_change", ["missing", "implementation"])
def test_enabled_category_is_not_offered_without_its_current_proof_receipt(
        tmp_path, monkeypatch, receipt_change):
    root = tmp_path / "books"
    manager = _library(root, monkeypatch)
    receipt_path = _receipt_path(manager, "category", "guided-writing")
    if receipt_change == "missing":
        receipt_path.unlink(missing_ok=True)
    else:
        receipt = _assert_receipt(manager, "category", "guided-writing")
        receipt["implementation_sha256"] = "0" * 64
        receipt_path.write_text(json.dumps(receipt), encoding="utf-8")

    restarted = GuidedManager(root, default_registry())
    managed_record = next(
        row for row in restarted.catalog()["categories"]
        if row["id"] == "guided-writing" and row["version"] == 1
    )
    assert managed_record["enabled"] is True
    assert managed_record["active"] is False
    public = restarted.public_catalog(restarted.registry())
    assert not any(row["id"] == "guided-writing" for row in public["categories"])
    assert any(row["id"] == "legacy-workbook" for row in public["categories"])
    with pytest.raises(StudioError) as error:
        restarted.ensure_available("guided-writing", 1)
    assert error.value.code == "category_needs_retest"


def test_receipt_is_bound_to_immutable_definition_bytes(tmp_path, monkeypatch):
    root = tmp_path / "books"
    manager = _library(root, monkeypatch)
    _assert_receipt(manager, "category", "guided-writing")

    # Keep the definition structurally valid while changing the exact bytes the
    # successful proof covered. A restart must not trust the old receipt.
    path = manager.store.root / "definitions/category/guided-writing/v00000001.json"
    definition = json.loads(path.read_text(encoding="utf-8"))
    definition["label"] = "Changed after proof"
    path.write_text(json.dumps(definition), encoding="utf-8")

    restarted = GuidedManager(root, default_registry())
    public = restarted.public_catalog(restarted.registry())
    assert not any(row["id"] == "guided-writing" for row in public["categories"])
    with pytest.raises(StudioError) as error:
        restarted.ensure_available("guided-writing", 1)
    assert error.value.code == "category_needs_retest"


def test_stale_dependency_receipts_are_not_offered_to_new_definitions(
        tmp_path, monkeypatch):
    root = tmp_path / "books"
    manager = _library(root, monkeypatch)
    manager.publish("icon", "dot", "Dot", _icon())
    _receipt_path(manager, "block", "write").unlink()
    _receipt_path(manager, "icon", "dot").unlink()

    restarted = GuidedManager(root, default_registry())
    catalog = restarted.catalog()
    stale_block = next(row for row in catalog["blocks"] if row["id"] == "write")
    stale_icon = next(row for row in catalog["icons"] if row["id"] == "dot")
    assert stale_block["enabled"] is True and stale_block["active"] is False
    assert stale_icon["enabled"] is True and stale_icon["active"] is False
    stale_category = next(row for row in catalog["categories"]
                          if row["id"] == "guided-writing")
    assert stale_category["enabled"] is True and stale_category["active"] is False
    assert not any(
        row["id"] == "guided-writing"
        for row in restarted.public_catalog(restarted.registry())["categories"]
    )
    with pytest.raises(StudioError) as unavailable:
        restarted.ensure_available("guided-writing", 1)
    assert unavailable.value.code == "category_needs_retest"
    assert restarted._enabled_icons().ids == ()
    with pytest.raises(StudioError) as error:
        restarted.publish(
            "category", "another-writing", "Another writing category", _category(),
        )
    assert error.value.code == "library_dependency_disabled"


def test_explicit_reenable_reproves_and_replaces_a_stale_receipt(tmp_path, monkeypatch):
    root = tmp_path / "books"
    manager = _library(root, monkeypatch)
    receipt_path = _receipt_path(manager, "category", "guided-writing")
    receipt = _assert_receipt(manager, "category", "guided-writing")
    receipt["implementation_sha256"] = "0" * 64
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")

    restarted = GuidedManager(root, default_registry())
    monkeypatch.setattr(
        "workbook_studio.guided_catalog.proof_category",
        lambda category, style: {"trims": {}},
    )
    activated = restarted.set_enabled("category", "guided-writing", 1, True)
    assert activated["enabled"] is True
    assert activated["active"] is True
    replacement = _assert_receipt(restarted, "category", "guided-writing")
    assert replacement["implementation_sha256"] != "0" * 64
    assert any(
        row["id"] == "guided-writing"
        for row in restarted.public_catalog(restarted.registry())["categories"]
    )


def test_lifecycle_lock_excludes_a_separate_process(tmp_path, monkeypatch):
    root = tmp_path / "books"
    manager = _library(root, monkeypatch)
    context = multiprocessing.get_context("spawn")
    entered = context.Event()
    release = context.Event()
    holder = context.Process(
        target=_hold_lifecycle_lock,
        args=(str(root), entered, release),
    )
    holder.start()
    try:
        assert entered.wait(10), "child process did not acquire lifecycle lock"
        with ThreadPoolExecutor(max_workers=1) as executor:
            deleting = executor.submit(manager.delete, "category", "guided-writing", 1)
            time.sleep(0.25)
            assert not deleting.done(), "manager mutation bypassed the cross-process lock"
            release.set()
            assert deleting.result(timeout=10) is True
    finally:
        release.set()
        holder.join(10)
        if holder.is_alive():
            holder.terminate()
            holder.join(5)
    assert holder.exitcode == 0
