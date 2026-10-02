"""Let only one PDF print-margin check run at a time.

The margin check (``kidsbook.export._margin_scan``) draws each page with
pdfium, which is not safe to use from two threads at once: a book build and
a Library print test running together could crash the whole Studio program
("Segmentation fault", "corrupted double-linked list").  Every caller reaches
the check through the module, so wrapping it once, before anything copies it,
covers book builds, Book Format proofs and block proofs alike.
"""
from __future__ import annotations

import functools
import threading

PDFIUM_LOCK = threading.RLock()


def install() -> None:
    from kidsbook import export

    if getattr(export._margin_scan, "_studio_one_at_a_time", False):
        return
    original = export._margin_scan

    @functools.wraps(original)
    def margin_scan(*args, **kwargs):
        with PDFIUM_LOCK:
            return original(*args, **kwargs)

    margin_scan._studio_one_at_a_time = True
    export._margin_scan = margin_scan
