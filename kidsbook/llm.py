"""Thin wrapper around the Messages API.

Two things happen here and nowhere else: the call, and turning a reply into
validated JSON. Retries are per batch and capped; there is no verification
loop and no regeneration loop.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

from . import config as C
from .schema import SchemaError, validate

_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.S)


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    by_model: dict[str, int] = field(default_factory=dict)

    def add(self, model: str, usage) -> None:
        self.calls += 1
        self.input_tokens += getattr(usage, "input_tokens", 0)
        self.output_tokens += getattr(usage, "output_tokens", 0)
        self.by_model[model] = self.by_model.get(model, 0) + 1

    def line(self) -> str:
        return (f"{self.calls} calls, {self.input_tokens} in / "
                f"{self.output_tokens} out tokens")


def extract_json(text: str) -> dict:
    """Models are told to return bare JSON; strip a fence anyway rather than
    burning a retry on punctuation."""
    cleaned = _FENCE.sub("", text.strip())
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            raise
        return json.loads(cleaned[start:end + 1])


class Client:
    def __init__(self, api_key: str | None = None, max_tokens: int = 8000):
        from anthropic import Anthropic  # imported lazily so --mock needs no key
        self._client = Anthropic(api_key=api_key) if api_key else Anthropic()
        self.max_tokens = max_tokens
        self.usage = Usage()

    def json_call(self, model: str, prompt: str, kind: str, *,
                  max_tokens: int | None = None, retries: int = C.MAX_BATCH_RETRIES,
                  temperature: float = 0.6, trim: str = C.DEFAULT_TRIM) -> dict:
        """One call, validated against `kind`. Retries only this call."""
        last: Exception | None = None
        for attempt in range(retries + 1):
            message = prompt if attempt == 0 else (
                prompt + f"\n\n## Previous attempt was rejected\n\n{last}\n\n"
                "Return corrected JSON only."
            )
            try:
                resp = self._client.messages.create(
                    model=model,
                    max_tokens=max_tokens or self.max_tokens,
                    temperature=temperature,
                    messages=[{"role": "user", "content": message}],
                )
                self.usage.add(model, resp.usage)
                text = "".join(b.text for b in resp.content if b.type == "text")
                data = extract_json(text)
                validate(kind, data, trim=trim)
                return data
            except (SchemaError, ValueError) as exc:
                last = exc
                if attempt < retries:
                    time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(
            f"{kind} call failed after {retries + 1} attempts: {last}"
        )
