"""Recoverable edits to accepted legacy content after a layout overflow.

Only a failed fit can nominate a batch for revision. The diagnostic pins every
input hash, so an unrelated manual edit cannot quietly expand that authority.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from kidsbook import content as content_stage
from kidsbook.schema import lint_page, validate

from .models import Stage, StudioError
from .stages import ManagedStages, _parse_response
from .storage import atomic_write_json


REPORT_NAME = ".studio/overflow-repair.json"


@contextmanager
def project_lock(stages: ManagedStages):
    """Serialize builds and revisions, releasing automatically after a crash."""
    path = stages._artifact(".studio/build-repair.lock", Stage.BUILD)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = path.open("a+b")
    except OSError as exc:
        raise StudioError(
            "project_lock_failed", "This book could not be opened safely for building or repair.",
            details=(str(exc),), stage=Stage.BUILD,
        ) from None
    with stream:
        try:
            stream.seek(0, os.SEEK_END)
            if stream.tell() == 0:
                stream.write(b"\0")
                stream.flush()
        except OSError as exc:
            raise StudioError(
                "project_lock_failed", "This book could not be opened safely for building or repair.",
                details=(str(exc),), stage=Stage.BUILD,
            ) from None
        deadline = time.monotonic() + 30
        while True:
            try:
                stream.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise StudioError(
                        "project_busy", "This book is already building or saving a repair. Try again shortly.",
                        stage=Stage.BUILD,
                    ) from None
                time.sleep(0.2)
        try:
            yield
        finally:
            try:
                stream.seek(0)
                if os.name == "nt":
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            except OSError:
                # Closing the handle still releases an OS-level lock. An
                # unlock error cannot turn a published PDF into a failed one.
                pass


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _backup_exact(path, backup, original: bytes) -> None:
    """Keep byte-identical old content, even if hard links are unavailable."""
    try:
        os.link(path, backup)
        return
    except OSError:
        pass
    descriptor, temporary_name = tempfile.mkstemp(
        dir=backup.parent, prefix=".backup-", suffix=".tmp",
    )
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(original)
            stream.flush()
            os.fsync(stream.fileno())
        if backup.exists():
            raise FileExistsError(backup)
        os.replace(temporary_name, backup)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


def _inputs(stages: ManagedStages, batch_count: int) -> dict[str, str | None]:
    # Import here to keep the build/repair dependency one-way at module load.
    from .build import input_hashes

    return input_hashes(stages, batch_count)


def _report_path(stages: ManagedStages):
    return stages._artifact(REPORT_NAME, Stage.BUILD)


def _batches(stages: ManagedStages):
    plan = stages._plan()
    return stages.workspace.batches(plan)


def load_report(stages: ManagedStages) -> dict | None:
    """Return only a current, internally consistent failed-fit diagnostic."""
    path = _report_path(stages)
    if not path.is_file():
        return None
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
        batches = _batches(stages)
        if not isinstance(report, dict) or report.get("schema_version") != 1:
            return None
        if not isinstance(report.get("inputs"), dict):
            return None
        current_inputs = _inputs(stages, len(batches))
        pending = report.pop("pending_revision", None)
        if pending is not None:
            if (not isinstance(pending, dict)
                    or type(pending.get("batch_number")) is not int
                    or not isinstance(pending.get("path"), str)
                    or not isinstance(pending.get("previous_sha256"), str)
                    or not isinstance(pending.get("current_sha256"), str)
                    or not isinstance(pending.get("backup"), str)):
                return None
            relative = pending["path"]
            if (relative != f"content/batch-{pending['batch_number']:02d}.json"
                    or report["inputs"].get(relative) != pending["previous_sha256"]
                    or not pending["backup"].startswith(
                        f".studio/revisions/batch-{pending['batch_number']:02d}-"
                    )
                    or not stages._artifact(pending["backup"], Stage.CONTENT).is_file()):
                return None
            if current_inputs.get(relative) == pending["current_sha256"]:
                report["inputs"][relative] = pending["current_sha256"]
                for row in report["batches"]:
                    if row["number"] == pending["batch_number"]:
                        row["revised"] = True
            elif current_inputs.get(relative) != pending["previous_sha256"]:
                return None
        if report.get("inputs") != current_inputs:
            return None
        pages = report.get("pages")
        front_pages = report.get("front_pages")
        rows = report.get("batches")
        if (not isinstance(pages, list) or not isinstance(front_pages, list)
                or not isinstance(rows, list)
                or any(type(page) is not int or page <= 0 for page in pages)
                or any(type(page) is not int or page >= 0 for page in front_pages)):
            return None
        if pages != sorted(set(pages)) or front_pages != sorted(set(front_pages)):
            return None
        mapped: dict[int, list[int]] = {}
        for number, batch in enumerate(batches, 1):
            hits = [page["page"] for page in batch if page["page"] in pages]
            if hits:
                mapped[number] = hits
        if len(rows) != len(mapped):
            return None
        seen: set[int] = set()
        for row in rows:
            if not isinstance(row, dict):
                return None
            number = row.get("number")
            if (type(number) is not int or number not in mapped or number in seen
                    or row.get("path") != f"content/batch-{number:02d}.json"
                    or row.get("pages") != mapped[number]
                    or type(row.get("revised")) is not bool):
                return None
            seen.add(number)
        return report
    except (OSError, ValueError, KeyError, TypeError, AttributeError, StudioError):
        return None


def record_overflow(stages: ManagedStages, unfitted: list[int],
                    source_hashes: dict[str, str | None]) -> dict:
    """Persist the exact failed-fit pages before the build raises."""
    batches = _batches(stages)
    if _inputs(stages, len(batches)) != source_hashes:
        raise StudioError(
            "inputs_changed", "Book content changed during the build; no PDF was published.",
            stage=Stage.BUILD,
        )
    previous = load_report(stages)
    revised = {
        row["number"] for row in previous["batches"] if row["revised"]
    } if previous else set()
    pages = sorted({number for number in unfitted if number > 0})
    front_pages = sorted({number for number in unfitted if number < 0})
    rows = []
    for number, batch in enumerate(batches, 1):
        hits = [entry["page"] for entry in batch if entry["page"] in pages]
        if hits:
            rows.append({
                "number": number,
                "path": f"content/batch-{number:02d}.json",
                "pages": hits,
                "revised": number in revised,
            })
    report = {
        "schema_version": 1,
        "pages": pages,
        "front_pages": front_pages,
        "batches": rows,
        "inputs": source_hashes,
    }
    try:
        atomic_write_json(_report_path(stages), report)
    except OSError as exc:
        raise StudioError(
            "repair_report_failed", "The overflowing pages were found, but the repair list could not be saved.",
            details=(str(exc),), stage=Stage.BUILD,
        ) from None
    return report


def error_details(report: dict) -> tuple[str, ...]:
    details = []
    mapped_pages = set()
    for row in report["batches"]:
        mapped_pages.update(row["pages"])
        pages = ", ".join(str(page) for page in row["pages"])
        details.append(
            f"Page{'s' if len(row['pages']) != 1 else ''} {pages}: "
            f"batch {row['number']} ({row['path']})."
        )
    unknown_pages = sorted(set(report["pages"]) - mapped_pages)
    if unknown_pages:
        details.append(
            "Content page(s) " + ", ".join(map(str, unknown_pages))
            + " could not be mapped to a saved batch."
        )
    if report["front_pages"]:
        details.append(
            "Front-matter page(s) " + ", ".join(
                str(abs(page)) for page in report["front_pages"]
            ) + " overflow; these are not editable content batches."
        )
    if not details:
        details.append("The overflowing page could not be mapped to a saved content batch.")
    return tuple(details)


def _repair_row(stages: ManagedStages, number: int) -> tuple[dict, dict]:
    report = load_report(stages)
    if report is None:
        raise StudioError(
            "no_overflow_repair", "There is no current overflow repair for this book.",
            stage=Stage.BUILD,
        )
    if type(number) is not int:
        row = None
    else:
        row = next((item for item in report["batches"]
                    if item["number"] == number), None)
    if row is None:
        raise StudioError(
            "batch_not_overflowing", "Choose a batch listed in the overflow repair.",
            stage=Stage.CONTENT,
        )
    return report, row


def repair_batch(stages: ManagedStages, number: int) -> dict:
    _, row = _repair_row(stages, number)
    path = stages._artifact(row["path"], Stage.CONTENT)
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise StudioError(
            "repair_read_failed", "This saved batch could not be opened for repair.",
            details=(str(exc),), stage=Stage.CONTENT,
        ) from None
    return {
        "batch_number": number,
        "path": row["path"],
        "text": text,
        "sha256": _digest(raw),
        "pages": list(row["pages"]),
    }


def revise_batch(stages: ManagedStages, number: int, text: str,
                 expected_sha256: str) -> dict:
    report, row = _repair_row(stages, number)
    if not isinstance(text, str) or not isinstance(expected_sha256, str):
        raise StudioError(
            "invalid_repair", "Paste the complete JSON batch before saving.",
            stage=Stage.CONTENT,
        )
    path = stages._artifact(row["path"], Stage.CONTENT)
    try:
        original = path.read_bytes()
    except OSError as exc:
        raise StudioError(
            "repair_read_failed", "This saved batch could not be opened for repair.",
            details=(str(exc),), stage=Stage.CONTENT,
        ) from None
    if _digest(original) != expected_sha256:
        raise StudioError(
            "stale_repair", "This batch changed since it was opened. Refresh it before saving.",
            stage=Stage.CONTENT,
        )
    data = _parse_response(text, Stage.CONTENT)
    try:
        validate("batch", data, trim=stages.workspace.trim)
        expected = _batches(stages)[number - 1]
        content_stage._align(data["pages"], expected)
        problems = [warning for page in data["pages"] for warning in lint_page(page)]
        if problems:
            raise ValueError("; ".join(problems[:8]))
    except (ValueError, KeyError, TypeError) as exc:
        raise StudioError(
            "invalid_response", "This batch needs correction before it can be saved.",
            details=(str(exc),), stage=Stage.CONTENT,
        ) from None
    if data == json.loads(original.decode("utf-8")):
        return report

    encoded = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    current_sha256 = _digest(encoded)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup_name = f".studio/revisions/batch-{number:02d}-{stamp}-{uuid.uuid4().hex[:8]}.json"
    backup = stages._artifact(backup_name, Stage.CONTENT)
    try:
        backup.parent.mkdir(parents=True, exist_ok=True)
        # A hard link captures the exact original bytes. Replacing the active
        # path below leaves the backup inode untouched, even on Windows.
        if _digest(path.read_bytes()) != expected_sha256:
            raise StudioError(
                "stale_repair", "This batch changed since it was opened. Refresh it before saving.",
                stage=Stage.CONTENT,
            )
        _backup_exact(path, backup, original)
        if _digest(backup.read_bytes()) != expected_sha256:
            raise StudioError(
                "stale_repair", "This batch changed while the previous version was being saved.",
                stage=Stage.CONTENT,
            )
        if _digest(path.read_bytes()) != expected_sha256:
            raise StudioError(
                "stale_repair", "This batch changed while the previous version was being saved.",
                stage=Stage.CONTENT,
            )
        # Durable intent first: after a crash, load_report can reconcile
        # either the old file or the new file with this pending state.
        report["pending_revision"] = {
            "batch_number": number,
            "path": row["path"],
            "previous_sha256": expected_sha256,
            "current_sha256": current_sha256,
            "backup": backup_name,
        }
        atomic_write_json(_report_path(stages), report)
        atomic_write_json(path, data)
    except StudioError:
        raise
    except OSError as exc:
        raise StudioError(
            "repair_save_failed", "The revised batch could not be saved. The previous version is retained.",
            details=(str(exc),), stage=Stage.CONTENT,
        ) from None

    report.pop("pending_revision", None)
    report["inputs"][row["path"]] = current_sha256
    row["revised"] = True
    try:
        atomic_write_json(_report_path(stages), report)
        stages.service._event(
            stages.path, "overflow_batch_revised", batch_number=number,
            previous_sha256=expected_sha256, current_sha256=report["inputs"][row["path"]],
            backup=backup_name,
        )
    except (OSError, ValueError) as exc:
        raise StudioError(
            "saved_followup_failed", "The revised batch is saved, but its repair status could not be updated.",
            details=(str(exc),), stage=Stage.CONTENT,
        ) from None
    return report


def clear_report(stages: ManagedStages) -> None:
    """A successful new build resolves the current failed-fit diagnostic."""
    path = _report_path(stages)
    if path.exists():
        path.unlink()
