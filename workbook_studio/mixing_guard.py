"""Never let Studio's answer mixing break a block's own rules.

"fill-4" Book Formats mix answers for print (``content_quality.arrange``).
Some blocks forbid that themselves: a picture-word block whose rules say
``pictures`` must equal ``words`` expects both lists in the same order, so a
mixed batch would always be refused and the book could never be written.

For such blocks Studio simply keeps the writer's order.  This only changes
batches that could never have been saved before, so no saved page or built
book changes, and the runtime modules books are pinned to stay untouched.
"""
from __future__ import annotations

from dataclasses import replace

from .models import StudioError

_MIXED_FIELDS = {"pairs": ("right",), "bank": ("bank",), "sort": ("items",),
                 "choice": ("choices", "index")}


def _equal_rule_fields(manifest: dict) -> set[str]:
    rules = manifest.get("rules") if isinstance(manifest, dict) else None
    assertions = rules.get("assertions") if isinstance(rules, dict) else None
    fields: set[str] = set()
    for assertion in assertions if isinstance(assertions, list) else []:
        if isinstance(assertion, dict) and assertion.get("type") == "equals":
            fields.update(str(assertion.get(side)) for side in ("left_field", "right_field"))
    return fields


def _mixing_breaks(runtime, block_id: str, profile) -> bool:
    from .content_quality import arrange

    rule = profile.arrangement or {}
    names = {rule.get(key) for key in _MIXED_FIELDS.get(rule.get("type"), ())}
    package = runtime.packages.get(block_id)
    try:
        if package is not None and names & _equal_rule_fields(package.manifest()):
            return True
    except (AttributeError, TypeError, ValueError):
        pass
    try:
        sample = runtime.blocks.mock(block_id)
        runtime.blocks.validate(block_id, sample)
    except (StudioError, AttributeError, KeyError, TypeError, ValueError):
        return False              # no usable sample: the static check above decides
    try:
        mixed, _ = arrange(profile, sample, "mixing-guard")
        runtime.blocks.validate(block_id, mixed)
    except StudioError:
        return True
    except (KeyError, TypeError, ValueError, IndexError):
        return False
    return False


def guard(runtime) -> None:
    """Turn mixing off, once per runtime, for blocks whose own rules it would break."""
    profiles = getattr(runtime, "profiles", None)
    if not isinstance(profiles, dict) or getattr(runtime, "_mixing_guarded", False):
        return
    kept_in_order = []
    for block_id, profile in list(profiles.items()):
        if profile.arrangement and _mixing_breaks(runtime, block_id, profile):
            if profile.arrangement.get("type") in ("pairs", "bank", "sort"):
                kept_in_order.append(block_id)
            profiles[block_id] = replace(profile, arrangement=None)
    runtime._kept_in_order = kept_in_order
    runtime._mixing_guarded = True
