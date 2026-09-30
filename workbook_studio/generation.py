"""Resumable API generation through the same boundary as manual answers.

The provider returns text only. It never writes a book artifact; ManagedStages
is the sole authority for accepting and publishing model output.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable, Protocol

from kidsbook import config as C

from .models import GenerationMode, Stage, StageState, StudioError
from .service import WorkbookService


@dataclass(frozen=True)
class ProviderReply:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0


class TextProvider(Protocol):
    def generate(self, prompt: str, *, model: str, max_tokens: int,
                 temperature: float) -> ProviderReply: ...


class AnthropicProvider:
    """Optional network adapter; imported only when automatic mode runs."""

    def __init__(self, api_key: str):
        try:
            from anthropic import Anthropic
        except ImportError:
            raise StudioError(
                "api_not_installed", "Automatic generation is not installed yet.",
                details=("Run Install Workbook Studio.cmd again.",),
            ) from None
        self.client = Anthropic(api_key=api_key, timeout=180.0, max_retries=2)

    def generate(self, prompt: str, *, model: str, max_tokens: int,
                 temperature: float) -> ProviderReply:
        try:
            response = self.client.messages.create(
                model=model,
                max_tokens=max_tokens,
                temperature=temperature,
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception as exc:
            # SDK errors may include request headers or other private data in
            # their representation. Keep the UI/log error deliberately generic.
            name = type(exc).__name__
            if name in ("AuthenticationError", "PermissionDeniedError"):
                message = "The API key was rejected. Check it in API settings."
            elif name == "RateLimitError":
                message = "The provider is rate-limiting requests. Wait, then resume."
            elif name in ("APITimeoutError", "APIConnectionError"):
                message = "The provider could not be reached. Check your connection and resume."
            else:
                message = "The provider could not generate this step. Resume later."
            raise StudioError("api_request_failed", message) from None
        text = "".join(
            block.text for block in response.content
            if getattr(block, "type", None) == "text"
        )
        if not text.strip():
            raise StudioError(
                "empty_api_response", "The provider returned no text. Resume to try again."
            )
        usage = response.usage
        return ProviderReply(
            text,
            int(getattr(usage, "input_tokens", 0) or 0),
            int(getattr(usage, "output_tokens", 0) or 0),
        )


class WindowsCredentialStore:
    """Keep API keys out of project files, browser storage, and process args."""

    SERVICE = "Workbook Studio Anthropic API"
    USER = "default"

    def _keyring(self):
        try:
            import keyring
            from keyring.backends.Windows import WinVaultKeyring
        except ImportError:
            raise StudioError(
                "credential_store_unavailable",
                "Secure API key storage is not installed.",
                details=("Run Install Workbook Studio.cmd again.",),
            ) from None
        if not isinstance(keyring.get_keyring(), WinVaultKeyring):
            raise StudioError(
                "credential_store_unavailable",
                "Windows Credential Manager is unavailable on this PC.",
                details=("Automatic mode needs secure Windows key storage.",),
            )
        return keyring

    def _service(self, provider: str | None) -> str:
        # Anthropic keeps its original entry, so keys saved before still work.
        return self.SERVICE if provider in (None, "anthropic") else f"Workbook Studio {provider} API"

    def get(self, provider: str | None = None) -> str | None:
        try:
            return self._keyring().get_password(self._service(provider), self.USER)
        except StudioError:
            raise
        except Exception:
            raise StudioError(
                "credential_store_unavailable", "The saved API key could not be read."
            ) from None

    def set(self, key: str, provider: str | None = None) -> None:
        if not isinstance(key, str) or not key.strip() or len(key) > 4096:
            raise StudioError("invalid_api_key", "Enter a valid API key.")
        try:
            self._keyring().set_password(self._service(provider), self.USER, key.strip())
        except StudioError:
            raise
        except Exception:
            raise StudioError(
                "credential_store_unavailable", "The API key could not be saved securely."
            ) from None


_LIMITS = {
    Stage.BLOCKS: (C.MODEL_PLAN, 2000, 0.6),
    Stage.PLAN: (C.MODEL_PLAN, 16000, 0.7),
    Stage.INTRO: (C.MODEL_CONTENT, 1500, 0.6),
    Stage.CONTENT: (C.MODEL_CONTENT, 8000, 0.6),
}


def run_generation(
    service: WorkbookService,
    project_id: str,
    selected: str,
    provider: TextProvider,
    *,
    cancel: threading.Event | None = None,
    progress: Callable[[str, str, int, int, int, int], None] | None = None,
) -> None:
    """Run a selected step or whole book; accepted artifacts are resume points.

    Progress callback receives step, message, completed, total, input tokens,
    and output tokens. Token counts are for this invocation only.
    """
    allowed = {"all", "blocks", "plan", "intro", "content", "build"}
    if selected not in allowed:
        raise StudioError("unsupported_stage", "Choose a valid generation step.")
    snapshot = service.snapshot(project_id)
    if not snapshot.managed or snapshot.generation_mode != GenerationMode.API:
        raise StudioError(
            "api_mode_required", "This book was set up for manual ChatGPT mode."
        )
    if cancel is None:
        cancel = threading.Event()
    if progress is None:
        progress = lambda *_: None
    usage_in = usage_out = completed = 0
    category = service._category_for_project(project_id)
    total_batches = next(s.total for s in snapshot.stages if s.stage == Stage.CONTENT)
    stages = ([Stage.BLOCKS, Stage.PLAN, Stage.INTRO, Stage.CONTENT, Stage.BUILD]
              if selected == "all" else [Stage(selected)])
    total = sum(total_batches if s == Stage.CONTENT else 1 for s in stages)

    def check_cancel() -> None:
        if cancel.is_set():
            raise StudioError("generation_cancelled", "Generation stopped. Saved work is safe.")

    def emit(step: Stage, message: str) -> None:
        progress(step.value, message, completed, total, usage_in, usage_out)

    def generate_one(stage: Stage, batch: int | None = None) -> None:
        nonlocal usage_in, usage_out, completed
        check_cancel()
        label = f"content batch {batch} of {total_batches}" if batch else stage.value
        prompt = service.get_prompt(project_id, stage, batch_number=batch)
        model, max_tokens, temperature = (
            category.runtime.generation_settings(stage)
            if category.runtime is not None else _LIMITS[stage]
        )
        last_error = None
        for attempt in range(3):
            check_cancel()
            emit(stage, f"Generating {label}" + (f" (correction {attempt})" if attempt else "") + "…")
            message = prompt if not last_error else (
                prompt + "\n\nYour previous answer failed these checks:\n"
                + "\n".join(last_error.details or (last_error.message,))
                + "\nReturn the COMPLETE corrected JSON only."
            )
            reply = provider.generate(
                message, model=model, max_tokens=max_tokens,
                temperature=temperature if not last_error else 0.4,
            )
            usage_in += reply.input_tokens
            usage_out += reply.output_tokens
            emit(stage, f"Checking {label}…")
            check_cancel()
            try:
                service.accept_response(
                    project_id, stage, reply.text, batch_number=batch,
                )
            except StudioError as exc:
                if exc.code not in ("invalid_json", "invalid_response"):
                    raise
                last_error = exc
                if attempt == 2:
                    raise StudioError(
                        "api_answer_invalid",
                        f"The provider could not produce a valid {label} after three tries.",
                        details=exc.details or (exc.message,), stage=stage,
                    ) from None
                continue
            completed += 1
            emit(stage, f"Saved {label}.")
            return

    for stage in stages:
        check_cancel()
        current = service.snapshot(project_id)
        state = next(s.state for s in current.stages if s.stage == stage)
        if stage == Stage.BUILD:
            if state == StageState.COMPLETE and selected == "all":
                completed += 1
                emit(stage, "The verified PDF is already ready.")
                continue
            service.validate_build(project_id)
            emit(stage, "Checking the layout and making the print PDF…")
            service.build_pdf(
                project_id,
                progress=lambda step, message: emit(stage, message),
            )
            completed += 1
            emit(stage, "Print-ready PDF saved.")
        elif stage == Stage.CONTENT:
            done = set(current.completed_batches)
            for batch in range(1, total_batches + 1):
                if batch in done:
                    completed += 1
                    emit(stage, f"Batch {batch} is already saved.")
                else:
                    generate_one(stage, batch)
        elif state in (StageState.COMPLETE, StageState.SKIPPED):
            completed += 1
            emit(stage, f"{stage.value.title()} is already saved.")
        else:
            generate_one(stage)
