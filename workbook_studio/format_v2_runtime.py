"""Opt-in runtime for immutable version-2 Book Formats.

This module is deliberately separate from the published ``kidsbook`` renderer
and from Guided Library V1.  A runtime is compiled from one already-validated
format manifest and exact, versioned Workbook Block Packages.  The accepted
plan/content JSON repeats those exact references, so a project can never drift
to a newer block version while it is being generated.
"""
from __future__ import annotations

import base64
import hashlib
import html
import io
import json
import shutil
import uuid
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

import pikepdf
from fontTools.ttLib import TTFont
from pypdf import PdfReader, PdfWriter

from kidsbook import config as C
from kidsbook import export as pdf_export
from kidsbook.fit import browser

from .block_packages import WorkbookBlockPackage
from .build import BuildReadiness, BuildResult
from .extension_blocks import BlockRegistry
from .format_v2_schema import PAGE_UNITS, ValidatedFormatV2
from .guided_icons import GuidedIconPack
from .models import Stage, StudioError
from .structured_runtime import StructuredBook, StructuredRuntime
from .storage import atomic_write_json


BlockRef = tuple[str, int]

__all__ = (
    "FormatV2Book", "FormatV2Runtime", "RuntimeAsset", "RuntimeFont",
)


@dataclass(frozen=True)
class RuntimeFont:
    """Trusted bytes for one exact font reference.

    The regular face is required.  A missing bold face intentionally reuses
    the regular bytes; browsers still embed the selected font rather than
    silently falling back to an unpinned system font.
    """

    regular: bytes
    bold: bytes | None = None


@dataclass(frozen=True)
class RuntimeAsset:
    """Trusted bytes for one exact picture, image, or title-page PDF reference."""

    media_type: str
    data: bytes


class FormatV2Book(StructuredBook):
    """Style entry point for a Book Format V2 category."""


def _ref(value: Mapping[str, object]) -> BlockRef:
    return str(value["id"]), int(value["version"])


def _ref_json(value: BlockRef) -> dict[str, object]:
    return {"id": value[0], "version": value[1]}


class FormatV2Runtime(StructuredRuntime):
    """Complete CategoryRuntime for a validated, fifteen-unit Book Format.

    All binary inputs are supplied as exact-version mappings by the catalog
    compiler.  This runtime never searches by filename and never substitutes a
    missing block, icon, font, image, or PDF.
    """

    strict_fonts = True

    def __init__(
        self,
        definition: ValidatedFormatV2,
        block_packages: Mapping[BlockRef, WorkbookBlockPackage],
        *,
        icon_pack: GuidedIconPack,
        icon_versions: Mapping[str, int],
        fonts: Mapping[BlockRef, RuntimeFont],
        pictures: Mapping[BlockRef, RuntimeAsset] | None = None,
        assets: Mapping[BlockRef, RuntimeAsset] | None = None,
        batch_size: int = 8,
    ):
        if not isinstance(definition, ValidatedFormatV2):
            raise ValueError("FormatV2Runtime needs a validated V2 Book Format")
        if not isinstance(icon_pack, GuidedIconPack):
            raise ValueError("FormatV2Runtime needs a validated icon pack")
        self.definition = definition
        self.manifest = definition.manifest()
        self.icon_pack = icon_pack
        self.icon_versions = dict(icon_versions)
        self.fonts = dict(fonts)
        self.pictures = dict(pictures or {})
        self.assets = dict(assets or {})

        selected_icons = {_ref(item) for item in self.manifest["icons"]}
        actual_icons = {
            (icon_id, self.icon_versions.get(icon_id))
            for icon_id in icon_pack.ids if icon_id in self.icon_versions
        }
        missing_icons = sorted(selected_icons - actual_icons)
        if missing_icons:
            raise ValueError(f"missing exact icon assets: {missing_icons}")

        selected_pictures = {
            _ref(item) for item in self.manifest.get("pictures", [])
        }
        missing_pictures = sorted(selected_pictures - set(self.pictures))
        if missing_pictures:
            raise ValueError(f"missing exact picture assets: {missing_pictures}")
        for picture_ref in sorted(selected_pictures):
            picture = self.pictures[picture_ref]
            if (not isinstance(picture, RuntimeAsset) or not picture.data
                    or picture.media_type != "image/png"):
                raise ValueError(f"invalid exact picture asset: {picture_ref}")
        picture_versions = {identifier: version for identifier, version in selected_pictures}
        picture_markup: dict[str, str] = {}

        def render_picture(identifier: str) -> str:
            version = picture_versions.get(identifier)
            if version is None:
                raise ValueError(f"picture {identifier!r} is not selected by this Book Format")
            if identifier not in picture_markup:
                picture = self.pictures[(identifier, version)]
                encoded = base64.b64encode(picture.data).decode("ascii")
                # The wrapper owns the accessible name. The image itself is a
                # normalized, exact-version PNG and cannot inject markup.
                picture_markup[identifier] = (
                    f'<img src="data:image/png;base64,{encoded}" alt="" '
                    'aria-hidden="true" decoding="sync">'
                )
            return picture_markup[identifier]

        selected_fonts = {
            _ref(self.manifest["fonts"][role]) for role in ("body", "heading")
        }
        font_names: set[str] = set()
        for font_ref in sorted(selected_fonts):
            font = self.fonts.get(font_ref)
            if (not isinstance(font, RuntimeFont)
                    or not isinstance(font.regular, bytes) or not font.regular):
                raise ValueError(f"missing exact font asset: {font_ref}")
            if font.bold is not None and (not isinstance(font.bold, bytes) or not font.bold):
                raise ValueError(f"invalid bold font asset: {font_ref}")
            try:
                font_names.add(self._font_postscript_name(font.regular))
                if font.bold:
                    font_names.add(self._font_postscript_name(font.bold))
            except Exception as exc:
                raise ValueError(f"invalid exact font asset: {font_ref}") from exc
        self._selected_font_names = frozenset(font_names)

        chosen: dict[str, WorkbookBlockPackage] = {}
        definitions = []
        for order, item in enumerate(self.manifest["blocks"]):
            block_ref = _ref(item["ref"])
            package = block_packages.get(block_ref)
            if not isinstance(package, WorkbookBlockPackage):
                raise ValueError(f"missing exact block package: {block_ref}")
            if (package.id, package.version) != block_ref:
                raise ValueError(f"block package identity does not match {block_ref}")
            if package.units != item["allowed_units"][0]:
                raise ValueError(f"block package size does not match {block_ref}")
            package_manifest = package.manifest()
            required_icons = {_ref(ref) for ref in package_manifest["assets"]["icons"]}
            required_pictures = {
                _ref(ref) for ref in package_manifest["assets"].get("pictures", [])
            }
            required_fonts = {_ref(ref) for ref in package_manifest["assets"]["fonts"]}
            if not required_icons <= selected_icons:
                raise ValueError(f"block {package.id} uses an unselected icon")
            if not required_pictures <= selected_pictures:
                raise ValueError(f"block {package.id} uses an unselected picture")
            if not required_fonts <= selected_fonts:
                raise ValueError(f"block {package.id} uses an unselected font")
            chosen[package.id] = package
            block = package.to_block_definition(icon_pack.use, render_picture)
            # Package order is global library metadata; format list order is
            # local and gives this isolated registry unique deterministic order.
            definitions.append(replace(block, order=order))
        self.packages = chosen

        title = self.manifest["title_page"]
        asset_by_key = {entry["key"]: _ref(entry["ref"])
                        for entry in self.manifest["assets"]}
        self._asset_by_key = asset_by_key
        required_assets: set[BlockRef] = set()
        if title["mode"] == "dynamic" and title.get("hero_asset"):
            required_assets.add(asset_by_key[title["hero_asset"]])
        elif title["mode"] == "pdf":
            required_assets.update(_ref(value) for value in title["pages"].values())
        for asset_ref in sorted(required_assets):
            asset = self.assets.get(asset_ref)
            if not isinstance(asset, RuntimeAsset) or not asset.data:
                raise ValueError(f"missing exact format asset: {asset_ref}")
        if title["mode"] == "dynamic" and title.get("hero_asset"):
            asset = self.assets[asset_by_key[title["hero_asset"]]]
            if asset.media_type not in {"image/png", "image/jpeg", "image/webp"}:
                raise ValueError("dynamic title artwork must be a validated raster image")
        if title["mode"] == "pdf":
            for value in title["pages"].values():
                asset = self.assets[_ref(value)]
                if asset.media_type != "application/pdf":
                    raise ValueError("uploaded title pages must be PDF assets")
                try:
                    if len(PdfReader(io.BytesIO(asset.data)).pages) != 1:
                        raise ValueError("not one page")
                except Exception as exc:
                    raise ValueError("uploaded title page is not a one-page PDF") from exc

        registry = BlockRegistry(
            definitions, supported_trims=tuple(self.manifest["supported_trims"]),
        )
        super().__init__(registry, batch_size=batch_size)

    def fingerprint(self) -> str:
        payload = {
            "structured_runtime": super().fingerprint(),
            "format": self.definition.fingerprint,
            "packages": {block_id: package.fingerprint
                         for block_id, package in sorted(self.packages.items())},
            "icons": self.icon_pack.fingerprint(),
            "icon_versions": dict(sorted(self.icon_versions.items())),
            "fonts": {
                f"{key[0]}@{key[1]}": {
                    "regular": hashlib.sha256(value.regular).hexdigest(),
                    "bold": hashlib.sha256(value.bold).hexdigest() if value.bold else None,
                }
                for key, value in sorted(self.fonts.items())
            },
            "pictures": {
                f"{key[0]}@{key[1]}": {
                    "media_type": value.media_type,
                    "sha256": hashlib.sha256(value.data).hexdigest(),
                }
                for key, value in sorted(self.pictures.items())
            },
            "assets": {
                f"{key[0]}@{key[1]}": {
                    "media_type": value.media_type,
                    "sha256": hashlib.sha256(value.data).hexdigest(),
                }
                for key, value in sorted(self.assets.items())
            },
        }
        digest = hashlib.sha256(json.dumps(
            payload, sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8"))
        digest.update(Path(__file__).read_bytes())
        return digest.hexdigest()

    def validate_spec(self, spec) -> None:
        super().validate_spec(spec)
        if spec.trim not in self.definition.trims:
            raise StudioError(
                "invalid_trim", "This Book Format does not support that page size.",
                stage=Stage.DETAILS,
            )

    def phase_schedule(self, page_count: int) -> tuple[str, ...]:
        """Allocate contiguous phase ranges with exact largest-remainder math."""
        if type(page_count) is not int or page_count < 1:
            raise ValueError("page_count must be a positive whole number")
        phases = self.manifest["progression"]["phases"]
        floors = [page_count * phase["weight"] // 100 for phase in phases]
        remainders = [page_count * phase["weight"] % 100 for phase in phases]
        remaining = page_count - sum(floors)
        for index in sorted(range(len(phases)), key=lambda i: (-remainders[i], i))[:remaining]:
            floors[index] += 1
        schedule = tuple(
            phase["id"]
            for phase, count in zip(phases, floors)
            for _ in range(count)
        )
        if len(schedule) != page_count:
            raise ValueError("progression allocation did not fill the book")
        return schedule

    def _phase_ranges(self, page_count: int) -> list[dict[str, object]]:
        schedule = self.phase_schedule(page_count)
        result = []
        cursor = 0
        for phase in self.manifest["progression"]["phases"]:
            count = schedule.count(phase["id"])
            item = {
                "id": phase["id"], "difficulty": phase["difficulty"],
                "page_count": count, "block_ids": phase["block_ids"],
            }
            if count:
                item["first_page"] = cursor + 1
                item["last_page"] = cursor + count
            result.append(item)
            cursor += count
        return result

    def _validate_plan(self, data: dict, meta: dict) -> dict:
        pages = data.get("pages")
        if (set(data) != {"schema_version", "pages"}
                or data.get("schema_version") != 2
                or not isinstance(pages, list) or len(pages) != meta["pages"]):
            raise StudioError(
                "invalid_response", "The plan needs every content page in the V2 format.",
                stage=Stage.PLAN,
            )
        phases = {phase["id"]: phase for phase in self.manifest["progression"]["phases"]}
        expected_phases = self.phase_schedule(meta["pages"])
        max_slots = self.manifest["page_model"]["max_slots"]
        for number, (entry, expected_phase) in enumerate(zip(pages, expected_phases), 1):
            if (not isinstance(entry, dict)
                    or set(entry) != {"page", "phase", "title", "slots"}
                    or type(entry.get("page")) is not int or entry["page"] != number
                    or entry.get("phase") != expected_phase
                    or not isinstance(entry.get("title"), str)
                    or not 1 <= len(entry["title"].strip()) <= 100
                    or not isinstance(entry.get("slots"), list)
                    or not 1 <= len(entry["slots"]) <= max_slots):
                raise StudioError("invalid_response", f"Check plan page {number}.", stage=Stage.PLAN)
            total = 0
            permitted = set(phases[expected_phase]["block_ids"])
            for slot_number, slot in enumerate(entry["slots"], 1):
                if (not isinstance(slot, dict)
                        or set(slot) != {"slot", "units", "block"}
                        or type(slot.get("slot")) is not int or slot["slot"] != slot_number
                        or type(slot.get("units")) is not int
                        or not isinstance(slot.get("block"), dict)
                        or set(slot["block"]) != {"id", "version"}):
                    raise StudioError(
                        "invalid_response", f"Check plan page {number}, slot {slot_number}.",
                        stage=Stage.PLAN,
                    )
                block_id = slot["block"].get("id")
                package = self.packages.get(block_id)
                if (package is None or block_id not in permitted
                        or slot["block"].get("version") != package.version
                        or slot["units"] != package.units):
                    raise StudioError(
                        "invalid_response",
                        f"Plan page {number}, slot {slot_number} uses an unavailable block or version.",
                        stage=Stage.PLAN,
                    )
                total += slot["units"]
            if total != PAGE_UNITS:
                raise StudioError(
                    "invalid_response", f"Plan page {number} must total exactly 15 units, not {total}.",
                    stage=Stage.PLAN,
                )
        return data

    def _validate_batch(self, data: dict, expected: list[dict], trim: str) -> dict:
        pages = data.get("pages")
        if (set(data) != {"schema_version", "pages"}
                or data.get("schema_version") != 2
                or not isinstance(pages, list) or len(pages) != len(expected)):
            raise StudioError(
                "invalid_response", "This batch needs every planned V2 page in order.",
                stage=Stage.CONTENT,
            )
        for entry, planned in zip(pages, expected):
            planned_slots = planned["slots"]
            if (not isinstance(entry, dict) or set(entry) != {"page", "slots"}
                    or entry.get("page") != planned["page"]
                    or not isinstance(entry.get("slots"), list)
                    or len(entry["slots"]) != len(planned_slots)):
                raise StudioError(
                    "invalid_response", f"Content page {planned['page']} does not match the plan.",
                    stage=Stage.CONTENT,
                )
            for supplied, expected_slot in zip(entry["slots"], planned_slots):
                if (not isinstance(supplied, dict)
                        or set(supplied) != {"slot", "block", "content"}
                        or supplied.get("slot") != expected_slot["slot"]
                        or supplied.get("block") != expected_slot["block"]):
                    raise StudioError(
                        "invalid_response",
                        f"Content page {planned['page']}, slot {expected_slot['slot']} does not match the plan.",
                        stage=Stage.CONTENT,
                    )
                block_id = expected_slot["block"]["id"]
                try:
                    self.blocks.validate(block_id, supplied["content"])
                    self.blocks.render(block_id, supplied["content"])
                    self.blocks.answer(block_id, supplied["content"])
                except StudioError as exc:
                    raise StudioError(
                        "invalid_response",
                        f"Check content page {planned['page']}, slot {expected_slot['slot']}.",
                        details=exc.details or (exc.message,), stage=Stage.CONTENT,
                    ) from None
        return data

    def _shared_prompt(self, meta: dict) -> str:
        return (
            f"Book: {meta['title']}\nAuthor: {meta['author']}\n"
            f"Topic/category: {meta['niche']}\nAudience: {meta['audience']}\n"
            f"Page size: {meta['trim']}\nAdditional details: "
            f"{json.dumps(meta.get('details', {}), ensure_ascii=False)}\n"
            "Return one complete JSON object only, without Markdown.\n"
        )

    def _sample_plan_page(self, number: int, phase_id: str) -> dict:
        phase = next(item for item in self.manifest["progression"]["phases"]
                     if item["id"] == phase_id)
        package = self.packages[phase["block_ids"][0]]
        return {
            "page": number, "phase": phase_id, "title": f"Activity {number}",
            "slots": [
                {"slot": slot, "units": package.units,
                 "block": {"id": package.id, "version": package.version}}
                for slot in range(1, PAGE_UNITS // package.units + 1)
            ],
        }

    def get_prompt(self, service, project, stage: Stage | str,
                   *, batch_number: int | None = None) -> str:
        stage = self._stage(stage)
        path = service.resolve_project(project)
        meta = self._meta(path)
        shared = self._shared_prompt(meta)
        if stage == Stage.BLOCKS:
            raise StudioError(
                "stage_skipped", "This Book Format already pins its block packages.",
                stage=Stage.BLOCKS,
            )
        if stage == Stage.PLAN:
            schedule = self.phase_schedule(meta["pages"])
            examples = [self._sample_plan_page(number, schedule[number - 1])
                        for number in range(1, min(2, meta["pages"]) + 1)]
            phase_rules = self._phase_ranges(meta["pages"])
            choices = [
                {"block": _ref_json((package.id, package.version)), "units": package.units}
                for package in self.packages.values()
            ]
            return (
                shared + f"Create exactly {meta['pages']} content pages using schema_version 2. "
                "Every page has page, phase, title, and slots. Every slot has slot, units, and "
                "an exact block {id, version}. Slot numbers start at 1. Every page must total "
                "exactly 15 units and may not mix phases. Use only blocks allowed by that phase.\n"
                f"Exact block choices: {json.dumps(choices, ensure_ascii=False)}\n"
                f"Required progression: {json.dumps(phase_rules, ensure_ascii=False)}\n"
                f"JSON shape example: {json.dumps({'schema_version': 2, 'pages': examples}, ensure_ascii=False)}"
            )
        plan = self._validated_plan(path, meta)
        if stage == Stage.INTRO:
            return (
                shared + "Write a brief introduction that fits one print page. "
                "Return {\"heading\": \"...\", \"paragraphs\": [\"...\"]}.\n"
                "Planned activities:\n" + json.dumps(plan["pages"][:12], ensure_ascii=False)
            )
        if stage == Stage.CONTENT:
            entries = self._batch_entries(plan, batch_number)
            examples = []
            for entry in entries:
                examples.append({
                    "page": entry["page"],
                    "slots": [
                        {"slot": slot["slot"], "block": slot["block"],
                         "content": self.blocks.mock(slot["block"]["id"])}
                        for slot in entry["slots"]
                    ],
                })
            return (
                shared + "Fill every planned slot in order. Repeat each exact block reference; "
                "do not add, remove, resize, or reorder slots.\n"
                f"Block contracts:\n{self.blocks.prompt_contracts}\n"
                f"Planned pages: {json.dumps(entries, ensure_ascii=False)}\n"
                f"JSON shape with safe sample content: "
                f"{json.dumps({'schema_version': 2, 'pages': examples}, ensure_ascii=False)}"
            )
        raise StudioError("unsupported_stage", "This stage has no prompt.")

    @staticmethod
    def _font_kind(data: bytes) -> tuple[str, str]:
        if data[:4] == b"OTTO":
            return "font/otf", "opentype"
        if data[:4] == b"wOF2":
            return "font/woff2", "woff2"
        return "font/ttf", "truetype"

    def _font_css(self) -> str:
        rules = []
        for role, family in (("body", "FormatBody"), ("heading", "FormatHeading")):
            font = self.fonts[_ref(self.manifest["fonts"][role])]
            faces = ((400, font.regular), (700, font.bold or font.regular))
            for weight, data in faces:
                mime, kind = self._font_kind(data)
                encoded = base64.b64encode(data).decode("ascii")
                rules.append(
                    f"@font-face{{font-family:{family};src:url(data:{mime};base64,{encoded}) "
                    f"format('{kind}');font-style:normal;font-weight:{weight}}}"
                )
        return "".join(rules)

    def _title_markup(self, meta: dict) -> str:
        title = self.manifest["title_page"]
        if title["mode"] == "pdf":
            return '<div class="format-pdf-title-placeholder" aria-hidden="true"></div>'
        author = (f"<p>{html.escape(meta['author'])}</p>" if title["show_author"] else "")
        hero = ""
        if title.get("hero_asset"):
            asset = self.assets[self._asset_by_key[title["hero_asset"]]]
            data = base64.b64encode(asset.data).decode("ascii")
            hero = (f'<img class="format-title-hero" alt="" '
                    f'src="data:{asset.media_type};base64,{data}">')
        return (
            f'<div class="format-title format-title-{title["template"]}">'
            f"{hero}<h1>{html.escape(meta['title'])}</h1>{author}</div>"
        )

    def _html(self, meta: dict, plan: dict, intro: dict, pages: list[dict],
              extra_css: str = "") -> str:
        trim = C.get_trim(meta["trim"])
        theme = self.manifest["theme"]
        padding = self.manifest["page_model"]["slot_padding_pt"]
        page_by_number = {entry["page"]: entry for entry in pages}
        sections = [
            self._title_markup(meta),
            f"<h2>Copyright</h2><p>© {meta['year']} {html.escape(meta['author'])}</p>",
            "<h2>Contents</h2>" + "".join(
                f"<p>{entry['page']}. {html.escape(entry['title'])}</p>"
                for entry in plan["pages"][:8]
            ) + ("<p>More activities follow.</p>" if len(plan["pages"]) > 8 else ""),
            f"<h2>{html.escape(intro['heading'])}</h2>" + "".join(
                f"<p>{html.escape(paragraph)}</p>" for paragraph in intro["paragraphs"]
            ),
            "",
        ]
        for planned in plan["pages"]:
            supplied = page_by_number[planned["page"]]
            rendered_slots = []
            for planned_slot, content_slot in zip(planned["slots"], supplied["slots"]):
                block_id = planned_slot["block"]["id"]
                markup = self.blocks.render(block_id, content_slot["content"])
                rendered_slots.append(
                    f'<div class="format-slot format-units-{planned_slot["units"]}" '
                    f'data-slot="{planned_slot["slot"]}" '
                    f'data-block-ref="{html.escape(block_id)}@{planned_slot["block"]["version"]}">'
                    f"{markup}</div>"
                )
            sections.append(
                f'<div class="format-slot-grid" aria-label="{html.escape(planned["title"], quote=True)}">'
                f'{"".join(rendered_slots)}</div>'
            )
        sections.append("")
        rendered = "".join(
            f'<div class="page {"recto" if index % 2 else "verso"}">'
            f'<div class="page-inner">{body}</div></div>'
            for index, body in enumerate(sections, 1)
        )
        sprite = self.icon_pack.sprite(icon_id for icon_id, _ in map(_ref, self.manifest["icons"]))
        # A zero-sized inline SVG still creates a text line box in Chromium.
        # Keep the V2 sprite in this page for <use> references without letting
        # it steal vertical space from the full-height title layout.
        sprite = f'<div class="format-icon-sprite">{sprite}</div>'
        rendered = rendered.replace('<div class="page-inner">',
                                    '<div class="page-inner">' + sprite, 1)
        stylesheet = f"""
        {self._font_css()}
        @page {{size:{trim.trim_w}in {trim.trim_h}in;margin:0}}
        * {{box-sizing:border-box}} html,body {{margin:0;padding:0}}
        body {{font-family:FormatBody,sans-serif;color:#111}}
        .page {{width:{trim.trim_w}in;height:{trim.trim_h}in;break-after:page;page-break-after:always;
                padding-top:{trim.margin_top + .08}in;padding-bottom:{trim.margin_bottom + .08}in}}
        .page:last-child {{break-after:auto;page-break-after:auto}}
        .page.recto {{padding-left:{trim.margin_inside + .08}in;padding-right:{trim.margin_outside + .08}in}}
        .page.verso {{padding-left:{trim.margin_outside + .08}in;padding-right:{trim.margin_inside + .08}in}}
        .page-inner {{height:100%;overflow:visible}}
        .format-icon-sprite {{position:absolute;width:0;height:0;overflow:hidden}}
        h1,h2 {{font-family:FormatHeading,sans-serif;color:{theme['heading_color']}}}
        h1 {{font-size:28pt;margin:0 0 18pt}} h2 {{font-size:17pt;margin:0 0 14pt}}
        p {{font-size:12pt;line-height:1.35;margin:0 0 10pt}}
        .format-title {{height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center}}
        .format-title-playful-grid {{background:linear-gradient(135deg,transparent 74%,{theme['accent_color']}22 74%)}}
        .format-title-hero {{display:block;max-width:72%;max-height:48%;object-fit:contain;margin:0 auto 18pt}}
        .format-slot-grid {{height:100%;display:grid;grid-template-rows:repeat(15,minmax(0,1fr));min-height:0}}
        .format-slot {{min-height:0;padding:{padding}pt;color:#111;border-color:{theme['rule_color']}}}
        .format-units-3 {{grid-row:span 3}} .format-units-5 {{grid-row:span 5}}
        .format-units-15 {{grid-row:span 15}}
        .format-slot > section,.format-slot .wbp-root {{height:100%;min-height:0}}
        {self.blocks.css}
        {extra_css}
        """
        return (
            '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            f"<title>{html.escape(meta['title'])}</title><style>{stylesheet}</style>"
            f"</head><body>{rendered}</body></html>"
        )

    def _merge_pdf_title(self, generated: Path, target: Path, trim: str) -> None:
        ref = _ref(self.manifest["title_page"]["pages"][trim])
        title = PdfReader(io.BytesIO(self.assets[ref].data))
        body = PdfReader(str(generated))
        if len(title.pages) != 1 or not body.pages:
            raise StudioError(
                "invalid_title_pdf", "The uploaded title page is no longer a one-page PDF.",
                stage=Stage.BUILD,
            )
        writer = PdfWriter()
        writer.add_page(title.pages[0])
        for page in body.pages[1:]:
            writer.add_page(page)
        with target.open("wb") as stream:
            writer.write(stream)

    @staticmethod
    def _font_postscript_name(data: bytes) -> str:
        with TTFont(io.BytesIO(data), lazy=True) as font:
            name_table = font["name"]
            values = [record.toUnicode().strip() for record in name_table.names
                      if record.nameID == 6 and record.toUnicode().strip()]
        if not values:
            raise ValueError("a selected font has no PostScript name")
        return values[0]

    def _expected_font_names(self) -> set[str]:
        return set(self._selected_font_names)

    def _unexpected_fonts(self, fonts: Mapping[str, bool], trim: str) -> list[str]:
        expected = self._expected_font_names()
        if self.manifest["title_page"]["mode"] == "pdf":
            asset_ref = _ref(self.manifest["title_page"]["pages"][trim])
            with pikepdf.open(io.BytesIO(self.assets[asset_ref].data)) as title_pdf:
                expected.update(name.split("+")[-1]
                                for name in pdf_export._font_report(title_pdf))
        return sorted(name for name in fonts if name.split("+")[-1] not in expected)

    def _verified_output(self, project: Path, meta: dict, count: int) -> tuple[Path | None, bool]:
        """Verify only V2 build manifests produced from the current pinned inputs."""
        builds = self._path(project, "out/builds", Stage.BUILD)
        if not builds.is_dir():
            return None, False
        candidates = sorted(
            (item for item in builds.iterdir()
             if item.is_dir() and item.name.startswith("build-")),
            key=lambda item: item.name, reverse=True,
        )
        if not candidates:
            return None, False
        try:
            inputs = self._inputs(project, count)
        except (OSError, StudioError):
            return None, True
        for candidate in candidates:
            try:
                manifest = json.loads(self._path(
                    project, f"out/builds/{candidate.name}/manifest.json", Stage.BUILD,
                ).read_text(encoding="utf-8"))
                preflight = manifest.get("preflight", {})
                readiness = manifest.get("readiness", {})
                if (manifest.get("schema_version") != 2
                        or manifest.get("format_fingerprint") != self.definition.fingerprint
                        or manifest.get("engine") != meta["studio"]["engine"]
                        or manifest.get("category") != meta["studio"]["category"]
                        or manifest.get("style") != meta["studio"]["style"]
                        or manifest.get("definition_fingerprints")
                        != meta["studio"].get("definition_fingerprints")
                        or manifest.get("inputs") != inputs
                        or preflight.get("trim_label") != meta["trim"]
                        or not preflight.get("trim_ok")
                        or not preflight.get("page_count_even")
                        or not preflight.get("fonts_embedded")
                        or preflight.get("unexpected_fonts") != []
                        or preflight.get("margin_violations") != []
                        or type(preflight.get("pages")) is not int
                        or preflight["pages"] != readiness.get("physical_pages")
                        or not 24 <= preflight["pages"] <= 828
                        or any("margin scan skipped" in note
                               for note in preflight.get("notes", []))):
                    continue
                outputs = manifest["outputs"]
                if all(
                    self._hash(self._path(
                        project, f"out/builds/{candidate.name}/{name}", Stage.BUILD,
                    )) == outputs[name]
                    for name in ("book.html", "book.pdf", "plan.html", "answers.md")
                ):
                    return candidate / "book.pdf", True
            except (OSError, ValueError, KeyError, TypeError, StudioError):
                continue
        return None, True

    def build_pdf(self, service, project, progress=None) -> BuildResult:
        """Build and preflight a V2 book; PDF title pages replace sheet one."""
        path = service.resolve_project(project)
        meta = self._meta(path)
        plan, intro, pages, count = self._complete(path, meta)
        readiness = BuildReadiness(len(pages), len(pages) + 6, count, meta["trim"])
        input_hashes = self._inputs(path, count)
        builds = self._path(path, "out/builds", Stage.BUILD)
        builds.mkdir(parents=True, exist_ok=True)
        temporary = self._path(path, f"out/builds/.building-{uuid.uuid4().hex}", Stage.BUILD)
        temporary.mkdir(exist_ok=False)
        warnings: list[str] = []

        def report(step: str, message: str) -> None:
            if progress:
                try:
                    progress(step, message)
                except Exception:
                    pass

        try:
            report("render", "Laying out the selected Book Format.")
            book_type = self._book_type(service, meta["studio"]["style"])
            document = book_type(self, meta, plan, intro, pages).to_html()
            with browser() as browser_page:
                browser_page.set_content(document, wait_until="load")
                browser_page.evaluate("() => document.fonts.ready")
                overflows = browser_page.evaluate("""() => [...document.querySelectorAll('.page-inner')]
                    .flatMap((node, i) => node.scrollHeight > node.clientHeight + 2 ? [i + 1] : [])""")
                if overflows:
                    raise StudioError(
                        "pages_do_not_fit", "Some pages overflow their printable area.",
                        details=(f"Pages: {overflows}",), stage=Stage.BUILD,
                    )
                (temporary / "book.html").write_text(document, encoding="utf-8")
                report("pdf", "Creating the print PDF.")
                generated = temporary / ("generated.pdf" if self.manifest["title_page"]["mode"] == "pdf"
                                         else "book.pdf")
                pdf_export.export_pdf(browser_page, document, generated,
                                      trim=C.get_trim(meta["trim"]))
            if self.manifest["title_page"]["mode"] == "pdf":
                self._merge_pdf_title(generated, temporary / "book.pdf", meta["trim"])
                generated.unlink()
            plan_html = "<html><body><ol>" + "".join(
                f"<li>{html.escape(entry['title'])}<ul>" + "".join(
                    f"<li>{html.escape(slot['block']['id'])}@{slot['block']['version']} "
                    f"({slot['units']} units)</li>" for slot in entry["slots"]
                ) + "</ul></li>" for entry in plan["pages"]
            ) + "</ol></body></html>"
            (temporary / "plan.html").write_text(plan_html, encoding="utf-8")
            answers = [f"# Answer key — {meta['title']}", ""]
            for entry in pages:
                for slot in entry["slots"]:
                    answer = self.blocks.answer(slot["block"]["id"], slot["content"])
                    if answer:
                        answers.extend((f"## Page {entry['page']} · Slot {slot['slot']}", answer, ""))
            (temporary / "answers.md").write_text("\n".join(answers), encoding="utf-8")
            report("preflight", "Checking PDF size, margins, and embedded fonts.")
            preflight = pdf_export.preflight(
                temporary / "book.pdf", readiness.physical_pages,
                trim=C.get_trim(meta["trim"]),
            )
            preflight.unexpected_fonts = self._unexpected_fonts(preflight.fonts, meta["trim"])
            if preflight.pages > 120:
                bad, notes = pdf_export._margin_scan(
                    temporary / "book.pdf", C.get_trim(meta["trim"]), sample_every=1,
                )
                preflight.margin_violations = bad
                preflight.notes = [note for note in preflight.notes
                                   if "margin scan sampled" not in note] + notes
            if (not preflight.ok or preflight.pages != readiness.physical_pages
                    or not 24 <= preflight.pages <= 828
                    or preflight.unexpected_fonts
                    or any("margin scan skipped" in note for note in preflight.notes)):
                raise StudioError(
                    "preflight_failed", "The PDF did not pass all print checks.",
                    details=(preflight.summary(),), stage=Stage.BUILD,
                )
            if self._inputs(path, count) != input_hashes:
                raise StudioError("inputs_changed", "Book content changed during the build.",
                                  stage=Stage.BUILD)
            outputs = {name: self._hash(temporary / name) for name in
                       ("book.html", "book.pdf", "plan.html", "answers.md")}
            manifest = {
                "schema_version": 2, "engine": meta["studio"]["engine"],
                "category": meta["studio"]["category"], "style": meta["studio"]["style"],
                "definition_fingerprints": meta["studio"].get("definition_fingerprints"),
                "format_fingerprint": self.definition.fingerprint,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "readiness": asdict(readiness), "inputs": input_hashes,
                "outputs": outputs, "preflight": {**asdict(preflight), "ok": preflight.ok},
            }
            atomic_write_json(temporary / "manifest.json", manifest)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            target = self._path(
                path, f"out/builds/build-{stamp}-{uuid.uuid4().hex[:12]}", Stage.BUILD,
            )
            temporary.rename(target)
        except Exception as exc:
            if (temporary.exists() and not temporary.is_symlink()
                    and temporary.resolve().parent == builds.resolve()
                    and temporary.name.startswith(".building-")):
                shutil.rmtree(temporary)
            if isinstance(exc, StudioError):
                raise
            raise StudioError(
                "build_failed", "The workbook could not be built; no PDF was published.",
                details=(str(exc),), stage=Stage.BUILD,
            ) from None
        try:
            service._event(path, "build_published", output=f"out/builds/{target.name}")
        except OSError:
            warnings.append("The PDF is saved, but the progress log was not updated.")
        report("complete", "The print PDF is ready.")
        return BuildResult(
            target, target / "book.pdf", target / "book.html", target / "plan.html",
            target / "answers.md", preflight.summary(), tuple(warnings),
        )
