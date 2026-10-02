"""Check each block's JSON rules once instead of on every load.

Loading the Library rebuilds every Book Format, and each rebuild checks every
block's content rules (``Draft202012Validator.check_schema``) again: about
40% of Studio's start-up time.  The check depends only on the rules' exact
text, so a set of rules that passed is remembered by that text.  Rules that
fail are checked every time, so their error is raised exactly as before.
"""
from __future__ import annotations

import json
import threading

_passed: set[str] = set()
_lock = threading.Lock()


def install() -> None:
    from jsonschema import Draft202012Validator

    original = Draft202012Validator.check_schema
    if getattr(original, "_studio_remembers", False):
        return

    def check_schema(cls, schema, *args, **kwargs):
        if args or kwargs:
            return original.__func__(cls, schema, *args, **kwargs)
        try:
            key = json.dumps(schema, sort_keys=True, separators=(",", ":"))
        except (TypeError, ValueError):
            return original.__func__(cls, schema)
        if key in _passed:
            return None
        original.__func__(cls, schema)
        with _lock:
            if len(_passed) > 5000:
                _passed.clear()
            _passed.add(key)
        return None

    check_schema._studio_remembers = True
    Draft202012Validator.check_schema = classmethod(check_schema)
