"""Reusable pictures stay version-pinned and fit through the safe V2 path."""
from __future__ import annotations

import base64
import io

import pytest
from PIL import Image, ImageDraw

from kidsbook import config as C
from kidsbook.fit import browser
from workbook_studio.block_lab import build_block_ai_prompt
from workbook_studio.block_packages import (
    BlockPackageValidationError,
    validate_block_package,
)
from workbook_studio.format_v2_runtime import FormatV2Runtime, RuntimeAsset, RuntimeFont
from workbook_studio.format_v2_schema import FormatV2ValidationError, validate_format_v2
from workbook_studio.guided_icons import GuidedIconPack, IconSpec
from workbook_studio.extension_blocks import BlockRegistry


def ref(identifier: str, version: int = 1) -> dict:
    return {"id": identifier, "version": version}


def png_bytes(*, shade: int = 0) -> bytes:
    image = Image.new("RGBA", (48, 48), (255, 255, 255, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((7, 7, 41, 41), fill=(shade, shade, shade, 255))
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def picture_package() -> dict:
    return {
        "schema_version": 2,
        "kind": "workbook-block",
        "id": "look-and-write",
        "version": 1,
        "label": "Look and Write",
        "order": 10,
        "size": "one_third",
        "content_prompt": "Choose the pictured word and ask the child to write it.",
        "content_schema": {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "additionalProperties": False,
            "required": ["instruction", "picture", "word"],
            "properties": {
                "instruction": {"type": "string", "minLength": 1, "maxLength": 60},
                "picture": {
                    "type": "string", "minLength": 3, "maxLength": 20,
                    "enum": ["cat-picture"],
                },
                "word": {"type": "string", "minLength": 3, "maxLength": 12},
            },
        },
        "assets": {"icons": [], "pictures": [ref("cat-picture", 3)], "fonts": []},
        "layout": {
            "type": "row",
            "style": {"border": "none", "padding": "sm", "gap": "md", "align": "center"},
            "children": [
                {"type": "picture", "source": "picture", "label": "Cat",
                 "fit": "contain", "size": "md"},
                {"type": "stack", "style": {"gap": "sm"}, "children": [
                    {"type": "text", "source": "instruction",
                     "style": {"font_size": "body"}},
                    {"type": "writing_lines", "count": 1, "line_style": "solid"},
                ]},
            ],
        },
        "rules": {
            "answer": {"type": "field", "field": "word"},
            "assertions": [{"type": "nonblank", "field": "word"}],
        },
        "fixtures": {
            "minimum": {"instruction": "Write.", "picture": "cat-picture", "word": "cat"},
            "normal": {"instruction": "Look and write the word.", "picture": "cat-picture", "word": "cat"},
            "maximum": {"instruction": "W" * 60, "picture": "cat-picture", "word": "c" * 12},
        },
    }


def icon_pack() -> GuidedIconPack:
    return GuidedIconPack((IconSpec(
        id="apple", label="Apple", keywords=("fruit",),
        svg=('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
             '<circle cx="12" cy="12" r="8" fill="none" stroke="currentColor"/></svg>'),
        license="LicenseRef-UserOwned", attribution="", source="test",
    ),))


def format_payload() -> dict:
    return {
        "schema_version": 2,
        "description": "CVC picture and writing practice.",
        "supported_trims": ["6x9"],
        "assets": [],
        "icons": [ref("apple")],
        "pictures": [ref("cat-picture", 3)],
        "fonts": {"body": ref("comic-neue"), "heading": ref("comic-neue")},
        "title_page": {"mode": "dynamic", "template": "centered", "show_author": True},
        "page_model": {"kind": "vertical-units", "units": 15,
                       "slot_padding_pt": 4, "max_slots": 3},
        "blocks": [{"ref": ref("look-and-write"), "allowed_units": [5]}],
        "progression": {
            "mode": "flat", "allocation": "largest-remainder",
            "phases": [{"id": "practice", "label": "Practice", "weight": 100,
                        "difficulty": 1, "block_ids": ["look-and-write"]}],
        },
        "theme": {"heading_color": "#111111", "rule_color": "#333333",
                  "accent_color": "#777777"},
    }


def validated_package():
    return validate_block_package(
        picture_package(), available_icons=set(),
        available_pictures={("cat-picture", 3)}, available_fonts=set(),
    )


def test_picture_primitive_is_closed_versioned_and_never_accepts_crop_or_paths():
    package = validated_package()
    payload = package.manifest()["fixtures"]["normal"]
    markup = package.render(
        payload,
        picture_renderer=lambda _identifier: '<img src="data:image/png;base64,AAAA" alt="">',
    )
    assert 'data-picture-fit="contain"' in markup
    assert "wbp-picture-size-md" in markup
    assert "cat-picture" not in markup  # no raw filename/path is emitted

    cropped = picture_package()
    cropped["layout"]["children"][0]["fit"] = "cover"
    with pytest.raises(BlockPackageValidationError) as error:
        validate_block_package(
            cropped, available_pictures={("cat-picture", 3)},
            available_icons=set(), available_fonts=set(),
        )
    assert "layout.picture_fit" in {item.code for item in error.value.diagnostics}

    with pytest.raises(BlockPackageValidationError) as error:
        validate_block_package(
            picture_package(), available_pictures={("cat-picture", 2)},
            available_icons=set(), available_fonts=set(),
        )
    assert "asset.missing" in {item.code for item in error.value.diagnostics}

    unsafe = package.to_block_definition(
        picture_renderer=lambda _identifier: '<img src="https://example.test/cat.png">')
    with pytest.raises(ValueError, match="startup self-test"):
        BlockRegistry([unsafe])


def test_block_prompt_lists_only_exact_pictures_and_explains_safe_primitive():
    prompt = build_block_ai_prompt(
        block_id="look-and-write", label="Look and Write", size="one_third",
        goal="Show one picture and let the child write its CVC word.", trims=["6x9"],
        pictures=[{"id": "cat-picture", "version": 3, "label": "Cat Picture",
                   "keywords": ["cat", "CVC"]}],
    )
    assert "INSTALLED PICTURES AVAILABLE TO THIS BLOCK" in prompt
    assert "cat-picture@3" in prompt
    assert "fit must be contain (never crop)" in prompt
    assert '"pictures": [' in prompt
    assert "Do not include PNG bytes, a data URL, filename, or asset path" in prompt


def test_format_requires_the_exact_picture_dependency_before_runtime():
    package = validated_package()
    kwargs = {
        "available_icons": {("apple", 1)},
        "available_pictures": {("cat-picture", 3)},
        "available_fonts": {("comic-neue", 1)},
        "available_blocks": {("look-and-write", 1): {"spec": package.manifest()}},
        "available_assets": {},
    }
    validated = validate_format_v2(format_payload(), **kwargs)
    assert validated.manifest()["pictures"] == [ref("cat-picture", 3)]

    missing = format_payload()
    missing["pictures"] = []
    with pytest.raises(FormatV2ValidationError) as error:
        validate_format_v2(missing, **kwargs)
    assert "dependency.picture_not_selected" in {
        item.code for item in error.value.diagnostics
    }


def test_runtime_embeds_normalized_png_by_exact_version_and_fingerprints_it():
    package = validated_package()
    validated = validate_format_v2(
        format_payload(), available_icons={("apple", 1)},
        available_pictures={("cat-picture", 3)},
        available_fonts={("comic-neue", 1)},
        available_blocks={("look-and-write", 1): {"spec": package.manifest()}},
        available_assets={},
    )
    font = RuntimeFont((C.FONT_DIR / "ComicNeue-Regular.ttf").read_bytes())
    picture = png_bytes()
    runtime = FormatV2Runtime(
        validated, {("look-and-write", 1): package},
        icon_pack=icon_pack(), icon_versions={"apple": 1},
        fonts={("comic-neue", 1): font},
        pictures={("cat-picture", 3): RuntimeAsset("image/png", picture)},
    )
    markup = runtime.blocks.render(
        "look-and-write", package.manifest()["fixtures"]["normal"])
    assert "data:image/png;base64," in markup
    assert base64.b64encode(picture).decode("ascii") in markup
    assert "object-fit:contain" in runtime.blocks.definition("look-and-write").css

    changed = FormatV2Runtime(
        validated, {("look-and-write", 1): package},
        icon_pack=icon_pack(), icon_versions={"apple": 1},
        fonts={("comic-neue", 1): font},
        pictures={("cat-picture", 3): RuntimeAsset("image/png", png_bytes(shade=40))},
    )
    assert runtime.fingerprint() != changed.fingerprint()

    document = runtime._html(
        {"title": "Picture proof", "author": "Studio", "year": 2026, "trim": "6x9"},
        {"pages": []},
        {"heading": "Introduction", "paragraphs": ["A short proof."]},
        [],
    )
    with browser() as page:
        page.set_content(document, wait_until="load")
        page.evaluate("() => document.fonts.ready")
        title = page.evaluate("""() => { const node=document.querySelector('.page-inner');
          return {client:node.clientHeight, scroll:node.scrollHeight}; }""")
    assert title["scroll"] <= title["client"] + 2

    with pytest.raises(ValueError, match="missing exact picture"):
        FormatV2Runtime(
            validated, {("look-and-write", 1): package},
            icon_pack=icon_pack(), icon_versions={"apple": 1},
            fonts={("comic-neue", 1): font}, pictures={},
        )


def test_picture_maximum_fixture_fits_real_browser_slot():
    package = validated_package()
    picture = base64.b64encode(png_bytes()).decode("ascii")
    renderer = lambda _identifier: f'<img src="data:image/png;base64,{picture}" alt="">'
    definition = package.to_block_definition(picture_renderer=renderer)
    rendered = package.render(
        package.manifest()["fixtures"]["maximum"], picture_renderer=renderer)
    trim = C.get_trim("6x9")
    height = package.slot_height_inches("6x9")
    document = f"""<!doctype html><html><head><style>
    * {{ box-sizing:border-box; }} html,body {{ margin:0; padding:0; }}
    #slot {{ width:{trim.content_w}in; height:{height}in; overflow:hidden; }}
    #slot > .wbp-root {{ width:100%; height:100%; overflow:hidden; }}
    {definition.css}
    </style></head><body><div id="slot">{rendered}</div></body></html>"""
    with browser() as page:
        page.set_content(document, wait_until="load")
        measured = page.evaluate("""() => { const s=document.getElementById('slot');
          const i=s.querySelector('img'); return {overflow:s.scrollHeight>s.clientHeight+2 ||
          s.scrollWidth>s.clientWidth+2, width:i.naturalWidth, height:i.naturalHeight}; }""")
    assert measured == {"overflow": False, "width": 48, "height": 48}
