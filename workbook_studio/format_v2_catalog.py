"""Compile persisted Book Format V2 records into isolated Studio definitions.

This is the trust boundary between the two immutable stores and the V2
runtime.  It deliberately has no activation or availability state: callers
may offer a format to new books only after :func:`proof_format` succeeds and
they durably record that exact proof.  Existing books can still resolve exact
versions after a library item is hidden, provided every pinned definition and
blob remains present and valid.
"""
from __future__ import annotations

import copy
import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any, Mapping

from kidsbook import config as C
from kidsbook import export as pdf_export
from kidsbook.fit import browser
from kidsbook.icons import library as lucide_library

from .definitions import CategoryDefinition, StyleDefinition
from .format_v2_assets import validate_font
from .format_v2_runtime import (
    FormatV2Book,
    FormatV2Runtime,
    RuntimeAsset,
    RuntimeFont,
)
from .format_v2_schema import FormatV2ValidationError, validate_format_v2
from .format_v2_store import FormatV2Store
from .guided_icons import GuidedIconPack
from .models import StudioError


BlockRef = tuple[str, int]
BUILTIN_FONT_REF: BlockRef = ("comic-neue", 1)
_ROOT = Path(__file__).resolve().parents[1]
_REGULAR_FONT = _ROOT / "assets" / "fonts" / "ComicNeue-Regular.ttf"
_BOLD_FONT = _ROOT / "assets" / "fonts" / "ComicNeue-Bold.ttf"

__all__ = (
    "BUILTIN_FONT_REF",
    "compile_format_record",
    "format_v2_proof_implementation_fingerprint",
    "format_v2_inventories",
    "proof_format",
)


_PROOF_IMPLEMENTATION_FILES = (
    "workbook_studio/format_v2_catalog.py",
    "workbook_studio/format_v2_runtime.py",
    "workbook_studio/format_v2_book_title.py",
    "workbook_studio/format_v2_fit.py",
    "workbook_studio/format_v2_fit2.py",
    "workbook_studio/format_v2_schema.py",
    "workbook_studio/format_v2_layout.py",
    "workbook_studio/block_components.py",
    "workbook_studio/block_quality.py",
    "workbook_studio/format_v2_design.py",
    "workbook_studio/classic_blocks.py",
    "workbook_studio/format_v2_planner.py",
    "workbook_studio/format_v2_planner2.py",
    "workbook_studio/format_v2_fit3.py",
    "workbook_studio/format_v2_fit4.py",
    "workbook_studio/content_profiles.py",
    "workbook_studio/content_quality.py",
    "workbook_studio/book_promises.py",
    "workbook_studio/block_packages.py",
    "workbook_studio/extension_blocks.py",
    "workbook_studio/guided_icons.py",
    "kidsbook/config.py",
    "kidsbook/export.py",
    "kidsbook/fit.py",
    "assets/fonts/ComicNeue-Regular.ttf",
    "assets/fonts/ComicNeue-Bold.ttf",
    "requirements-studio.txt",
)


def format_v2_proof_implementation_fingerprint() -> str:
    """Pin every local implementation input used by the whole-book proof."""
    digest = hashlib.sha256(b"workbook-studio-format-v2-proof-v1\0")
    for relative in _PROOF_IMPLEMENTATION_FILES:
        path = _ROOT / relative
        digest.update(relative.encode("utf-8") + b"\0")
        try:
            digest.update(path.read_bytes())
        except OSError as exc:
            raise _error(
                "format_v2_proof_unavailable",
                "The Book Format proof implementation cannot be verified.",
                str(exc),
            ) from None
    return digest.hexdigest()


def _error(code: str, message: str, *details: str) -> StudioError:
    return StudioError(code, message, details=tuple(str(item) for item in details if item))


def _ref(value: Mapping[str, object]) -> BlockRef:
    return str(value["id"]), int(value["version"])


def _label(identifier: str) -> str:
    return " ".join(piece.capitalize() for piece in identifier.split("-"))


def _builtin_icon_specs() -> dict[BlockRef, dict[str, Any]]:
    """Turn the frozen Lucide catalogue into strict GuidedIconPack specs.

    The old renderer's permissive missing-icon fallback is intentionally not
    used.  The generated SVG contains only the already-vendored geometry and
    conservative root paint attributes accepted by ``GuidedIconPack``.
    """
    try:
        source = lucide_library()
        icons = source["icons"]
        attribution = source.get(
            "attribution", "Icons by Lucide (lucide.dev), used under the ISC License.")
        if not isinstance(icons, dict) or not icons:
            raise ValueError("the built-in icon catalogue is empty")
        result: dict[BlockRef, dict[str, Any]] = {}
        for icon_id, metadata in sorted(icons.items()):
            if not isinstance(metadata, dict) or not isinstance(metadata.get("inner"), str):
                raise ValueError(f"built-in icon {icon_id!r} is incomplete")
            raw_keywords = metadata.get("keywords")
            if not isinstance(raw_keywords, list) or not raw_keywords:
                raw_keywords = icon_id.split("-")
            keywords: list[str] = []
            seen: set[str] = set()
            for value in raw_keywords:
                if not isinstance(value, str):
                    continue
                clean = value.strip()[:40]
                if clean and clean.casefold() not in seen:
                    seen.add(clean.casefold())
                    keywords.append(clean)
            if not keywords:
                keywords = ["icon"]
            spec = {
                "id": icon_id,
                "label": _label(icon_id),
                "keywords": keywords[:16],
                "license": "ISC",
                "attribution": attribution,
                "source": str(metadata.get("source") or "lucide-static"),
                "svg": (
                    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
                    'fill="none" stroke="currentColor" stroke-width="2" '
                    'stroke-linecap="round" stroke-linejoin="round">'
                    f'{metadata["inner"]}</svg>'
                ),
            }
            # Validate each built-in through the production V2 icon boundary.
            GuidedIconPack((spec,))
            result[(icon_id, 1)] = {
                "id": icon_id, "version": 1, "label": spec["label"],
                "source": "built-in", "spec": spec,
            }
        return result
    except StudioError:
        raise
    except Exception as exc:
        raise _error(
            "format_builtin_icons_invalid",
            "The built-in icon library is not safe to use in Book Formats.",
            str(exc),
        ) from exc


def _font_face(data: bytes, *, weight: int) -> dict[str, Any]:
    metadata = validate_font(data)
    return {
        "family_name": metadata.family_name,
        "subfamily_name": metadata.subfamily_name,
        "postscript_name": metadata.postscript_name,
        "weight": weight,
        "style": "normal",
        "embedding_allowed": True,
        "embedding_permission": metadata.embedding_permission,
        "no_subsetting": metadata.no_subsetting,
        "container": metadata.container,
        "units_per_em": metadata.units_per_em,
        "glyph_count": metadata.glyph_count,
    }


def _builtin_font_record() -> dict[str, Any]:
    try:
        regular = _REGULAR_FONT.read_bytes()
        bold = _BOLD_FONT.read_bytes()
        return {
            "id": BUILTIN_FONT_REF[0], "version": BUILTIN_FONT_REF[1],
            "label": "Comic Neue", "source": "built-in",
            "spec": {
                "purpose": "font-family",
                "media_type": "font/ttf",
                "faces": [
                    _font_face(regular, weight=400),
                    _font_face(bold, weight=700),
                ],
                "family_sha256": hashlib.sha256(regular + bold).hexdigest(),
            },
        }
    except StudioError:
        raise
    except Exception as exc:
        raise _error(
            "format_builtin_font_invalid",
            "The built-in Comic Neue font is missing or cannot be embedded.",
            str(exc),
        ) from exc


def format_v2_inventories(guided_manager: Any, store: FormatV2Store, *,
                          include_disabled: bool = False) -> dict[str, dict]:
    """Return exact validation inventories plus verified package objects.

    Invalid unrelated uploads are omitted; selecting their exact reference then
    fails with the normal ``*.missing`` schema diagnostic.  A Workbook Block
    Package enters this inventory only through
    ``GuidedManager.verified_block_package``.
    """
    if not isinstance(store, FormatV2Store):
        raise TypeError("store must be a FormatV2Store")
    guided_store = getattr(guided_manager, "store", None)
    if (guided_store is None or not callable(getattr(guided_store, "list", None))
            or not callable(getattr(guided_manager, "verified_block_package", None))):
        raise TypeError("guided_manager must expose its immutable store and verified packages")

    icons = _builtin_icon_specs()
    builtin_ids = {key[0] for key in icons}
    for record in guided_store.list("icon"):
        try:
            key = (record["id"], record["version"])
            # Older libraries could predate collision prevention.  The frozen
            # built-in ID remains authoritative at v1 and cannot be shadowed.
            if key[0] in builtin_ids:
                continue
            if not include_disabled and not guided_manager._active(record):
                continue
            spec = record["spec"]
            GuidedIconPack((spec,))
            icons[key] = record
        except (KeyError, TypeError, ValueError, StudioError):
            continue

    packages: dict[BlockRef, Any] = {}
    blocks: dict[BlockRef, dict[str, Any]] = {}
    for record in guided_store.list("block"):
        try:
            key = (record["id"], record["version"])
            package = guided_manager.verified_block_package(
                *key, for_existing=include_disabled,
            )
            if (package.id, package.version) != key:
                raise ValueError("verified package returned the wrong identity")
            packages[key] = package
            blocks[key] = {"spec": package.manifest(), "record": record}
        except (KeyError, TypeError, ValueError, StudioError):
            continue

    fonts = store.inventory("font")
    fonts[BUILTIN_FONT_REF] = _builtin_font_record()
    all_assets = store.inventory("asset")
    pictures = {
        key: record for key, record in all_assets.items()
        if (record.get("spec", {}).get("purpose") == "workbook-picture"
            and (include_disabled or not callable(getattr(guided_manager, "picture_enabled", None))
                 or guided_manager.picture_enabled(*key)))
    }
    # A picture is offered in exactly one picker. It is not duplicated in the
    # title-PDF/general asset inventory.
    assets = {
        key: record for key, record in all_assets.items()
        if record.get("spec", {}).get("purpose") != "workbook-picture"
    }
    return {
        "available_icons": icons,
        "available_pictures": pictures,
        "available_blocks": blocks,
        "available_fonts": fonts,
        "available_assets": assets,
        "block_packages": packages,
    }


def _persisted_record(record: Mapping[str, Any], store: FormatV2Store) -> dict[str, Any]:
    try:
        if (not isinstance(record, Mapping) or record.get("kind") != "format"
                or not isinstance(record.get("id"), str)
                or type(record.get("version")) is not int):
            raise ValueError("not a persisted Book Format record")
        current = store.get("format", record["id"], record["version"])
        if (record.get("sha256") != current.get("sha256")
                or record.get("format_fingerprint") != current.get("format_fingerprint")):
            raise ValueError("the Book Format record is stale or changed")
        return current
    except StudioError:
        raise
    except Exception as exc:
        raise _error(
            "format_record_invalid",
            "This Book Format version is not the exact persisted definition.",
            str(exc),
        ) from exc


def _selected_icon_pack(manifest: dict[str, Any], inventory: dict[BlockRef, dict],
                        guided_manager: Any) -> tuple[GuidedIconPack, dict[str, int]]:
    specs = []
    versions: dict[str, int] = {}
    for raw in manifest["icons"]:
        key = _ref(raw)
        entry = inventory.get(key)
        if entry is None:
            raise _error(
                "format_dependency_missing",
                f"Icon {key[0]} version {key[1]} is no longer available.",
            )
        if entry.get("source") == "built-in":
            spec = entry["spec"]
        else:
            # Reload the exact immutable record instead of trusting an inventory
            # assembled earlier in the request.
            stored = guided_manager.store.get("icon", *key)
            if stored.get("sha256") != entry.get("sha256"):
                raise _error("format_dependency_changed", "An icon changed while the format was compiling.")
            spec = stored["spec"]
        if spec.get("id") != key[0]:
            raise _error("format_dependency_changed", "An icon definition has the wrong identity.")
        specs.append(spec)
        versions[key[0]] = key[1]
    return GuidedIconPack(specs), versions


def _selected_fonts(manifest: dict[str, Any], store: FormatV2Store,
                    inventory: dict[BlockRef, dict]) -> dict[BlockRef, RuntimeFont]:
    result: dict[BlockRef, RuntimeFont] = {}
    for role in ("body", "heading"):
        key = _ref(manifest["fonts"][role])
        if key in result:
            continue
        if key == BUILTIN_FONT_REF:
            # Re-run strict validation at compile time; packaged files can be
            # missing or replaced independently of the JSON stores.
            regular = _REGULAR_FONT.read_bytes()
            bold = _BOLD_FONT.read_bytes()
            validate_font(regular)
            validate_font(bold)
            result[key] = RuntimeFont(regular=regular, bold=bold)
            continue
        entry = inventory.get(key)
        if entry is None:
            raise _error(
                "format_dependency_missing", f"Font {key[0]} version {key[1]} is missing.")
        current = store.get("font", *key)
        if current.get("sha256") != entry.get("sha256"):
            raise _error("format_dependency_changed", "A font changed while the format was compiling.")
        result[key] = RuntimeFont(regular=store.read_blob("font", *key))
    return result


def _selected_assets(manifest: dict[str, Any], store: FormatV2Store,
                     inventory: dict[BlockRef, dict]) -> dict[BlockRef, RuntimeAsset]:
    result: dict[BlockRef, RuntimeAsset] = {}
    for raw in manifest["assets"]:
        key = _ref(raw["ref"])
        entry = inventory.get(key)
        if entry is None:
            raise _error(
                "format_dependency_missing", f"Asset {key[0]} version {key[1]} is missing.")
        current = store.get("asset", *key)
        if current.get("sha256") != entry.get("sha256"):
            raise _error("format_dependency_changed", "An asset changed while the format was compiling.")
        media_type = current.get("spec", {}).get("media_type")
        if not isinstance(media_type, str):
            raise _error("format_dependency_changed", "A stored asset has invalid metadata.")
        result[key] = RuntimeAsset(
            media_type=media_type, data=store.read_blob("asset", *key))
    return result


def _selected_pictures(manifest: dict[str, Any], store: FormatV2Store,
                       inventory: dict[BlockRef, dict]) -> dict[BlockRef, RuntimeAsset]:
    """Reload exact normalized PNGs selected for block layouts."""
    result: dict[BlockRef, RuntimeAsset] = {}
    for raw in manifest.get("pictures", []):
        key = _ref(raw)
        entry = inventory.get(key)
        if entry is None:
            raise _error(
                "format_dependency_missing", f"Picture {key[0]} version {key[1]} is missing.")
        current = store.get("asset", *key)
        if current.get("sha256") != entry.get("sha256"):
            raise _error("format_dependency_changed", "A picture changed while the format was compiling.")
        spec = current.get("spec", {})
        if (spec.get("purpose") != "workbook-picture"
                or spec.get("media_type") != "image/png"):
            raise _error("format_dependency_changed", "A stored picture has invalid metadata.")
        result[key] = RuntimeAsset(
            media_type="image/png", data=store.read_blob("asset", *key))
    return result


def compile_format_record(record: Mapping[str, Any], guided_manager: Any,
                          store: FormatV2Store
                          ) -> tuple[CategoryDefinition, StyleDefinition]:
    """Compile one exact persisted format into an isolated runtime pair."""
    persisted = _persisted_record(record, store)
    inventory = format_v2_inventories(
        guided_manager, store, include_disabled=True,
    )
    try:
        validated = validate_format_v2(
            persisted["spec"],
            available_icons=inventory["available_icons"],
            available_pictures=inventory["available_pictures"],
            available_blocks=inventory["available_blocks"],
            available_fonts=inventory["available_fonts"],
            available_assets=inventory["available_assets"],
        )
    except FormatV2ValidationError as exc:
        raise _error(
            "format_dependencies_invalid",
            "This Book Format has missing or invalid pinned dependencies.",
            *(f"{item.path}: {item.message}" for item in exc.diagnostics),
        ) from None
    if validated.fingerprint != persisted.get("format_fingerprint"):
        raise _error(
            "format_record_changed",
            "This Book Format no longer matches its persisted fingerprint.",
        )

    manifest = validated.manifest()
    selected_packages = {}
    for raw in manifest["blocks"]:
        key = _ref(raw["ref"])
        # Re-enter the verified boundary instead of reusing the inventory's
        # transient object.  This also catches a proof/asset change mid-compile.
        package = guided_manager.verified_block_package(
            *key, for_existing=True,
        )
        if (package.id, package.version) != key:
            raise _error("format_dependency_changed", "A block package has the wrong identity.")
        selected_packages[key] = package
    try:
        icon_pack, icon_versions = _selected_icon_pack(
            manifest, inventory["available_icons"], guided_manager)
        # Formats whose books upload their own title page, or whose blocks
        # fill their space, use their own runtime classes, so books made
        # with earlier formats keep theirs.
        from .format_v2_book_title import BookTitleFormatV2Runtime
        from .format_v2_fit import (
            BLOCK_FIT, FillBookTitleFormatV2Runtime, FillFormatV2Runtime,
        )
        from .format_v2_fit2 import (
            BLOCK_FIT as BLOCK_FIT_2, Fill2BookTitleFormatV2Runtime, Fill2FormatV2Runtime,
        )
        from .format_v2_fit3 import (
            BLOCK_FIT as BLOCK_FIT_3, Fill3BookTitleFormatV2Runtime, Fill3FormatV2Runtime,
        )
        from .format_v2_fit4 import (
            BLOCK_FIT as BLOCK_FIT_4, Fill4BookTitleFormatV2Runtime, Fill4FormatV2Runtime,
        )

        book_title = manifest["title_page"]["mode"] == "book-pdf"
        block_fit = manifest["page_model"].get("block_fit")
        if block_fit == BLOCK_FIT_4:
            runtime_class = (Fill4BookTitleFormatV2Runtime if book_title
                             else Fill4FormatV2Runtime)
        elif block_fit == BLOCK_FIT_3:
            runtime_class = (Fill3BookTitleFormatV2Runtime if book_title
                             else Fill3FormatV2Runtime)
        elif block_fit == BLOCK_FIT_2:
            runtime_class = (Fill2BookTitleFormatV2Runtime if book_title
                             else Fill2FormatV2Runtime)
        elif block_fit == BLOCK_FIT:
            runtime_class = (FillBookTitleFormatV2Runtime if book_title
                             else FillFormatV2Runtime)
        else:
            runtime_class = BookTitleFormatV2Runtime if book_title else FormatV2Runtime
        runtime = runtime_class(
            validated,
            selected_packages,
            icon_pack=icon_pack,
            icon_versions=icon_versions,
            fonts=_selected_fonts(manifest, store, inventory["available_fonts"]),
            pictures=_selected_pictures(
                manifest, store, inventory["available_pictures"]),
            assets=_selected_assets(manifest, store, inventory["available_assets"]),
        )
    except StudioError:
        raise
    except Exception as exc:
        raise _error(
            "format_dependencies_invalid",
            "This Book Format could not load its exact pinned assets.",
            str(exc),
        ) from exc
    style_id = f"format-{persisted['id']}"
    category = CategoryDefinition(
        id=persisted["id"], version=persisted["version"], label=persisted["label"],
        engine_id="format-v2", engine_version=2,
        compatible_styles=((style_id, persisted["version"]),), runtime=runtime,
        description=manifest["description"],
    )
    style = StyleDefinition(
        id=style_id, version=persisted["version"],
        label=f"{persisted['label']} print style",
        compatible_categories=(category.key,), book_factory=FormatV2Book,
        description="Pinned print layout for this Book Format version.",
    )
    return category, style


def _proof_document(category: CategoryDefinition, style: StyleDefinition,
                    trim: str) -> tuple[str, int]:
    runtime = category.runtime
    if not isinstance(runtime, FormatV2Runtime) or style.book_factory is not FormatV2Book:
        raise ValueError("the category and style are not a Book Format V2 pair")
    if style.key not in category.compatible_styles or category.key not in style.compatible_categories:
        raise ValueError("the Book Format category and style do not match")
    if trim not in runtime.definition.trims:
        raise ValueError(f"the Book Format does not support {trim}")

    pages: list[dict[str, Any]] = []
    plan: list[dict[str, Any]] = []
    phase_for: dict[str, str] = {}
    for phase in runtime.manifest["progression"]["phases"]:
        for block_id in phase["block_ids"]:
            phase_for.setdefault(block_id, phase["id"])
    for package in runtime.packages.values():
        fixture = package.manifest()["fixtures"]["maximum"]
        package.validate_content(fixture)
        slots = 15 // package.units
        number = len(plan) + 1
        planned_slots = [
            {"slot": index, "units": package.units,
             "block": {"id": package.id, "version": package.version}}
            for index in range(1, slots + 1)
        ]
        content_slots = [
            {"slot": index, "block": {"id": package.id, "version": package.version},
             "content": copy.deepcopy(fixture)}
            for index in range(1, slots + 1)
        ]
        plan.append({
            "page": number, "phase": phase_for[package.id],
            "title": f"Maximum test: {package.label}", "slots": planned_slots,
        })
        pages.append({"page": number, "slots": content_slots})

    # KDP preflight needs at least 24 physical pages and an even page count.
    # Repeating maximum fixtures is intentionally more stressful than mocks.
    originals = list(zip(copy.deepcopy(plan), copy.deepcopy(pages)))
    cursor = 0
    while len(plan) < 18 or len(plan) % 2:
        planned, supplied = copy.deepcopy(originals[cursor % len(originals)])
        number = len(plan) + 1
        planned["page"] = supplied["page"] = number
        plan.append(planned)
        pages.append(supplied)
        cursor += 1

    plan_data = {"schema_version": 2, "pages": plan}
    intro = {"heading": "Private print test", "paragraphs": [
        "This private workbook tests maximum content before activation."]}
    runtime._validate_intro(intro)
    runtime._validate_batch({"schema_version": 2, "pages": pages}, plan, trim)
    meta = {
        "title": "Book Format private print test", "author": "Workbook Studio",
        "niche": "Private format proof", "audience": "Sample readers",
        "pages": len(plan), "year": 2026, "trim": trim, "details": {},
    }
    document = style.book_factory(runtime, meta, plan_data, intro, pages).to_html()
    marker = '<div class="page-inner">'
    if marker not in document:
        raise ValueError("the Book Format proof has no printable page")
    document = document.replace(marker, marker + runtime.icon_pack.proof_previews(), 1)
    return document, runtime.physical_page_count(meta, plan_data)


_PROOF_JS = """async () => {
  const pictures = [...document.querySelectorAll('.wbp-picture img')];
  await Promise.all(pictures.map(image => image.decode().catch(() => null)));
  const pages = [...document.querySelectorAll('.page-inner')];
  const overflow = pages.flatMap((node, i) =>
    node.scrollHeight > node.clientHeight + 2 || node.scrollWidth > node.clientWidth + 2
      ? [i + 1] : []);
  const missingIcons = [...document.querySelectorAll('use[href]')]
    .map(node => node.getAttribute('href'))
    .filter(href => !href || !href.startsWith('#') || !document.getElementById(href.slice(1)));
  const unprintableIcons = [];
  const brokenPictures = pictures
    .filter(image => !image.complete || image.naturalWidth < 1 || image.naturalHeight < 1)
    .map(image => image.closest('.wbp-picture')?.getAttribute('aria-label') || 'picture');
  for (const svg of document.querySelectorAll('[data-guided-icon-proof]')) {
    const clone = svg.cloneNode(true);
    const use = clone.querySelector('use');
    const href = use && use.getAttribute('href');
    const symbol = href && href.startsWith('#') ? document.getElementById(href.slice(1)) : null;
    if (!symbol) { unprintableIcons.push(svg.dataset.guidedIconProof); continue; }
    const definitions = document.createElementNS('http://www.w3.org/2000/svg', 'defs');
    definitions.appendChild(symbol.cloneNode(true)); clone.insertBefore(definitions, clone.firstChild);
    clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg'); clone.setAttribute('width', '128');
    clone.setAttribute('height', '128'); clone.setAttribute('viewBox', symbol.getAttribute('viewBox'));
    const blob = new Blob([new XMLSerializer().serializeToString(clone)],
      {type: 'image/svg+xml;charset=utf-8'});
    const url = URL.createObjectURL(blob); let printable = false;
    try {
      const image = new Image(); image.src = url; await image.decode();
      const canvas = document.createElement('canvas'); canvas.width = 128; canvas.height = 128;
      const context = canvas.getContext('2d', {willReadFrequently: true});
      context.fillStyle = '#fff'; context.fillRect(0, 0, 128, 128); context.drawImage(image, 0, 0, 128, 128);
      const pixels = context.getImageData(0, 0, 128, 128).data;
      for (let i = 0; i < pixels.length; i += 4) {
        if (pixels[i] < 245 || pixels[i + 1] < 245 || pixels[i + 2] < 245) { printable = true; break; }
      }
    } catch (_) { printable = false; } finally { URL.revokeObjectURL(url); }
    if (!printable) unprintableIcons.push(svg.dataset.guidedIconProof);
  }
  return {pages: pages.length, overflow, missingIcons, unprintableIcons, brokenPictures};
}"""


def proof_format(category: CategoryDefinition, style: StyleDefinition) -> dict[str, Any]:
    """Scratch-render every maximum fixture on every selected print trim.

    This function never writes activation state.  The caller must persist a
    proof receipt tied to its exact definition/runtime fingerprints before it
    exposes the format for new books.
    """
    runtime = category.runtime
    if not isinstance(runtime, FormatV2Runtime):
        raise _error("format_v2_proof_failed", "This is not a Book Format V2 category.")
    result: dict[str, Any] = {
        "schema": 1,
        "kind": "book-format-v2-private-proof",
        "category": {"id": category.id, "version": category.version},
        "format_fingerprint": runtime.definition.fingerprint,
        "runtime_fingerprint": runtime.fingerprint(),
        "proof_implementation_sha256": format_v2_proof_implementation_fingerprint(),
        "fixture": "maximum",
        "trims": {},
    }
    try:
        with tempfile.TemporaryDirectory(prefix="format-v2-proof-") as temporary:
            root = Path(temporary)
            documents = {
                trim: _proof_document(category, style, trim)
                for trim in runtime.definition.trims
            }
            with browser() as page:
                for trim, (document, expected_pages) in documents.items():
                    page.set_content(document, wait_until="load")
                    page.evaluate("() => document.fonts.ready")
                    measured = page.evaluate(_PROOF_JS)
                    if (not isinstance(measured, dict)
                            or measured.get("pages") != expected_pages
                            or measured.get("overflow") or measured.get("missingIcons")
                            or measured.get("unprintableIcons")
                            or measured.get("brokenPictures")):
                        raise ValueError(
                            f"{trim}: page overflow or unprintable asset: {measured}")
                    generated = root / f"proof-generated-{trim}.pdf"
                    target = root / f"proof-{trim}.pdf"
                    pdf_export.export_pdf(page, document, generated, trim=C.get_trim(trim))
                    if runtime.manifest["title_page"]["mode"] == "pdf":
                        runtime._merge_pdf_title(generated, target, trim)
                    else:
                        generated.replace(target)
                    report = pdf_export.preflight(
                        target, expected_pages, trim=C.get_trim(trim))
                    report.unexpected_fonts = runtime._unexpected_fonts(report.fonts, trim)
                    if (not report.ok or report.pages != expected_pages
                            or report.trim_label != trim or report.unexpected_fonts
                            or any("margin scan skipped" in note for note in report.notes)):
                        raise ValueError(f"{trim}: {report.summary()}")
                    result["trims"][trim] = {
                        "pages": report.pages, "summary": report.summary(),
                    }
    except StudioError:
        raise
    except Exception as exc:
        raise _error(
            "format_v2_proof_failed",
            "This Book Format did not pass its private fit and print test.",
            str(exc),
        ) from exc
    return result
