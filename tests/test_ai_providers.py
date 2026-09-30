"""Automatic books with any OpenAI-compatible AI (NVIDIA, Gemini, Groq, Ollama...)."""
from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from kidsbook import mock
from kidsbook.workspace import Workspace
from workbook_studio import StudioError
from workbook_studio.ai_providers import OpenAICompatibleProvider, load
from test_workbook_webapp import request, running_app


@contextmanager
def fake_ai(answer):
    """A local chat server; ``answer(body)`` returns (status, json) for each request."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append({"path": self.path, "auth": self.headers.get("Authorization"),
                         "body": body})
            status, data = answer(body)
            payload = json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1", seen
    finally:
        server.shutdown()


def _reply(text, prompt_tokens=7, completion_tokens=9):
    return 200, {"choices": [{"message": {"content": text}}],
                 "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens}}


def test_the_adapter_sends_the_chosen_model_and_returns_only_the_json():
    answer = lambda body: _reply('<think>plan the pages</think>Here it is: {"pages": []} Enjoy!')
    with fake_ai(answer) as (base, seen):
        reply = OpenAICompatibleProvider(base, "nv-key", "meta/llama").generate(
            "Write it.", model="claude-sonnet-5", max_tokens=6000, temperature=0.5)
    assert reply.text == '{"pages": []}' and (reply.input_tokens, reply.output_tokens) == (7, 9)
    assert seen[0]["path"] == "/v1/chat/completions" and seen[0]["auth"] == "Bearer nv-key"
    assert seen[0]["body"]["model"] == "meta/llama"
    assert seen[0]["body"]["messages"] == [{"role": "user", "content": "Write it."}]


def test_the_adapter_adapts_to_what_a_provider_accepts():
    def answer(body):
        if "max_tokens" in body:
            return 400, {"error": {"message": "Use max_completion_tokens instead."}}
        return _reply('{"ok": true}')
    with fake_ai(answer) as (base, seen):
        reply = OpenAICompatibleProvider(base, "k", "m").generate(
            "x", model="", max_tokens=6000, temperature=0.5)
    assert reply.text == '{"ok": true}' and seen[1]["body"]["max_completion_tokens"] == 6000


@pytest.mark.parametrize("status, words", [(401, "key was rejected"), (429, "limit was reached"),
                                           (404, "does not know this model")])
def test_provider_errors_are_explained_plainly(status, words):
    with fake_ai(lambda body: (status, {"error": "no"})) as (base, _):
        with pytest.raises(StudioError) as error:
            OpenAICompatibleProvider(base, "k", "m", label="NVIDIA").generate(
                "x", model="", max_tokens=100, temperature=0.5)
    assert words in error.value.message


def test_a_book_is_written_automatically_by_another_provider(tmp_path):
    root = tmp_path / "books"

    class MemoryCredentials:
        def __init__(self):
            self.keys = {}

        def get(self, provider=None):
            return self.keys.get(provider or "anthropic")

        def set(self, key, provider=None):
            self.keys[provider or "anthropic"] = key

    def never(key):
        raise AssertionError("the Anthropic adapter must not be used")

    def answer(body):
        plan = mock.make_plan("number sense", "7-9", 16, seed=37,
                              blocks=Workspace(root / "Other_AI_Book").selection())
        return _reply("```json\n" + json.dumps(plan) + "\n```", 30, 40)

    credentials = MemoryCredentials()
    with fake_ai(answer) as (ai_base, seen), running_app(
            root, credential_store=credentials, provider_factory=never) as base:
        token = request(base, "/api/session")[1]["token"]
        status, settings = request(base, "/api/settings/ai")
        assert status == 200 and settings["provider"] == "anthropic"
        assert {item["id"] for item in settings["providers"]} >= {"nvidia", "gemini", "ollama"}
        status, error = request(base, "/api/settings/ai", method="POST", token=token,
                                data={"provider": "custom", "base_url": ai_base, "model": "x"})
        assert status == 400                                    # a key is needed first
        status, settings = request(base, "/api/settings/ai", method="POST", token=token, data={
            "provider": "custom", "base_url": ai_base, "model": "my-model", "key": "other-key"})
        assert status == 200 and settings["configured"] and settings["model"] == "my-model"
        assert credentials.keys == {"custom": "other-key"}
        assert load(root)["base_url"] == ai_base
        assert "other-key" not in (root / ".studio" / "ai-settings.json").read_text("utf-8")

        values = {"niche": "number sense", "title": "Other AI Book", "author": "A. Author",
                  "audience": "ages 7-9", "pages": 16, "year": 2026, "generation_mode": "api"}
        assert request(base, "/api/projects", method="POST", data=values, token=token)[0] == 200
        status, result = request(base, "/api/projects/Other_AI_Book/generate", method="POST",
                                 data={"stage": "plan"}, token=token)
        assert status == 200
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            job = request(base, f"/api/jobs/{result['job_id']}")[1]
            if job["state"] in ("complete", "error"):
                break
            time.sleep(0.05)
    assert job["state"] == "complete", job
    assert job["usage"] == {"input_tokens": 30, "output_tokens": 40}
    assert seen[0]["body"]["model"] == "my-model" and seen[0]["auth"] == "Bearer other-key"
    assert (root / "Other_AI_Book" / "plan.json").is_file()
