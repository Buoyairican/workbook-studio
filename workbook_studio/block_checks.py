"""Block rules written as small formulas, checked by Studio itself.

A block package may carry rules such as

    {"type": "check", "rule": "sum(numbers) == total",
     "message": "The numbers must add up to the total."}

    {"type": "check", "each": "words", "rule": "length(item) == 3",
     "message": "Every word must have exactly 3 letters."}

in ``rules.assertions``.  Studio checks them on the block's fixtures before
the block can be saved, and on every batch pasted into a book, so a page
that breaks a rule never reaches the PDF.  The rule's own message is what
the person (and ChatGPT) is shown.

The formulas are data, never code: this module has its own small parser and
evaluator, knows only the functions listed in ``FUNCTIONS``, and stops any
formula that grows too large or does too much work.
"""

from __future__ import annotations

import math
import re
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from typing import Any

MAX_RULE_CHARS = 500
MAX_MESSAGE_CHARS = 240
MAX_DEPTH = 40
MAX_STEPS = 200_000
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
            return ("not", self.negation())
        return self.comparison()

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
            return ("negative", self.unary())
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


@lru_cache(maxsize=512)
def parse(text: str) -> tuple:
    """The formula as a tree, or ``RuleError`` saying what is wrong with it."""
    if not isinstance(text, str) or not text.strip():
        raise RuleError("The rule is empty.")
    if len(text) > MAX_RULE_CHARS:
        raise RuleError(f"A rule can be at most {MAX_RULE_CHARS} characters. Split it into simpler rules.")
    return _Parser(text).parse()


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
        return what in where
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
}
_PLAIN = {
    "contains": _contains, "index_of": _find, "range": _range, "slice": _slice,
    "join": _join, "split": _split, "replace": _replace, "round": _round,
    "starts_with": lambda t, s: _want(t, "text", "starts_with()").startswith(_want(s, "text", "starts_with()")),
    "ends_with": lambda t, s: _want(t, "text", "ends_with()").endswith(_want(s, "text", "ends_with()")),
}


class _Evaluator:
    def __init__(self, content: Any) -> None:
        self.content = content
        self.scopes: list[tuple[Any, int]] = []
        self.steps = 0

    def run(self, node: tuple) -> Any:
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise RuleError("This rule is too much work to check. Make it simpler.")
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
                ok = {"<": left < right, "<=": left <= right or _equal(left, right),
                      ">": left > right, ">=": left >= right or _equal(left, right)}[op]
                if op in {"<", ">"} and _equal(left, right):
                    ok = False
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
        if op == "/":
            return _number(a // b if isinstance(a, int) and isinstance(b, int) and a % b == 0 else a / b)
        return _number({"+": a + b, "-": a - b, "*": a * b, "%": a % b}[op])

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


def evaluate(rule: str, content: Any, item: Any = None, index: int | None = None) -> Any:
    """Work ``rule`` out against ``content`` (and ``item`` for each-item rules)."""
    evaluator = _Evaluator(content)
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
    try:
        if each is None:
            result = evaluate(rule, content)
            if not isinstance(result, bool):
                raise RuleError(f"The rule gives {_kind(result)}, not true or false.")
            return [] if result else [message]
        items = evaluate(each, content) if isinstance(each, str) else None
        if not isinstance(items, list):
            raise RuleError(f"'{each}' is not a list.")
        broken, unsure = [], []
        for index, item in enumerate(items):
            try:
                result = evaluate(rule, content, item, index)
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


# =============================================================================================
# Hooking into the package checks
# =============================================================================================

def _validate_check(check: dict[str, Any], path: str, schema: dict[str, Any], problems: Any) -> None:
    from . import block_packages as packages

    packages._exact_fields(check, {"type", "rule", "message", "each"}, path, problems,
                           required={"type", "rule", "message"})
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


def _uses_checks(rules: Any) -> bool:
    assertions = rules.get("assertions") if isinstance(rules, dict) else None
    return isinstance(assertions, list) and any(
        isinstance(item, dict) and item.get("type") == "check" for item in assertions)


_TYPES_MESSAGE = "Assertion type must be nonblank, distinct, member, equals, or check."


def install() -> None:
    """Teach block packages the ``check`` rule (once per process)."""
    from dataclasses import replace

    from . import block_packages as packages

    if getattr(packages, "_studio_checks", False):
        return

    original_validate = packages._validate_rules

    def validate_rules(value, schema, problems):
        before = len(problems.items)
        original_validate(value, schema, problems)
        assertions = value.get("assertions") if isinstance(value, dict) else None
        if not isinstance(assertions, list) or len(assertions) > 50:
            return
        checks = [index for index, item in enumerate(assertions)
                  if isinstance(item, dict) and item.get("type") == "check"]
        mine = {f"$.rules.assertions[{index}].type" for index in checks}
        kept = []
        for problem in problems.items[before:]:
            if problem.code == "rules.assertion_type":
                if problem.path in mine:
                    continue
                problem = packages.PackageDiagnostic(problem.code, problem.path, _TYPES_MESSAGE, problem.hint)
            kept.append(problem)
        problems.items[before:] = kept
        for index in checks:
            _validate_check(assertions[index], f"$.rules.assertions[{index}]", schema, problems)

    packages._validate_rules = validate_rules

    original_semantic = packages._semantic_problems

    def semantic_problems(rules, content, base_path):
        found = original_semantic(rules, content, base_path)
        if not _uses_checks(rules):
            return found
        for index, item in enumerate(rules["assertions"]):
            if isinstance(item, dict) and item.get("type") == "check":
                found += [packages.PackageDiagnostic("content.check", f"{base_path}.rules[{index}]", message)
                          for message in failures(item, content)]
        return found

    packages._semantic_problems = semantic_problems

    # A batch that breaks several rules shows every broken rule at once, so
    # one rewrite fixes them all.  Blocks without checks keep their message.
    original_definition = packages.WorkbookBlockPackage.to_block_definition

    def to_block_definition(self, *args, **kwargs):
        definition = original_definition(self, *args, **kwargs)
        package = self.manifest()
        if not _uses_checks(package.get("rules")):
            return definition

        def semantic_validator(data):
            diagnostics = (packages._semantic_problems(package["rules"], data, "$")
                           + packages._classic_problems(package, data, "$"))
            if diagnostics:
                raise ValueError("\n".join(dict.fromkeys(item.message for item in diagnostics[:8])))

        # The writer is told every rule up front, in the block's own words.
        messages = [item["message"] for item in package["rules"]["assertions"]
                    if isinstance(item, dict) and item.get("type") == "check"]
        contract = (definition.prompt_contract + "\nStudio refuses content that breaks any of these rules:\n"
                    + "\n".join(f"- {message}" for message in dict.fromkeys(messages)))
        return replace(definition, semantic_validator=semantic_validator, prompt_contract=contract)

    packages.WorkbookBlockPackage.to_block_definition = to_block_definition
    packages._studio_checks = True


def language_help() -> str:
    """The rule language, for the prompt that asks an AI to make a block."""
    names = sorted(name for name in FUNCTIONS if name != "len")
    return "\n".join(f"  - {FUNCTIONS[name][3]}" for name in names)
