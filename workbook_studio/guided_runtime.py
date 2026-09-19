"""Opt-in structured runtime for versioned Guided Library categories.

The legacy workbook renderer is intentionally not involved. This adapter only
adds an exact icon pack and a constrained theme to the structured runtime.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from collections.abc import Mapping

from .structured_runtime import StructuredBook, StructuredRuntime


_COLOR = re.compile(r"#[0-9a-fA-F]{6}\Z")
_THEME_KEYS = frozenset({"heading_color", "rule_color"})


def validated_theme(value: object) -> dict[str, str]:
    """Accept only passive print colors, never arbitrary CSS."""
    if value is None:
        return {"heading_color": "#111111", "rule_color": "#333333"}
    if not isinstance(value, Mapping) or set(value) - _THEME_KEYS:
        raise ValueError("The theme has unsupported settings.")
    result = {"heading_color": "#111111", "rule_color": "#333333"}
    for key, color in value.items():
        if not isinstance(color, str) or not _COLOR.fullmatch(color):
            raise ValueError(f"The {key} color must be a six-digit hex value.")
        result[key] = color.lower()
    return result


class GuidedBook(StructuredBook):
    """Shared, print-safe theme for a configured category."""

    def extra_css(self) -> str:
        theme = self.runtime.theme
        return (
            f"h1,h2 {{ color:{theme['heading_color']} }} "
            f".guided-rule {{ border-color:{theme['rule_color']} }} "
            ".guided-icon-credit { font-size:8pt; line-height:1.15; margin:0 0 4pt; }"
        )


class GuidedRuntime(StructuredRuntime):
    """A structured runtime pinned to a validated library definition."""

    strict_fonts = True

    def __init__(self, blocks, icon_pack, category_manifest: Mapping,
                 *, batch_size: int = 8):
        self.icon_pack = icon_pack
        self.theme = validated_theme(category_manifest.get("theme"))
        self.category_manifest = json.loads(json.dumps(
            category_manifest, sort_keys=True, allow_nan=False,
        ))
        super().__init__(blocks, batch_size=batch_size)

    def fingerprint(self) -> str:
        icon_fingerprint = self.icon_pack.fingerprint
        if callable(icon_fingerprint):
            icon_fingerprint = icon_fingerprint()
        payload = {
            "runtime": super().fingerprint(),
            "icons": icon_fingerprint,
            "category": self.category_manifest,
            "theme": self.theme,
        }
        return hashlib.sha256(json.dumps(
            payload, sort_keys=True, separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")).hexdigest()

    def _html(self, meta: dict, plan: dict, intro: dict, pages: list[dict],
              extra_css: str = "") -> str:
        document = super()._html(meta, plan, intro, pages, extra_css=extra_css)
        # The pack has already rejected unsafe SVG; its self-contained symbols
        # are inserted once for all `<use>` references in guided blocks.
        sprite = self.icon_pack.sprite()
        first_page = '<div class="page-inner">'
        if first_page not in document:
            raise ValueError("The structured book has no page for its icon pack.")
        # A zero-sized SVG before the first paged element can make Chromium
        # emit an otherwise blank extra sheet. Keep definitions inside page 1.
        document = document.replace(first_page, first_page + sprite, 1)
        credits = self.category_manifest.get("icon_credits", [])
        if credits:
            copyright_line = (f"<h2>Copyright</h2><p>© {meta['year']} "
                              f"{html.escape(meta['author'])}</p>")
            if copyright_line not in document:
                raise ValueError("The guided book has no copyright page for icon credits.")
            lines = []
            for credit in credits:
                if not isinstance(credit, dict) or any(
                    not isinstance(credit.get(key, ""), str)
                    for key in ("label", "license", "attribution", "source")
                ):
                    raise ValueError("The guided icon credits are invalid.")
                message = " · ".join(part for part in (
                    credit.get("label", ""), credit.get("license", ""),
                    credit.get("attribution", ""), credit.get("source", ""),
                ) if part)
                lines.append(f'<p class="guided-icon-credit">{html.escape(message)}</p>')
            document = document.replace(copyright_line,
                                        copyright_line + "".join(lines), 1)
        return document
