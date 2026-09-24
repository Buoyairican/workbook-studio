"""The Guided Library store never operates on real book directories here."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from workbook_studio.guided_store import GuidedStore, MAX_DOCUMENT_BYTES
from workbook_studio.models import StudioError


def test_publish_versions_are_immutable_and_enabled_state_is_separate(tmp_path):
    store = GuidedStore(tmp_path / "library")
    assert store.list() == []
    assert not store.root.exists()

    source = {"fields": ["prompt"], "value": "first"}
    first = store.publish("block", "short-question", "Short question", source)
    source["value"] = "changed later"
    source["fields"].append("answer")
    assert first == store.get("block", "short-question", 1)
    assert first["version"] == 1
    assert first["spec"] == {"fields": ["prompt"], "value": "first"}
    assert first["enabled"] is True
    assert len(first["sha256"]) == 64

    original_file = store.root / "definitions/block/short-question/v00000001.json"
    original_bytes = original_file.read_bytes()
    disabled = store.set_enabled("block", "short-question", 1, False)
    assert disabled["enabled"] is False
    assert disabled["sha256"] == first["sha256"]
    assert original_file.read_bytes() == original_bytes
    assert (store.root / "state/block/short-question/v00000001.json").is_file()

    second = store.publish("block", "short-question", "Short question v2", {"value": "second"})
    assert second["version"] == 2
    assert second["enabled"] is True
    assert store.get("block", "short-question", 1)["enabled"] is False
    assert [row["version"] for row in store.list("block")] == [1, 2]
    assert store.set_enabled("block", "short-question", 1, True)["enabled"] is True
    assert original_file.read_bytes() == original_bytes


def test_private_proof_evidence_is_part_of_immutable_definition_bytes(tmp_path):
    store = GuidedStore(tmp_path / "library")
    source_proof = {
        "schema": 1,
        "kind": "workbook-block-private-proof",
        "package_fingerprint": "a" * 64,
        "implementation_sha256": "b" * 64,
        "report": {"fixture": "maximum", "trims": {"6x9": {}}},
    }
    record = store.publish(
        "block", "feeling-words", "Feeling Words",
        {"schema_version": 2}, proof=source_proof,
    )
    path = store.root / "definitions/block/feeling-words/v00000001.json"
    original = path.read_bytes()

    assert record["schema"] == 2
    assert record["proof"] == source_proof
    source_proof["package_fingerprint"] = "0" * 64
    assert store.get("block", "feeling-words", 1)["proof"]["package_fingerprint"] == "a" * 64
    store.set_enabled("block", "feeling-words", 1, False)
    assert path.read_bytes() == original


def test_kind_filter_and_missing_version(tmp_path):
    store = GuidedStore(tmp_path / "library")
    store.publish("icon", "rocket", "Rocket", {"asset": "rocket.svg"})
    store.publish("category", "coding", "Coding", {"blocks": []})
    assert [row["kind"] for row in store.list("icon")] == ["icon"]
    assert len(store.list()) == 2
    with pytest.raises(StudioError) as error:
        store.get("block", "missing", 1)
    assert error.value.code == "library_missing"


def test_delete_needs_explicit_approval_and_never_reuses_version(tmp_path):
    store = GuidedStore(tmp_path / "library")
    first = store.publish("icon", "star", "Star", {"asset": "star.svg"})
    with pytest.raises(StudioError) as error:
        store.delete("icon", "star", 1)
    assert error.value.code == "library_delete_not_approved"
    assert store.get("icon", "star", 1) == first
    assert store.delete("icon", "star", 1, approved=True) is True
    assert store.delete("icon", "star", 1, approved=True) is False
    assert store.list() == []
    with pytest.raises(StudioError) as error:
        store.get("icon", "star", 1)
    assert error.value.code == "library_missing"
    assert store.publish("icon", "star", "Star again", {})["version"] == 2
    assert (store.root / "tombstones/icon/star/v00000001.json").is_file()


@pytest.mark.parametrize("kind,definition_id,label,spec", [
    ("other", "good", "Good", {}),
    ("icon", "../escape", "Bad", {}),
    ("icon", "CON", "Bad", {}),
    ("icon", "con", "Bad", {}),
    ("icon", "good", "", {}),
    ("icon", "good", "Good", []),
    ("icon", "good", "Good", {"value": (1, 2)}),
    ("icon", "good", "Good", {1: "value"}),
    ("icon", "good", "Good", {"value": float("nan")}),
    ("icon", "good", "Good", {"value": object()}),
])
def test_invalid_definition_is_rejected_before_any_publish(
        tmp_path, kind, definition_id, label, spec):
    store = GuidedStore(tmp_path / "library")
    with pytest.raises(StudioError):
        store.publish(kind, definition_id, label, spec)
    assert store.list() == []


def test_oversize_definition_and_non_boolean_state_are_rejected(tmp_path):
    store = GuidedStore(tmp_path / "library")
    with pytest.raises(StudioError) as error:
        store.publish("icon", "huge", "Huge", {"svg": "x" * (MAX_DOCUMENT_BYTES + 1)})
    assert error.value.code == "invalid_library_definition"
    store.publish("icon", "small", "Small", {})
    with pytest.raises(StudioError) as error:
        store.set_enabled("icon", "small", 1, 1)
    assert error.value.code == "invalid_library_state"
    assert store.get("icon", "small", 1)["enabled"] is True


def test_corrupt_definition_and_state_fail_closed(tmp_path):
    store = GuidedStore(tmp_path / "library")
    store.publish("block", "question", "Question", {})
    version_file = store.root / "definitions/block/question/v00000001.json"
    version_file.write_text('{"schema":1,"schema":1}', encoding="utf-8")
    with pytest.raises(StudioError) as error:
        store.list()
    assert error.value.code == "library_corrupt"
    with pytest.raises(StudioError) as error:
        store.publish("block", "another", "Another", {})
    assert error.value.code == "library_corrupt"

    version_file.write_text(json.dumps({"schema": 1, "kind": "block", "id": "question",
                                        "version": 1, "label": "Question", "spec": {}}), encoding="utf-8")
    store.set_enabled("block", "question", 1, False)
    state_file = store.root / "state/block/question/v00000001.json"
    state_file.write_text('{"schema":1,"enabled":"no"}', encoding="utf-8")
    with pytest.raises(StudioError) as error:
        store.get("block", "question", 1)
    assert error.value.code == "library_corrupt"


def test_symlinked_definition_path_is_rejected(tmp_path):
    store = GuidedStore(tmp_path / "library")
    store.publish("icon", "star", "Star", {})
    version_file = store.root / "definitions/icon/star/v00000001.json"
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    version_file.unlink()
    try:
        version_file.symlink_to(outside)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks unavailable: {exc}")
    with pytest.raises(StudioError) as error:
        store.list()
    assert error.value.code in {"library_corrupt", "library_path_unsafe"}
    assert outside.read_text(encoding="utf-8") == "{}"


def test_concurrent_publish_assigns_unique_ordered_versions(tmp_path):
    root = tmp_path / "library"

    def publish(number):
        return GuidedStore(root).publish("block", "task", f"Task {number}", {"number": number})

    with ThreadPoolExecutor(max_workers=5) as executor:
        rows = list(executor.map(publish, range(8)))
    assert sorted(row["version"] for row in rows) == list(range(1, 9))
    assert len(GuidedStore(root).list("block")) == 8


def test_interrupted_delete_fails_closed_until_explicit_retry(tmp_path):
    store = GuidedStore(tmp_path / "library")
    store.publish("icon", "star", "Star", {})
    marker = store.root / "tombstones/icon/star/v00000001.json"
    marker.parent.mkdir(parents=True)
    marker.write_text(json.dumps({"schema": 1, "kind": "icon", "id": "star", "version": 1}),
                      encoding="utf-8")
    with pytest.raises(StudioError) as error:
        store.get("icon", "star", 1)
    assert error.value.code == "library_corrupt"
    assert store.delete("icon", "star", 1, approved=True) is True
    assert store.list() == []
