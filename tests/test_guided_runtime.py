"""Guided categories do not require or mutate the legacy book renderer."""
from __future__ import annotations

import pytest

from workbook_studio.guided_runtime import GuidedRuntime, validated_theme


def test_theme_rejects_arbitrary_css():
    assert validated_theme(None) == {
        "heading_color": "#111111", "rule_color": "#333333",
    }
    assert validated_theme({"heading_color": "#ABCDEF"})["heading_color"] == "#abcdef"
    with pytest.raises(ValueError):
        validated_theme({"heading_color": "red; display:none"})
    with pytest.raises(ValueError):
        validated_theme({"custom_css": "body { display:none }"})


def test_guided_runtime_pins_icon_and_manifest_changes(monkeypatch):
    class FakeBlocks:
        ids = ("sample",)

        def mock(self, _):
            return {}

        def render(self, *_):
            return "<p>Sample</p>"

        def answer(self, *_):
            return "answer"

        def budget(self, *_):
            return 1.0

    class FakeIcons:
        fingerprint = "icons-a"

        def sprite(self):
            return '<svg id="guided-sprite" width="0" height="0"></svg>'

    monkeypatch.setattr(
        "workbook_studio.structured_runtime.StructuredRuntime.__init__",
        lambda self, blocks, batch_size=8: None,
    )
    monkeypatch.setattr(
        "workbook_studio.structured_runtime.StructuredRuntime.fingerprint",
        lambda self: "base-runtime",
    )
    first = GuidedRuntime(FakeBlocks(), FakeIcons(), {"id": "sample"})
    same = GuidedRuntime(FakeBlocks(), FakeIcons(), {"id": "sample"})
    changed = GuidedRuntime(FakeBlocks(), FakeIcons(), {"id": "another"})
    assert first.fingerprint() == same.fingerprint()
    assert first.fingerprint() != changed.fingerprint()


def test_icon_sprite_and_license_credits_are_inside_pages_and_escaped(monkeypatch):
    class FakeBlocks:
        pass

    class FakeIcons:
        fingerprint = "icons-a"

        def sprite(self):
            return '<svg id="guided-sprite" width="0" height="0"></svg>'

    monkeypatch.setattr(
        "workbook_studio.structured_runtime.StructuredRuntime.__init__",
        lambda self, blocks, batch_size=8: None,
    )
    monkeypatch.setattr(
        "workbook_studio.structured_runtime.StructuredRuntime._html",
        lambda self, meta, plan, intro, pages, extra_css="": (
            '<body><div class="page"><div class="page-inner"><h1>Title</h1></div></div>'
            f'<div class="page"><div class="page-inner"><h2>Copyright</h2><p>© {meta["year"]} '
            f'{meta["author"]}</p></div></div></body>'
        ),
    )
    runtime = GuidedRuntime(FakeBlocks(), FakeIcons(), {
        "id": "sample", "icon_credits": [{"id": "dot", "label": "Dot <unsafe>",
                                             "license": "CC-BY-4.0",
                                             "attribution": "A & B", "source": "local"}],
    })
    document = runtime._html({"year": 2026, "author": "Author"}, {}, {}, [])
    assert '<div class="page-inner"><svg id="guided-sprite"' in document
    assert "Dot &lt;unsafe&gt; · CC-BY-4.0 · A &amp; B · local" in document
    assert "Dot <unsafe>" not in document
    assert document.count('id="guided-sprite"') == 1


def test_guided_runtime_enables_strict_font_preflight():
    assert GuidedRuntime.strict_fonts is True
