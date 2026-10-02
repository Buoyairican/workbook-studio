"""Keep the details of unexpected errors where Claude can read them.

Studio shows the person a plain message; the technical part (what failed, and
where in the code) goes to ``studio-errors.log`` in the books folder.  The log
stays small: when it grows past ``LIMIT`` the older half is dropped.
"""
from __future__ import annotations

import threading
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

LOG_NAME = "studio-errors.log"
LIMIT = 512 * 1024
_lock = threading.Lock()


def record(folder: Path, exc: BaseException, where: str) -> str:
    """Write one error to the log; a short reference the person can quote."""
    reference = uuid.uuid4().hex[:8]
    try:
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        entry = f"=== {stamp} ref {reference} {where}\n{text}\n"
        path = Path(folder) / LOG_NAME
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                old = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                old = ""
            if len(old) + len(entry) > LIMIT:
                old = old[len(old) // 2:]
                old = old[old.find("=== "):] if "=== " in old else ""
            path.write_text(old + entry, encoding="utf-8")
    except Exception:   # the log must never be the thing that fails
        pass
    return reference
