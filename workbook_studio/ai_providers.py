"""Which AI writes automatic books: Anthropic, or any "OpenAI-compatible" API.

NVIDIA, Google Gemini, OpenRouter, Groq, OpenAI and a local Ollama all accept
the same chat request, so one small adapter covers them.  The choice (provider,
model, address) is kept in ``.studio/ai-settings.json`` next to the books; the
key itself stays in Windows Credential Manager, one entry per provider.

Whatever the provider, it only returns text: every answer still goes through
the same checks as a pasted one before anything is saved.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path

from .models import StudioError
from .storage import atomic_write_json

SETTINGS = ".studio/ai-settings.json"

# Model names change often; each one is only a suggestion the user can edit.
PROVIDERS: dict[str, dict] = {
    "anthropic": {"label": "Anthropic (Claude)", "base_url": "", "model": "",
                  "key_url": "https://console.anthropic.com/settings/keys", "needs_key": True,
                  "note": "Best results. Studio picks the Claude models itself. Paid."},
    "nvidia": {"label": "NVIDIA", "base_url": "https://integrate.api.nvidia.com/v1",
               "model": "meta/llama-3.3-70b-instruct", "key_url": "https://build.nvidia.com",
               "needs_key": True, "note": "Free credits for testing, with limits."},
    "gemini": {"label": "Google Gemini",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "model": "gemini-2.5-flash", "key_url": "https://aistudio.google.com/apikey",
               "needs_key": True, "note": "Has a free tier, with daily limits."},
    "openrouter": {"label": "OpenRouter", "base_url": "https://openrouter.ai/api/v1",
                   "model": "openrouter/auto", "key_url": "https://openrouter.ai/keys",
                   "needs_key": True, "note": "Many models behind one key; some are free."},
    "groq": {"label": "Groq", "base_url": "https://api.groq.com/openai/v1",
             "model": "llama-3.3-70b-versatile", "key_url": "https://console.groq.com/keys",
             "needs_key": True, "note": "Very fast; has a free tier with limits."},
    "openai": {"label": "OpenAI (ChatGPT API)", "base_url": "https://api.openai.com/v1",
               "model": "gpt-4.1-mini", "key_url": "https://platform.openai.com/api-keys",
               "needs_key": True, "note": "Paid. Separate from a ChatGPT subscription."},
    "ollama": {"label": "Ollama (free, on this PC)", "base_url": "http://127.0.0.1:11434/v1",
               "model": "llama3.1", "key_url": "https://ollama.com/download",
               "needs_key": False, "note": "Free and private, but needs a strong PC."},
    "custom": {"label": "Other (OpenAI-compatible)", "base_url": "", "model": "",
               "key_url": "", "needs_key": True,
               "note": "Any service that offers an OpenAI-compatible chat API."},
}


def load(root: Path) -> dict:
    """The saved choice, or Anthropic when nothing was chosen yet."""
    try:
        data = json.loads((Path(root) / SETTINGS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}                    # a damaged settings file means "nothing chosen yet"
    provider = data.get("provider") if data.get("provider") in PROVIDERS else "anthropic"
    preset = PROVIDERS[provider]
    return {"provider": provider,
            "model": str(data.get("model") or preset["model"]),
            "base_url": str(data.get("base_url") or preset["base_url"]).rstrip("/")}


def save(root: Path, provider: str, model: str = "", base_url: str = "") -> dict:
    if provider not in PROVIDERS:
        raise StudioError("invalid_provider", "Choose an AI provider from the list.")
    preset = PROVIDERS[provider]
    model = " ".join(str(model or "").split())[:200] or preset["model"]
    base_url = str(base_url or "").strip().rstrip("/") or preset["base_url"]
    if provider != "anthropic":
        if not model:
            raise StudioError("invalid_model", "Enter the model name from the provider's website.")
        if not re.match(r"^https?://[^\s/]+", base_url):
            raise StudioError("invalid_base_url",
                              "Enter the provider's API address, starting with https://")
    atomic_write_json(Path(root) / SETTINGS,
                      {"provider": provider, "model": model if provider != "anthropic" else "",
                       "base_url": base_url if provider != "anthropic" else ""})
    return load(root)


def get_key(store, provider: str) -> str | None:
    return store.get() if provider == "anthropic" else store.get(provider)


def set_key(store, provider: str, key: str) -> None:
    if provider == "anthropic":
        store.set(key)
    else:
        store.set(key, provider)


def ready(store, settings: dict) -> bool:
    """Whether automatic generation can start with the chosen provider."""
    if not PROVIDERS[settings["provider"]]["needs_key"]:
        return True
    try:
        return bool(get_key(store, settings["provider"]))
    except StudioError:
        return False


_THINKING = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def _clean(text: str) -> str:
    """The JSON part of an answer: no hidden reasoning, no chatter around it."""
    text = _THINKING.sub("", text).strip()
    if "```" in text or text.startswith(("{", "[")):
        return text
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if 0 <= start < end else text


class OpenAICompatibleProvider:
    """Sends one prompt to an OpenAI-style chat API and returns its text."""

    def __init__(self, base_url: str, api_key: str | None, model: str, *, label: str = "",
                 timeout: float = 300.0):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.key = api_key or ""
        self.model = model
        self.label = label or "The provider"
        self.timeout = timeout

    def _post(self, body: dict) -> dict:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        request = urllib.request.Request(self.url, data=json.dumps(body).encode("utf-8"),
                                         headers=headers, method="POST")
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def generate(self, prompt: str, *, model: str, max_tokens: int, temperature: float):
        from .generation import ProviderReply

        # The chosen model always wins: Studio's own model names are Claude's.
        body = {"model": self.model, "temperature": temperature, "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": prompt}]}
        data = None
        for _ in range(3):
            try:
                data = self._post(body)
                break
            except urllib.error.HTTPError as exc:
                try:
                    detail = exc.read().decode("utf-8", "replace")[:600]
                except Exception:
                    detail = ""
                lowered = detail.lower()
                if exc.code == 400 and "max_completion_tokens" in lowered and "max_tokens" in body:
                    body["max_completion_tokens"] = body.pop("max_tokens")
                    continue
                if exc.code == 400 and "token" in lowered and body.get("max_tokens", 0) > 4096:
                    body["max_tokens"] = 4096
                    continue
                if exc.code == 400 and "temperature" in lowered and "temperature" in body:
                    body.pop("temperature")
                    continue
                message = {401: "The API key was rejected. Check it in API settings.",
                           403: "The API key was rejected. Check it in API settings.",
                           404: "The provider does not know this model or address. Check "
                                "them in API settings.",
                           429: "The provider's limit was reached (free tiers have daily "
                                "limits). Wait, then resume."}.get(
                    exc.code, f"{self.label} could not generate this step. Resume later.")
                raise StudioError("api_request_failed", message,
                                  details=(f"HTTP {exc.code}",)) from None
            except (urllib.error.URLError, TimeoutError, OSError):
                raise StudioError("api_request_failed",
                                  f"{self.label} could not be reached. Check your connection "
                                  "(and that the program is running, for Ollama), then resume.") from None
            except ValueError:
                raise StudioError("api_request_failed",
                                  f"{self.label} sent an answer Studio could not read.") from None
        if data is None:
            raise StudioError("api_request_failed", f"{self.label} refused the request.")
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            text = ""
        text = _clean(text if isinstance(text, str) else "")
        if not text:
            raise StudioError("empty_api_response",
                              "The provider returned no text. Resume to try again.")
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        return ProviderReply(text, int(usage.get("prompt_tokens") or 0),
                             int(usage.get("completion_tokens") or 0))


def make_provider(settings: dict, key: str | None, anthropic_factory):
    if settings["provider"] == "anthropic":
        return anthropic_factory(key)
    preset = PROVIDERS[settings["provider"]]
    return OpenAICompatibleProvider(settings["base_url"], key, settings["model"],
                                    label=preset["label"])


def public(store, root: Path) -> dict:
    settings = load(root)
    configured = {}
    for provider, preset in PROVIDERS.items():
        if not preset["needs_key"]:
            configured[provider] = True
            continue
        try:
            configured[provider] = bool(get_key(store, provider))
        except (StudioError, TypeError):
            configured[provider] = False
    return {**settings, "configured": configured[settings["provider"]],
            "configured_by_provider": configured,
            "providers": [{"id": provider, **{key: preset[key] for key in
                                              ("label", "base_url", "model", "key_url",
                                               "needs_key", "note")}}
                          for provider, preset in PROVIDERS.items()]}
