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
from kidsbook import icons as builtin_icons
from kidsbook.copytext import REVIEW_SENTENCE, copyright_paragraphs
from kidsbook.fit import browser

from .block_packages import CSS_CHUNK, WorkbookBlockPackage, layout_grows
from .build import BuildReadiness, BuildResult
from . import format_v2_layout as layout
from . import format_v2_planner as planner
from .format_v2_design import (
    DEFAULT_AGE_BAND, DEFAULT_BLOCK_STYLE, HEADER_GAP_IN, tokens as design_tokens,
)
from .extension_blocks import BlockRegistry
from .format_v2_schema import PAGE_UNITS, ValidatedFormatV2
from .guided_icons import GuidedIconPack
from .models import Stage, StudioError
from .structured_runtime import StructuredBook, StructuredRuntime
from .storage import atomic_write_json


BlockRef = tuple[str, int]

_TITLE_PLACEHOLDER = "<section title naming the skill>"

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
        self.layout_revision = layout.layout_revision(self.manifest)
        self.age_band = self.manifest["page_model"].get("age_band", DEFAULT_AGE_BAND)
        self.block_style = self.manifest["theme"].get("block_style", DEFAULT_BLOCK_STYLE)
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
            block = package.to_block_definition(
                icon_pack.use, render_picture, layout_revision=self.layout_revision,
            )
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
        digest.update(Path(layout.__file__).read_bytes())
        # Code that draws or sizes blocks is part of what a proved book prints.
        for module in ("block_components.py", "format_v2_design.py", "format_v2_planner.py",
                       "classic_blocks.py"):
            digest.update((Path(layout.__file__).parent / module).read_bytes())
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
            if self.layout_revision >= 2:
                # Revision 2 prints the title on the page and in the contents.
                problem = (layout.page_title_problem(entry["title"])
                           or self._title_width_problem(entry["title"], meta["trim"]))
                if problem:
                    raise StudioError(
                        "invalid_response", f"Plan page {number} {problem}.", stage=Stage.PLAN,
                    )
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
                # Revision 2 lets a block print in a slightly taller slot so
                # pages can mix block sizes; revision 1 slots are exact.
                allowed_units = ((package.units,) if package is None or self.layout_revision == 1
                                 else planner.SLOT_UNITS[package.units])
                if (package is None or block_id not in permitted
                        or slot["block"].get("version") != package.version
                        or slot["units"] not in allowed_units):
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
        if self.layout_revision >= 2:
            problem = planner.repeated_layout_problem(pages)
            if problem:
                raise StudioError("invalid_response", problem, stage=Stage.PLAN)
        return data

    def expand_outline(self, outline: dict, meta: dict) -> dict:
        """Studio's own page plan for a section outline (revision 2)."""
        if self.layout_revision == 1:
            raise StudioError("invalid_response",
                              "This Book Format needs a complete plan, not an outline.",
                              stage=Stage.PLAN)
        phase_blocks = {
            phase["id"]: [planner.PlannerBlock(
                block_id, self.packages[block_id].version, self.packages[block_id].units,
                layout_grows(self.packages[block_id].manifest()["layout"]))
                for block_id in phase["block_ids"]]
            for phase in self.manifest["progression"]["phases"]
        }
        try:
            return planner.expand_outline(
                outline, schedule=self.phase_schedule(meta["pages"]), phase_blocks=phase_blocks,
                max_slots=self.manifest["page_model"]["max_slots"],
                seed=str(meta.get("studio", {}).get("project_id", meta["title"])),
            )
        except planner.OutlineError as exc:
            raise StudioError("invalid_response", str(exc), stage=Stage.PLAN) from None

    def accept_response(self, service, project, stage: Stage | str, payload,
                        *, batch_number: int | None = None):
        """A revision-2 plan may be answered with a section outline.

        Studio expands the outline into the complete plan it saves, so every
        later stage and the build see an ordinary, fully validated plan.
        """
        if self._stage(stage) == Stage.PLAN and self.layout_revision >= 2:
            from .stages import _parse_response

            data = _parse_response(payload, Stage.PLAN)
            if planner.is_outline(data):
                meta = self._meta(service.resolve_project(project))
                payload = self.expand_outline(data, meta)
        return super().accept_response(service, project, stage, payload,
                                       batch_number=batch_number)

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
        # Revision 2 prints titles, so its example must not model a generic one.
        title = (f"Activity {number}" if self.layout_revision == 1
                 else _TITLE_PLACEHOLDER)
        return {
            "page": number, "phase": phase_id, "title": title,
            "slots": [
                {"slot": slot, "units": package.units,
                 "block": {"id": package.id, "version": package.version}}
                for slot in range(1, PAGE_UNITS // package.units + 1)
            ],
        }

    def _difficulty_guidance(self, entries: list[dict]) -> str:
        """Tell the content writer how hard each planned page should be."""
        phases = {phase["id"]: phase for phase in self.manifest["progression"]["phases"]}
        levels = [
            {"page": entry["page"], "title": entry["title"],
             "phase": phases[entry["phase"]]["label"],
             "difficulty": phases[entry["phase"]]["difficulty"]}
            for entry in entries
        ]
        titled = (" Each page's title is printed above its activities, so every slot "
                  "on the page must practise that title's skill."
                  if self.layout_revision >= 2 else "")
        return (
            "Difficulty runs from 1 (easiest) to 5 (hardest) for the stated audience. "
            "Write every page at its level: 1-2 use short, familiar items with the most "
            "support; 3 is typical practice for the audience; 4-5 use longer or less "
            "familiar items, fewer hints and more steps, always within each block's "
            f"limits.{titled}\n"
            f"Page levels: {json.dumps(levels, ensure_ascii=False)}\n"
        )

    def _outline_prompt(self, meta: dict, shared: str) -> str:
        """Revision 2: the writing model outlines sections; Studio lays out pages."""
        phases = [
            {"label": rule["label"], "difficulty": rule["difficulty"],
             "first_page": rule.get("first_page"), "last_page": rule.get("last_page"),
             "activities": [self.packages[block_id].label for block_id in rule["block_ids"]]}
            for rule in (
                {**item, "label": phase["label"]}
                for item, phase in zip(self._phase_ranges(meta["pages"]),
                                       self.manifest["progression"]["phases"]))
            if rule["page_count"]
        ]
        example = {"schema_version": 2, "sections": [
            {"title": "<section title naming the skill>", "pages": 3},
            {"title": "<next section title>", "pages": 2}]}
        return (
            shared + f"Outline this workbook's {meta['pages']} activity pages as sections. "
            "Studio then lays out every page itself, choosing and mixing the activities below "
            "so the book stays varied; do not plan individual pages or blocks.\n"
            "Return {\"schema_version\": 2, \"sections\": [{\"title\": ..., \"pages\": ...}]}. "
            f"The section pages must add up to exactly {meta['pages']}. Sections usually "
            "have 2 to 6 pages.\n"
            "Every title is a real section title of "
            f"{layout.MIN_PAGE_TITLE_CHARS} to {layout.MAX_PAGE_TITLE_CHARS} characters that "
            "names the skill or topic those pages practise, written for the child (for example "
            "the sound, word family, operation, or idea). It is printed at the top of each page "
            "and in the table of contents. Order sections from the simplest skill to the "
            "hardest, following the difficulty phases below. Never use a generic title such as "
            "'Activity 3', 'Page 3', or 'Practice', and never copy the placeholder titles.\n"
            f"Difficulty phases and the activities Studio can use in each: "
            f"{json.dumps(phases, ensure_ascii=False)}\n"
            f"JSON shape example: {json.dumps(example, ensure_ascii=False)}"
        )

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
        if stage == Stage.PLAN and self.layout_revision >= 2:
            return self._outline_prompt(meta, shared)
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
                + self._difficulty_guidance(entries) +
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

    def front_matter(self, meta: dict, plan: dict) -> layout.FrontMatter:
        """Revision-2 page layout of the whole book, including page numbers."""
        return layout.front_matter([entry["title"] for entry in plan["pages"]], meta["trim"])

    def physical_page_count(self, meta: dict, plan: dict) -> int:
        if self.layout_revision == 1:
            return len(plan["pages"]) + 6
        return self.front_matter(meta, plan).physical_pages

    def printed_page_number(self, meta: dict, plan: dict, content_page: int) -> int:
        """The page number a reader sees; revision 1 prints none."""
        if self.layout_revision == 1:
            return content_page
        return self.front_matter(meta, plan).physical_page(content_page)

    def validate_build(self, service, project) -> BuildReadiness:
        path = service.resolve_project(project)
        meta = self._meta(path)
        plan, _, pages, count = self._complete(path, meta)
        return BuildReadiness(len(pages), self.physical_page_count(meta, plan), count, meta["trim"])

    def _heading_text_width_pt(self, text: str, size_pt: float) -> float:
        """Advance width of ``text`` in the bold heading face, without kerning."""
        if not hasattr(self, "_heading_metrics"):
            font = self.fonts[_ref(self.manifest["fonts"]["heading"])]
            with TTFont(io.BytesIO(font.bold or font.regular), lazy=True) as face:
                cmap = dict(face.getBestCmap() or {})
                advances = {name: width for name, (width, _) in face["hmtx"].metrics.items()}
                self._heading_metrics = (cmap, advances, face["head"].unitsPerEm)
        cmap, advances, units_per_em = self._heading_metrics
        fallback = units_per_em * 0.6
        total = sum(advances.get(cmap.get(ord(character), ""), fallback) for character in text)
        return total * size_pt / units_per_em

    def _title_width_problem(self, title: str, trim: str) -> str | None:
        """Reject a title before content is written if it cannot print on one line."""
        sizes = design_tokens(self.age_band, trim)
        title_pt = sizes.page_title
        grid_width, _ = layout.slot_grid_in(trim, self.layout_revision, self.age_band)
        # The page-number badge and the gap beside it share the header row.
        available = grid_width * 72 - sizes.folio - 8
        if self._heading_text_width_pt(title.strip(), title_pt) * 1.05 > available:
            return "has a section title too wide to print on one line; shorten it"
        return None

    def _uses_builtin_icons(self) -> bool:
        installed = builtin_icons.library().get("icons", {})
        return any(item["id"] in installed for item in self.manifest["icons"])

    def _html(self, meta: dict, plan: dict, intro: dict, pages: list[dict],
              extra_css: str = "") -> str:
        if self.layout_revision >= 2:
            return self._html_revision_2(meta, plan, intro, pages, extra_css)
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

    def _html_revision_2(self, meta: dict, plan: dict, intro: dict, pages: list[dict],
                         extra_css: str = "") -> str:
        """Current page design: printed titles, page numbers and real front matter."""
        trim_name = meta["trim"]
        trim = C.get_trim(trim_name)
        theme = self.manifest["theme"]
        padding = self.manifest["page_model"]["slot_padding_pt"]
        book = self.front_matter(meta, plan)
        page_by_number = {entry["page"]: entry for entry in pages}
        escape = html.escape

        legal = "".join(f"<p>{escape(text)}</p>"
                        for text in copyright_paragraphs(meta["author"], meta["year"]))
        if self._uses_builtin_icons():
            legal += f'<p class="fv2-attribution">{escape(builtin_icons.attribution())}</p>'
        sections: list[tuple[str, str]] = [
            ("fv2-title-page", self._title_markup(meta)),
            ("fv2-copyright-page", f'<div class="fv2-legal">{legal}</div>'),
        ]
        rows_per_page = layout.CONTENTS_ROWS_PER_PAGE[trim_name]
        for index in range(book.contents_pages):
            rows = "".join(
                '<div class="fv2-toc-row">'
                f'<span class="fv2-toc-title">{escape(section.title)}</span>'
                '<span class="fv2-toc-dots" aria-hidden="true"></span>'
                f'<span class="fv2-toc-page">{book.physical_page(section.first_content_page)}</span>'
                "</div>"
                for section in book.sections[index * rows_per_page:(index + 1) * rows_per_page]
            )
            heading = "Contents" if index == 0 else "Contents, continued"
            sections.append(("fv2-contents-page",
                             f'<h2 class="fv2-front-heading">{heading}</h2>'
                             f'<div class="fv2-toc">{rows}</div>'))
        closing = (f'<p class="fv2-review">{escape(REVIEW_SENTENCE)}</p>'
                   if REVIEW_SENTENCE else "")
        sections.append(("fv2-intro-page",
                         f'<h2 class="fv2-front-heading">{escape(intro["heading"])}</h2>'
                         '<div class="fv2-intro">' + "".join(
                             f"<p>{escape(paragraph)}</p>" for paragraph in intro["paragraphs"]
                         ) + closing + "</div>"))
        sections.extend(("fv2-blank-page", "") for _ in range(book.blank_after_intro))
        for planned in plan["pages"]:
            supplied = page_by_number[planned["page"]]
            rendered_slots = []
            for planned_slot, content_slot in zip(planned["slots"], supplied["slots"]):
                block_id = planned_slot["block"]["id"]
                markup = self.blocks.render(block_id, content_slot["content"])
                rendered_slots.append(
                    f'<div class="format-slot format-units-{planned_slot["units"]}" '
                    f'data-slot="{planned_slot["slot"]}" '
                    f'data-block-ref="{escape(block_id)}@{planned_slot["block"]["version"]}">'
                    f"{markup}</div>"
                )
            number = book.physical_page(planned["page"])
            title = planned["title"].strip()
            sections.append((
                "fv2-content-page",
                f'<header class="fv2-head" data-content-page="{planned["page"]}">'
                f'<span class="fv2-head-title">{escape(title)}</span>'
                f'<span class="fv2-folio">{number}</span></header>'
                f'<div class="format-slot-grid" aria-label="{escape(title, quote=True)}">'
                f'{"".join(rendered_slots)}</div>'
            ))
        sections.extend(("fv2-blank-page", "") for _ in range(book.blank_at_end))
        if len(sections) != book.physical_pages:
            raise ValueError("the revision-2 page layout does not match its page count")

        rendered = "".join(
            f'<div class="page {"recto" if index % 2 else "verso"} {kind}">'
            f'<div class="page-inner">{body}</div></div>'
            for index, (kind, body) in enumerate(sections, 1)
        )
        sprite = self.icon_pack.sprite(icon_id for icon_id, _ in map(_ref, self.manifest["icons"]))
        sprite = f'<div class="format-icon-sprite">{sprite}</div>'
        rendered = rendered.replace('<div class="page-inner">',
                                    '<div class="page-inner">' + sprite, 1)

        sizes = design_tokens(self.age_band, trim_name)
        # Packages that share a stylesheet (every classic block, say) print it once.
        block_css = "\n".join(dict.fromkeys(
            chunk for item in self.blocks._definitions for chunk in item.css.split(CSS_CHUNK)))
        band = layout.header_band_in(trim_name, self.layout_revision, self.age_band)
        grid_width, grid_height = layout.slot_grid_in(
            trim_name, self.layout_revision, self.age_band)
        title_pt = sizes.page_title
        large = trim_name != "6x9"
        legal_pt = 9.5 if large else 8.5
        toc_pt = min(sizes.fonts["body"], 15)
        toc_row_pt = 25 if large else 24
        body_pt = sizes.fonts["body"]
        head_gap = HEADER_GAP_IN
        accent = theme["accent_color"]
        # A solid 18% tint of the accent: printers handle it better than alpha.
        soft = "#" + "".join(
            f"{round(255 - (255 - int(accent[index:index + 2], 16)) * 0.18):02x}"
            for index in (1, 3, 5))
        stylesheet = f"""
        {self._font_css()}
        @page {{size:{trim.trim_w}in {trim.trim_h}in;margin:0}}
        * {{box-sizing:border-box}} html,body {{margin:0;padding:0}}
        body {{font-family:FormatBody,sans-serif;color:#111}}
        body.fv2-r2 {{{sizes.css_variables()};--fv2-heading-font:FormatHeading,sans-serif;
                     --fv2-heading-color:{theme['heading_color']};--fv2-rule-color:{theme['rule_color']};
                     --fv2-accent-soft:{soft}}}
        .page {{width:{trim.trim_w}in;height:{trim.trim_h}in;break-after:page;page-break-after:always;
                padding-top:{trim.margin_top + layout.PAGE_INSET_IN}in;
                padding-bottom:{trim.margin_bottom + layout.PAGE_INSET_IN}in}}
        .page:last-child {{break-after:auto;page-break-after:auto}}
        .page.recto {{padding-left:{trim.margin_inside + layout.PAGE_INSET_IN}in;
                      padding-right:{trim.margin_outside + layout.PAGE_INSET_IN}in}}
        .page.verso {{padding-left:{trim.margin_outside + layout.PAGE_INSET_IN}in;
                      padding-right:{trim.margin_inside + layout.PAGE_INSET_IN}in}}
        .page-inner {{height:100%;overflow:visible;display:flex;flex-direction:column;min-height:0}}
        .format-icon-sprite {{position:absolute;width:0;height:0;overflow:hidden}}
        h1,h2 {{font-family:FormatHeading,sans-serif;color:{theme['heading_color']}}}
        h1 {{font-size:28pt;margin:0 0 18pt}}
        .format-title p,.fv2-intro p {{font-size:{body_pt}pt;line-height:1.35;margin:0 0 10pt}}
        .format-title {{height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center}}
        .format-title-playful-grid {{background:linear-gradient(135deg,transparent 74%,{theme['accent_color']}22 74%)}}
        .format-title-hero {{display:block;max-width:72%;max-height:48%;object-fit:contain;margin:0 auto 18pt}}
        .fv2-front-heading {{font-size:{title_pt + 6}pt;margin:0 0 14pt;padding-bottom:6pt;
                             border-bottom:1.5pt solid {theme['rule_color']}}}
        .fv2-legal {{margin-top:auto}}
        .fv2-legal p {{font-size:{legal_pt}pt;line-height:1.35;margin:0 0 {legal_pt * .7:.1f}pt}}
        .fv2-toc-row {{display:flex;align-items:baseline;gap:6pt;height:{toc_row_pt}pt;font-size:{toc_pt}pt}}
        .fv2-toc-title {{flex:0 1 auto;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
        .fv2-toc-dots {{flex:1 1 auto;min-width:12pt;border-bottom:1.5pt dotted {theme['rule_color']}}}
        .fv2-toc-page {{flex:none;font-weight:700;min-width:2em;text-align:right}}
        .fv2-head {{flex:none;height:{band - head_gap:.3f}in;margin-bottom:{head_gap}in;display:flex;
                    align-items:center;gap:8pt;border-bottom:1.5pt solid {theme['rule_color']}}}
        .page.verso .fv2-head {{flex-direction:row-reverse}}
        .fv2-head-title {{flex:1 1 auto;min-width:0;font-family:FormatHeading,sans-serif;font-weight:700;
                          font-size:{title_pt}pt;line-height:1.2;color:{theme['heading_color']};
                          white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
        .fv2-folio {{flex:none;min-width:{sizes.folio:g}pt;height:{sizes.folio:g}pt;padding:0 4pt;
                     border:1.5pt solid {theme['accent_color']};border-radius:999pt;display:flex;
                     align-items:center;justify-content:center;font-weight:700;
                     font-size:{title_pt - 2}pt;color:{theme['heading_color']}}}
        .format-slot-grid {{flex:none;width:{grid_width:.4f}in;height:{grid_height:.4f}in;display:grid;
                            grid-template-rows:repeat(15,minmax(0,1fr));min-height:0}}
        .format-slot {{min-height:0;padding:{padding}pt;color:#111;border-color:{theme['rule_color']}}}
        .format-units-3 {{grid-row:span 3}} .format-units-5 {{grid-row:span 5}}
        .format-units-4 {{grid-row:span 4}} .format-units-6 {{grid-row:span 6}}
        .format-units-7 {{grid-row:span 7}} .format-units-15 {{grid-row:span 15}}
        .format-slot > section {{height:100%;min-height:0}}
        {block_css}
        {extra_css}
        """
        return (
            '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            f"<title>{escape(meta['title'])}</title><style>{stylesheet}</style>"
            f'</head><body class="fv2-r2 fv2-style-{self.block_style}">{rendered}</body></html>'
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
        readiness = BuildReadiness(
            len(pages), self.physical_page_count(meta, plan), count, meta["trim"],
        )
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
                if self.layout_revision >= 2:
                    clipped = browser_page.evaluate("""() => [...document.querySelectorAll(
                        '.fv2-head-title, .fv2-toc-title')]
                        .flatMap(node => node.scrollWidth > node.clientWidth + 1
                                 ? [node.textContent] : [])""")
                    if clipped:
                        raise StudioError(
                            "page_titles_do_not_fit",
                            "Some page titles are too wide to print on one line.",
                            details=tuple(f"Shorten: {title}" for title in sorted(set(clipped))),
                            stage=Stage.BUILD,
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
                printed = self.printed_page_number(meta, plan, entry["page"])
                for slot in entry["slots"]:
                    answer = self.blocks.answer(slot["block"]["id"], slot["content"])
                    if answer:
                        answers.extend((f"## Page {printed} · Slot {slot['slot']}", answer, ""))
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
