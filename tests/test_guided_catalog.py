"""Versioned category compilation and private activation proofs."""
from __future__ import annotations

from contextlib import contextmanager

import pytest

from workbook_studio.definitions import DefinitionRegistry
from workbook_studio.guided_catalog import compile_category, proof_category
from workbook_studio.guided_store import GuidedStore
from workbook_studio.models import StudioError


SVG = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/></svg>'


def block_spec():
    return {"id": "write", "order": 1, "template": "writing-lines",
            "settings": {"lines": 4, "line_style": "solid", "spacing": "compact",
                         "max_prompt_chars": 80}}


def icon_spec(svg=SVG):
    return {"id": "dot", "label": "Dot", "keywords": ["count", "shape"],
            "license": "LicenseRef-UserOwned", "svg": svg,
            "attribution": "", "source": ""}


def category_spec(icon_version=1):
    return {"description": "A guided practice workbook.",
            "blocks": [{"id": "write", "version": 1}],
            "icons": [{"id": "dot", "version": icon_version}],
            "theme": {"heading_color": "#111111", "rule_color": "#333333"}}


def saved_records(tmp_path):
    store = GuidedStore(tmp_path / "library")
    # Default SVG fill must survive the production icon-count CSS.  A prior
    # outline override made this valid icon blank even though its preview passed.
    store.publish("icon", "dot", "Dot", icon_spec(
        '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="6" stroke="none"/></svg>'
    ))
    store.publish("block", "write", "Writing lines", block_spec())
    category = store.publish("category", "practice", "Practice", category_spec())
    return store, category


def test_compile_pins_exact_versions_hashes_and_credits(tmp_path):
    store, record = saved_records(tmp_path)
    category, style = compile_category(record, store)
    DefinitionRegistry([category], [style])
    assert category.key == ("practice", 1)
    assert category.engine_id == "guided-structured"
    assert category.engine_version == 1
    assert style.key == ("guided-practice", 1)
    manifest = category.runtime.category_manifest
    assert manifest["sha256"] == record["sha256"]
    assert manifest["blocks"][0]["sha256"] == store.get("block", "write", 1)["sha256"]
    assert manifest["icons"][0]["sha256"] == store.get("icon", "dot", 1)["sha256"]
    assert manifest["icon_credits"] == [{"id": "dot", "label": "Dot",
                                         "license": "LicenseRef-UserOwned",
                                         "attribution": "", "source": ""}]
    assert len(category.runtime.fingerprint()) == 64


def test_disabled_dependency_still_compiles_for_old_book(tmp_path):
    store, record = saved_records(tmp_path)
    before, _ = compile_category(record, store)
    store.set_enabled("icon", "dot", 1, False)
    store.set_enabled("block", "write", 1, False)
    store.set_enabled("category", "practice", 1, False)
    after, _ = compile_category(store.get("category", "practice", 1), store)
    assert after.runtime.fingerprint() == before.runtime.fingerprint()


def test_new_icon_version_changes_runtime_without_mutating_old_version(tmp_path):
    store, record = saved_records(tmp_path)
    original, _ = compile_category(record, store)
    store.publish("icon", "dot", "Dot", icon_spec(
        '<svg viewBox="0 0 24 24"><rect x="2" y="2" width="20" height="20"/></svg>'))
    newer = store.publish("category", "practice", "Practice", category_spec(icon_version=2))
    changed, _ = compile_category(newer, store)
    assert changed.runtime.fingerprint() != original.runtime.fingerprint()
    assert compile_category(store.get("category", "practice", 1), store)[0].runtime.fingerprint() == original.runtime.fingerprint()


@pytest.mark.parametrize("mutation,match", [
    (lambda spec: spec.update(unknown=True), "exactly"),
    (lambda spec: spec.update(blocks=[]), "references"),
    (lambda spec: spec["blocks"].append({"id": "write", "version": 2}), "repeats"),
    (lambda spec: spec["icons"].append({"id": "dot", "version": 2}), "repeats"),
    (lambda spec: spec["icons"][0].update(version=99), "not installed"),
    (lambda spec: spec["theme"].update(heading_color="red;display:none"), "hex"),
])
def test_invalid_category_rejected_before_rendering(tmp_path, mutation, match):
    store, _ = saved_records(tmp_path)
    spec = category_spec()
    mutation(spec)
    record = store.publish("category", "bad", "Bad", spec)
    with pytest.raises((ValueError, StudioError), match=match):
        compile_category(record, store)


@pytest.mark.parametrize("license_name", ["Banana", "cc-by-4.0"])
def test_category_compile_rejects_fake_or_case_bypassed_icon_license(tmp_path, license_name):
    store = GuidedStore(tmp_path / "bad-license-library")
    spec = icon_spec()
    spec["license"] = license_name
    spec["attribution"] = ""  # Lowercase must not bypass CC-BY attribution.
    store.publish("icon", "dot", "Dot", spec)
    store.publish("block", "write", "Writing lines", block_spec())
    record = store.publish("category", "bad-license", "Bad license", category_spec())
    with pytest.raises((StudioError, ValueError), match="license|SPDX|attribution"):
        compile_category(record, store)


def test_proof_uses_temporary_files_and_checks_both_trims(tmp_path, monkeypatch):
    store, record = saved_records(tmp_path)
    category, style = compile_category(record, store)
    monkeypatch.setattr(category.runtime, "_font_data", lambda: ("", ""))
    observed = []

    class Page:
        def set_content(self, document, wait_until):
            assert wait_until == "load"
            assert document.count('class="page ') == 24
            observed.append(document)

        def evaluate(self, expression):
            if "document.fonts.ready" in expression:
                return None
            return {"pages": 24, "overflow": [], "missingIcons": []}

    @contextmanager
    def fake_browser():
        yield Page()

    class Report:
        ok = True
        pages = 24
        unexpected_fonts = []
        notes = []

        def __init__(self, trim):
            self.trim_label = trim

        def summary(self):
            return "print checks passed"

    written_paths = []

    def fake_export(page, document, path, trim):
        assert path.parent.is_dir()
        path.write_bytes(b"fake PDF")
        written_paths.append(path)

    monkeypatch.setattr("workbook_studio.guided_catalog.browser", fake_browser)
    monkeypatch.setattr("workbook_studio.guided_catalog.pdf_export.export_pdf", fake_export)
    monkeypatch.setattr("workbook_studio.guided_catalog.pdf_export.preflight",
                        lambda path, expected, trim: Report(trim.label))
    result = proof_category(category, style)
    assert set(result["trims"]) == {"6x9", "8.5x11"}
    assert len(observed) == 2  # One measured book per supported trim.
    assert len(written_paths) == 2
    assert all(not path.exists() for path in written_paths)


@pytest.mark.parametrize("issue", [
    {"pages": 24, "overflow": [9], "missingIcons": []},
    {"pages": 24, "overflow": [], "missingIcons": ["#guided-icon-missing"]},
])
def test_proof_rejects_bad_layout_or_icon_reference(tmp_path, monkeypatch, issue):
    store, record = saved_records(tmp_path)
    category, style = compile_category(record, store)
    monkeypatch.setattr(category.runtime, "_font_data", lambda: ("", ""))

    class Page:
        def set_content(self, *_args, **_kwargs):
            pass

        def evaluate(self, expression):
            return None if "document.fonts.ready" in expression else issue

    @contextmanager
    def fake_browser():
        yield Page()

    monkeypatch.setattr("workbook_studio.guided_catalog.browser", fake_browser)
    with pytest.raises(StudioError, match="did not pass"):
        proof_category(category, style)


def test_real_private_proof_passes_icon_block_on_both_print_trims(tmp_path):
    """Exercise real Chromium, embedded fonts, SVG use, PDF, and margin scan."""
    store = GuidedStore(tmp_path / "real-proof-library")
    store.publish("icon", "dot", "Dot", icon_spec())
    store.publish("block", "count-dots", "Count dots", {
        "id": "count-dots", "order": 1, "template": "icon-count",
        "settings": {"icon": "dot", "max_icons": 12, "layout": "grid",
                     "max_question_chars": 120},
    })
    category_record = store.publish("category", "counting-proof", "Counting proof", {
        "description": "A real private proof fixture.",
        "blocks": [{"id": "count-dots", "version": 1}],
        "icons": [{"id": "dot", "version": 1}],
        "theme": {"heading_color": "#111111", "rule_color": "#333333"},
    })
    category, style = compile_category(category_record, store)
    report = proof_category(category, style)
    assert report["trims"]["6x9"]["pages"] == 24
    assert report["trims"]["8.5x11"]["pages"] == 24


@pytest.mark.parametrize("bad_svg", [
    # Structurally valid references are insufficient: these assets produce no
    # visible mark in the icon's viewBox and must fail before activation.
    '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="5" fill="none" stroke="none"/></svg>',
    '<svg viewBox="0 0 24 24"><circle cx="4000" cy="4000" r="1"/></svg>',
    # Paint and intersection must belong to the same shape.  A visible shape
    # off-canvas plus an invisible shape in-canvas still prints nothing.
    '<svg viewBox="0 0 24 24"><circle cx="4000" cy="4000" r="1"/><circle cx="12" cy="12" r="5" fill="none" stroke="none"/></svg>',
    # Merely touching the clipping boundary has zero printable area.
    '<svg viewBox="0 0 24 24"><rect x="24" y="4" width="4" height="4"/></svg>',
])
def test_private_proof_rejects_icon_with_no_visible_printed_ink(tmp_path, bad_svg):
    store = GuidedStore(tmp_path / "invisible-icon-library")
    store.publish("icon", "dot", "Dot", icon_spec(bad_svg))
    store.publish("block", "count-dots", "Count dots", {
        "id": "count-dots", "order": 1, "template": "icon-count",
        "settings": {"icon": "dot", "max_icons": 4, "layout": "row",
                     "max_question_chars": 80},
    })
    record = store.publish("category", "bad-icon-proof", "Bad icon proof", {
        "description": "An invisible icon must not activate.",
        "blocks": [{"id": "count-dots", "version": 1}],
        "icons": [{"id": "dot", "version": 1}],
        "theme": {"heading_color": "#111111", "rule_color": "#333333"},
    })
    with pytest.raises((StudioError, ValueError), match="visible|print|ink|viewBox"):
        category, style = compile_category(record, store)
        proof_category(category, style)


def test_real_private_proof_passes_both_print_sizes(tmp_path):
    store, record = saved_records(tmp_path)
    category, style = compile_category(record, store)
    result = proof_category(category, style)
    assert {trim: report["pages"] for trim, report in result["trims"].items()} == {
        "6x9": 24, "8.5x11": 24,
    }
