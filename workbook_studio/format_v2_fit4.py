"""Book Formats with ``page_model.block_fit: "fill-4"``: varied, answerable content.

Everything "fill-3" does (``format_v2_fit3``), and the content stage changes:

- the writing prompt says what each activity can do (read from the block
  itself, ``content_profiles``), how to give its answers, what earlier pages
  already used, which pictures are used least, and which slots must deliver a
  book promise (``book_promises``);
- a pasted batch is checked for repeats of earlier pages and for answers a
  child cannot give (``content_quality``), and refused with plain reasons the
  writer can act on;
- answers are given in order and Studio mixes them for print with a seed
  fixed for the page, keeping the true answer in the slot's ``key`` for the
  answer key.

It lives in its own file on purpose: a book is pinned to the source file of
its runtime class, so books made with earlier formats keep their behaviour.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from . import book_promises, content_profiles, content_quality
from .content_quality import Ledger, arrange, check_slot, content_words
from .format_v2_fit3 import Fill3BookTitleFormatV2Runtime, Fill3FormatV2Runtime
from .models import Stage, StudioError
from .stages import _parse_response

BLOCK_FIT = "fill-4"
_MODULES = (content_profiles, content_quality, book_promises)


def _canonical(payload: Any) -> str:
    if isinstance(payload, str):
        payload = json.loads(payload)
    return json.dumps(payload, sort_keys=True, ensure_ascii=False)


class _Answers:
    """The book's block registry, answering from Studio's kept answer keys."""

    def __init__(self, blocks):
        self._blocks = blocks
        self.keys: dict[tuple[str, str], str] = {}

    def __getattr__(self, name):
        return getattr(self._blocks, name)

    def answer(self, block_id, payload):
        try:
            key = self.keys.get((block_id, _canonical(payload)))
        except (TypeError, ValueError):
            key = None
        return key or self._blocks.answer(block_id, payload)


class _Fill4:
    """Mixin: content that is varied across the book and always answerable."""

    block_fit = BLOCK_FIT

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.blocks = _Answers(self.blocks)
        self.profiles = {
            block_id: content_profiles.profile_for(package.manifest(), block_id, package.label)
            for block_id, package in self.packages.items()
        }

    def fingerprint(self) -> str:
        # These modules decide what a saved batch contains, so they are pinned too.
        digest = hashlib.sha256(super().fingerprint().encode("ascii"))
        for module in _MODULES:
            digest.update(Path(module.__file__).read_bytes())
        return digest.hexdigest()

    # --- saved batches ------------------------------------------------------------------

    def _validate_batch(self, data: dict, expected: list[dict], trim: str) -> dict:
        """Check a saved (already arranged) batch; its answer keys feed the answer key."""
        pages = data.get("pages") if isinstance(data, dict) else None
        if isinstance(pages, list):
            stripped = []
            for entry in pages:
                if isinstance(entry, dict) and isinstance(entry.get("slots"), list):
                    slots = []
                    for slot in entry["slots"]:
                        if isinstance(slot, dict) and "key" in slot:
                            slot = dict(slot)
                            key = slot.pop("key")
                            block = slot.get("block") if isinstance(slot.get("block"), dict) else {}
                            if isinstance(key, str) and key and "content" in slot:
                                try:
                                    self.blocks.keys[(block.get("id"), _canonical(slot["content"]))] = key
                                except (TypeError, ValueError):
                                    pass
                        slots.append(slot)
                    entry = {**entry, "slots": slots}
                stripped.append(entry)
            super()._validate_batch({**data, "pages": stripped}, expected, trim)
            return data
        return super()._validate_batch(data, expected, trim)

    def _ledger(self, project: Path, meta: dict, skip_batch: int | None) -> Ledger:
        ledger = Ledger()
        count = -(-meta["pages"] // self.batch_size)
        for number in range(1, count + 1):
            if number == skip_batch:
                continue
            target = self._path(project, f"content/batch-{number:02d}.json", Stage.CONTENT)
            if not target.is_file():
                continue
            try:
                saved = json.loads(target.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for entry in saved.get("pages", []):
                for slot in entry.get("slots", []):
                    profile = self.profiles.get((slot.get("block") or {}).get("id"))
                    if profile and isinstance(slot.get("content"), Mapping):
                        ledger.add(entry.get("page", 0), slot.get("slot", 0), profile,
                                   slot["content"])
        return ledger

    def _promised(self, project: Path, plan: dict) -> tuple[dict, list[dict]]:
        phases = {phase["id"]: phase["label"] for phase in self.manifest["progression"]["phases"]}
        return book_promises.assign(plan, book_promises.load(project), phases)

    # --- the writing prompt ---------------------------------------------------------------

    def _capabilities(self, entries: list[dict]) -> str:
        used = []
        for entry in entries:
            for slot in entry["slots"]:
                if slot["block"]["id"] not in used:
                    used.append(slot["block"]["id"])
        lines = []
        for block_id in used:
            profile = self.profiles[block_id]
            note = profile.arrangement_note()
            lines.append(f"- {profile.label} ({block_id}): the child {profile.does}. Its "
                         "instruction and questions may only ask for that."
                         + (f" {note}" if note else ""))
        return ("What each activity does (never ask an activity for something it cannot do, "
                "such as drawing where there is no drawing area):\n" + "\n".join(lines) + "\n")

    def get_prompt(self, service, project, stage: Stage | str,
                   *, batch_number: int | None = None) -> str:
        if self._stage(stage) != Stage.CONTENT:
            return super().get_prompt(service, project, stage, batch_number=batch_number)
        path = service.resolve_project(project)
        meta = self._meta(path)
        plan = self._validated_plan(path, meta)
        entries = self._batch_entries(plan, batch_number)
        ledger = self._ledger(path, meta, batch_number)
        block_ids = {slot["block"]["id"] for entry in entries for slot in entry["slots"]}
        promised, _ = self._promised(path, plan)
        promise_lines = [
            f"- Page {entry['page']}, slot {slot['slot']} ({self.profiles[slot['block']['id']].label}): "
            f"{promised[(entry['page'], slot['slot'])].how}"
            for entry in entries for slot in entry["slots"]
            if (entry["page"], slot["slot"]) in promised]
        guidance = self._difficulty_guidance(entries).replace(
            "so every slot on the page must practise that title's skill.",
            "so every slot practises that title's skill, each in the way its activity works.")
        examples = [{"page": entry["page"], "slots": [
            {"slot": slot["slot"], "block": slot["block"],
             "content": self.blocks.mock(slot["block"]["id"])} for slot in entry["slots"]]}
            for entry in entries]
        memory = "\n".join(part for part in (
            ledger.prompt(self.profiles, block_ids, entries[0]["page"]),
            ledger.picture_prompt(self.profiles[block_id] for block_id in block_ids)) if part)
        return (
            self._shared_prompt(meta)
            + "Fill every planned slot in order. Repeat each exact block reference; do not add, "
            "remove, resize, or reorder slots.\n"
            + guidance
            + self._capabilities(entries)
            + "Before you answer, check every item: it has exactly one right answer; every word "
            "is a real word unless the item asks for made-up words; a 'change one letter' task "
            "names a letter that appears once and makes a real word; nothing gives the answer "
            "away; and no page repeats another page.\n"
            + (f"{memory}\n" if memory else "")
            + ("Book promises: these slots must deliver exactly this:\n"
               + "\n".join(promise_lines) + "\n" if promise_lines else "")
            + f"Block contracts:\n{self.blocks.prompt_contracts}\n"
            f"Planned pages: {json.dumps(entries, ensure_ascii=False)}\n"
            "JSON shape with safe sample content: "
            f"{json.dumps({'schema_version': 2, 'pages': examples}, ensure_ascii=False)}"
        )

    # --- accepting a batch --------------------------------------------------------------------

    def accept_response(self, service, project, stage: Stage | str, payload,
                        *, batch_number: int | None = None):
        if self._stage(stage) != Stage.CONTENT:
            return super().accept_response(service, project, stage, payload,
                                           batch_number=batch_number)
        path = service.resolve_project(project)
        meta = self._meta(path)
        data = _parse_response(payload, Stage.CONTENT)
        plan = self._validated_plan(path, meta)
        expected = self._batch_entries(plan, batch_number)
        if not isinstance(data, dict):
            raise StudioError("invalid_response", "Paste one complete JSON object.",
                              stage=Stage.CONTENT)
        seed = str(meta.get("studio", {}).get("project_id", meta["title"]))
        # Studio writes the parts it builds itself (a code key) before any check.
        for entry in data.get("pages") or []:
            for slot in (entry.get("slots") or []) if isinstance(entry, dict) else []:
                profile = self.profiles.get(((slot or {}).get("block") or {}).get("id"))
                if (profile and (profile.arrangement or {}).get("type") == "code"
                        and isinstance(slot.get("content"), dict)):
                    slot["content"] = arrange(profile, slot["content"],
                                              f"{seed}:{entry.get('page')}:{slot.get('slot')}")[0]
        # The usual structure, schema, print and font checks come first.
        super()._validate_batch(data, expected, meta["trim"])

        ledger = self._ledger(path, meta, batch_number)
        problems = []
        for entry in data["pages"]:
            for slot in entry["slots"]:
                profile = self.profiles[slot["block"]["id"]]
                where = f"Page {entry['page']}, slot {slot['slot']} ({profile.label})"
                for problem in check_slot(profile, slot["content"]):
                    problems.append(f"{where}: {problem}")
                repeat = ledger.repeat_of(entry["page"], profile,
                                          content_words(profile, slot["content"]))
                if repeat:
                    problems.append(f"{where} repeats page {repeat[0]}, slot {repeat[1]}. "
                                    "Write different items.")
                ledger.add(entry["page"], slot["slot"], profile, slot["content"])
        if problems:
            raise StudioError(
                "invalid_response", "Some pages need changes before they can be saved.",
                details=tuple(problems[:25]), stage=Stage.CONTENT,
            )

        arranged_pages = []
        for entry in data["pages"]:
            slots = []
            for slot in entry["slots"]:
                profile = self.profiles[slot["block"]["id"]]
                content, key = arrange(profile, slot["content"],
                                       f"{seed}:{entry['page']}:{slot['slot']}")
                slots.append({**slot, "content": content, **({"key": key} if key else {})})
            arranged_pages.append({**entry, "slots": slots})
        return super().accept_response(
            service, project, stage, {**data, "pages": arranged_pages},
            batch_number=batch_number)

    # --- book promises ------------------------------------------------------------------------

    def promises_status(self, service, project) -> dict:
        path = service.resolve_project(project)
        meta = self._meta(path)
        promises = book_promises.load(path)
        phases = [phase["label"] for phase in self.manifest["progression"]["phases"]]
        status = {"supported": True, "text": "\n".join(item.text for item in promises),
                  "activities": [profile.label for profile in self.profiles.values()],
                  "phases": phases, "plan_ready": False, "report": []}
        try:
            plan = self._validated_plan(path, meta)
        except StudioError:
            status["report"] = [{**item.as_dict(), "reserved": None, "pages": []}
                                for item in promises]
            return status
        _, report = self._promised(path, plan)
        status.update(plan_ready=True, report=report)
        return status

    def save_promises(self, service, project, text: str) -> dict:
        path = service.resolve_project(project)
        blocks = {block_id: profile.label for block_id, profile in self.profiles.items()}
        phases = [phase["label"] for phase in self.manifest["progression"]["phases"]]
        book_promises.save(path, book_promises.parse(text, blocks, phases))
        return self.promises_status(service, project)


class Fill4FormatV2Runtime(_Fill4, Fill3FormatV2Runtime):
    """As Fill3FormatV2Runtime, with varied, checked, fairly shuffled content."""


class Fill4BookTitleFormatV2Runtime(_Fill4, Fill3BookTitleFormatV2Runtime):
    """As Fill4FormatV2Runtime, for books that upload their own title page."""
