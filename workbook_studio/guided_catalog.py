"""Compile immutable Guided Library category records and privately prove print fit.

Published books resolve exact dependency versions even when those definitions
have since been disabled for new books. No legacy category, icon, or renderer is
modified by this module. A successful static compile is not activation: call
``proof_category`` before offering the version to new books.
"""
from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path
from typing import Any, Mapping

from kidsbook import config as C
from kidsbook import export as pdf_export
from kidsbook.fit import browser

from .definitions import CategoryDefinition, StyleDefinition
from .extension_blocks import BlockRegistry
from .guided_blocks import compile_block
from .guided_icons import GuidedIconPack
from .guided_runtime import GuidedBook, GuidedRuntime, validated_theme
from .models import StudioError


_ID = re.compile(r"[a-z][a-z0-9-]{0,63}\Z", re.ASCII)
_SHA = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_TRIMS = ("6x9", "8.5x11")
_CONTENT_PAGES = 18  # Six front/back matter pages make a 24-page print proof.


def _object(value: object, name: str, required: set[str], optional: set[str] = frozenset()) -> dict:
    if not isinstance(value, Mapping) or not required <= value.keys() or set(value) - required - optional:
        raise ValueError(f"{name} must have exactly these fields: {', '.join(sorted(required))}")
    try:
        result = json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must contain plain JSON values") from exc
    return result


def _record(value: object, kind: str, definition_id: str | None = None,
            version: int | None = None) -> dict:
    item = _object(value, f"{kind} version", {"id", "version", "label", "spec", "sha256"},
                   {"schema", "kind", "enabled", "activation"})
    if item.get("kind", kind) != kind or not isinstance(item["id"], str) or not _ID.fullmatch(item["id"]):
        raise ValueError(f"{kind} has an invalid identity")
    if type(item["version"]) is not int or not 1 <= item["version"] <= 99_999_999:
        raise ValueError(f"{kind} {item['id']} has an invalid version")
    if definition_id is not None and item["id"] != definition_id or version is not None and item["version"] != version:
        raise ValueError(f"{kind} store returned the wrong definition version")
    if not isinstance(item["label"], str) or not item["label"].strip() or len(item["label"]) > 160:
        raise ValueError(f"{kind} {item['id']} needs a short label")
    if not isinstance(item["spec"], dict):
        raise ValueError(f"{kind} {item['id']} needs a definition object")
    if not isinstance(item["sha256"], str) or not _SHA.fullmatch(item["sha256"]):
        raise ValueError(f"{kind} {item['id']} has no trustworthy version fingerprint")
    if "schema" in item and item["schema"] != 1:
        raise ValueError(f"{kind} {item['id']} has an unsupported schema")
    if "enabled" in item and type(item["enabled"]) is not bool:
        raise ValueError(f"{kind} {item['id']} has invalid availability")
    return item


def _refs(value: object, name: str, *, minimum: int, maximum: int) -> list[dict]:
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise ValueError(f"{name} needs {minimum}–{maximum} versioned references")
    result = []
    seen = set()
    for entry in value:
        ref = _object(entry, f"{name} reference", {"id", "version"})
        if not isinstance(ref["id"], str) or not _ID.fullmatch(ref["id"]):
            raise ValueError(f"{name} reference has an invalid ID")
        if type(ref["version"]) is not int or not 1 <= ref["version"] <= 99_999_999:
            raise ValueError(f"{name} {ref['id']} needs a positive version")
        # The content contract uses an ID, not an (ID, version) pair. Two
        # versions of one ID in a category would make plan JSON ambiguous.
        if ref["id"] in seen:
            raise ValueError(f"{name} repeats {ref['id']}; choose one version")
        seen.add(ref["id"])
        result.append(ref)
    return result


def compile_category(record: Mapping[str, Any], store: Any
                     ) -> tuple[CategoryDefinition, StyleDefinition]:
    """Resolve exact versioned dependencies into one self-contained runtime.

    ``store`` implements ``get(kind, id, version)`` and returns GuidedStore
    records, including immutable ``sha256`` hashes. Availability is ignored
    here because old books must remain openable after disable; the publishing
    caller decides whether a version may be offered for a *new* book.
    """
    category = _record(record, "category")
    spec = _object(category["spec"], "category spec",
                   {"description", "blocks", "icons", "theme"})
    description = spec["description"]
    if not isinstance(description, str) or not description.strip() or len(description) > 1000:
        raise ValueError("category needs a short description")
    theme = _object(spec["theme"], "category theme", {"heading_color", "rule_color"})
    validated_theme(theme)
    block_refs = _refs(spec["blocks"], "blocks", minimum=1, maximum=_CONTENT_PAGES)
    icon_refs = _refs(spec["icons"], "icons", minimum=0, maximum=128)

    icon_records = []
    for ref in icon_refs:
        resolved = _record(store.get("icon", ref["id"], ref["version"]), "icon",
                           ref["id"], ref["version"])
        icon_spec = _object(resolved["spec"], f"icon {ref['id']} spec",
                            {"id", "label", "keywords", "license", "svg"},
                            {"attribution", "source"})
        if icon_spec["id"] != resolved["id"] or icon_spec["label"] != resolved["label"]:
            raise ValueError(f"icon {ref['id']} spec does not match its published identity")
        icon_records.append(resolved)
    icon_pack = GuidedIconPack([item["spec"] for item in icon_records])

    block_records = []
    for ref in block_refs:
        resolved = _record(store.get("block", ref["id"], ref["version"]), "block",
                           ref["id"], ref["version"])
        if resolved["spec"].get("id") != resolved["id"]:
            raise ValueError(f"block {ref['id']} spec does not match its published identity")
        block_records.append(resolved)
    compiled = [compile_block(item["spec"], icon_pack) for item in block_records]
    blocks = BlockRegistry(compiled, supported_trims=_TRIMS)

    credits = [{"id": item["id"], "label": item["label"],
                "license": item["spec"]["license"],
                "attribution": item["spec"].get("attribution", ""),
                "source": item["spec"].get("source", "")}
               for item in sorted(icon_records, key=lambda row: row["id"])]
    manifest = {
        "id": category["id"], "version": category["version"],
        "sha256": category["sha256"], "description": description,
        "theme": theme,
        "blocks": [{"id": item["id"], "version": item["version"],
                    "sha256": item["sha256"], "spec": item["spec"]}
                   for item in block_records],
        "icons": [{"id": item["id"], "version": item["version"],
                   "sha256": item["sha256"]} for item in icon_records],
        "icon_credits": credits,
    }
    runtime = GuidedRuntime(blocks, icon_pack, manifest)
    style_id = f"guided-{category['id']}"
    category_definition = CategoryDefinition(
        id=category["id"], version=category["version"], label=category["label"],
        engine_id="guided-structured", engine_version=1,
        compatible_styles=((style_id, category["version"]),), runtime=runtime,
        description=description,
    )
    style_definition = StyleDefinition(
        id=style_id, version=category["version"],
        label=f"{category['label']} print style",
        compatible_categories=((category["id"], category["version"]),),
        book_factory=GuidedBook, description="Guided print layout for this category.",
    )
    return category_definition, style_definition


def _boundary_content(spec: dict) -> dict:
    settings = spec["settings"]
    template = spec["template"]
    if template == "writing-lines":
        return {"prompt": "W" * settings["max_prompt_chars"]}
    if template == "multiple-choice":
        return {"question": "W" * settings["max_question_chars"],
                "options": [chr(65 + index) * settings["max_option_chars"]
                            for index in range(settings["options"])],
                "answer_index": 0}
    if template == "icon-count":
        return {"question": "W" * settings["max_question_chars"],
                "count": settings["max_icons"]}
    raise ValueError(f"No boundary proof exists for {template}; this category cannot be activated")


def _proof_document(category: CategoryDefinition, style: StyleDefinition, trim: str) -> str:
    runtime = category.runtime
    if not isinstance(runtime, GuidedRuntime) or style.book_factory is not GuidedBook:
        raise ValueError("The category and style are not a guided print pair")
    if style.key not in category.compatible_styles or category.key not in style.compatible_categories:
        raise ValueError("The category and style do not match")
    manifest = runtime.category_manifest
    specs = {entry["id"]: entry["spec"] for entry in manifest["blocks"]}
    block_ids = runtime.blocks.ids
    if len(block_ids) > _CONTENT_PAGES:
        raise ValueError("Too many blocks for the 24-page activation proof")
    # Each block is shown at its maximum permitted content at least once; the
    # remaining pages exercise the representative mock, plan, and answer rules.
    pages = []
    plan = []
    for number in range(1, _CONTENT_PAGES + 1):
        block_id = block_ids[(number - 1) % len(block_ids)]
        content = (_boundary_content(specs[block_id]) if number <= len(block_ids)
                   else runtime.blocks.mock(block_id))
        runtime.blocks.validate(block_id, content)
        runtime.blocks.render(block_id, content)
        runtime.blocks.answer(block_id, content)
        runtime.blocks.budget(block_id, content, trim)
        title = f"Page {number}: {block_id}"
        plan.append({"page": number, "block": block_id, "title": title})
        pages.append({"page": number, "block": block_id, "content": content})
    meta = {"title": "Guided category print proof", "author": "Workbook Studio",
            "niche": "Sample activities", "audience": "Sample readers",
            "pages": _CONTENT_PAGES, "year": 2026, "trim": trim, "details": {}}
    intro = {"heading": "Introduction", "paragraphs": ["Practice each activity carefully."]}
    runtime._validate_plan({"pages": plan}, meta)
    runtime._validate_intro(intro)
    runtime._validate_batch({"pages": pages[:8]}, plan[:8], trim)
    runtime._validate_batch({"pages": pages[8:16]}, plan[8:16], trim)
    runtime._validate_batch({"pages": pages[16:]}, plan[16:], trim)
    document = style.book_factory(runtime, meta, {"pages": plan}, intro, pages).to_html()
    marker = '<div class="page-inner">'
    if marker not in document:
        raise ValueError("The guided proof has no printable page")
    return document.replace(marker, marker + runtime.icon_pack.proof_previews(), 1)


_PROOF_JS = """async () => {
  const pages = [...document.querySelectorAll('.page-inner')];
  const overflow = pages.flatMap((node, i) =>
    node.scrollHeight > node.clientHeight + 2 || node.scrollWidth > node.clientWidth + 2
      ? [i + 1] : []);
  const missingIcons = [...document.querySelectorAll('use[href]')]
    .map(node => node.getAttribute('href'))
    .filter(href => !href || !href.startsWith('#') ||
      !document.getElementById(href.slice(1)));
  const unprintableIcons = [];
  for (const svg of document.querySelectorAll('[data-guided-icon-proof]')) {
    const clone = svg.cloneNode(true);
    const use = clone.querySelector('use');
    const href = use && use.getAttribute('href');
    const symbol = href && href.startsWith('#') ? document.getElementById(href.slice(1)) : null;
    if (!symbol) { unprintableIcons.push(svg.dataset.guidedIconProof); continue; }
    const definitions = document.createElementNS('http://www.w3.org/2000/svg', 'defs');
    definitions.appendChild(symbol.cloneNode(true));
    clone.insertBefore(definitions, clone.firstChild);
    clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
    clone.setAttribute('width', '128');
    clone.setAttribute('height', '128');
    clone.setAttribute('viewBox', symbol.getAttribute('viewBox'));
    const computed = getComputedStyle(svg);
    for (const property of ['color', 'fill', 'fill-opacity', 'stroke',
      'stroke-opacity', 'stroke-width', 'opacity']) {
      clone.style.setProperty(property, computed.getPropertyValue(property));
    }
    const blob = new Blob([new XMLSerializer().serializeToString(clone)],
      {type: 'image/svg+xml;charset=utf-8'});
    const url = URL.createObjectURL(blob);
    let printable = false;
    try {
      const image = new Image();
      image.src = url;
      await image.decode();
      const canvas = document.createElement('canvas');
      canvas.width = 128; canvas.height = 128;
      const context = canvas.getContext('2d', {willReadFrequently: true});
      context.fillStyle = '#fff'; context.fillRect(0, 0, 128, 128);
      context.drawImage(image, 0, 0, 128, 128);
      const pixels = context.getImageData(0, 0, 128, 128).data;
      for (let index = 0; index < pixels.length; index += 4) {
        if (pixels[index] < 245 || pixels[index + 1] < 245 || pixels[index + 2] < 245) {
          printable = true; break;
        }
      }
    } catch (_) {
      printable = false;
    } finally {
      URL.revokeObjectURL(url);
    }
    if (!printable) unprintableIcons.push(svg.dataset.guidedIconProof);
  }
  return {pages: pages.length, overflow, missingIcons, unprintableIcons};
}"""


def proof_category(category: CategoryDefinition, style: StyleDefinition) -> dict:
    """Scratch-render two 24-page books; publish nothing unless all checks pass.

    Checks both supported trims, all block maximums, DOM overflow and internal
    SVG references, PDF trim/page count/embedded fonts, font substitution, and
    every margin. No user project is created or changed, and no API is called.
    """
    result = {"category": {"id": category.id, "version": category.version}, "trims": {}}
    try:
        with tempfile.TemporaryDirectory(prefix="guided-proof-") as temporary:
            root = Path(temporary)
            documents = {trim: _proof_document(category, style, trim) for trim in _TRIMS}
            with browser() as page:
                for trim, document in documents.items():
                    page.set_content(document, wait_until="load")
                    page.evaluate("() => document.fonts.ready")
                    measured = page.evaluate(_PROOF_JS)
                    if (not isinstance(measured, dict) or measured.get("pages") != 24
                            or measured.get("overflow") or measured.get("missingIcons")
                            or measured.get("unprintableIcons")):
                        raise ValueError(f"{trim}: page overflow or unprintable icon: {measured}")
                    html_path = root / f"proof-{trim}.html"
                    pdf_path = root / f"proof-{trim}.pdf"
                    html_path.write_text(document, encoding="utf-8")
                    pdf_export.export_pdf(page, document, pdf_path, trim=C.get_trim(trim))
                    report = pdf_export.preflight(pdf_path, 24, trim=C.get_trim(trim))
                    if (not report.ok or report.pages != 24 or report.trim_label != trim
                            or report.unexpected_fonts
                            or any("margin scan skipped" in note for note in report.notes)):
                        raise ValueError(f"{trim}: {report.summary()}")
                    result["trims"][trim] = {"pages": report.pages, "summary": report.summary()}
    except StudioError:
        raise
    except Exception as exc:
        raise StudioError("guided_proof_failed",
                          "This category did not pass its private fit and print test.",
                          details=(str(exc),)) from exc
    return result
