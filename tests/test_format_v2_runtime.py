"""Book Format V2 runtime keeps plans, content, and rendering version-pinned."""
from __future__ import annotations

import copy
import io
import json

import pytest
from pypdf import PdfReader, PdfWriter

from kidsbook import config as C
from workbook_studio.block_packages import validate_block_package
from workbook_studio.format_v2_runtime import (
    FormatV2Runtime,
    RuntimeAsset,
    RuntimeFont,
)
from workbook_studio.format_v2_schema import validate_format_v2
from workbook_studio.guided_icons import GuidedIconPack, IconSpec
from workbook_studio.models import Stage, StudioError


def ref(identifier: str, version: int = 1) -> dict:
    return {"id": identifier, "version": version}


def package_payload(identifier: str, size: str, order: int) -> dict:
    return {
        "schema_version": 2,
        "kind": "workbook-block",
        "id": identifier,
        "version": 1,
        "label": identifier.replace("-", " ").title(),
        "order": order,
        "size": size,
        "content_prompt": "Write one short child-friendly instruction.",
        "content_schema": {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "additionalProperties": False,
            "required": ["instruction"],
            "properties": {
                "instruction": {"type": "string", "minLength": 1, "maxLength": 80},
            },
        },
        "assets": {"icons": [], "fonts": []},
        "layout": {
            "type": "stack",
            "style": {"border": "none", "padding": "sm", "gap": "sm"},
            "children": [
                {"type": "text", "source": "instruction",
                 "style": {"font_size": "body"}},
                {"type": "writing_lines", "count": 1, "line_style": "solid"},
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


def packages():
    return {
        ("quick-practice", 1): validate_block_package(
            package_payload("quick-practice", "one_fifth", 10),
            available_icons=set(), available_fonts=set(),
        ),
        ("guided-practice", 1): validate_block_package(
            package_payload("guided-practice", "one_third", 10),
            available_icons=set(), available_fonts=set(),
        ),
        ("project-page", 1): validate_block_package(
            package_payload("project-page", "full", 10),
            available_icons=set(), available_fonts=set(),
        ),
    }


def format_payload() -> dict:
    return {
        "schema_version": 2,
        "description": "An isolated runtime test format.",
        "supported_trims": ["6x9", "8.5x11"],
        "assets": [],
        "icons": [ref("apple", 4)],
        "fonts": {"body": ref("comic-neue", 2), "heading": ref("comic-neue", 2)},
        "title_page": {"mode": "dynamic", "template": "centered", "show_author": True},
        "page_model": {
            "kind": "vertical-units", "units": 15,
            "slot_padding_pt": 4, "max_slots": 5,
        },
        "blocks": [
            {"ref": ref("quick-practice"), "allowed_units": [3]},
            {"ref": ref("guided-practice"), "allowed_units": [5]},
            {"ref": ref("project-page"), "allowed_units": [15]},
        ],
        "progression": {
            "mode": "flat", "allocation": "largest-remainder",
            "phases": [{
                "id": "practice", "label": "Practice", "weight": 100, "difficulty": 2,
                "block_ids": ["quick-practice", "guided-practice", "project-page"],
            }],
        },
        "theme": {
            "heading_color": "#112233", "rule_color": "#334455",
            "accent_color": "#556677",
        },
    }


def icon_pack() -> GuidedIconPack:
    return GuidedIconPack((IconSpec(
        id="apple", label="Apple", keywords=("fruit",),
        svg='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
            '<circle cx="12" cy="12" r="8" fill="none" stroke="currentColor"/></svg>',
        license="LicenseRef-UserOwned", attribution="", source="User upload",
    ),))


def validated_format(payload: dict | None = None, package_map=None):
    package_map = package_map or packages()
    return validate_format_v2(
        payload or format_payload(),
        available_icons={("apple", 4)},
        available_fonts={("comic-neue", 2): {"spec": {"faces": [
            {"weight": 400, "style": "normal", "embedding_allowed": True},
            {"weight": 700, "style": "normal", "embedding_allowed": True},
        ]}}},
        available_assets={},
        available_blocks={key: {"spec": value.manifest()}
                          for key, value in package_map.items()},
    )


def runtime(payload: dict | None = None, package_map=None, assets=None) -> FormatV2Runtime:
    package_map = package_map or packages()
    definition = validated_format(payload, package_map)
    font = RuntimeFont(
        (C.FONT_DIR / "ComicNeue-Regular.ttf").read_bytes(),
        (C.FONT_DIR / "ComicNeue-Bold.ttf").read_bytes(),
    )
    return FormatV2Runtime(
        definition, package_map, icon_pack=icon_pack(), icon_versions={"apple": 4},
        fonts={("comic-neue", 2): font}, assets=assets or {},
    )


def runtime_font() -> RuntimeFont:
    return RuntimeFont((C.FONT_DIR / "ComicNeue-Regular.ttf").read_bytes())


def plan_page(number: int, block_id: str, units: int, slots: int) -> dict:
    return {
        "page": number, "phase": "practice", "title": f"Activity {number}",
        "slots": [
            {"slot": slot, "units": units, "block": ref(block_id)}
            for slot in range(1, slots + 1)
        ],
    }


def meta(page_count: int = 18) -> dict:
    return {
        "niche": "CVC", "title": "Words", "author": "Author", "audience": "Age 6",
        "pages": page_count, "year": 2026, "trim": "6x9", "details": {},
        "studio": {"project_id": "words"},
    }


def complete_plan(page_count: int = 18) -> dict:
    choices = (
        ("quick-practice", 3, 5),
        ("guided-practice", 5, 3),
        ("project-page", 15, 1),
    )
    return {
        "schema_version": 2,
        "pages": [plan_page(number, *choices[(number - 1) % len(choices)])
                  for number in range(1, page_count + 1)],
    }


def content_for(planned_pages: list[dict]) -> dict:
    return {
        "schema_version": 2,
        "pages": [
            {"page": page["page"], "slots": [
                {"slot": slot["slot"], "block": slot["block"],
                 "content": {"instruction": f"Write item {slot['slot']}."}}
                for slot in page["slots"]
            ]}
            for page in planned_pages
        ],
    }


def test_runtime_requires_every_exact_dependency_and_fingerprints_bytes():
    packages_by_ref = packages()
    first = runtime(package_map=packages_by_ref)
    second = runtime(package_map=packages_by_ref)
    assert first.fingerprint() == second.fingerprint()
    assert first.blocks.ids == ("quick-practice", "guided-practice", "project-page")

    missing = dict(packages_by_ref)
    missing.pop(("guided-practice", 1))
    with pytest.raises(ValueError, match="missing exact block package"):
        FormatV2Runtime(
            validated_format(package_map=packages_by_ref), missing,
            icon_pack=icon_pack(), icon_versions={"apple": 4},
            fonts={("comic-neue", 2): runtime_font()},
        )

    with pytest.raises(ValueError, match="missing exact icon"):
        FormatV2Runtime(
            validated_format(package_map=packages_by_ref), packages_by_ref,
            icon_pack=icon_pack(), icon_versions={"apple": 3},
            fonts={("comic-neue", 2): runtime_font()},
        )


def test_progression_uses_contiguous_largest_remainder_ranges_with_stable_ties():
    payload = format_payload()
    payload["progression"] = {
        "mode": "easy-to-hard", "allocation": "largest-remainder",
        "phases": [
            {"id": "easy", "label": "Easy", "weight": 50, "difficulty": 1,
             "block_ids": ["quick-practice"]},
            {"id": "hard", "label": "Hard", "weight": 50, "difficulty": 3,
             "block_ids": ["project-page", "guided-practice"]},
        ],
    }
    book = runtime(payload)
    # Both remainders are 50. Manifest order wins the one remaining page.
    assert book.phase_schedule(19) == ("easy",) * 10 + ("hard",) * 9


def test_plan_accepts_only_exact_refs_phase_blocks_and_fifteen_unit_pages():
    book = runtime()
    plan = complete_plan()
    assert book._validate_plan(plan, meta()) is plan

    wrong_version = copy.deepcopy(plan)
    wrong_version["pages"][0]["slots"][0]["block"]["version"] = 2
    with pytest.raises(StudioError, match="unavailable block or version"):
        book._validate_plan(wrong_version, meta())

    short = copy.deepcopy(plan)
    short["pages"][1]["slots"].pop()
    with pytest.raises(StudioError, match="exactly 15 units"):
        book._validate_plan(short, meta())


def test_content_must_mirror_every_slot_and_safe_rendering_escapes_text():
    book = runtime()
    plan = complete_plan()
    expected = plan["pages"][:8]
    content = content_for(expected)
    assert book._validate_batch(content, expected, "6x9") is content

    moved = copy.deepcopy(content)
    moved["pages"][0]["slots"][0]["slot"] = 2
    with pytest.raises(StudioError, match="does not match the plan"):
        book._validate_batch(moved, expected, "6x9")

    content["pages"][0]["slots"][0]["content"]["instruction"] = "<script>bad</script>"
    book._validate_batch(content, expected, "6x9")
    markup = book.blocks.render(
        "quick-practice", content["pages"][0]["slots"][0]["content"],
    )
    assert "<script>" not in markup
    assert "&lt;script&gt;" in markup


def test_html_uses_fixed_grid_rows_theme_fonts_and_exact_block_versions():
    book = runtime()
    plan = {"schema_version": 2, "pages": [plan_page(1, "guided-practice", 5, 3)]}
    content = content_for(plan["pages"])
    document = book._html(
        {**meta(1), "title": "A < B"}, plan,
        {"heading": "Hello", "paragraphs": ["Welcome."]}, content["pages"],
    )
    assert "grid-template-rows:repeat(15" in document
    assert document.count("format-units-5\"") == 3
    assert 'data-block-ref="guided-practice@1"' in document
    assert "#112233" in document and "#334455" in document
    assert "font-family:FormatBody" in document
    assert "A &lt; B" in document
    assert "guided-icon-apple" in document


def test_custom_font_allowlist_rejects_browser_fallbacks():
    book = runtime()
    assert book._unexpected_fonts({
        "AAAAAA+ComicNeue-Regular": True,
        "BBBBBB+ComicNeue-Bold": True,
    }, "6x9") == []
    assert book._unexpected_fonts({
        "AAAAAA+ComicNeue-Regular": True,
        "CCCCCC+ArialMT": True,
    }, "6x9") == ["CCCCCC+ArialMT"]


def test_plan_prompt_publishes_units_exact_versions_and_progression(tmp_path):
    book = runtime()
    project = tmp_path / "words"
    project.mkdir()
    (project / "meta.json").write_text(json.dumps(meta()), encoding="utf-8")

    class Service:
        @staticmethod
        def resolve_project(_project):
            return project

    prompt = book.get_prompt(Service(), project, Stage.PLAN)
    assert "exactly 15 units" in prompt
    assert '"version": 1' in prompt
    assert "Required progression" in prompt
    assert "quick-practice" in prompt


def _pdf_bytes(width: float, height: float, pages: int) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=width, height=height)
    stream = io.BytesIO()
    writer.write(stream)
    return stream.getvalue()


def test_uploaded_title_pdf_replaces_only_the_generated_first_sheet(tmp_path):
    payload = format_payload()
    payload["supported_trims"] = ["6x9"]
    payload["assets"] = [{"key": "title", "ref": ref("title-pdf", 3)}]
    payload["title_page"] = {"mode": "pdf", "pages": {"6x9": ref("title-pdf", 3)}}
    package_map = packages()
    title_bytes = _pdf_bytes(432, 648, 1)
    definition = validate_format_v2(
        payload,
        available_icons={("apple", 4)},
        available_fonts={("comic-neue", 2): {"spec": {"faces": [
            {"weight": 400, "style": "normal", "embedding_allowed": True}
        ]}}},
        available_blocks={key: {"spec": value.manifest()}
                          for key, value in package_map.items()},
        available_assets={("title-pdf", 3): {"spec": {
            "purpose": "title-page-pdf", "media_type": "application/pdf",
            "intrinsic": {"pages": 1, "trim": "6x9",
                          "fonts": [{"postscript_name": "A", "embedded": True}]},
        }}},
    )
    font = RuntimeFont((C.FONT_DIR / "ComicNeue-Regular.ttf").read_bytes())
    book = FormatV2Runtime(
        definition, package_map, icon_pack=icon_pack(), icon_versions={"apple": 4},
        fonts={("comic-neue", 2): font},
        assets={("title-pdf", 3): RuntimeAsset("application/pdf", title_bytes)},
    )
    generated = tmp_path / "generated.pdf"
    generated.write_bytes(_pdf_bytes(432, 648, 3))
    result = tmp_path / "book.pdf"
    book._merge_pdf_title(generated, result, "6x9")

    merged = PdfReader(str(result))
    assert len(merged.pages) == 3
    assert float(merged.pages[0].mediabox.width) == 432


def test_snapshot_recognizes_a_verified_v2_build_manifest(tmp_path):
    book = runtime()
    project = tmp_path / "words"
    (project / "content").mkdir(parents=True)
    saved_meta = meta()
    saved_meta["studio"] = {
        "schema_version": 1, "project_id": "words", "generation_mode": "manual",
        "engine": {"id": "format-v2", "version": 2},
        "category": {"id": "cvc", "version": 1},
        "style": {"id": "cvc", "version": 1},
        "definition_fingerprints": {"category": "a" * 64, "style": "b" * 64},
    }
    plan = complete_plan()
    intro = {"heading": "Welcome", "paragraphs": ["Let us begin."]}
    (project / "meta.json").write_text(json.dumps(saved_meta), encoding="utf-8")
    (project / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    (project / "intro.json").write_text(json.dumps(intro), encoding="utf-8")
    for number, start in enumerate((0, 8, 16), 1):
        batch = content_for(plan["pages"][start:start + 8])
        (project / "content" / f"batch-{number:02d}.json").write_text(
            json.dumps(batch), encoding="utf-8",
        )

    output = project / "out" / "builds" / "build-verified"
    output.mkdir(parents=True)
    for name, value in {
        "book.html": b"html", "book.pdf": b"pdf",
        "plan.html": b"plan", "answers.md": b"answers",
    }.items():
        (output / name).write_bytes(value)
    inputs = book._inputs(project, 3)
    outputs = {name: book._hash(output / name) for name in
               ("book.html", "book.pdf", "plan.html", "answers.md")}
    manifest = {
        "schema_version": 2,
        "format_fingerprint": book.definition.fingerprint,
        "engine": saved_meta["studio"]["engine"],
        "category": saved_meta["studio"]["category"],
        "style": saved_meta["studio"]["style"],
        "definition_fingerprints": saved_meta["studio"]["definition_fingerprints"],
        "inputs": inputs, "outputs": outputs,
        "readiness": {"physical_pages": 24},
        "preflight": {
            "trim_label": "6x9", "trim_ok": True, "page_count_even": True,
            "fonts_embedded": True, "unexpected_fonts": [],
            "margin_violations": [], "pages": 24, "notes": [],
        },
    }
    (output / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    class Service:
        @staticmethod
        def resolve_project(value):
            return value

    snapshot = book.snapshot(Service(), project, saved_meta)
    assert snapshot.latest_pdf == output / "book.pdf"
