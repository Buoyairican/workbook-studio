"""Change a book's saved pages after they were written.

A book's content is saved one batch at a time.  This module lets a person
find the batch that holds what they want to change, edit it, and save it
again, with the same checks a pasted answer gets:

- every save goes through the book's own runtime checks (structure, block
  contracts, print fit), so an edited batch is exactly as safe as a new one;
- the previous version is kept in ``content/history`` and can be put back;
- books on "fill-4" Book Formats save answers mixed for print.  The editor
  shows them in the writer's order (Studio undoes its own mixing, and proves it
  by mixing again), then checks and mixes edited items exactly as a new batch
  would be.  Items nobody changed are kept exactly, answer keys included.

Nothing here changes how a book prints or how a new batch is checked, so it
is not pinned to books the way runtime modules are.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .answer_space import give_room
from .models import Stage, StudioError
from .stages import _parse_response
from .storage import atomic_write_bytes, atomic_write_json

HISTORY = "content/history"
MAX_HITS = 60
_PERMUTED = {"pairs": "right", "bank": "bank", "sort": "items", "choice": "choices"}
_NOTES = {
    "pairs": "Each item is shown next to its partner. Studio mixes them again for print.",
    "bank": "The first words are the answers, in order. Studio mixes the word bank again "
            "for print.",
    "sort": "Words are listed group by group. Studio mixes them again for print.",
    "choice": "Pick the right answer from the list. Studio mixes the choices again for print.",
    "code": "Studio makes the code key itself from the answer.",
}
_LOCKED_NOTE = ("Studio cannot show this activity's answers in order, so it cannot be changed "
                "here. Ask ChatGPT to change it instead.")
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock(path: Path) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(str(path), threading.Lock())


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _stamp() -> str:
    return f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}-{uuid.uuid4().hex[:6]}"


def _entry_items(entry: dict) -> list[dict]:
    """The items of one saved page: its slots, or the page itself for one-block books."""
    return entry["slots"] if isinstance(entry.get("slots"), list) else [entry]


def _block_id(item: Any) -> str | None:
    block = item.get("block") if isinstance(item, dict) else None
    return block.get("id") if isinstance(block, dict) else block if isinstance(block, str) else None


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


# --- the book -------------------------------------------------------------------------------

class _Book:
    """One book's runtime, details and plan, read once per request."""

    def __init__(self, service, project):
        self.runtime = service._category_for_project(project).runtime
        if self.runtime is None:
            raise StudioError("editing_not_supported",
                              "Editing saved pages needs a book made with a Book Format.")
        self.path = service.resolve_project(project)
        self.meta = self.runtime._meta(self.path)
        self.plan = self.runtime._validated_plan(self.path, self.meta)
        self.count = -(-self.meta["pages"] // self.runtime.batch_size)
        self.titles = {entry["page"]: str(entry.get("title", "")) for entry in self.plan["pages"]}
        from .format_v2_fit4 import _Fill4

        self.mixed = isinstance(self.runtime, _Fill4)
        self.seed = str(self.meta.get("studio", {}).get("project_id", self.meta["title"]))

    def entries(self, number: int) -> list[dict]:
        return self.runtime._batch_entries(self.plan, number)

    def file(self, number: int) -> Path:
        return self.runtime._path(self.path, f"content/batch-{number:02d}.json", Stage.CONTENT)

    def saved(self, number: int) -> tuple[bytes, dict]:
        if (type(number) is not int or not 1 <= number <= self.count
                or not self.file(number).is_file()):
            raise StudioError("batch_not_saved",
                              f"Batch {number} has no saved pages yet. Write it in Production "
                              "steps first.", stage=Stage.CONTENT)
        raw = self.file(number).read_bytes()
        try:
            data = json.loads(raw)
        except ValueError:
            raise StudioError("invalid_batch", f"Batch {number} cannot be read.",
                              stage=Stage.CONTENT) from None
        return raw, data

    def printed(self, page: int) -> int:
        """The page number the reader sees in the PDF."""
        try:
            return int(self.runtime.printed_page_number(self.meta, self.plan, page))
        except (AttributeError, KeyError, TypeError, ValueError):
            return page

    def label(self, block_id: str | None) -> str:
        package = getattr(self.runtime, "packages", {}).get(block_id)
        return getattr(package, "label", None) or str(block_id)

    def schema(self, block_id: str | None) -> dict | None:
        package = getattr(self.runtime, "packages", {}).get(block_id)
        try:
            schema = package.manifest().get("content_schema") if package else None
        except (AttributeError, TypeError, ValueError):
            return None
        return schema if isinstance(schema, dict) else None

    def profile(self, block_id: str | None):
        return getattr(self.runtime, "profiles", {}).get(block_id) if self.mixed else None

    def choice_fields(self, block_id: str | None) -> dict | None:
        """For a pick-one activity: which field lists the choices and which holds the answer."""
        profile = self.profile(block_id)
        if profile is None and not self.mixed:
            package = getattr(self.runtime, "packages", {}).get(block_id)
            try:
                from .content_profiles import profile_for

                profile = profile_for(package.manifest(), block_id, package.label) if package else None
            except (AttributeError, KeyError, TypeError, ValueError):
                profile = None
        rule = (profile.arrangement or {}) if profile else {}
        return ({"choices": rule["choices"], "index": rule["index"]}
                if rule.get("type") == "choice" else None)

    def calculated(self, block_id: str | None) -> list[str]:
        """The fields Studio works out itself for this activity: "total", or "problems.answer"."""
        from .block_checks import calculations

        package = getattr(self.runtime, "packages", {}).get(block_id)
        try:
            rules = package.manifest().get("rules") if package else None
        except (AttributeError, TypeError, ValueError):
            return []
        return [calc["field"] if calc.get("each") is None else f"{calc['each']}.{calc['field']}"
                for calc in calculations(rules)]

    def kind(self, block_id: str | None) -> str | None:
        profile = self.profile(block_id)
        return (profile.arrangement or {}).get("type") if profile else None

    def slot_seed(self, page: Any, slot: Any) -> str:
        return f"{self.seed}:{page}:{slot}"

    def history(self, number: int) -> list[Path]:
        folder = self.path / HISTORY
        return sorted(folder.glob(f"batch-{number:02d}-*.json")) if folder.is_dir() else []


# --- answers in the writer's order ---------------------------------------------------------------

def _in_order(book: _Book, page: int, slot: dict, key: str | None) -> dict | None:
    """A fill-4 slot's content as the writer gave it, or None when that cannot be proven.

    Studio mixed the answers with an order that depends only on the page's seed
    and the list lengths, so mixing a list of position markers shows where each
    item went.  The result is only used when mixing it again gives back exactly
    what is saved.
    """
    from .content_quality import arrange

    profile = book.profile(_block_id(slot))
    content = slot["content"]
    rule = (profile.arrangement or {}) if profile else {}
    if not rule.get("type"):
        return copy.deepcopy(content)
    seed = book.slot_seed(page, slot.get("slot"))
    expected = (content, key or None)
    field = rule.get(_PERMUTED.get(rule["type"], ""))
    try:
        if field and isinstance(content.get(field), list):
            values = content[field]
            probe = copy.deepcopy(content)
            probe[field] = [f"\u0000{index}" for index in range(len(values))]
            mixed, _ = arrange(profile, probe, seed)
            original: list[Any] = [None] * len(values)
            for position, marker in enumerate(mixed[field]):
                original[int(str(marker)[1:])] = values[position]
            candidate = copy.deepcopy(content)
            candidate[field] = original
            again, again_key = arrange(profile, candidate, seed)
            if (again, again_key or None) == expected:
                return candidate
        again, again_key = arrange(profile, content, seed)
        if (again, again_key or None) == expected:
            return copy.deepcopy(content)
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        pass
    return None


def _editable(book: _Book, saved: dict) -> tuple[dict, set[tuple[Any, Any]]]:
    """The batch as a person edits it, and the slots that could not be put back in order."""
    batch = copy.deepcopy(saved)
    locked: set[tuple[Any, Any]] = set()
    for entry in batch.get("pages", []):
        if not isinstance(entry.get("slots"), list):
            continue
        for slot in entry["slots"]:
            key = slot.pop("key", None)
            if book.mixed and isinstance(slot.get("content"), dict):
                ordered = _in_order(book, entry.get("page"), slot, key)
                if ordered is None:
                    locked.add((entry.get("page"), slot.get("slot")))
                else:
                    slot["content"] = ordered
    return batch, locked


# --- finding pages --------------------------------------------------------------------------------

def _snippet(text: str, query: str) -> str:
    at = text.lower().find(query.lower())
    start, end = max(0, at - 40), min(len(text), at + len(query) + 60)
    return ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")


def overview(service, project, query: str = "") -> dict:
    """Every batch with its pages, and the pages matching ``query`` (words or a page number)."""
    book = _Book(service, project)
    query = " ".join(str(query or "").split())[:80]
    number = re.fullmatch(r"(?:(?:pdf\s*)?(?:page|p\.?)\s*)?(\d{1,4})", query, re.IGNORECASE)
    batches, hits = [], []
    for batch_number in range(1, book.count + 1):
        entries = book.entries(batch_number)
        try:
            _, saved = book.saved(batch_number)
        except StudioError:
            saved = None
        batches.append({"number": batch_number, "saved": saved is not None,
                        "pages": [entry["page"] for entry in entries],
                        "first": book.printed(entries[0]["page"]),
                        "last": book.printed(entries[-1]["page"]),
                        "changes": len(book.history(batch_number))})
        if saved is None or not query:
            continue
        for entry in saved.get("pages", []) if isinstance(saved, dict) else []:
            page = entry.get("page")
            printed = book.printed(page)
            title = book.titles.get(page, "")
            found = {"batch": batch_number, "page": page, "printed": printed, "title": title}
            if number:
                if printed == int(number.group(1)):
                    hits.append({**found, "slot": None, "label": "Whole page", "text": title})
                continue
            if query.lower() in title.lower():
                hits.append({**found, "slot": None, "label": "Page title",
                             "text": _snippet(title, query)})
            for item in _entry_items(entry):
                content = item.get("content")
                if not isinstance(content, dict):
                    continue
                matches = [text for text in _strings(content) if query.lower() in text.lower()]
                if matches:
                    hits.append({**found, "slot": item.get("slot"),
                                 "label": book.label(_block_id(item)),
                                 "text": _snippet(matches[0], query),
                                 "more": len(matches) - 1})
    return {"supported": True, "mixed": book.mixed, "batches": batches,
            "hits": hits[:MAX_HITS], "total_hits": len(hits), "query": query}


# --- opening a batch --------------------------------------------------------------------------------

def _calculated_note(names: list[str]) -> str:
    """'Studio works out the answer of every item in problems and the total itself, ...'"""
    parts = []
    for name in names:
        listed, _, field = name.rpartition(".")
        field = field.replace("_", " ")
        parts.append(f"the {field} of every item in {listed.replace('_', ' ')}" if listed
                     else f"the {field}")
    joined = parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"
    return (f"Studio works out {joined} itself, so {'it is' if len(parts) == 1 else 'they are'} "
            "not shown here.")


def open_batch(service, project, number: int) -> dict:
    """One saved batch as a person edits it, with what each page and activity is."""
    book = _Book(service, project)
    raw, saved = book.saved(number)
    batch, locked = _editable(book, saved)
    pages, schemas = [], {}
    for entry in batch.get("pages", []):
        page = entry.get("page")
        slots = []
        for item in _entry_items(entry):
            block_id = _block_id(item)
            kind = book.kind(block_id)
            is_locked = (page, item.get("slot")) in locked
            if block_id not in schemas:
                schemas[block_id] = book.schema(block_id)
            calculated = book.calculated(block_id)
            note = _LOCKED_NOTE if is_locked else _NOTES.get(kind, "")
            if calculated and not is_locked:
                note = " ".join(part for part in (note, _calculated_note(calculated)) if part)
            slots.append({"slot": item.get("slot"), "block": block_id,
                          "label": book.label(block_id), "locked": is_locked, "note": note,
                          "studio_fields": (["key"] if kind == "code" else []) + calculated,
                          "choice": book.choice_fields(block_id)})
        pages.append({"page": page, "printed": book.printed(page),
                      "title": book.titles.get(page, ""), "slots": slots})
    return {"batch_number": number, "sha256": _sha(raw), "batch": batch, "pages": pages,
            "schemas": schemas, "mixed": book.mixed, "changes": len(book.history(number)),
            "first": pages[0]["printed"] if pages else None,
            "last": pages[-1]["printed"] if pages else None}


# --- saving a batch ----------------------------------------------------------------------------------

def _checked(book: _Book, number: int, saved: dict, data: dict) -> dict:
    """The batch to save: checked like a new answer, mixed like a new answer."""
    entries = book.entries(number)
    trim = book.meta["trim"]
    if not book.mixed:
        book.runtime._validate_batch(data, entries, trim)
        return data

    from .content_quality import arrange, check_slot, content_words

    runtime = book.runtime
    data = copy.deepcopy(data)
    # Studio's own parts first (a code key), exactly as a new batch gets them.
    for entry in data.get("pages") or []:
        for slot in (entry.get("slots") or []) if isinstance(entry, dict) else []:
            if not isinstance(slot, dict):
                continue
            slot.pop("key", None)
            profile = book.profile(_block_id(slot))
            if (profile and (profile.arrangement or {}).get("type") == "code"
                    and isinstance(slot.get("content"), dict)):
                slot["content"] = arrange(profile, slot["content"],
                                          book.slot_seed(entry.get("page"), slot.get("slot")))[0]
    runtime._validate_batch(data, entries, trim)

    opened, _ = _editable(book, saved)
    ledger = runtime._ledger(book.path, book.meta, number)
    rows = []
    for entry, opened_entry, saved_entry in zip(data["pages"], opened["pages"], saved["pages"]):
        for slot, opened_slot, saved_slot in zip(entry["slots"], opened_entry["slots"],
                                                 saved_entry["slots"]):
            changed = slot["content"] != opened_slot["content"]
            rows.append((entry["page"], slot, saved_slot, changed))
            if not changed:
                ledger.add(entry["page"], slot["slot"], runtime.profiles[_block_id(slot)],
                           saved_slot["content"])
    problems = []
    for page, slot, _, changed in rows:
        if not changed:
            continue
        profile = runtime.profiles[_block_id(slot)]
        where = f"PDF page {book.printed(page)} ({profile.label})"
        problems.extend(f"{where}: {problem}" for problem in check_slot(profile, slot["content"]))
        repeat = ledger.repeat_of(page, profile, content_words(profile, slot["content"]))
        if repeat:
            problems.append(f"{where} repeats PDF page {book.printed(repeat[0])}. "
                            "Write different items.")
        ledger.add(page, slot["slot"], profile, slot["content"])
    if problems:
        raise StudioError("invalid_response", "Some pages need changes before they can be saved.",
                          details=tuple(problems[:25]), stage=Stage.CONTENT)

    pages, index = [], 0
    for entry in data["pages"]:
        slots = []
        for _ in entry["slots"]:
            page, slot, saved_slot, changed = rows[index]
            index += 1
            if not changed:
                slots.append(saved_slot)
                continue
            content, key = arrange(runtime.profiles[_block_id(slot)], slot["content"],
                                   book.slot_seed(page, slot["slot"]))
            slots.append({"slot": slot["slot"], "block": slot["block"], "content": content,
                          **({"key": key} if key else {})})
        pages.append({"page": entry["page"], "slots": slots})
    updated = {**data, "pages": pages}
    runtime._validate_batch(copy.deepcopy(updated), entries, trim)
    return updated


def _keep(book: _Book, number: int, raw: bytes, prefix: str = "") -> Path:
    target = book.path / HISTORY / f"{prefix}batch-{number:02d}-{_stamp()}.json"
    atomic_write_bytes(target, raw)
    return target


def _changed_pages(book: _Book, before: dict, after: dict) -> list[int]:
    return [book.printed(new.get("page")) for old, new in
            zip(before.get("pages", []), after.get("pages", [])) if old != new]


def save_batch(service, project, number: int, text: str, expected_sha256: str) -> dict:
    """Check and save a changed batch; the version before it is kept."""
    book = _Book(service, project)
    with _lock(book.path):
        raw, saved = book.saved(number)
        if _sha(raw) != expected_sha256:
            raise StudioError(
                "batch_changed", "This batch changed after you opened it, so your edit was not "
                "saved. Open the batch again to see its newest version.", stage=Stage.CONTENT)
        data = _parse_response(text, Stage.CONTENT)
        if not isinstance(data, dict):
            raise StudioError("invalid_response", "Paste one complete JSON object.",
                              stage=Stage.CONTENT)
        service._check_chains(book.runtime, Stage.CONTENT, data)
        give_room(data)
        updated = _checked(book, number, saved, data)
        if updated == saved:
            return {"batch_number": number, "changed": False, "pages": []}
        backup = _keep(book, number, raw)
        atomic_write_json(book.file(number), updated)
        service._forget_snapshot(book.path)
        try:
            service._event(book.path, "batch_edited", batch_number=number,
                           kept=f"{HISTORY}/{backup.name}")
        except OSError:
            pass
    return {"batch_number": number, "changed": True, "pages": _changed_pages(book, saved, updated)}


def undo_batch(service, project, number: int, expected_sha256: str) -> dict:
    """Put back the version saved before the last change."""
    book = _Book(service, project)
    with _lock(book.path):
        raw, current = book.saved(number)
        if _sha(raw) != expected_sha256:
            raise StudioError(
                "batch_changed", "This batch changed after you opened it. Open it again first.",
                stage=Stage.CONTENT)
        history = book.history(number)
        if not history:
            raise StudioError("nothing_to_undo", "This batch has no earlier version to go back to.",
                              stage=Stage.CONTENT)
        previous_raw = history[-1].read_bytes()
        try:
            previous = json.loads(previous_raw)
            book.runtime._validate_batch(copy.deepcopy(previous), book.entries(number),
                                         book.meta["trim"])
        except (ValueError, StudioError) as exc:
            details = getattr(exc, "details", ()) or (str(getattr(exc, "message", exc)),)
            raise StudioError("undo_failed", "The earlier version no longer passes this book's "
                              "checks, so it was not put back.", details=details,
                              stage=Stage.CONTENT) from None
        _keep(book, number, raw, prefix="undone-")
        atomic_write_bytes(book.file(number), previous_raw)
        history[-1].unlink()
        service._forget_snapshot(book.path)
        try:
            service._event(book.path, "batch_edit_undone", batch_number=number)
        except OSError:
            pass
    return {"batch_number": number, "changed": True, "changes": len(history) - 1,
            "pages": _changed_pages(book, current, previous)}


def rewrite_prompt(service, project, number: int, request: str, draft: str | None = None) -> str:
    """A prompt asking the writing AI to change only what the person describes."""
    request = str(request or "").strip()[:3000]
    if not request:
        raise StudioError("empty_request", "Write what should change first.", stage=Stage.CONTENT)
    view = open_batch(service, project, number)
    batch = view["batch"]
    if draft:
        try:
            parsed = json.loads(draft)
            if isinstance(parsed, dict) and isinstance(parsed.get("pages"), list):
                batch = parsed
        except ValueError:
            pass
    base = service.get_prompt(project, Stage.CONTENT, batch_number=number)
    numbers = "; ".join(f"page {page['page']} is PDF page {page['printed']}"
                        for page in view["pages"] if page["page"] != page["printed"])
    return (
        f"{base}\n\n--- CHANGE A SAVED BATCH ---\n"
        "This batch is already written and saved. The person wants this changed:\n"
        f"{request}\n"
        + (f"They count pages as printed in the PDF: {numbers}.\n" if numbers else "")
        + ("The answers below are in order, as you give them; Studio mixes them for print.\n"
           if view["mixed"] else "")
        + "Change only what they asked for, following every rule above. Keep every other page, "
        "slot and item exactly as it is.\n"
        "Return the complete batch as one JSON object in exactly this shape, with no Markdown:\n"
        + json.dumps(batch, ensure_ascii=False)
    )


# --- after a change --------------------------------------------------------------------------------

def edited_after_last_pdf(path: Path) -> bool:
    """Whether pages were changed after the newest PDF was made."""
    folder = path / HISTORY
    try:
        edits = [item.stat().st_mtime_ns for item in folder.glob("*.json")] if folder.is_dir() else []
        builds = path / "out" / "builds"
        made = ([item.stat().st_mtime_ns for item in builds.glob("build-*")]
                if builds.is_dir() else [])
    except OSError:
        return False
    return bool(edits) and max(edits) > max(made, default=0)
