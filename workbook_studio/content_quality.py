"""Checks and arrangement that make a book's content varied and answerable.

Used by Book Formats with ``block_fit: "fill-4"`` (``format_v2_fit4``).  Every
rule works from a block's profile (``content_profiles``), so it applies to any
block, including blocks made in Block Lab.

- **Variety across batches.**  Each slot's content is reduced to its words.
  A slot that repeats an earlier slot of the same block is refused: anywhere
  in the book for rich content (5 words or more), within ``REPEAT_WINDOW``
  pages for short content, where a few repeats in a long book are natural.
  The writing prompt lists what earlier pages used, and which pictures are
  used least, so the writer can avoid repeats in the first place.
- **Answers the child can actually give.**  Pairs must be real pairs (a rhyme
  rhymes, and only with its own partner), a choice question may not print
  its answer, a blank needs a word, a story must read as sentences, and an
  instruction may only ask for what the block can do.
- **Canonical answers.**  The writer gives answers in order; Studio mixes
  them with a seed fixed for the page and keeps the true answer for the
  answer key.  A mixed column never leaves an item beside its own partner.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import string
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .content_profiles import BlockProfile

REPEAT_WINDOW = 24          # pages within which even short content may not repeat
RICH_WORDS = 5              # content with this many words may not repeat anywhere
NEAR_DUPLICATE = 0.8        # word-set overlap that counts as the same content

_WORD = re.compile(r"[a-z0-9]+")
_BLANK = re.compile(r"_{3,}")
_VOWELS = "aeiouy"


# --- words and signatures -------------------------------------------------------------

def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        yield str(value)


def content_words(profile: BlockProfile, content: Mapping[str, Any]) -> list[str]:
    """The words a child sees in one slot (instructions and headings left out)."""
    words: list[str] = []
    for name, value in content.items():
        if name in profile.skip_fields:
            continue
        for text in _strings(value):
            words.extend(_WORD.findall(text.lower().replace("_", " ")))
    return words


def _similar(first: Sequence[str], second: Sequence[str]) -> bool:
    if len(first) < 2 or len(second) < 2:
        return False
    if sorted(first) == sorted(second):
        return True
    a, b = set(first), set(second)
    if min(len(a), len(b)) < RICH_WORDS - 1:
        return False
    return len(a & b) / len(a | b) >= NEAR_DUPLICATE


class Ledger:
    """What a book's saved pages already contain, per block."""

    def __init__(self):
        self.entries: list[tuple[int, int, str, list[str]]] = []   # page, slot, block, words
        self.pictures: Counter[str] = Counter()
        self.words: Counter[str] = Counter()

    def add(self, page: int, slot: int, profile: BlockProfile, content: Mapping[str, Any]) -> None:
        words = content_words(profile, content)
        self.entries.append((page, slot, profile.id, words))
        for text in _strings({key: value for key, value in content.items()
                              if key not in profile.skip_fields}):
            if text in profile.pictures:
                self.pictures[text] += 1
        self.words.update(word for word in words if len(word) > 1 and not word.isdigit())

    def repeat_of(self, page: int, profile: BlockProfile, words: Sequence[str]
                  ) -> tuple[int, int] | None:
        for earlier_page, earlier_slot, block, earlier in self.entries:
            if block != profile.id:
                continue
            rich = min(len(set(words)), len(set(earlier))) >= RICH_WORDS
            if (rich or abs(page - earlier_page) <= REPEAT_WINDOW) and _similar(words, earlier):
                return earlier_page, earlier_slot
        return None

    def prompt(self, profiles: Mapping[str, BlockProfile], block_ids: Iterable[str],
               before_page: int, limit: int = 60) -> str:
        """Plain-text memory of earlier pages for the writing prompt."""
        wanted = set(block_ids)
        lines = []
        for page, slot, block, words in self.entries:
            if block in wanted and words and page < before_page:
                lines.append(f"p{page} {profiles[block].label}: {' '.join(words[:14])}")
        lines = lines[-limit:]
        parts = []
        if lines:
            parts.append("Already used on earlier pages (do not repeat these items, word sets, "
                         "chains or stories; vary them):\n" + "\n".join(lines))
        if self.words:
            common = ", ".join(f"{word} ({count})" for word, count in self.words.most_common(15))
            parts.append(f"Most used words so far (use them less): {common}")
        return "\n".join(parts)

    def picture_prompt(self, profiles: Iterable[BlockProfile]) -> str:
        pictures = sorted({picture for profile in profiles for picture in profile.pictures})
        if not pictures:
            return ""
        ranked = sorted(pictures, key=lambda picture: (self.pictures[picture], picture))
        unused = [picture for picture in ranked if not self.pictures[picture]]
        used = ", ".join(f"{picture} ({self.pictures[picture]})"
                         for picture in ranked if self.pictures[picture])
        text = "Pictures: spread them out; always prefer the least used ones that fit the page."
        if unused:
            text += f" Not used yet: {', '.join(unused)}."
        if used:
            text += f" Used so far: {used}."
        return text


# --- rhymes ---------------------------------------------------------------------------

def rime(word: str) -> str:
    """The part of a word that rhymes: its last vowel group and what follows."""
    word = "".join(_WORD.findall(word.lower()))
    if not word:
        return ""
    if len(word) > 3 and word.endswith("e") and word[-2] not in _VOWELS \
            and any(char in _VOWELS for char in word[:-2]):
        return rime(word[:-1]) + "e"          # a silent e: cake, mistake -> "ake"
    index = len(word) - 1
    while index > 0 and word[index] not in _VOWELS:
        index -= 1
    while index > 0 and word[index - 1] in _VOWELS:
        index -= 1
    if index == 0 and word[0] not in _VOWELS:
        return word
    return word[index:]


def rhymes(first: str, second: str) -> bool:
    a, b = "".join(_WORD.findall(first.lower())), "".join(_WORD.findall(second.lower()))
    return bool(a and b and a != b and rime(a) == rime(b))


# --- checks ---------------------------------------------------------------------------

_IMPERATIVE = r"(?:^|[.!?:;]\s*|\b(?:then|and|now|please)\s+)"
_ACTIONS = (
    ("draw", re.compile(_IMPERATIVE + r"draw\b(?!\s+(?:a\s+)?lines?\b)"),
     "drawing area"),
    ("match", re.compile(_IMPERATIVE + r"(?:match|connect|join|draw\s+(?:a\s+)?lines?)\b"),
     "columns to join with lines"),
    ("sort", re.compile(_IMPERATIVE + r"sort\b"), "groups to sort into"),
    ("trace", re.compile(_IMPERATIVE + r"trace\b"), "letters to trace"),
    ("pictures", re.compile(_IMPERATIVE + r"colou?r\b"), "picture or drawing to colour"),
)
_NOUNS = (
    ("grid", re.compile(r"\b(?:grid|word search)\b"), "a letter grid"),
    ("pictures", re.compile(r"\b(?:the|this|each|every|these)\s+pictures?\b"), "a picture"),
)


def _texts(content: Mapping[str, Any], fields: Iterable[str]) -> list[str]:
    return [text for name in fields for text in _strings(content.get(name))]


def check_slot(profile: BlockProfile, content: Mapping[str, Any]) -> list[str]:
    """Problems with one slot's content, as plain sentences (empty when fine)."""
    problems: list[str] = []
    can = profile.can | ({"pictures"} if "draw" in profile.can else set())
    for text in _texts(content, profile.ask_fields):
        lowered = text.lower()
        for need, pattern, missing in _ACTIONS:
            if need not in can and pattern.search(lowered):
                problems.append(f"\"{text}\" asks for something this activity cannot do: it has "
                                f"no {missing}. Here the child {profile.does}; write an "
                                "instruction or question for that.")
                break
        for need, pattern, missing in _NOUNS:
            if need not in can and pattern.search(lowered):
                problems.append(f"\"{text}\" mentions {missing}, but this activity prints none. "
                                f"Here the child {profile.does}.")
                break

    for name in profile.prose_fields:
        text = content.get(name)
        if not isinstance(text, str) or not text.strip():
            continue
        tokens = _WORD.findall(text.lower())
        singles = [token for token in tokens if len(token) == 1 and token not in {"a", "i"}]
        marks = len(re.findall(r"[.!?]", text))
        if tokens and len(singles) / len(tokens) > 0.2:
            problems.append(f"The {name} is not written as sentences (it looks like a list of "
                            "letters). Write a real short text for the child to read.")
        elif len(text) >= 120 and marks < 2:
            problems.append(f"The {name} needs real sentences, each ending with . ! or ?")
        if _BLANK.search(text) and "word_bank" not in profile.kinds:
            problems.append(f"The {name} has blanks but this activity has no word bank. Write "
                            "it without blanks.")

    rule = profile.arrangement or {}
    kind = rule.get("type")
    if kind == "pairs":
        left, right = content.get(rule["left"]) or [], content.get(rule["right"]) or []
        if len(left) != len(right):
            problems.append(f"{rule['left']} and {rule['right']} need the same number of items, "
                            "one partner for each.")
        elif rule.get("relation") == "rhyme":
            for word, partner in zip(left, right):
                if not rhymes(word, partner):
                    problems.append(f"\"{word}\" and \"{partner}\" do not rhyme. Put each word's "
                                    f"rhyme at the same position in {rule['right']}.")
            for word, partner in zip(left, right):
                others = [other for other in right if other != partner and rhymes(word, other)]
                if others:
                    problems.append(f"\"{word}\" rhymes with more than one word on the right "
                                    f"({', '.join([partner, *others])}), so the page has two "
                                    "right answers. Use words from different word families.")
        elif rule.get("relation") == "names":
            for picture, word in zip(left, right):
                plain = "".join(_WORD.findall(picture.lower()))
                if plain == picture.lower() and plain != "".join(_WORD.findall(word.lower())):
                    problems.append(f"The word beside picture \"{picture}\" must be its name, "
                                    f"at the same position in {rule['right']}.")
        for side in (rule["left"], rule["right"]):
            values = [str(item).lower() for item in content.get(side) or []]
            if len(set(values)) != len(values):
                problems.append(f"{side} repeats an item; every item must be different.")
    elif kind == "bank":
        bank, items = content.get(rule["bank"]) or [], content.get(rule["items"]) or []
        if len(bank) < len(items):
            problems.append(f"{rule['bank']} needs one word for each of the {len(items)} "
                            f"{rule['items']}, in the same order.")
        for number, item in enumerate(items, 1):
            if len(_BLANK.findall(str(item))) != 1:
                problems.append(f"{rule['items']} {number} needs exactly one ___ blank.")
        if len({str(word).lower() for word in bank}) != len(bank):
            problems.append(f"{rule['bank']} repeats a word, so two blanks could take it.")
    elif kind == "sort":
        words, groups = content.get(rule["items"]) or [], content.get(rule["groups"]) or []
        if groups and len(words) % len(groups):
            problems.append(f"List the {rule['items']} group by group with the same number for "
                            f"each group: {len(words)} words cannot be shared equally by "
                            f"{len(groups)} groups.")
        if len({str(word).lower() for word in words}) != len(words):
            problems.append(f"{rule['items']} repeats a word.")
    elif kind == "choice":
        choices, index = content.get(rule["choices"]) or [], content.get(rule["index"])
        if isinstance(index, int) and 0 <= index < len(choices):
            answer = str(choices[index]).lower()
            question = " ".join(_texts(content, profile.ask_fields)).lower()
            others = [str(item).lower() for position, item in enumerate(choices)
                      if position != index]
            def said(word: str) -> bool:
                return bool(word.strip()) and re.search(
                    rf"(?<![a-z0-9]){re.escape(word.strip())}(?![a-z0-9])", question) is not None
            if said(answer) and not any(said(other) for other in others):
                problems.append(f"The question already contains the answer \"{choices[index]}\". "
                                "Ask it without naming the answer.")
        if len({str(item).lower() for item in choices}) != len(choices):
            problems.append(f"{rule['choices']} repeats a choice.")
    return problems


# --- arrangement and answer keys ---------------------------------------------------------

def _rng(seed: str) -> random.Random:
    return random.Random(int.from_bytes(hashlib.sha256(seed.encode("utf-8")).digest()[:8], "big"))


def _deranged(count: int, rng: random.Random) -> list[int]:
    """A shuffled order in which no item keeps its own place (when count > 1)."""
    order = list(range(count))
    if count < 2:
        return order
    for _ in range(100):
        rng.shuffle(order)
        if all(position != item for position, item in enumerate(order)):
            return order
    return order[1:] + order[:1]


_SYMBOLS = "@#+=%&*$?!~^"


def arrange(profile: BlockProfile, content: Mapping[str, Any], seed: str
            ) -> tuple[dict[str, Any], str | None]:
    """Mix a slot's answers for print; return the mixed content and its answer key."""
    rule = profile.arrangement or {}
    kind = rule.get("type")
    arranged = json.loads(json.dumps(content))
    rng = _rng(seed)
    if kind == "pairs":
        left, right = arranged[rule["left"]], arranged[rule["right"]]
        order = _deranged(len(right), rng)
        arranged[rule["right"]] = [right[index] for index in order]
        return arranged, "; ".join(f"{a} - {b}" for a, b in zip(left, right))
    if kind == "bank":
        bank, items = arranged[rule["bank"]], arranged[rule["items"]]
        answers = bank[:len(items)]
        order = _deranged(len(bank), rng)
        arranged[rule["bank"]] = [bank[index] for index in order]
        return arranged, "; ".join(f"{number}. {word}" for number, word in enumerate(answers, 1))
    if kind == "sort":
        words, groups = arranged[rule["items"]], arranged[rule["groups"]]
        size = len(words) // len(groups) if groups else 0
        group_of = [index // size if size else 0 for index in range(len(words))]
        order = _deranged(len(words), rng)
        for _ in range(200):
            # Never two words of one group side by side, when that is possible.
            if all(group_of[a] != group_of[b] for a, b in zip(order, order[1:])):
                break
            order = _deranged(len(words), rng)
        arranged[rule["items"]] = [words[index] for index in order]
        return arranged, "; ".join(
            f"{group}: {', '.join(words[number * size:(number + 1) * size])}"
            for number, group in enumerate(groups))
    if kind == "choice":
        choices, index = arranged[rule["choices"]], arranged[rule["index"]]
        answer = choices[index]
        others = [choice for position, choice in enumerate(choices) if position != index]
        rng.shuffle(others)
        position = rng.randrange(len(choices))
        arranged[rule["choices"]] = others[:position] + [answer] + others[position:]
        arranged[rule["index"]] = position
        return arranged, None           # the block's own answer rule reads the new index
    if kind == "code":
        answer = str(arranged.get("answer", ""))
        letters = list(dict.fromkeys(char for char in answer if char.isalnum()))
        if not letters or len(letters) > 10:
            return arranged, None
        upper = answer.upper() == answer
        pool = [char for char in (string.ascii_uppercase if upper else string.ascii_lowercase)
                if char not in letters]
        rng.shuffle(pool)
        values = letters + pool[:max(0, min(10, max(len(letters) + 3, 6)) - len(letters))]
        symbols = list(_SYMBOLS)
        rng.shuffle(symbols)
        key = [{"symbol": symbol, "value": value} for symbol, value in zip(symbols, values)]
        rng.shuffle(key)
        arranged["key"] = key
        return arranged, None
    return arranged, None
