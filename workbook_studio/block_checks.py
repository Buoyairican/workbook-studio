"""Block rules and calculated fields written as small formulas, run by Studio itself.

A block package may carry, in ``rules.assertions``, rules Studio checks:

    {"type": "check", "rule": "sum(numbers) == total",
     "message": "The numbers must add up to the total."}

    {"type": "check", "each": "words", "rule": "length(item) == 3",
     "message": "Every word must have exactly 3 letters."}

and fields Studio works out itself, so the writer can never get them wrong:

    {"type": "calculate", "field": "total", "formula": "sum(numbers)"}

    {"type": "calculate", "each": "problems", "field": "answer",
     "formula": "item.a + item.b"}

Calculations run in order and replace whatever the writer put in the field;
checks run after them.  Both are tested on the block's fixtures before the
block can be saved, and run on every batch pasted into a book, so a page
that breaks a rule, or a wrong total, never reaches the PDF.

The formulas are data, never code: this module has its own small parser and
evaluator, knows only the functions listed in ``FUNCTIONS``, and stops any
formula that grows too large or does too much work.

Books are pinned to the source of their blocks' callbacks, so nothing here
becomes a callback: Studio's fixed block code calls into this module through
the names ``install`` replaces, and changing this file never locks a book.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from typing import Any

from . import word_facts

MAX_RULE_CHARS = 500
MAX_MESSAGE_CHARS = 240
MAX_DEPTH = 40
MAX_STEPS = 200_000
MAX_TOTAL_STEPS = 1_000_000
MAX_ITEMS = 10_000
MAX_TEXT = 20_000
MAX_NUMBER = 10 ** 15
SHOWN_ITEMS = 3


class RuleError(ValueError):
    """A rule that cannot be read or cannot be worked out, in plain words."""


# =============================================================================================
# Reading a formula
# =============================================================================================

_TOKEN = re.compile(r"""
    (?P<space>\s+)
  | (?P<number>\d+(?:\.\d+)?)
  | (?P<text>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|“[^”]*”|‘[^’]*’)
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op>==|!=|<>|<=|>=|&&|\|\||[-+*/%<>=!().,\[\]])
""", re.VERBOSE)

_KEYWORDS = {"and", "or", "not", "in", "true", "false", "null"}
_SAME = {"=": "==", "<>": "!=", "&&": "and", "||": "or", "!": "not"}
_COMPARE = {"==", "!=", "<", "<=", ">", ">=", "in", "not in"}


def _tokens(text: str) -> list[tuple[str, Any, int]]:
    found, at = [], 0
    while at < len(text):
        match = _TOKEN.match(text, at)
        if not match:
            raise RuleError(f"Studio does not understand '{text[at]}' at character {at + 1}.")
        kind, value = match.lastgroup, match.group()
        if kind == "number":
            found.append(("value", float(value) if "." in value else int(value), at))
        elif kind == "text":
            body = value[1:-1]
            if value[0] in "\"'":
                body = re.sub(r"\\(.)", r"\1", body)
            found.append(("value", body, at))
        elif kind == "name" and value.lower() in _KEYWORDS:
            word = value.lower()
            if word in {"true", "false", "null"}:
                found.append(("value", {"true": True, "false": False, "null": None}[word], at))
            else:
                found.append(("op", word, at))
        elif kind == "name":
            found.append(("name", value, at))
        elif kind == "op":
            found.append(("op", _SAME.get(value, value), at))
        at = match.end()
    found.append(("end", None, len(text)))
    return found


class _Parser:
    def __init__(self, text: str) -> None:
        self.tokens = _tokens(text)
        self.at = 0
        self.depth = 0

    def peek(self, value: str | None = None) -> bool:
        kind, item, _ = self.tokens[self.at]
        return kind == "op" and (value is None or item == value)

    def take(self) -> tuple[str, Any, int]:
        token = self.tokens[self.at]
        self.at += 1
        return token

    def expect(self, value: str) -> None:
        kind, item, at = self.take()
        if kind != "op" or item != value:
            raise RuleError(f"Studio expected '{value}' at character {at + 1}.")

    def parse(self) -> tuple:
        node = self.expression()
        kind, _, at = self.tokens[self.at]
        if kind != "end":
            raise RuleError(f"Studio did not expect more after character {at}. "
                            "Is an 'and', 'or' or a bracket missing?")
        return node

    def expression(self) -> tuple:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise RuleError("The rule is nested too deeply. Split it into simpler rules.")
        node = self.either()
        self.depth -= 1
        return node

    def either(self) -> tuple:
        node = self.both()
        while self.peek("or"):
            self.take()
            node = ("or", node, self.both())
        return node

    def both(self) -> tuple:
        node = self.negation()
        while self.peek("and"):
            self.take()
            node = ("and", node, self.negation())
        return node

    def negation(self) -> tuple:
        if self.peek("not"):
            self.take()
            return ("not", self.nested(self.negation))
        return self.comparison()

    def nested(self, step) -> tuple:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise RuleError("The rule is nested too deeply. Split it into simpler rules.")
        node = step()
        self.depth -= 1
        return node

    def comparison(self) -> tuple:
        first = self.sums()
        ops, nodes = [], [first]
        while True:
            if self.peek("not") and self.tokens[self.at + 1][:2] == ("op", "in"):
                self.take(), self.take()
                ops.append("not in")
            elif self.peek() and self.tokens[self.at][1] in _COMPARE:
                ops.append(self.take()[1])
            else:
                break
            nodes.append(self.sums())
        return ("compare", ops, nodes) if ops else first

    def sums(self) -> tuple:
        node = self.products()
        while self.peek("+") or self.peek("-"):
            node = ("math", self.take()[1], node, self.products())
        return node

    def products(self) -> tuple:
        node = self.unary()
        while self.peek("*") or self.peek("/") or self.peek("%"):
            node = ("math", self.take()[1], node, self.unary())
        return node

    def unary(self) -> tuple:
        if self.peek("-"):
            self.take()
            return ("negative", self.nested(self.unary))
        return self.postfix(self.primary())

    def postfix(self, node: tuple) -> tuple:
        while True:
            if self.peek("."):
                self.take()
                kind, name, at = self.take()
                if kind != "name":
                    raise RuleError(f"A field name must follow the '.' at character {at}.")
                node = ("field", node, name)
            elif self.peek("["):
                self.take()
                node = ("at", node, self.expression())
                self.expect("]")
            else:
                return node

    def primary(self) -> tuple:
        kind, value, at = self.take()
        if kind == "value":
            return ("value", value)
        if kind == "name":
            if self.peek("("):
                self.take()
                args = self.items(")")
                return ("call", value.lower(), args, at)
            return ("name", value)
        if kind == "op" and value == "(":
            node = self.expression()
            self.expect(")")
            return node
        if kind == "op" and value == "[":
            return ("list", self.items("]"))
        if kind == "end":
            raise RuleError("The rule stops too early. Is something missing at the end?")
        raise RuleError(f"Studio did not expect '{value}' at character {at + 1}.")

    def items(self, close: str) -> list[tuple]:
        found = []
        if self.peek(close):
            self.take()
            return found
        while True:
            found.append(self.expression())
            if self.peek(","):
                self.take()
                continue
            self.expect(close)
            return found


def parse(text: Any) -> tuple:
    """The formula as a tree, or ``RuleError`` saying what is wrong with it."""
    if not isinstance(text, str):
        raise RuleError("A formula must be written as text in quotes.")
    if not text.strip():
        raise RuleError("The rule is empty.")
    if len(text) > MAX_RULE_CHARS:
        raise RuleError(f"A rule can be at most {MAX_RULE_CHARS} characters. Split it into simpler rules.")
    return _parsed(text)


def _deepest(tree: tuple) -> int:
    """How many nodes deep ``tree`` goes, counted without recursion."""
    deepest, stack = 0, [(tree, 1)]
    while stack:
        node, depth = stack.pop()
        deepest = max(deepest, depth)
        for part in node[1:]:
            children = part if isinstance(part, list) else [part]
            stack.extend((child, depth + 1) for child in children if isinstance(child, tuple))
    return deepest


@lru_cache(maxsize=512)
def _parsed(text: str) -> tuple:
    tree = _Parser(text).parse()
    # Long chains such as "- - - - x" or "a + a + a ..." are nested too, and
    # working them out goes one level deeper in Python for every link.
    if _deepest(tree) > 2 * MAX_DEPTH:
        raise RuleError("The rule is nested too deeply. Split it into simpler rules.")
    return tree


# =============================================================================================
# Working a formula out
# =============================================================================================

def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _kind(value: Any) -> str:
    if value is None:
        return "nothing"
    if isinstance(value, bool):
        return "true/false"
    if _is_number(value):
        return "a number"
    if isinstance(value, str):
        return "text"
    if isinstance(value, list):
        return "a list"
    return "a group of fields"


def _equal(a: Any, b: Any) -> bool:
    if _is_number(a) and _is_number(b):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_equal(a[key], b[key]) for key in a)
    return type(a) is type(b) and a == b


def _key(value: Any) -> Any:
    """A hashable stand-in, equal for values ``_equal`` calls equal."""
    if _is_number(value):
        return ("n", round(float(value), 9))
    if isinstance(value, list):
        return ("l", tuple(_key(item) for item in value))
    if isinstance(value, dict):
        return ("d", tuple(sorted((name, _key(item)) for name, item in value.items())))
    return (type(value).__name__, value)


def _number(value: Any) -> int | float:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if _is_number(value) and abs(value) > MAX_NUMBER:
        raise RuleError("A number in the rule grew too large.")
    return value


def _text_of(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if _is_number(value):
        value = _number(value)
        return str(value) if isinstance(value, int) else f"{value:.10g}"
    raise RuleError(f"text() needs text or a number, not {_kind(value)}.")


def _want(value: Any, kind: str, name: str) -> Any:
    ok = {"list": isinstance(value, list), "text": isinstance(value, str),
          "number": _is_number(value), "true/false": isinstance(value, bool)}[kind]
    if not ok:
        raise RuleError(f"{name} needs {'a ' if kind in {'list', 'number'} else ''}{kind}, "
                        f"not {_kind(value)}.")
    return value


def _whole(value: Any, name: str) -> int:
    if not _is_number(value) or not float(value).is_integer():
        raise RuleError(f"{name} needs a whole number, not {_kind(value)}.")
    return int(value)


def _sized(value: Any) -> Any:
    if isinstance(value, list) and len(value) > MAX_ITEMS:
        raise RuleError("A list in the rule grew too long.")
    if isinstance(value, str) and len(value) > MAX_TEXT:
        raise RuleError("A piece of text in the rule grew too long.")
    return value


_VOWELS = set("aeiouAEIOU")


def _cv(text: str) -> str:
    letters = [c for c in text if c.isalpha()]
    return "".join("V" if c in _VOWELS or (c in "yY" and at > 0) else "C"
                   for at, c in enumerate(letters))


def _round(value: Any, digits: Any = 0) -> int | float:
    value, places = _want(value, "number", "round()"), _whole(digits, "round()")
    if not 0 <= places <= 6:
        raise RuleError("round() keeps 0 to 6 decimal places.")
    result = Decimal(str(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    return int(result) if places == 0 else float(result)


def _bounds(values: list, name: str) -> list:
    if not values:
        raise RuleError(f"{name} needs at least one value.")
    if all(_is_number(item) for item in values) or all(isinstance(item, str) for item in values):
        return values
    raise RuleError(f"{name} needs all numbers or all text.")


def _range(start: Any, end: Any) -> list[int]:
    first, last = _whole(start, "range()"), _whole(end, "range()")
    if last - first + 1 > MAX_ITEMS:
        raise RuleError("range() would make too long a list.")
    return list(range(first, last + 1))


def _slice(value: Any, start: Any, end: Any = None) -> Any:
    if not isinstance(value, (list, str)):
        raise RuleError(f"slice() needs a list or text, not {_kind(value)}.")
    first = _whole(start, "slice()")
    return value[first:] if end is None else value[first:_whole(end, "slice()")]


def _find(where: Any, what: Any) -> int:
    if isinstance(where, str):
        return where.find(_want(what, "text", "index_of()"))
    for at, item in enumerate(_want(where, "list", "index_of()")):
        if _equal(item, what):
            return at
    return -1


def _contains(where: Any, what: Any) -> bool:
    if isinstance(where, str):
        return _want(what, "text", "contains()") in where
    if isinstance(where, dict):
        return isinstance(what, str) and what in where
    return any(_equal(item, what) for item in _want(where, "list", "contains()"))


def _distinct(values: list) -> list:
    seen, kept = set(), []
    for item in values:
        if _key(item) not in seen:
            seen.add(_key(item))
            kept.append(item)
    return kept


def _flatten(values: list) -> list:
    flat = []
    for item in values:
        flat.extend(item if isinstance(item, list) else [item])
    return flat


def _sort(values: list) -> list:
    return sorted(_bounds(values, "sort()")) if values else []


def _join(values: Any, separator: Any = "") -> str:
    return _want(separator, "text", "join()").join(
        _text_of(item) for item in _want(values, "list", "join()"))


def _split(text: Any, separator: Any = None) -> list[str]:
    _want(text, "text", "split()")
    if separator is None:
        return text.split()
    if not _want(separator, "text", "split()"):
        raise RuleError("split() needs something to split on.")
    return text.split(separator)


def _replace(text: Any, old: Any, new: Any) -> str:
    _want(text, "text", "replace()"), _want(new, "text", "replace()")
    if not _want(old, "text", "replace()"):
        raise RuleError("replace() needs some text to replace.")
    if len(text) + text.count(old) * len(new) > MAX_TEXT:
        raise RuleError("A piece of text in the rule grew too long.")
    return text.replace(old, new)


def _to_number(value: Any) -> int | float:
    if _is_number(value):
        return value
    text = _want(value, "text", "number()").strip()
    if re.fullmatch(r"-?\d{1,15}", text):
        return int(text)
    if re.fullmatch(r"-?\d{1,15}\.\d{1,9}", text):
        return float(text)
    raise RuleError(f"number() cannot read '{text[:30]}' as a number.")


def _length(value: Any) -> int:
    if isinstance(value, (list, str, dict)):
        return len(value)
    raise RuleError(f"length() needs a list or text, not {_kind(value)}.")


def _stored(value: Any) -> Any:
    """A fresh JSON copy of ``value``, numbers tidied as a page should print them."""
    if _is_number(value):
        return _number(round(value, 9) if isinstance(value, float) else value)
    if isinstance(value, list):
        return [_stored(item) for item in value]
    if isinstance(value, dict):
        return {name: _stored(item) for name, item in value.items()}
    return value


def _canonical(value: Any) -> str:
    return json.dumps(_stored(value), sort_keys=True, ensure_ascii=False, separators=(",", ":"))


# Studio's "random" choices are worked out from the content, never from a clock,
# so the same page always gets the same order and the answer key never drifts.
def _draw(key: Any, salt: Any, below: int) -> int:
    digest = hashlib.sha256(_canonical([key, salt]).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % below


def _mixed(values: list, key: Any) -> list:
    order = list(values)
    for at in range(len(order) - 1, 0, -1):
        other = _draw(key, at, at + 1)
        order[at], order[other] = order[other], order[at]
    return order


def _shuffle(value: Any, key: Any = None) -> Any:
    if isinstance(value, str):
        return "".join(_mixed(list(value), value if key is None else key))
    return _mixed(_want(value, "list", "shuffle()"), value if key is None else key)


def _scramble(text: Any, key: Any = None) -> str:
    letters = list(_want(text, "text", "scramble()"))
    for attempt in range(20):
        mixed = _mixed(letters, [text if key is None else key, attempt])
        if mixed != letters or len(set(letters)) < 2:
            return "".join(mixed)
    return "".join(letters[1:] + letters[:1])


def _pick(values: Any, key: Any = None) -> Any:
    if not _want(values, "list", "pick()"):
        raise RuleError("pick() needs a list with something in it.")
    return values[_draw(values if key is None else key, "pick", len(values))]


def _hide(text: Any, position: Any, mark: Any = "_") -> str:
    _want(text, "text", "hide()")
    if not isinstance(mark, str) or len(mark) > 10:
        raise RuleError("hide() needs a short text to show instead, such as '_'.")
    at = _whole(position, "hide()")
    if not -len(text) <= at < len(text):
        raise RuleError(f"Position {at} is outside '{text[:30]}'.")
    at %= len(text)
    return text[:at] + mark + text[at + 1:]


def _fixed(value: Any, decimals: Any) -> str:
    places = _whole(decimals, "fixed()")
    if not 0 <= places <= 6:
        raise RuleError("fixed() keeps 0 to 6 decimal places.")
    number = Decimal(str(_want(value, "number", "fixed()")))
    return f"{number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP):f}"


def _repeat(text: Any, count: Any) -> str:
    times = _whole(count, "repeat()")
    if times < 0 or times * len(_want(text, "text", "repeat()")) > MAX_TEXT:
        raise RuleError("repeat() would make too long a text.")
    return text * times


# name: (fewest arguments, most arguments or None, arguments worked out once per item, plain help)
FUNCTIONS: dict[str, tuple[int, int | None, tuple[int, ...], str]] = {
    "length": (1, 1, (), "length(x): how many items in a list, or letters in a text"),
    "count": (1, 2, (1,), "count(list) or count(list, condition): how many items (match)"),
    "sum": (1, 2, (1,), "sum(list) or sum(list, value of item): add up"),
    "average": (1, 2, (1,), "average(list) or average(list, value of item)"),
    "min": (1, None, (), "min(list) or min(a, b, ...): the smallest"),
    "max": (1, None, (), "max(list) or max(a, b, ...): the largest"),
    "all": (2, 2, (1,), "all(list, condition): every item matches"),
    "any": (2, 2, (1,), "any(list, condition): at least one item matches"),
    "none": (2, 2, (1,), "none(list, condition): no item matches"),
    "unique": (1, 2, (1,), "unique(list) or unique(list, value of item): no repeats"),
    "map": (2, 2, (1,), "map(list, value of item): a new list"),
    "filter": (2, 2, (1,), "filter(list, condition): only the items that match"),
    "distinct": (1, 1, (), "distinct(list): the list without repeats"),
    "sort": (1, 1, (), "sort(list): smallest to largest, or A to Z"),
    "reverse": (1, 1, (), "reverse(list or text)"),
    "first": (1, 1, (), "first(list or text)"),
    "last": (1, 1, (), "last(list or text)"),
    "flatten": (1, 1, (), "flatten(list of lists): one list"),
    "contains": (2, 2, (), "contains(list or text, value)"),
    "index_of": (2, 2, (), "index_of(list or text, value): position from 0, or -1"),
    "range": (2, 2, (), "range(a, b): the whole numbers from a to b"),
    "slice": (2, 3, (), "slice(list or text, start, end): a part, positions from 0"),
    "join": (1, 2, (), "join(list, separator): one text"),
    "split": (1, 2, (), "split(text, separator): a list of texts"),
    "lower": (1, 1, (), "lower(text)"),
    "upper": (1, 1, (), "upper(text)"),
    "trim": (1, 1, (), "trim(text): without spaces at the ends"),
    "letters": (1, 1, (), "letters(text): the list of its letters"),
    "words": (1, 1, (), "words(text): the list of its words"),
    "vowels": (1, 1, (), "vowels(text): the list of its vowels a, e, i, o, u"),
    "cv_pattern": (1, 1, (), "cv_pattern(text): consonants and vowels, e.g. 'CVC' for cat"),
    "starts_with": (2, 2, (), "starts_with(text, start)"),
    "ends_with": (2, 2, (), "ends_with(text, end)"),
    "replace": (3, 3, (), "replace(text, old, new)"),
    "is_letters": (1, 1, (), "is_letters(text): only letters"),
    "is_blank": (1, 1, (), "is_blank(text): empty or only spaces"),
    "is_number": (1, 1, (), "is_number(x)"),
    "is_whole": (1, 1, (), "is_whole(x): a whole number"),
    "is_text": (1, 1, (), "is_text(x)"),
    "is_list": (1, 1, (), "is_list(x)"),
    "text": (1, 1, (), "text(number): the number written as text"),
    "number": (1, 1, (), "number(text): the text read as a number"),
    "abs": (1, 1, (), "abs(number)"),
    "round": (1, 2, (), "round(number) or round(number, decimals)"),
    "floor": (1, 1, (), "floor(number): round down"),
    "ceil": (1, 1, (), "ceil(number): round up"),
    "if": (3, 3, (), "if(condition, then, otherwise)"),
    "characters": (1, 1, (), "characters(text): the list of all its characters, spaces too"),
    "hide": (2, 3, (), "hide(text, position, mark): the text with the character at position "
                       "(from 0) shown as mark, '_' if not given"),
    "shuffle": (1, 2, (), "shuffle(list or text, key): the same items in an order Studio mixes; "
                          "the same key always gives the same order"),
    "scramble": (1, 2, (), "scramble(text, key): its letters mixed, never left in their own "
                           "order when they can be mixed"),
    "pick": (1, 2, (), "pick(list, key): one item Studio chooses; the same key always "
                       "chooses the same item"),
    "fixed": (2, 2, (), "fixed(number, decimals): the number as text with exactly that many "
                        "decimals, e.g. fixed(3.5, 2) is '3.50'"),
    "repeat": (2, 2, (), "repeat(text, count): the text written count times"),
    "is_word": (1, 1, (), "is_word(text): every word in it is a real English word"),
    "word_level": (1, 1, (), "word_level(text): how common its rarest word is: 10 the most "
                             "common words, 20 and 35 everyday words, 50 to 70 rarer ones, "
                             "99 not a word Studio knows"),
    "syllables": (1, 1, (), "syllables(text): how many syllables it has"),
    "rhymes": (2, 2, (), "rhymes(word, word): two different words that rhyme"),
    "sounds": (1, 1, (), "sounds(text): its sounds as CMU symbols, e.g. cat is "
                         "['K', 'AE', 'T']"),
    "vowel_sounds": (1, 1, (), "vowel_sounds(text): its vowel sounds in order, from: short a, "
                               "short e, short i, short o, short u, long a, long e, long i, "
                               "long o, long u, long oo, short oo, ar, or, er, aw, ow, oy, "
                               "schwa; e.g. happy is ['short a', 'long e']"),
    "picture_words": (1, 1, (), "picture_words(picture or icon ID): the words it names, e.g. "
                                "'red-apple' names 'red', 'apple' and 'red apple'"),
    "names_picture": (2, 2, (), "names_picture(word, picture or icon ID): the word names that "
                                "picture (apples names red-apple)"),
}
FUNCTIONS["len"] = FUNCTIONS["length"]

# Functions with a single plain argument each; the rest are worked out in _Evaluator.call.
_SIMPLE = {
    "length": _length,
    "distinct": lambda x: _distinct(_want(x, "list", "distinct()")),
    "sort": lambda x: _sort(_want(x, "list", "sort()")),
    "reverse": lambda x: x[::-1] if isinstance(x, (list, str)) else _want(x, "list", "reverse()"),
    "flatten": lambda x: _flatten(_want(x, "list", "flatten()")),
    "lower": lambda x: _want(x, "text", "lower()").lower(),
    "upper": lambda x: _want(x, "text", "upper()").upper(),
    "trim": lambda x: _want(x, "text", "trim()").strip(),
    "letters": lambda x: [c for c in _want(x, "text", "letters()") if c.isalpha()],
    "words": lambda x: re.findall(r"[^\W_]+(?:['’-][^\W_]+)*", _want(x, "text", "words()")),
    "vowels": lambda x: [c for c in _want(x, "text", "vowels()") if c in _VOWELS],
    "cv_pattern": lambda x: _cv(_want(x, "text", "cv_pattern()")),
    "is_letters": lambda x: isinstance(x, str) and x.isalpha(),
    "is_blank": lambda x: x is None or (isinstance(x, str) and not x.strip()),
    "is_number": _is_number,
    "is_whole": lambda x: _is_number(x) and float(x).is_integer(),
    "is_text": lambda x: isinstance(x, str),
    "is_list": lambda x: isinstance(x, list),
    "text": _text_of,
    "number": _to_number,
    "abs": lambda x: abs(_want(x, "number", "abs()")),
    "floor": lambda x: math.floor(_want(x, "number", "floor()")),
    "ceil": lambda x: math.ceil(_want(x, "number", "ceil()")),
    "characters": lambda x: list(_want(x, "text", "characters()")),
}
def _facts(question: Any) -> Any:
    """A word_facts question whose plain reasons become RuleErrors."""
    def ask(*values: Any) -> Any:
        try:
            return question(*values)
        except word_facts.WordError as error:
            raise RuleError(str(error)) from None
    return ask


_WORD_FACTS = {name: _facts(getattr(word_facts, name)) for name in (
    "is_word", "word_level", "syllables", "rhymes", "sounds", "vowel_sounds",
    "picture_words", "names_picture")}

_PLAIN = {
    "contains": _contains, "index_of": _find, "range": _range, "slice": _slice,
    "join": _join, "split": _split, "replace": _replace, "round": _round,
    "hide": _hide, "shuffle": _shuffle, "scramble": _scramble, "pick": _pick,
    "fixed": _fixed, "repeat": _repeat, **_WORD_FACTS,
    "starts_with": lambda t, s: _want(t, "text", "starts_with()").startswith(_want(s, "text", "starts_with()")),
    "ends_with": lambda t, s: _want(t, "text", "ends_with()").endswith(_want(s, "text", "ends_with()")),
}


class _Evaluator:
    def __init__(self, content: Any, budget: list[int]) -> None:
        self.content = content
        self.scopes: list[tuple[Any, int]] = []
        self.steps = 0
        self.budget = budget          # shared by every formula run for one page

    def run(self, node: tuple) -> Any:
        self.steps += 1
        self.budget[0] -= 1
        if self.steps > MAX_STEPS or self.budget[0] < 0:
            raise RuleError("This formula is too much work for Studio. Make it simpler.")
        return _sized(getattr(self, f"do_{node[0]}")(*node[1:]))

    def truth(self, node: tuple, what: str) -> bool:
        value = self.run(node)
        if not isinstance(value, bool):
            raise RuleError(f"{what} needs true or false, not {_kind(value)}.")
        return value

    def do_value(self, value: Any) -> Any:
        return value

    def do_list(self, items: list[tuple]) -> list:
        return [self.run(item) for item in items]

    def do_name(self, name: str) -> Any:
        if name in {"item", "index"} and self.scopes:
            item, index = self.scopes[-1]
            return item if name == "item" else index
        if isinstance(self.content, dict) and name in self.content:
            return self.content[name]
        raise RuleError(f"The field '{name}' is missing.")

    def do_field(self, node: tuple, name: str) -> Any:
        value = self.run(node)
        if isinstance(value, dict) and name in value:
            return value[name]
        raise RuleError(f"The field '{name}' is missing.")

    def do_at(self, node: tuple, index: tuple) -> Any:
        value, at = self.run(node), self.run(index)
        if isinstance(value, dict):
            if isinstance(at, str) and at in value:
                return value[at]
            raise RuleError(f"The field '{at}' is missing.")
        if not isinstance(value, (list, str)):
            raise RuleError(f"[position] needs a list or text, not {_kind(value)}.")
        position = _whole(at, "[position]")
        if not -len(value) <= position < len(value):
            raise RuleError(f"Position {position} is outside a list of {len(value)}.")
        return value[position]

    def do_negative(self, node: tuple) -> Any:
        return _number(-_want(self.run(node), "number", "'-'"))

    def do_not(self, node: tuple) -> bool:
        return not self.truth(node, "'not'")

    def do_and(self, left: tuple, right: tuple) -> bool:
        return self.truth(left, "'and'") and self.truth(right, "'and'")

    def do_or(self, left: tuple, right: tuple) -> bool:
        return self.truth(left, "'or'") or self.truth(right, "'or'")

    def do_compare(self, ops: list[str], nodes: list[tuple]) -> bool:
        left = self.run(nodes[0])
        for op, node in zip(ops, nodes[1:]):
            right = self.run(node)
            if op == "==":
                ok = _equal(left, right)
            elif op == "!=":
                ok = not _equal(left, right)
            elif op in {"in", "not in"}:
                ok = _contains(right, left) == (op == "in")
            else:
                if not ((_is_number(left) and _is_number(right))
                        or (isinstance(left, str) and isinstance(right, str))):
                    raise RuleError(f"'{op}' compares two numbers or two texts, "
                                    f"not {_kind(left)} and {_kind(right)}.")
                same = _equal(left, right)
                if op == "<":
                    ok = left < right and not same
                elif op == "<=":
                    ok = left < right or same
                elif op == ">":
                    ok = left > right and not same
                else:
                    ok = left > right or same
            if not ok:
                return False
            left = right
        return True

    def do_math(self, op: str, left: tuple, right: tuple) -> Any:
        a, b = self.run(left), self.run(right)
        if op == "+" and isinstance(a, str) and isinstance(b, str):
            return a + b
        if op == "+" and isinstance(a, list) and isinstance(b, list):
            return a + b
        if not (_is_number(a) and _is_number(b)):
            raise RuleError(f"'{op}' needs two numbers, not {_kind(a)} and {_kind(b)}."
                            + (" Use text() to turn a number into text." if op == "+" else ""))
        if op in {"/", "%"} and b == 0:
            raise RuleError("The rule divides by zero.")
        if op == "+":
            return _number(a + b)
        if op == "-":
            return _number(a - b)
        if op == "*":
            if abs(a) > MAX_NUMBER or abs(b) > MAX_NUMBER:
                raise RuleError("A number in the rule grew too large.")
            return _number(a * b)
        if op == "%":
            return _number(a % b)
        return _number(a // b if isinstance(a, int) and isinstance(b, int) and a % b == 0 else a / b)

    def each(self, values: Any, node: tuple, name: str) -> list:
        _want(values, "list", f"{name}()")
        results = []
        for index, item in enumerate(values):
            self.scopes.append((item, index))
            try:
                results.append(self.run(node))
            finally:
                self.scopes.pop()
        return results

    def conditions(self, values: Any, node: tuple, name: str) -> list[bool]:
        results = self.each(values, node, name)
        if not all(isinstance(item, bool) for item in results):
            raise RuleError(f"The condition in {name}() must give true or false.")
        return results

    def do_call(self, name: str, args: list[tuple], at: int) -> Any:
        if name == "if":
            return self.run(args[1] if self.truth(args[0], "if()") else args[2])
        first = self.run(args[0])
        if name in _SIMPLE:
            return _SIMPLE[name](first)
        if name in _PLAIN:
            return _PLAIN[name](first, *(self.run(arg) for arg in args[1:]))
        if name in {"all", "any", "none"}:
            found = self.conditions(first, args[1], name)
            return {"all": all, "any": any, "none": lambda xs: not any(xs)}[name](found)
        if name == "count":
            if len(args) == 1:
                return len(_want(first, "list", "count()"))
            return sum(self.conditions(first, args[1], name))
        if name == "filter":
            keep = self.conditions(first, args[1], name)
            return [item for item, ok in zip(first, keep) if ok]
        values = (self.each(first, args[1], name) if len(args) > 1 and name in {"sum", "average", "unique", "map"}
                  else first)
        if name == "map":
            return values
        if name == "unique":
            _want(values, "list", "unique()")
            return len({_key(item) for item in values}) == len(values)
        if name in {"sum", "average"}:
            numbers = [_want(item, "number", f"{name}()") for item in _want(values, "list", f"{name}()")]
            if name == "average" and not numbers:
                raise RuleError("average() needs at least one number.")
            total = _number(sum(numbers))
            return total if name == "sum" else _number(total / len(numbers))
        if name in {"min", "max"}:
            pool = values if len(args) == 1 and isinstance(values, list) else [first, *(self.run(arg) for arg in args[1:])]
            pool = _bounds(pool, f"{name}()")
            return min(pool) if name == "min" else max(pool)
        if name in {"first", "last"}:
            if not isinstance(first, (list, str)) or not first:
                raise RuleError(f"{name}() needs a list or text with something in it.")
            return first[0] if name == "first" else first[-1]
        raise RuleError(f"Studio has no function called {name}().")


def evaluate(rule: str, content: Any, item: Any = None, index: int | None = None,
             budget: list[int] | None = None) -> Any:
    """Work ``rule`` out against ``content`` (and ``item`` for each-item rules).

    Pass one ``budget`` to every run for the same page so that, together,
    they cannot do more than ``MAX_TOTAL_STEPS`` of work.
    """
    evaluator = _Evaluator(content, [MAX_TOTAL_STEPS] if budget is None else budget)
    if index is not None:
        evaluator.scopes.append((item, index))
    return evaluator.run(parse(rule))


# =============================================================================================
# Checking a rule before the block is saved
# =============================================================================================

def rule_problems(rule: Any, fields: set[str], *, each: bool = False) -> list[str]:
    """Why ``rule`` cannot be used, in plain words; empty when it can.

    ``fields`` are the block's top-level content fields.  ``each`` says the
    rule is checked once per item, so ``item`` and ``index`` exist.
    """
    try:
        tree = parse(rule)
    except RuleError as error:
        return [str(error)]
    problems: list[str] = []

    def visit(node: tuple, inside: bool) -> None:
        kind = node[0]
        if kind == "name":
            name = node[1]
            if name in {"item", "index"} and inside:
                return
            if name in fields:
                return
            if name in {"item", "index"}:
                problems.append(f"'{name}' only means something inside all(), any(), count(), sum(), "
                                "map(), filter() or unique(), or in a rule with \"each\".")
            else:
                problems.append(f"There is no field called '{name}'. The fields are: "
                                f"{', '.join(sorted(fields)) or 'none'}. Put text in quotes.")
            return
        if kind == "call":
            name, args = node[1], node[2]
            spec = FUNCTIONS.get(name)
            if spec is None:
                problems.append(f"Studio has no function called {name}(). See the list of functions.")
            else:
                least, most, per_item, _ = spec
                if len(args) < least or (most is not None and len(args) > most):
                    problems.append(f"{name}() was given {len(args)} values. Use it like {spec[3]}.")
                for at, arg in enumerate(args):
                    visit(arg, inside or at in per_item)
                return
            for arg in args:
                visit(arg, inside)
            return
        for part in node[1:]:
            if isinstance(part, tuple):
                visit(part, inside)
            elif isinstance(part, list):
                for child in part:
                    if isinstance(child, tuple):
                        visit(child, inside)

    visit(tree, each)
    return list(dict.fromkeys(problems))


def _reads(rule: str, each: bool) -> tuple[set[str], set[str], bool]:
    """What ``rule`` reads: top-level fields, fields of the "each" item, and the whole item."""
    roots: set[str] = set()
    item_fields: set[str] = set()
    whole_item = False

    def visit(node: tuple, binding: str | None) -> None:
        # ``binding`` says what ``item`` means here: the "each" item, a function's item, or nothing.
        nonlocal whole_item
        kind = node[0]
        if kind == "name":
            if node[1] in {"item", "index"} and binding:
                whole_item = whole_item or (node[1] == "item" and binding == "each")
            else:
                roots.add(node[1])
            return
        if binding == "each" and node[1] == ("name", "item"):
            if kind == "field":
                item_fields.add(node[2])
                return
            if kind == "at" and node[2][0] == "value" and isinstance(node[2][1], str):
                item_fields.add(node[2][1])
                return
        if kind == "call":
            spec = FUNCTIONS.get(node[1])
            per_item = spec[2] if spec else ()
            for at, arg in enumerate(node[2]):
                visit(arg, "function" if at in per_item else binding)
            return
        for part in node[1:]:
            if isinstance(part, tuple):
                visit(part, binding)
            elif isinstance(part, list):
                for child in part:
                    if isinstance(child, tuple):
                        visit(child, binding)

    visit(parse(rule), "each" if each else None)
    return roots, item_fields, whole_item


# =============================================================================================
# Fields Studio works out itself
# =============================================================================================

_TARGET = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z")
_MISSING = object()


def _usable(calc: Any) -> bool:
    if not (isinstance(calc, dict) and calc.get("type") == "calculate"
            and isinstance(calc.get("field"), str) and _TARGET.fullmatch(calc["field"])
            and isinstance(calc.get("formula"), str)
            and (calc.get("each") is None or isinstance(calc.get("each"), str))):
        return False
    try:
        parse(calc["formula"])
    except RuleError:
        return False
    return True


def calculations(rules: Any) -> list[dict[str, Any]]:
    """The fields a block's rules have Studio work out, in the order it works them out."""
    assertions = rules.get("assertions") if isinstance(rules, dict) else None
    return [item for item in assertions if _usable(item)] if isinstance(assertions, list) else []


def _list_at(content: Any, path: str) -> list:
    value = content
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            raise RuleError(f"The field '{path}' is missing.")
        value = value[part]
    if not isinstance(value, list):
        raise RuleError(f"'{path}' is not a list.")
    return value


def _where(calc: dict[str, Any], index: int | None = None) -> str:
    if calc.get("each") is None or index is None:
        return f"'{calc['field']}'"
    return f"'{calc['field']}' in item {index + 1} of '{calc['each']}'"


def fill(calcs: list[dict[str, Any]], content: dict[str, Any]) -> None:
    """Write every calculated field into ``content``, in order, replacing what is there."""
    budget = [MAX_TOTAL_STEPS]
    for calc in calcs:
        field, formula, each = calc["field"], calc["formula"], calc.get("each")
        if each is None:
            try:
                content[field] = _stored(evaluate(formula, content, budget=budget))
            except RuleError as error:
                raise RuleError(f"Studio could not work out {_where(calc)}: {error}") from None
            continue
        try:
            items = _list_at(content, each)
        except RuleError as error:
            raise RuleError(f"Studio could not work out {_where(calc)}: {error}") from None
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                raise RuleError(f"Studio could not work out {_where(calc, index)}: "
                                "the item is not a group of fields.")
            try:
                item[field] = _stored(evaluate(formula, content, item, index, budget))
            except RuleError as error:
                raise RuleError(f"Studio could not work out {_where(calc, index)}: {error}") from None


def filled(rules: Any, content: Any) -> Any:
    """A copy of ``content`` with Studio's values in it, or ``content`` as it is.

    For code that reads a block's examples directly: the saved block keeps
    them as the block maker wrote them.
    """
    calcs = calculations(rules)
    if not calcs or not isinstance(content, dict):
        return content
    copied = _stored(content)
    try:
        fill(calcs, copied)
    except (TypeError, ValueError):
        return content                # the block's own checks name the problem
    return copied


def _shown(value: Any) -> str:
    if value is _MISSING:
        return "nothing"
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 60 else text[:57] + "..."


def calculation_problems(calcs: list[dict[str, Any]], content: Any) -> list[str]:
    """How ``content`` differs from what Studio works out; empty when it holds Studio's values.

    Studio fills the fields before every check, so this only speaks up when
    a formula cannot be worked out, or when content skipped the filling.
    """
    if not calcs or not isinstance(content, dict):
        return []
    expected = _stored(content)
    try:
        fill(calcs, expected)
    except RuleError as error:
        return [str(error)]
    problems = []
    for calc in calcs:
        field, each = calc["field"], calc.get("each")
        if each is None:
            pairs = [(content.get(field, _MISSING), expected[field], None)]
        else:
            pairs = [(given.get(field, _MISSING) if isinstance(given, dict) else _MISSING,
                      wanted[field], index)
                     for index, (given, wanted) in enumerate(zip(_list_at(content, each),
                                                                 _list_at(expected, each)))]
        for given, wanted, index in pairs:
            if given is _MISSING or _canonical(given) != _canonical(wanted):
                problems.append(f"{_where(calc, index)} is worked out by Studio and should be "
                                f"{_shown(wanted)}, not {_shown(given)}.")
                break
    return problems


def _validate_calculations(assertions: list, schema: Any, problems: Any) -> None:
    from . import block_packages as packages

    properties = schema.get("properties") if isinstance(schema, dict) else None
    fields = set(properties) if isinstance(properties, dict) else set()
    order: list[tuple[int, str | None, str, str]] = []
    seen: set[tuple[str | None, str]] = set()
    for index, calc in enumerate(assertions):
        if not isinstance(calc, dict) or calc.get("type") != "calculate":
            continue
        path = f"$.rules.assertions[{index}]"
        packages._exact_fields(calc, {"type", "field", "formula", "each"}, path, problems,
                               required={"type", "field", "formula"})
        field, each, formula = calc.get("field"), calc.get("each"), calc.get("formula")
        if each is not None and not isinstance(each, str):
            problems.add("rules.calculate_each", f"{path}.each",
                         "\"each\" must name a list field of the content, such as \"problems\".")
            continue
        if not isinstance(field, str) or not _TARGET.fullmatch(field):
            problems.add("rules.calculate_field", f"{path}.field",
                         "\"field\" must name one content field, such as \"total\".")
            continue
        if each is None:
            if field not in fields:
                problems.add("rules.calculate_field", f"{path}.field",
                             f"There is no field called '{field}' in content_schema. Studio fills "
                             "it in, but content_schema must still describe it.")
        else:
            listed = packages._field_schema(schema, each)
            items = listed.get("items") if isinstance(listed, dict) else None
            if packages._schema_type(listed) != "array":
                problems.add("rules.calculate_each", f"{path}.each",
                             "\"each\" must name a list field of the content, such as \"problems\".")
            elif (packages._schema_type(items) != "object"
                    or field not in (items.get("properties") or {})):
                problems.add("rules.calculate_field", f"{path}.field",
                             f"Each item of '{each}' must be a group of fields that includes "
                             f"'{field}' in content_schema.")
        if (each, field) in seen:
            problems.add("rules.calculate_twice", f"{path}.field",
                         f"{_where({'field': field})} is worked out twice. Keep one calculation for it.")
        seen.add((each, field))
        found = rule_problems(formula, fields, each=each is not None)
        for problem in found:
            problems.add("rules.calculate_formula", f"{path}.formula", problem)
        if not found:
            order.append((index, each, field, formula))

    # A formula may only use what is already worked out, so filling twice
    # gives the same page and the writer's own values never leak through.
    for position, (index, each, field, formula) in enumerate(order):
        path = f"$.rules.assertions[{index}].formula"
        roots, item_fields, whole_item = _reads(formula, each is not None)
        found = []
        own = each.split(".")[0] if each else None
        if own and own in roots:
            found.append(f"A calculation for each item of '{each}' cannot use '{own}' itself. "
                         "Use item.")
        if whole_item:
            found.append(f"A calculation for each item of '{each}' must name the parts of the "
                         "item it uses, such as item.word, not the whole item.")
        for later_index, later_each, later_field, _ in order[position:]:
            itself = later_index == index
            if later_each is None and later_field in roots:
                found.append(f"The formula for '{field}' cannot use '{field}': it is the field "
                              "being worked out." if itself else
                              f"The formula for '{field}' uses '{later_field}', which Studio works "
                              f"out further down. Move the calculation of '{later_field}' above "
                              "this one.")
            if later_each is not None and not itself and later_each.split(".")[0] in roots:
                found.append(f"The formula for '{field}' uses '{later_each.split('.')[0]}', whose "
                             f"items get '{later_field}' from a calculation further down. Move that "
                             "calculation above this one.")
            if later_each is not None and later_each == each and later_field in item_fields:
                found.append(f"The formula for '{field}' cannot use item.{field}: it is the field "
                             "being worked out." if itself else
                             f"The formula for '{field}' uses item.{later_field}, which Studio "
                             f"works out further down. Move the calculation of '{later_field}' "
                             "above this one.")
        for problem in dict.fromkeys(found):
            problems.add("rules.calculate_order", path, problem)


# =============================================================================================
# Rules Studio checks
# =============================================================================================

def _describe(item: Any) -> str:
    if isinstance(item, (str, int, float)) and not isinstance(item, bool):
        text = _text_of(item)
    elif isinstance(item, dict):
        text = next((value for value in item.values() if isinstance(value, str) and value.strip()), "")
    else:
        text = ""
    text = " ".join(text.split())
    return f' "{text[:40]}"' if text else ""


def failures(check: dict[str, Any], content: Any) -> list[str]:
    """The messages of every way ``content`` breaks one check rule."""
    rule, message = check.get("rule"), check.get("message")
    if not isinstance(rule, str) or not isinstance(message, str):
        return []
    try:
        parse(rule)
    except RuleError:
        return []                     # the package check already reports it
    each = check.get("each")
    budget = [MAX_TOTAL_STEPS]
    try:
        if each is None:
            result = evaluate(rule, content, budget=budget)
            if not isinstance(result, bool):
                raise RuleError(f"The rule gives {_kind(result)}, not true or false.")
            return [] if result else [message]
        items = evaluate(each, content, budget=budget) if isinstance(each, str) else None
        if not isinstance(items, list):
            raise RuleError(f"'{each}' is not a list.")
        broken, unsure = [], []
        for index, item in enumerate(items):
            try:
                result = evaluate(rule, content, item, index, budget)
                if not isinstance(result, bool):
                    raise RuleError(f"The rule gives {_kind(result)}, not true or false.")
            except RuleError as error:
                unsure.append(f"item {index + 1}: {error}")
                continue
            if not result:
                broken.append(f"item {index + 1}{_describe(item)}")
        found = []
        if broken:
            more = len(broken) - SHOWN_ITEMS
            found.append(f"{message} Check {', '.join(broken[:SHOWN_ITEMS])}"
                         f"{f' and {more} more' if more > 0 else ''}.")
        if unsure:
            found.append(f"{message} Studio could not check {unsure[0]}")
        return found
    except RuleError as error:
        return [f"{message} Studio could not check this rule: {error}"]


def _validate_check(check: dict[str, Any], path: str, schema: dict[str, Any], problems: Any) -> None:
    from . import block_packages as packages

    packages._exact_fields(check, {"type", "rule", "message", "each", "broken"}, path, problems,
                           required={"type", "rule", "message", "broken"})
    message = check.get("message")
    if not isinstance(message, str) or not message.strip() or len(message) > MAX_MESSAGE_CHARS:
        problems.add("rules.check_message", f"{path}.message",
                     f"Every check needs a message of 1 to {MAX_MESSAGE_CHARS} characters "
                     "telling the writer what to fix.")
    each = check.get("each")
    if each is not None and packages._schema_type(packages._field_schema(schema, each)) != "array":
        problems.add("rules.check_each", f"{path}.each",
                     "\"each\" must name a list field of the content, such as \"words\".")
    properties = schema.get("properties") if isinstance(schema, dict) else None
    fields = set(properties) if isinstance(properties, dict) else set()
    for problem in rule_problems(check.get("rule"), fields, each=each is not None):
        problems.add("rules.check_rule", f"{path}.rule", problem)
    broken = check.get("broken")
    if "broken" in check and (not isinstance(broken, dict) or not broken
                              or any(name not in fields for name in broken)):
        problems.add("rules.check_broken", f"{path}.broken",
                     "\"broken\" must change some fields of fixtures.normal so that this rule is "
                     "broken, e.g. {\"words\": [\"frog\", \"cat\", \"dog\"]}.")


def _validate_review(review: dict[str, Any], path: str, problems: Any) -> None:
    from . import block_packages as packages

    packages._exact_fields(review, {"type", "message"}, path, problems)
    message = review.get("message")
    if not isinstance(message, str) or not message.strip() or len(message) > MAX_MESSAGE_CHARS:
        problems.add("rules.review_message", f"{path}.message",
                     f"Every review rule needs a message of 1 to {MAX_MESSAGE_CHARS} characters "
                     "saying what a person must look at.")


def _broken_problems(rules: Any, fixtures: Any, schema: Any) -> list[tuple[str, str]]:
    """(path, why) for every check that does not catch its own broken example.

    The broken example is fixtures.normal with the check's "broken" fields
    changed.  It must still be valid content, and this check must refuse it:
    a rule that cannot tell good from bad is no rule at all.
    """
    from jsonschema import Draft202012Validator

    normal = fixtures.get("normal") if isinstance(fixtures, dict) else None
    if not isinstance(normal, dict):
        return []
    try:
        validator = Draft202012Validator(schema)
    except Exception:                 # the schema's own problem is reported already
        return []
    calcs, found = calculations(rules), []
    for index, check in _checks(rules):
        broken = check.get("broken")
        if not isinstance(broken, dict) or not broken:
            continue
        path = f"$.rules.assertions[{index}].broken"
        example = {**_stored(normal), **_stored(broken)}
        try:
            fill(calcs, example)
        except RuleError as error:
            # A page this rule refuses often cannot be worked out either ("exactly one
            # word rhymes" leaves no answer to find): Studio refuses that page too, and
            # with this rule's message, so the rule still proves itself.
            if not _catches(check, example):
                found.append((path, f"The broken example cannot be worked out: {error}"))
            continue
        errors = sorted(validator.iter_errors(example), key=lambda item: item.message)
        if errors:
            where = ".".join(str(part) for part in errors[0].absolute_path) or "content"
            found.append((path, "The broken example must still be valid content, so that only "
                                f"this rule refuses it: {where}: {errors[0].message}"))
        elif not failures(check, example):
            found.append((path, "This rule does not catch its own broken example, so it cannot "
                                "tell a good page from a bad one. Fix the rule or the example"
                                + (" (Studio works out some fields itself: change the fields "
                                   "the writer writes)." if calcs else ".")))
    return found


def _catches(check: dict[str, Any], example: dict[str, Any]) -> bool:
    """Whether ``check`` refuses ``example`` for its own reason, not for a field it cannot read."""
    try:
        found = failures(check, example)
    except (TypeError, ValueError):
        return False
    message = check.get("message")
    return bool(found) and all(item == message or item.startswith(f"{message} Check ")
                               for item in found)


def _reviews(rules: Any) -> list[tuple[int, dict[str, Any]]]:
    assertions = rules.get("assertions") if isinstance(rules, dict) else None
    if not isinstance(assertions, list):
        return []
    return [(index, item) for index, item in enumerate(assertions)
            if isinstance(item, dict) and item.get("type") == "review"]


def _checks(rules: Any) -> list[tuple[int, dict[str, Any]]]:
    assertions = rules.get("assertions") if isinstance(rules, dict) else None
    if not isinstance(assertions, list):
        return []
    return [(index, item) for index, item in enumerate(assertions)
            if isinstance(item, dict) and item.get("type") == "check"]


# =============================================================================================
# Hooking into the package checks
# =============================================================================================

_TYPES = {"check", "calculate", "review"}
_TYPES_MESSAGE = ("Assertion type must be nonblank, distinct, member, equals, check, calculate, "
                  "or review.")

# package fingerprint -> its calculations, for the block registries that only know the fingerprint
_CALCULATED: dict[str, list[dict[str, Any]]] = {}


def _package_calculations(package: Any) -> list[dict[str, Any]]:
    found = _CALCULATED.get(package.fingerprint)
    if found is None:
        found = _CALCULATED[package.fingerprint] = calculations(package.manifest().get("rules"))
    return found


def install() -> None:
    """Teach block packages the ``check`` and ``calculate`` rules (once per process).

    Only module names that Studio's fixed block code looks up when it runs are
    replaced.  The callbacks a book is pinned to stay in ``block_packages``.
    """
    from . import block_packages as packages
    from . import extension_blocks

    if getattr(packages, "_studio_checks", False):
        return

    original_validate = packages._validate_rules

    def validate_rules(value, schema, problems):
        before = len(problems.items)
        original_validate(value, schema, problems)
        assertions = value.get("assertions") if isinstance(value, dict) else None
        if not isinstance(assertions, list) or len(assertions) > 50:
            return
        mine = {f"$.rules.assertions[{index}].type" for index, item in enumerate(assertions)
                if isinstance(item, dict) and isinstance(item.get("type"), str)
                and item["type"] in _TYPES}
        kept = []
        for problem in problems.items[before:]:
            if problem.code == "rules.assertion_type":
                if problem.path in mine:
                    continue
                problem = packages.PackageDiagnostic(problem.code, problem.path, _TYPES_MESSAGE, problem.hint)
            kept.append(problem)
        problems.items[before:] = kept
        for index, item in _checks(value):
            _validate_check(item, f"$.rules.assertions[{index}]", schema, problems)
        for index, item in _reviews(value):
            _validate_review(item, f"$.rules.assertions[{index}]", problems)
        _validate_calculations(assertions, schema, problems)

    packages._validate_rules = validate_rules

    # The block's own examples are checked with Studio's values in them.  The
    # saved block keeps its examples as written: its fingerprint must never
    # depend on this file, or a change here would lock the books that use it.
    original_fixtures = packages._validate_fixtures

    def validate_fixtures(value, schema, rules, problems):
        filled_fixtures(value, schema, rules, problems)
        # Only rules that can be read, over examples that are good, can be tested.
        if not any(problem.path.startswith(("$.rules", "$.fixtures", "$.content_schema"))
                   for problem in problems.items):
            for path, why in _broken_problems(rules, value, schema):
                problems.add("rules.check_broken", path, why)

    def filled_fixtures(value, schema, rules, problems):
        calcs = calculations(rules)
        if not calcs or not isinstance(value, dict):
            return original_fixtures(value, schema, rules, problems)
        scratch = packages._Problems()
        _validate_calculations(rules["assertions"], schema, scratch)
        checked, reported = dict(value), {}
        for name in ("minimum", "normal", "maximum") if not scratch.items else ():
            if isinstance(value.get(name), dict):
                checked[name] = _stored(value[name])
                try:
                    fill(calcs, checked[name])
                except RuleError as error:
                    reported[f"$.fixtures.{name}"] = str(error)
                    problems.add("fixture.calculate", f"$.fixtures.{name}", str(error))
        before = len(problems.items)
        original_fixtures(checked, schema, rules, problems)
        problems.items[before:] = [problem for problem in problems.items[before:]
                                   if reported.get(problem.path) != problem.message]

    packages._validate_fixtures = validate_fixtures

    # Classic and dot-grid checks look at the examples as printed.
    original_classic = packages._classic_problems

    def classic_problems(package, content, base_path):
        return original_classic(package, filled(package.get("rules") if isinstance(package, dict)
                                                else None, content), base_path)

    packages._classic_problems = classic_problems

    original_semantic = packages._semantic_problems

    def semantic_problems(rules, content, base_path):
        found = original_semantic(rules, content, base_path)
        calcs, checks = calculations(rules), _checks(rules)
        if not calcs and not checks:
            return found
        found += [packages.PackageDiagnostic("content.calculate", base_path, message)
                  for message in calculation_problems(calcs, content)]
        for index, item in checks:
            found += [packages.PackageDiagnostic("content.check", f"{base_path}.rules[{index}]", message)
                      for message in failures(item, content)]
        # A page's checker shows only the first problem, so a page that breaks
        # several rules gets them all in one message, and one rewrite fixes them.
        if base_path == "$" and len(found) > 1:
            messages = list(dict.fromkeys(item.message for item in found))
            found = [packages.PackageDiagnostic(found[0].code, base_path, "\n".join(messages[:8]))]
        return found

    packages._semantic_problems = semantic_problems

    original_content = packages.WorkbookBlockPackage.validate_content

    def validate_content(self, payload):
        calcs = _package_calculations(self)
        if calcs:
            content = packages._plain_json(payload)
            try:
                fill(calcs, content)
            except RuleError:
                pass                  # the content check names it, after the schema check
            payload = content
        return original_content(self, payload)

    packages.WorkbookBlockPackage.validate_content = validate_content

    original_definition = packages.WorkbookBlockPackage.to_block_definition

    def to_block_definition(self, *args, **kwargs):
        _package_calculations(self)   # so the book's block registry can fill the fields
        return original_definition(self, *args, **kwargs)

    packages.WorkbookBlockPackage.to_block_definition = to_block_definition

    # Every page reaches a book through its block registry: pasted, generated,
    # edited or carried to a new version.  Studio writes its values into the
    # page it is given, so the batch it saves holds them, and they are worked
    # out again before every render and answer key.
    original_registry = extension_blocks.BlockRegistry.validate

    def registry_validate(self, block_id, payload):
        item = self._by_id.get(block_id) if isinstance(block_id, str) else None
        calcs = _CALCULATED.get(getattr(item, "configuration_digest", "") or "")
        if calcs:
            content = payload if isinstance(payload, dict) else extension_blocks._json_object(payload)
            try:
                fill(calcs, content)
            except (TypeError, ValueError):
                pass                  # the block's own checks name it: bad JSON, schema, then content
            payload = content
        return original_registry(self, block_id, payload)

    extension_blocks.BlockRegistry.validate = registry_validate
    packages._studio_checks = True


_PLAIN_ASSERTIONS = {
    "nonblank": lambda item: f"'{item.get('field')}' is not blank.",
    "distinct": lambda item: f"'{item.get('field')}' has no repeats.",
    "member": lambda item: f"'{item.get('value_field')}' is one of '{item.get('array_field')}'.",
    "equals": lambda item: f"'{item.get('left_field')}' is the same as '{item.get('right_field')}'.",
}
NOT_CHECKED = ("Whether the words suit the reader's age, make sense, are kind, and match the "
               "pictures in meaning. Look at a few finished pages yourself.")


def rules_summary(manifest: Any) -> dict[str, list[str]]:
    """A block's rules in plain words, for Block Lab: what Studio checks, works out, cannot check."""
    rules = manifest.get("rules") if isinstance(manifest, dict) else None
    assertions = rules.get("assertions") if isinstance(rules, dict) else None
    checked, calculated = [], []
    for item in assertions if isinstance(assertions, list) else []:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind in _PLAIN_ASSERTIONS:
            checked.append(_PLAIN_ASSERTIONS[kind](item))
        elif kind == "check" and isinstance(item.get("message"), str):
            checked.append(f"{item['message']} (tested: Studio refuses its broken example)")
    for calc in calculations(rules):
        calculated.append(f"{calc['field']}" if calc.get("each") is None
                          else f"{calc['field']} in every item of {calc['each']}")
    answer = rules.get("answer") if isinstance(rules, dict) else None
    if isinstance(answer, dict) and answer.get("type") == "indexed_choice":
        checked.append("The answer points at one of the choices.")
    if isinstance(answer, dict) and answer.get("type") == "classic":
        checked.append("Studio's own puzzle checks: every puzzle can be solved.")
    reviews = [item["message"] for _, item in _reviews(rules) if isinstance(item.get("message"), str)]
    return {"checked": checked, "calculated": calculated, "review": reviews + [NOT_CHECKED]}


def writer_notes(runtime: Any) -> str:
    """The rules and calculated fields of a format's blocks, for the writing prompt."""
    rules, fields, reviews = [], [], []
    for block_id, package in sorted(getattr(runtime, "packages", {}).items()):
        try:
            block_rules = package.manifest().get("rules")
        except (AttributeError, TypeError, ValueError):
            continue
        rules += [f"- {block_id}: {message}" for message in
                  dict.fromkeys(item["message"] for _, item in _checks(block_rules)
                                if isinstance(item.get("message"), str))]
        reviews += [f"- {block_id}: {item['message']}" for _, item in _reviews(block_rules)
                    if isinstance(item.get("message"), str)]
        calcs = calculations(block_rules)
        if calcs:
            fields.append(f"- {block_id}: " + ", ".join(
                calc["field"] if calc.get("each") is None
                else f"{calc['field']} in every item of {calc['each']}" for calc in calcs))
    parts = []
    if rules:
        parts.append("Studio checks every page against these rules and refuses a page that "
                     "breaks one:\n" + "\n".join(rules))
    if fields:
        parts.append("Studio works out these fields itself and replaces whatever is written in "
                     "them, so you may leave them out:\n" + "\n".join(fields))
    if reviews:
        parts.append("Studio cannot check these, so take extra care with them:\n"
                     + "\n".join(reviews))
    return "\n".join(parts)


def language_help() -> str:
    """The formula language, for the prompt that asks an AI to make a block."""
    names = sorted(name for name in FUNCTIONS if name != "len")
    return "\n".join(f"  - {FUNCTIONS[name][3]}" for name in names)
