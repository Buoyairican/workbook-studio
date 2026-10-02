"""Damaged build records never stop a book from opening.

Each PDF build keeps a ``manifest.json``.  The structured runtimes (pinned
files) skip a build whose record is broken, except when the record holds the
wrong kind of JSON (a list, or ``null``): then opening the book failed.  Such
a build is not a verified PDF, so the book opens without one ("make a new
PDF"), exactly as when no build matches.  Builds are tried newest first, so a
newer good PDF is still found before a damaged older record is reached.
"""
from __future__ import annotations

import functools


def install() -> None:
    from .format_v2_runtime import FormatV2Runtime
    from .structured_runtime import StructuredRuntime

    for runtime in (StructuredRuntime, FormatV2Runtime):
        original = runtime.__dict__["_verified_output"]
        if getattr(original, "_studio_safe", False):
            continue

        def make(original):
            @functools.wraps(original)
            def verified_output(self, project, meta, count):
                try:
                    return original(self, project, meta, count)
                except AttributeError:      # a build record that is not a JSON object
                    return None, True
            verified_output._studio_safe = True
            return verified_output

        setattr(runtime, "_verified_output", make(original))
