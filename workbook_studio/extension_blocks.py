"""Complete, opt-in block definitions for *new* category runtimes.

This module deliberately does not register with or modify ``kidsbook``. A
category owns a BlockRegistry and therefore owns its schema, prompt contract,
rendering, page budget, answers, and test examples in one place. Published
legacy block behavior remains on its original path.

Block renderers receive a copy of validated data whose strings have already
been HTML-escaped (including quotes). They must use that copy for all text,
must not undo escaping, and must not generate active HTML or dynamic URLs.
"""
from __future__ import annotations

import copy
import hashlib
import html
import inspect
import json
import math
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, Callable, Mapping

from jsonschema import Draft202012Validator

from .models import StudioError


JsonObject = dict[str, Any]
Renderer = Callable[[JsonObject], str]
Budget = Callable[[JsonObject, str], float]
Validator = Callable[[JsonObject], None]
Answer = Callable[[JsonObject], str]
MockFactory = Callable[[], JsonObject]


@dataclass(frozen=True)
class BlockDefinition:
    """All capabilities required to introduce one block to a new category."""

    id: str
    order: int
    schema: Mapping[str, Any]
    prompt_contract: str
    renderer: Renderer
    budget: Budget
    semantic_validator: Validator
    answer: Answer
    css: str
    mock_factory: MockFactory
    # Declarative templates share callback source. Include their validated
    # settings (and any pinned assets) in the owning registry fingerprint.
    configuration_digest: str = ""


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON field: {key}")
        result[key] = value
    return result


def _json_object(payload: str | Mapping[str, Any]) -> JsonObject:
    try:
        if isinstance(payload, str):
            value = json.loads(payload, object_pairs_hook=_reject_duplicate_keys,
                               parse_constant=lambda value: (_ for _ in ()).throw(
                                   ValueError(f"Invalid JSON constant: {value}")))
        elif isinstance(payload, Mapping):
            # A JSON round-trip rejects Python-only values and makes a private
            # copy so a caller cannot change data during validation/rendering.
            value = json.loads(json.dumps(payload, allow_nan=False))
        else:
            raise ValueError("A JSON object is required")
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise StudioError("invalid_block_json", "This block is not valid JSON.",
                          details=(str(exc),)) from exc
    if not isinstance(value, dict):
        raise StudioError("invalid_block_json", "This block must be a JSON object.")
    return value


def _escape_strings(value: Any) -> Any:
    if isinstance(value, str):
        return html.escape(value, quote=True)
    if isinstance(value, list):
        return [_escape_strings(item) for item in value]
    if isinstance(value, dict):
        return {key: _escape_strings(item) for key, item in value.items()}
    return value


class _PassiveHtmlCheck(HTMLParser):
    """Fail closed on active markup; static layout HTML/SVG remains allowed."""

    _forbidden = frozenset({
        "script", "iframe", "object", "embed", "form", "input", "button",
        "link", "meta", "style", "base", "applet", "audio", "video",
    })
    _url_attributes = frozenset({"href", "src", "srcset", "action", "formaction", "xlink:href"})

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._forbidden:
            raise ValueError(f"Active HTML tag is not allowed: {tag}")
        for name, value in attrs:
            if (tag == "use" and name == "href" and isinstance(value, str)
                    and re.fullmatch(r"#[A-Za-z][A-Za-z0-9_-]*", value)):
                # Versioned icon sprites are local SVG fragments, never URLs.
                continue
            if (tag == "img" and name == "src" and isinstance(value, str)
                    and len(value) <= 16_000_000
                    and re.fullmatch(r"data:image/png;base64,[A-Za-z0-9+/]+={0,2}", value)):
                # V2 picture renderers inject only normalized, immutable PNG
                # bytes. Network URLs, paths, SVG data and arbitrary data
                # media types remain forbidden.
                continue
            if name.startswith("on") or name in self._url_attributes or name == "style":
                raise ValueError(f"Dynamic HTML attribute is not allowed: {name}")

    handle_startendtag = handle_starttag


class BlockRegistry:
    """Validated, ordered block collection owned by one category version."""

    def __init__(self, definitions: tuple[BlockDefinition, ...] | list[BlockDefinition],
                 *, supported_trims: tuple[str, ...] = ("6x9", "8.5x11")):
        if not definitions:
            raise ValueError("a new category needs at least one block definition")
        if (not isinstance(supported_trims, tuple) or not supported_trims
                or any(not isinstance(trim, str) or not trim for trim in supported_trims)
                or len(set(supported_trims)) != len(supported_trims)):
            raise ValueError("supported trims must be a nonempty tuple of unique names")
        entries: dict[str, BlockDefinition] = {}
        orders: set[int] = set()
        validators: dict[str, Draft202012Validator] = {}
        for item in definitions:
            if not isinstance(item, BlockDefinition):
                raise ValueError("blocks must be BlockDefinition objects")
            if not isinstance(item.id, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", item.id):
                raise ValueError("block IDs must be lowercase ASCII slugs")
            if type(item.order) is not int or item.order < 0:
                raise ValueError(f"block {item.id} needs a nonnegative integer order")
            if item.id in entries:
                raise ValueError(f"duplicate block ID: {item.id}")
            if item.order in orders:
                raise ValueError(f"duplicate block order: {item.order}")
            if not isinstance(item.prompt_contract, str) or not item.prompt_contract.strip():
                raise ValueError(f"block {item.id} has no prompt contract")
            if not isinstance(item.css, str) or not item.css.strip() or "</style" in item.css.lower():
                raise ValueError(f"block {item.id} needs safe, nonempty CSS")
            if (not isinstance(item.configuration_digest, str)
                    or (item.configuration_digest and not re.fullmatch(
                        r"[0-9a-f]{64}", item.configuration_digest))):
                raise ValueError(f"block {item.id} has an invalid configuration digest")
            for name in ("renderer", "budget", "semantic_validator", "answer", "mock_factory"):
                if not callable(getattr(item, name)):
                    raise ValueError(f"block {item.id} has no {name} capability")
            if not isinstance(item.schema, Mapping) or item.schema.get("type") != "object":
                raise ValueError(f"block {item.id} needs an object JSON schema")
            try:
                schema = copy.deepcopy(dict(item.schema))
                Draft202012Validator.check_schema(schema)
            except Exception as exc:
                raise ValueError(f"block {item.id} has an invalid JSON schema: {exc}") from exc
            entries[item.id] = item
            orders.add(item.order)
            validators[item.id] = Draft202012Validator(schema)
        self._definitions = tuple(sorted(entries.values(), key=lambda item: item.order))
        self._by_id = entries
        self._validators = validators
        self.supported_trims = supported_trims
        # A definition that merely supplies callables is insufficient: check
        # that its representative payload works end-to-end before any book is
        # created. Real pages are still validated again at acceptance/build.
        for item in self._definitions:
            try:
                sample = self.mock(item.id)
                self.render(item.id, sample)
                self.answer(item.id, sample)
                for trim in supported_trims:
                    self.budget(item.id, sample, trim)
            except Exception as exc:
                raise ValueError(f"block {item.id} failed its startup self-test: {exc}") from exc
        # Reject unpinnable callback implementations before they can be used
        # for a project; this digest is stored by the owning category runtime.
        self.fingerprint()

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(item.id for item in self._definitions)

    @property
    def css(self) -> str:
        return "\n".join(item.css for item in self._definitions)

    @property
    def prompt_contracts(self) -> str:
        return "\n\n".join(f"{item.id}: {item.prompt_contract}" for item in self._definitions)

    def fingerprint(self) -> str:
        """Hash contracts and callback source so edits require a new version.

        Paths are intentionally omitted from the digest so moving an unchanged
        installation does not make an existing project unreadable. Imported
        helper modules used by callbacks must be kept in the category's own
        versioned module or pinned separately by its runtime.
        """
        records = []
        for item in self._definitions:
            callbacks = []
            for name in ("renderer", "budget", "semantic_validator", "answer", "mock_factory"):
                callback = getattr(item, name)
                try:
                    source_file = inspect.getsourcefile(callback)
                except (TypeError, OSError):
                    source_file = None
                if source_file is None:
                    source_file = inspect.getsourcefile(type(callback))
                if source_file is None:
                    raise ValueError(f"block {item.id} {name} has no inspectable source")
                with open(source_file, "rb") as source:
                    source_hash = hashlib.sha256(source.read()).hexdigest()
                callbacks.append({
                    "name": name,
                    "module": getattr(callback, "__module__", type(callback).__module__),
                    "qualname": getattr(callback, "__qualname__", type(callback).__qualname__),
                    "source_sha256": source_hash,
                })
            record = {
                "id": item.id,
                "order": item.order,
                "schema": item.schema,
                "prompt_contract": item.prompt_contract,
                "css": item.css,
                "callbacks": callbacks,
            }
            # Keep the prior digest for existing callback-defined categories.
            # Guided definitions always provide this additional pin.
            if item.configuration_digest:
                record["configuration_digest"] = item.configuration_digest
            records.append(record)
        try:
            manifest = json.dumps({"blocks": records, "supported_trims": self.supported_trims},
                                  sort_keys=True, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError("block definitions are not JSON-serializable") from exc
        return hashlib.sha256(manifest.encode("utf-8")).hexdigest()

    def definition(self, block_id: str) -> BlockDefinition:
        try:
            return self._by_id[block_id]
        except (KeyError, TypeError):
            raise StudioError("unsupported_block", f"Block type '{block_id}' is not installed.") from None

    def validate(self, block_id: str, payload: str | Mapping[str, Any]) -> JsonObject:
        item = self.definition(block_id)
        data = _json_object(payload)
        errors = sorted(self._validators[item.id].iter_errors(data),
                        key=lambda error: (tuple(str(part) for part in error.absolute_path), error.message))
        if errors:
            first = errors[0]
            path = ".".join(str(part) for part in first.absolute_path) or "block"
            raise StudioError("block_schema_error", f"The {block_id} block has invalid content.",
                              details=(f"{path}: {first.message}",))
        try:
            item.semantic_validator(copy.deepcopy(data))
        except StudioError:
            raise
        except (ValueError, TypeError, AssertionError) as exc:
            raise StudioError("block_semantics_error", f"The {block_id} block is not answerable.",
                              details=(str(exc),)) from exc
        return data

    def render(self, block_id: str, payload: str | Mapping[str, Any]) -> str:
        item = self.definition(block_id)
        data = self.validate(block_id, payload)
        markup = item.renderer(_escape_strings(data))
        if not isinstance(markup, str):
            raise StudioError("block_render_error", f"The {block_id} renderer did not return HTML.")
        try:
            parser = _PassiveHtmlCheck()
            parser.feed(markup)
            parser.close()
        except ValueError as exc:
            raise StudioError("block_render_error", f"The {block_id} renderer produced unsafe HTML.",
                              details=(str(exc),)) from exc
        return f'<section data-extension-block="{block_id}">{markup}</section>'

    def budget(self, block_id: str, payload: str | Mapping[str, Any], trim: str) -> float:
        item = self.definition(block_id)
        data = self.validate(block_id, payload)
        value = item.budget(data, trim)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise StudioError("block_budget_error", f"The {block_id} block has an invalid page budget.")
        return float(value)

    def answer(self, block_id: str, payload: str | Mapping[str, Any]) -> str:
        item = self.definition(block_id)
        data = self.validate(block_id, payload)
        value = item.answer(data)
        if not isinstance(value, str):
            raise StudioError("block_answer_error", f"The {block_id} block has no text answer.")
        return value

    def mock(self, block_id: str) -> JsonObject:
        item = self.definition(block_id)
        return self.validate(block_id, item.mock_factory())
