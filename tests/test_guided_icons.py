"""An uploaded guided icon is static, printable, and pinned by content."""
from __future__ import annotations

from dataclasses import replace

import pytest

from workbook_studio.guided_icons import GuidedIconPack, IconSpec
from workbook_studio.models import StudioError


SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor"><path d="M2 2 L22 22" stroke-width="2"/></svg>'


def icon(name: str = "arrow") -> IconSpec:
    return IconSpec(id=name, label="Arrow", keywords=("direction", "coding"),
                    license="ISC", svg=SVG, attribution="Lucide")


def test_valid_icon_pack_has_self_contained_sprite_and_strict_use():
    pack = GuidedIconPack([icon("arrow"), replace(icon("star"), svg='<svg viewBox="0 0 24 24"><polygon points="12,1 23,23 1,23"/></svg>')])
    assert pack.ids == ("arrow", "star")
    assert pack.require(["star", "arrow"]) == ("star", "arrow")
    assert '<symbol id="guided-icon-arrow" viewBox="0 0 24 24"' in pack.sprite({"arrow"})
    assert "guided-icon-star" not in pack.sprite({"arrow"})
    assert '<use href="#guided-icon-arrow"/>' in pack.use("arrow")
    assert "http://www.w3.org/2000/svg" in pack.sprite()


def test_missing_icon_or_svg_fails_closed():
    pack = GuidedIconPack([icon()])
    with pytest.raises(StudioError, match="not installed"):
        pack.use("arow")
    with pytest.raises(StudioError, match="not installed"):
        pack.sprite(["arow"])
    with pytest.raises(StudioError, match="missing"):
        GuidedIconPack([replace(icon(), svg="")])
    with pytest.raises(StudioError, match="Duplicate"):
        GuidedIconPack([icon(), icon()])


@pytest.mark.parametrize("malicious", [
    '<svg viewBox="0 0 24 24"><script>alert(1)</script></svg>',
    '<svg viewBox="0 0 24 24"><foreignObject><p>bad</p></foreignObject></svg>',
    '<svg viewBox="0 0 24 24"><style>path{fill:red}</style><path d="M1 1L2 2"/></svg>',
    '<svg viewBox="0 0 24 24"><path onload="alert(1)" d="M1 1L2 2"/></svg>',
    '<svg viewBox="0 0 24 24"><image href="https://example.com/a.png"/></svg>',
    '<svg viewBox="0 0 24 24"><use href="#unknown"/></svg>',
    '<svg viewBox="0 0 24 24"><path fill="url(https://example.com/x)" d="M1 1L2 2"/></svg>',
    '<svg viewBox="0 0 24 24"><path style="stroke:red" d="M1 1L2 2"/></svg>',
    '<svg viewBox="0 0 24 24"><path id="arbitrary" d="M1 1L2 2"/></svg>',
    '<!DOCTYPE svg [<!ENTITY x "boom">]><svg viewBox="0 0 24 24"><path d="M1 1L2 2"/></svg>',
    '<svg viewBox="0 0 24 24"><path d="M1 1L1e999 2"/></svg>',
    '<svg viewBox="0 0 24 24"><path d="M1 1L2"/></svg>',
    '<svg viewBox="0 0 24 24"><path d="M1 1 Z"/></svg>',
    '<svg viewBox="0 0 0 24"><path d="M1 1L2 2"/></svg>',
    '<svg viewBox="0 0 24 24"><circle r="0"/></svg>',
])
def test_unsafe_or_unprintable_svg_is_rejected(malicious):
    with pytest.raises(StudioError, match="cannot be used"):
        GuidedIconPack([replace(icon(), svg=malicious)])


def test_license_and_metadata_are_required():
    for license_name in ("", "unknown", "All rights reserved", "CC BY 4.0"):
        with pytest.raises(StudioError):
            GuidedIconPack([replace(icon(), license=license_name)])
    with pytest.raises(StudioError, match="attribution"):
        GuidedIconPack([replace(icon(), license="CC-BY-4.0", attribution="")])
    with pytest.raises(StudioError):
        GuidedIconPack([replace(icon(), keywords=())])
    with pytest.raises(StudioError):
        GuidedIconPack([replace(icon(), label="")])


def test_mapping_input_and_deterministic_content_fingerprint():
    first = icon("arrow")
    second = replace(icon("star"), svg='<svg viewBox="0 0 24 24"><rect x="1" y="1" width="22" height="22"/></svg>')
    pack_a = GuidedIconPack([first, second])
    pack_b = GuidedIconPack([second, {"id": first.id, "label": first.label,
                                      "keywords": list(first.keywords), "license": first.license,
                                      "svg": '<svg stroke="currentColor" fill="none" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg"><path stroke-width="2" d="M2 2 L22 22"/></svg>',
                                      "attribution": "Lucide"}])
    assert pack_a.fingerprint() == pack_b.fingerprint()
    changed = GuidedIconPack([replace(first, label="Diagonal Arrow"), second])
    assert pack_a.fingerprint() != changed.fingerprint()
    assert len(pack_a.fingerprint()) == 64


def test_standard_xml_prolog_is_accepted_but_other_instructions_are_not():
    plain = GuidedIconPack([icon()])
    with_prolog = GuidedIconPack([replace(icon(), svg='<?xml version="1.0" encoding="UTF-8"?>' + SVG)])
    assert plain.fingerprint() == with_prolog.fingerprint()
    with pytest.raises(StudioError):
        GuidedIconPack([replace(icon(), svg='<?xml-stylesheet href="a.css"?>' + SVG)])


def test_class_name_and_reference_cannot_inject_markup():
    pack = GuidedIconPack([icon()])
    with pytest.raises(StudioError):
        pack.use("arrow", 'x" onload="alert(1)')
    with pytest.raises(StudioError):
        pack.use('arrow" onload="alert(1)')
