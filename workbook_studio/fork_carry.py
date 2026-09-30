"""Fork a book onto another Book Format version and keep its pages.

A plain fork starts the new book from nothing.  Keeping the pages is for
fixing a block or the look of a format while the book stays the same: the
plan, introduction, promises, title page and every batch are carried over,
each through the new version's own checks, exactly as if they had been
pasted there.  A batch the new version refuses (a block whose fields changed,
a page a new check catches) is left for the user to write again, and the
report names it.

``compare`` shows what differs between the book's format and the chosen one
before anything is created.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from .models import Stage, StudioError
from .storage import atomic_write_json

REPORT = "carried.json"


def _packages(runtime) -> dict:
    return getattr(runtime, "packages", None) or {}


def _label(runtime, block_id: str) -> str:
    package = _packages(runtime).get(block_id)
    return getattr(package, "label", None) or block_id


def _remap(plan: dict, target) -> tuple[dict, list[str]]:
    """The plan with every block reference moved to the target's version of that block."""
    plan = copy.deepcopy(plan)
    missing = []
    packages = _packages(target)
    for entry in plan.get("pages", []):
        for slot in entry.get("slots", []):
            block = slot.get("block") or {}
            package = packages.get(block.get("id"))
            if package is None:
                missing.append(block.get("id"))
            else:
                slot["block"] = {"id": block["id"], "version": package.version}
    return plan, sorted(set(filter(None, missing)))


def _remap_batch(batch: dict, plan: dict) -> dict:
    """A saved batch with the block references of the (remapped) plan."""
    refs = {(entry["page"], slot["slot"]): slot["block"]
            for entry in plan.get("pages", []) for slot in entry.get("slots", [])}
    batch = copy.deepcopy(batch)
    for entry in batch.get("pages", []):
        for slot in entry.get("slots", []) if isinstance(entry.get("slots"), list) else []:
            slot.pop("key", None)
            ref = refs.get((entry.get("page"), slot.get("slot")))
            if ref is not None:
                slot["block"] = dict(ref)
    return batch


def _look(source_manifest: dict, target_manifest: dict) -> list[str]:
    changes = []
    names = {"theme": "Colours and block style", "fonts": "Fonts",
             "title_page": "Title page", "supported_trims": "Page sizes"}
    for key, name in names.items():
        if source_manifest.get(key) != target_manifest.get(key):
            changes.append(f"{name} changed")
    before, after = source_manifest.get("page_model") or {}, target_manifest.get("page_model") or {}
    for key, name in (("block_fit", "How blocks fill the page"), ("layout_revision", "Page layout"),
                      ("max_slots", "Activities per page"), ("slot_padding_pt", "Space between blocks"),
                      ("age_band", "Age band")):
        if before.get(key) != after.get(key):
            changes.append(f"{name}: {before.get(key)} → {after.get(key)}")
    phases = lambda manifest: [(phase.get("label"), sorted(phase.get("block_ids", [])))
                               for phase in (manifest.get("progression") or {}).get("phases", [])]
    if phases(source_manifest) != phases(target_manifest):
        changes.append("Book sections (phases) or their activities changed")
    return changes


def compare(service, project, category_id: str, category_version: int) -> dict:
    """What differs between the book's format and the chosen one, and whether pages can be kept."""
    source = service._category_for_project(project).runtime
    try:
        target = service.registry.category(category_id, category_version).runtime
    except StudioError:
        raise StudioError("unknown_category", "Choose an available Book Format.") from None
    if not _packages(source) or not _packages(target) or not hasattr(target, "manifest"):
        return {"keep_supported": False,
                "reason": "Keeping pages works between Book Formats made in the Studio Library."}
    path = service.resolve_project(project)
    meta = source._meta(path)
    try:
        plan = source._validated_plan(path, meta)
    except StudioError:
        plan = None
    used = sorted({slot["block"]["id"] for entry in (plan or {}).get("pages", [])
                   for slot in entry["slots"]}) if plan else sorted(_packages(source))
    src, tgt = _packages(source), _packages(target)
    result = {
        "keep_supported": True,
        "same": [_label(source, block) for block in used
                 if block in tgt and tgt[block].version == src[block].version],
        "updated": [{"label": _label(target, block), "from": src[block].version,
                     "to": tgt[block].version} for block in used
                    if block in tgt and block in src and tgt[block].version != src[block].version],
        "removed": [_label(source, block) for block in used if block not in tgt],
        "added": [_label(target, block) for block in sorted(tgt) if block not in used],
        "look": _look(getattr(source, "manifest", {}), target.manifest),
        "same_trim": meta["trim"] in target.manifest.get("supported_trims", [meta["trim"]]),
    }
    if not result["same_trim"]:
        result.update(keep_possible=False,
                      reason=f"The new version does not print at this book's size ({meta['trim']}).")
    elif plan is None:
        result.update(keep_possible=False, reason="This book has no page plan yet, so there are "
                      "no pages to keep.")
    elif result["removed"]:
        result.update(keep_possible=False,
                      reason="The page plan uses activities the new version does not have: "
                      + ", ".join(result["removed"]) + ". Start fresh, or add them to the format.")
    else:
        remapped, _ = _remap(plan, target)
        try:
            target._validate_plan(remapped, meta)
            result.update(keep_possible=True, reason="")
        except StudioError as exc:
            result.update(keep_possible=False, reason="The page plan does not fit the new version: "
                          + " ".join((exc.message, *exc.details)).strip())
    return result


def carry(service, source_project, new_project) -> dict:
    """Copy plan, introduction, promises, title page and batches through the new book's checks."""
    from . import book_promises
    from .format_v2_book_title import BOOK_TITLE_PDF

    source = service._category_for_project(source_project).runtime
    source_path = service.resolve_project(source_project)
    target_path = service.resolve_project(new_project)
    target = service._category_for_project(target_path).runtime
    meta = source._meta(source_path)
    report: dict[str, Any] = {"from": str(meta.get("title", source_path.name)), "plan": False,
                              "intro": False, "kept": [], "write_again": [], "promises": False,
                              "title_pdf": False}

    def detail(exc: StudioError) -> str:
        return " ".join((exc.message, *exc.details[:3])).strip()

    try:
        plan = source._validated_plan(source_path, meta)
        remapped, _ = _remap(plan, target)
        service.accept_response(target_path, Stage.PLAN, json.dumps(remapped, ensure_ascii=False))
        report["plan"] = True
    except StudioError as exc:
        report["plan_reason"] = detail(exc)
        remapped = None

    intro = source_path / "intro.json"
    if intro.is_file():
        try:
            service.accept_response(target_path, Stage.INTRO, intro.read_text(encoding="utf-8"))
            report["intro"] = True
        except StudioError:
            pass

    promises = book_promises.load(source_path)
    if promises and hasattr(target, "save_promises"):
        try:
            book_promises.save(target_path, promises)
            report["promises"] = True
        except (OSError, StudioError):
            pass

    title = source_path / BOOK_TITLE_PDF
    if title.is_file() and hasattr(target, "save_title_pdf"):
        try:
            service.save_title_pdf(target_path, title.read_bytes())
            report["title_pdf"] = True
        except (OSError, StudioError):
            pass

    if remapped is not None:
        count = -(-meta["pages"] // source.batch_size)
        editable = None
        from .format_v2_fit4 import _Fill4

        if isinstance(source, _Fill4):
            from .batch_editor import _Book
            editable = _Book(service, source_path)
        for number in range(1, count + 1):
            batch_file = source_path / "content" / f"batch-{number:02d}.json"
            if not batch_file.is_file():
                continue
            try:
                batch = json.loads(batch_file.read_text(encoding="utf-8"))
                if editable is not None:
                    from .batch_editor import _editable
                    batch = _editable(editable, batch)[0]      # answers back in order
                batch = _remap_batch(batch, remapped)
                service.accept_response(target_path, Stage.CONTENT,
                                        json.dumps(batch, ensure_ascii=False), batch_number=number)
                report["kept"].append(number)
            except StudioError as exc:
                report["write_again"].append({"batch": number, "reason": detail(exc)})
            except (OSError, ValueError) as exc:
                report["write_again"].append({"batch": number, "reason": str(exc)})
    atomic_write_json(target_path / REPORT, report)
    service._forget_snapshot(target_path)
    return report


def load_report(path: Path) -> dict | None:
    try:
        data = json.loads((Path(path) / REPORT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None
