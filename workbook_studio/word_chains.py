"""Check "change one letter" chains in any activity.

A chain starts from a word ("map") and lists steps such as "Change m to c":
each step changes the word left by the step before (map, cap, cat ...).  A
step whose letter is not in that word ("Change t to g" on "map") cannot be
done by a child, so a batch with one is refused with a sentence the writer
can act on.  Studio has no dictionary, so it cannot prove each new word is
real; the prompt asks the writer to check that.

This works on any block, including ones made later with AI: it only looks
for "Change X to Y" steps and the word they start from.
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterator

STEP = re.compile(r"\bchange\s+(?:the\s+)?(?:letter\s+)?[\"'“‘]?([a-z])[\"'”’]?\s+"
                  r"(?:to|into|for)\s+(?:an?\s+)?[\"'“‘]?([a-z])[\"'”’]?(?![a-z])", re.I)
_WORD = re.compile(r"^[a-z]{2,10}$", re.I)
_START_KEYS = ("start", "word", "base", "first")

HINT = ("Letter-change steps (\"Change X to Y\"): the first step changes the starting word, and "
        "each next step changes the word made by the step before. X must appear exactly once in "
        "that word, and every new word must be a real word the child knows. Work the chain out "
        "word by word before answering, for example: map -> change m to c -> cap -> change p to "
        "t -> cat.")


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def steps(content: Any) -> list[tuple[str, str, str]]:
    """Every "Change X to Y" step in the content, in order: (text, X, Y)."""
    found = []
    for text in _strings(content):
        for match in STEP.finditer(text):
            found.append((match.group(0), match.group(1).lower(), match.group(2).lower()))
    return found


def _start(content: dict) -> str | None:
    words = [(key, value) for key, value in content.items()
             if isinstance(value, str) and _WORD.match(value.strip())
             and key.lower() not in ("instruction", "heading", "title", "answer")]
    for key, value in words:
        if any(part in key.lower() for part in _START_KEYS):
            return value.strip().lower()
    return words[0][1].strip().lower() if words else None


def problems(content: Any) -> list[str]:
    """Why a chain in this content cannot be done (empty when fine or when there is none)."""
    if not isinstance(content, dict):
        return []
    chain = steps(content)
    if not chain:
        return []
    word = _start(content)
    if word is None:
        return []
    seen, found = [word], []
    for number, (text, old, new) in enumerate(chain, 1):
        where = f"Step {number} \"{text.strip()}\""
        count = word.count(old)
        if old == new:
            found.append(f"{where} changes nothing.")
        elif count == 0:
            found.append(f"{where}: \"{word}\" has no {old}. Each step changes the word made "
                         f"by the step before, starting from \"{seen[0]}\"; the chain so far is "
                         f"{' -> '.join(seen)}.")
        elif count > 1:
            found.append(f"{where}: \"{word}\" has more than one {old}, so the child cannot "
                         "tell which one to change.")
        if found:
            break
        word = word.replace(old, new, 1)
        if word in seen:
            found.append(f"{where} makes \"{word}\" again; every step must make a new word.")
            break
        seen.append(word)
    return found


def batch_problems(runtime, data: Any) -> list[str]:
    """Chain problems in a pasted batch, each starting with where it is."""
    found = []
    pages = data.get("pages") if isinstance(data, dict) else None
    for entry in pages if isinstance(pages, list) else []:
        if not isinstance(entry, dict):
            continue
        items = entry.get("slots") if isinstance(entry.get("slots"), list) else [entry]
        for item in items:
            if not isinstance(item, dict):
                continue
            block = item.get("block")
            block_id = block.get("id") if isinstance(block, dict) else block
            package = getattr(runtime, "packages", {}).get(block_id)
            label = getattr(package, "label", None) or block_id
            where = f"Page {entry.get('page')}" + (
                f", slot {item.get('slot')}" if "slot" in item else "") + f" ({label})"
            found.extend(f"{where}: {problem}" for problem in problems(item.get("content")))
    return found


def uses_chains(runtime) -> bool:
    """Whether any activity of this format has letter-change steps in its own examples."""
    cached = getattr(runtime, "_uses_chains", None)
    if cached is not None:
        return cached
    result = False
    for package in getattr(runtime, "packages", {}).values():
        try:
            manifest = package.manifest()
        except (AttributeError, TypeError, ValueError):
            continue
        text = json.dumps([manifest.get("fixtures"), manifest.get("content_prompt"),
                           manifest.get("label")], ensure_ascii=False)
        if STEP.search(text) or re.search(r"change\s+one\s+letter", text, re.I):
            result = True
            break
    runtime._uses_chains = result
    return result
