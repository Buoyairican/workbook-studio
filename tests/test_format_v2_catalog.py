"""Persisted V2 formats compile only from exact, proved dependencies."""
from __future__ import annotations

import contextlib
import copy
from pathlib import Path

import pytest

from workbook_studio.block_packages import validate_block_package
from workbook_studio.definitions import DefinitionRegistry
from workbook_studio.format_v2_catalog import (
    BUILTIN_FONT_REF,
    _proof_document,
    compile_format_record,
    format_v2_inventories,
    proof_format,
)
from workbook_studio.format_v2_runtime import FormatV2Book, FormatV2Runtime
from workbook_studio.format_v2_store import FormatV2Store
from workbook_studio.models import StudioError


def ref(identifier: str, version: int = 1) -> dict:
    return {"id": identifier, "version": version}


def block_payload() -> dict:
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


def format_payload(*, trims=None) -> dict:
    return {
        "schema_version": 2,
        "description": "A pinned CVC practice format.",
        "supported_trims": trims or ["6x9", "8.5x11"],
        "assets": [],
        "icons": [ref("apple")],
        "fonts": {"body": ref("comic-neue"), "heading": ref("comic-neue")},
        "title_page": {
            "mode": "dynamic", "template": "centered", "show_author": True,
        },
        "page_model": {
            "kind": "vertical-units", "units": 15,
            "slot_padding_pt": 6, "max_slots": 1,
        },
        "blocks": [{"ref": ref("quick-write"), "allowed_units": [15]}],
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


class FakeGuidedStore:
    def __init__(self, block_record: dict, icons=()):
        self.block_record = block_record
        self.icons = list(icons)

    def list(self, kind: str):
        if kind == "block":
            return [copy.deepcopy(self.block_record)]
        if kind == "icon":
            return copy.deepcopy(self.icons)
        return []

    def get(self, kind: str, identifier: str, version: int):
        records = self.list(kind)
        for record in records:
            if (record["id"], record["version"]) == (identifier, version):
                return record
        raise StudioError("library_missing", "missing")


class FakeGuidedManager:
    def __init__(self, package, *, verified=True, icons=()):
        self.package = package
        self.verified = verified
        self.calls = []
        self.store = FakeGuidedStore({
            "kind": "block", "id": package.id, "version": package.version,
            "label": package.label, "spec": package.manifest(),
            "sha256": "a" * 64, "enabled": True,
        }, icons)

    @staticmethod
    def _active(record):
        return True

    def verified_block_package(self, identifier: str, version: int, *,
                               for_existing: bool = False):
        self.calls.append((identifier, version))
        if not self.verified:
            raise StudioError("block_package_needs_retest", "needs retest")
        assert (identifier, version) == (self.package.id, self.package.version)
        return self.package


def setup_format(tmp_path: Path, *, trims=None):
    package = validate_block_package(
        block_payload(), available_icons=set(), available_fonts=set())
    manager = FakeGuidedManager(package)
    store = FormatV2Store(tmp_path / "v2")
    inventories = format_v2_inventories(manager, store)
    record = store.publish_format(
        "cvc-format", "CVC Format", format_payload(trims=trims),
        available_icons=inventories["available_icons"],
        available_blocks=inventories["available_blocks"],
        additional_fonts=inventories["available_fonts"],
        additional_assets=inventories["available_assets"],
    )
    return package, manager, store, record


def test_inventories_include_safe_lucide_comic_neue_and_only_verified_blocks(tmp_path):
    package = validate_block_package(
        block_payload(), available_icons=set(), available_fonts=set())
    manager = FakeGuidedManager(package)
    store = FormatV2Store(tmp_path / "v2")

    inventory = format_v2_inventories(manager, store)

    assert ("apple", 1) in inventory["available_icons"]
    apple = inventory["available_icons"][("apple", 1)]["spec"]
    assert apple["license"] == "ISC"
    assert "<script" not in apple["svg"]
    assert BUILTIN_FONT_REF in inventory["available_fonts"]
    assert {face["weight"] for face in
            inventory["available_fonts"][BUILTIN_FONT_REF]["spec"]["faces"]} == {400, 700}
    assert inventory["block_packages"][("quick-write", 1)] is package
    assert manager.calls == [("quick-write", 1)]

    manager.verified = False
    unavailable = format_v2_inventories(manager, store)
    assert ("quick-write", 1) not in unavailable["available_blocks"]
    assert ("quick-write", 1) not in unavailable["block_packages"]


def test_compile_returns_isolated_runtime_and_reenters_verified_boundary(tmp_path):
    package, manager, store, record = setup_format(tmp_path)
    calls_before = len(manager.calls)

    category, style = compile_format_record(record, manager, store)

    assert isinstance(category.runtime, FormatV2Runtime)
    assert style.book_factory is FormatV2Book
    assert category.key == ("cvc-format", 1)
    assert style.key == ("format-cvc-format", 1)
    assert category.compatible_styles == (style.key,)
    assert category.runtime.packages["quick-write"] is package
    assert category.runtime.icon_versions == {"apple": 1}
    assert category.runtime.fonts[BUILTIN_FONT_REF].bold is not None
    DefinitionRegistry(categories=(category,), styles=(style,))
    # One call builds the inventory and a second resolves the selected package.
    assert len(manager.calls) == calls_before + 2


def test_compile_combines_selected_uploaded_icons_with_builtin_lucide(tmp_path):
    package = validate_block_package(
        block_payload(), available_icons=set(), available_fonts=set())
    custom = {
        "kind": "icon", "id": "my-face", "version": 3, "label": "My Face",
        "sha256": "b" * 64, "enabled": False,
        "spec": {
            "id": "my-face", "label": "My Face", "keywords": ["face"],
            "license": "LicenseRef-UserOwned", "attribution": "",
            "source": "User upload",
            "svg": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
                    '<circle cx="12" cy="12" r="8" fill="none" '
                    'stroke="currentColor"/></svg>'),
        },
    }
    manager = FakeGuidedManager(package, icons=(custom,))
    store = FormatV2Store(tmp_path / "v2")
    inventory = format_v2_inventories(manager, store)
    payload = format_payload(trims=["6x9"])
    payload["icons"].append(ref("my-face", 3))
    record = store.publish_format(
        "cvc-icons", "CVC Icons", payload,
        available_icons=inventory["available_icons"],
        available_blocks=inventory["available_blocks"],
        additional_fonts=inventory["available_fonts"],
    )

    category, _ = compile_format_record(record, manager, store)

    # Availability state is irrelevant to an already-persisted exact version;
    # removing or corrupting its immutable record would still fail closed.
    assert category.runtime.icon_pack.ids == ("apple", "my-face")
    assert category.runtime.icon_versions == {"apple": 1, "my-face": 3}


def test_compile_rejects_stale_record_and_package_that_lost_its_proof(tmp_path):
    _, manager, store, record = setup_format(tmp_path)
    stale = dict(record)
    stale["sha256"] = "0" * 64
    with pytest.raises(StudioError) as changed:
        compile_format_record(stale, manager, store)
    assert changed.value.code == "format_record_invalid"

    manager.verified = False
    with pytest.raises(StudioError) as unproved:
        compile_format_record(record, manager, store)
    assert unproved.value.code == "format_dependencies_invalid"
    assert "not installed" in " ".join(unproved.value.details).lower()


def test_private_document_uses_every_maximum_fixture_and_each_selected_trim(tmp_path):
    _, manager, store, record = setup_format(tmp_path)
    category, style = compile_format_record(record, manager, store)

    for trim in ("6x9", "8.5x11"):
        document, pages = _proof_document(category, style, trim)
        assert pages == 24
        assert "W" * 80 in document
        assert 'data-block-ref="quick-write@1"' in document
        assert 'data-guided-icon-proof="apple"' in document


def test_full_proof_checks_all_selected_trims_without_recording_activation(
        tmp_path, monkeypatch):
    _, manager, store, record = setup_format(tmp_path)
    category, style = compile_format_record(record, manager, store)
    visited = []

    class Page:
        def set_content(self, document, wait_until=None):
            pass

        def evaluate(self, script):
            if "document.fonts.ready" in script:
                return None
            return {"pages": 24, "overflow": [], "missingIcons": [],
                    "unprintableIcons": []}

    @contextlib.contextmanager
    def fake_browser():
        yield Page()

    class Report:
        ok = True
        pages = 24
        trim_label = ""
        unexpected_fonts = []
        margin_violations = []
        notes = []
        fonts_embedded = True
        fonts = {"AAAAAA+ComicNeue-Regular": True}

        def summary(self):
            return "print proof passed"

    def fake_document(_category, _style, trim):
        visited.append(trim)
        return "<html></html>", 24

    def fake_export(_page, _html, path, trim=None):
        path.write_bytes(b"pdf")
        return path

    def fake_preflight(_path, _expected, trim=None):
        report = Report()
        report.trim_label = trim.label
        return report

    monkeypatch.setattr("workbook_studio.format_v2_catalog._proof_document", fake_document)
    monkeypatch.setattr("workbook_studio.format_v2_catalog.browser", fake_browser)
    monkeypatch.setattr("workbook_studio.format_v2_catalog.pdf_export.export_pdf", fake_export)
    monkeypatch.setattr("workbook_studio.format_v2_catalog.pdf_export.preflight", fake_preflight)

    result = proof_format(category, style)

    assert visited == ["6x9", "8.5x11"]
    assert set(result["trims"]) == {"6x9", "8.5x11"}
    assert result["kind"] == "book-format-v2-private-proof"
    assert "activation" not in result


def test_real_private_proof_passes_for_a_current_layout_revision_format(tmp_path):
    """The activation proof renders, exports and preflights a revision-2 book."""
    block = block_payload()
    block["fixtures"]["maximum"] = {"instruction": ("Write the word " * 5).strip()}
    package = validate_block_package(block, available_icons=set(), available_fonts=set())
    manager = FakeGuidedManager(package)
    store = FormatV2Store(tmp_path / "v2")
    inventories = format_v2_inventories(manager, store)
    payload = format_payload()
    payload["page_model"]["layout_revision"] = 2
    record = store.publish_format(
        "cvc-format", "CVC Format", payload,
        available_icons=inventories["available_icons"],
        available_blocks=inventories["available_blocks"],
        additional_fonts=inventories["available_fonts"],
        additional_assets=inventories["available_assets"],
    )
    category, style = compile_format_record(record, manager, store)
    assert category.runtime.layout_revision == 2

    for trim in ("6x9", "8.5x11"):
        document, pages = _proof_document(category, style, trim)
        # 18 full-page proofs: title, copyright, contents, intro, 18 pages, 2 blank.
        assert pages == 24
        assert document.count('class="fv2-head"') == 18

    result = proof_format(category, style)
    assert {trim: value["pages"] for trim, value in result["trims"].items()} == {
        "6x9": 24, "8.5x11": 24,
    }
