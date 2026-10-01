"""Loopback UI contracts: no cross-site writes and no unverified downloads."""
from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from types import SimpleNamespace

import uvicorn
from playwright.sync_api import sync_playwright

from kidsbook import mock
from kidsbook.workspace import Workspace
from workbook_studio import BookSpec, Stage, StudioError, WorkbookService
from workbook_studio.webapp import create_app
from workbook_studio.generation import ProviderReply


@contextmanager
def running_app(root, **app_options):
    listening = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listening.bind(("127.0.0.1", 0))
    listening.listen(16)
    port = listening.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(
        create_app(root, **app_options), host="127.0.0.1", port=port,
        log_level="error", access_log=False,
    ))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listening]}, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(base + "/api/session", timeout=0.5):
                break
        except OSError:
            time.sleep(0.025)
    else:
        server.should_exit = True
        thread.join(timeout=3)
        raise AssertionError("local Studio server did not start")
    try:
        yield base
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        listening.close()


def request(base, path, *, method="GET", data=None, token=None, origin=None,
            host=None, content_length=None):
    headers = {}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token is not None:
        headers["X-Studio-Token"] = token
    if origin is not None:
        headers["Origin"] = origin
    if host is not None:
        headers["Host"] = host
    if content_length is not None:
        headers["Content-Length"] = str(content_length)
    body = json.dumps(data).encode("utf-8") if data is not None else None
    outgoing = urllib.request.Request(
        base + path, data=body, method=method, headers=headers,
    )
    try:
        with urllib.request.urlopen(outgoing, timeout=10) as response:
            content = response.read()
            try:
                return response.status, json.loads(content) if content else {}
            except json.JSONDecodeError:
                return response.status, content.decode("utf-8")
    except urllib.error.HTTPError as error:
        content = error.read()
        try:
            return error.code, json.loads(content) if content else {}
        except json.JSONDecodeError:
            return error.code, content.decode("utf-8")


def ready_project(root, title="Resume Book", batches=3):
    service = WorkbookService(root)
    created = service.create_project(BookSpec(
        niche="number sense", title=title, author="A. Author",
        audience="ages 7-9", pages=24, year=2026,
    ))
    plan = mock.make_plan(
        "number sense", "7-9", 24, seed=37,
        blocks=Workspace(created.path).selection(),
    )
    service.accept_response(created.path, Stage.PLAN, plan)
    service.accept_response(
        created.path, Stage.INTRO, mock.write_intro("number sense", title),
    )
    pages = mock.write_pages(plan, "number sense", seed=41)
    for number in range(1, batches + 1):
        service.accept_response(
            created.path, Stage.CONTENT,
            {"pages": pages[(number - 1) * 8:number * 8]}, batch_number=number,
        )
    return created


def test_local_ui_security_and_manual_project_flow(tmp_path):
    with running_app(tmp_path / "books") as base:
        status, session = request(base, "/api/session")
        assert status == 200 and session["app"] == "workbook-studio"
        token = session["token"]
        values = {
            "niche": "number sense", "title": "Web Book", "author": "A. Author",
            "audience": "ages 7-9", "pages": 24, "year": 2026,
            "trim": "6x9", "generation_mode": "manual",
        }
        assert request(base, "/api/projects", method="POST", data=values)[0] == 403
        assert request(
            base, "/api/projects", method="POST", data=values, token=token,
            origin="https://untrusted.example",
        )[0] == 403
        assert request(base, "/api/projects", host="untrusted.example")[0] == 400

        status, created = request(
            base, "/api/projects", method="POST", data=values, token=token,
            origin=base,
        )
        assert status == 200
        assert created["id"] == "Web_Book"
        assert created["stages"][1]["state"] == "ready"
        assert created["completed_batches"] == []
        status, prompt = request(base, "/api/projects/Web_Book/prompts/plan")
        assert status == 200 and "number sense" in prompt["prompt"]
        status, error = request(
            base, "/api/projects/Web_Book/answers/plan", method="POST",
            data={"text": "not JSON"}, token=token,
        )
        assert status == 400 and error["error"]["code"] == "invalid_json"
        assert not (tmp_path / "books" / "Web_Book" / "plan.json").exists()
        status, _ = request(
            base, "/api/projects/Web_Book/answers/plan", method="POST",
            data={"text": "x"}, token=token, content_length=16_000_001,
        )
        assert status == 413
        assert not (tmp_path / "books" / "Web_Book" / "plan.json").exists()
        assert request(base, "/api/projects/Web_Book/pdf")[0] == 404
        assert request(base, "/api/projects/%2E%2E/pdf")[0] in (400, 404)


def test_legacy_project_cannot_accept_pasted_json(tmp_path):
    root = tmp_path / "books"
    legacy = root / "Old"
    legacy.mkdir(parents=True)
    (legacy / "meta.json").write_text('{"title":"Old"}', encoding="utf-8")
    with running_app(root) as base:
        token = request(base, "/api/session")[1]["token"]
        status, error = request(
            base, "/api/projects/Old/answers/intro", method="POST",
            data={"text": "{}"}, token=token,
        )
        assert status == 400 and error["error"]["code"] == "read_only_project"
        assert not (legacy / "intro.json").exists()


def test_browser_form_prompt_and_untrusted_title_are_safe(tmp_path):
    with running_app(tmp_path / "books") as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.goto(base)
            page.locator("#new-book").click()
            malicious_title = '<img src=x onerror=window.studioHacked=1>'
            page.locator('input[name="niche"]').fill("number sense")
            page.locator('input[name="title"]').fill(malicious_title)
            page.locator('input[name="author"]').fill("A. Author")
            page.locator('input[name="audience"]').fill("ages 7-9")
            page.locator('#book-form button[type="submit"]').click()
            page.locator("#stage-plan").wait_for()
            assert page.locator("h1").inner_text() == malicious_title
            assert page.locator("h1 img").count() == 0
            assert page.evaluate("window.studioHacked") is None
            page.locator('[data-stage="plan"]').click()
            page.wait_for_function(
                "document.querySelector('#prompt-plan').value.length > 100"
            )
            page.locator("#answer-plan").fill("not JSON")
            page.locator('[data-save="plan"]').click()
            page.locator("#error-plan").wait_for(state="visible")
            assert "not valid JSON" in page.locator("#error-plan").inner_text()
        finally:
            browser.close()


def test_background_build_is_serialized(tmp_path, monkeypatch):
    from workbook_studio.service import WorkbookService

    def fake_build(self, project, progress=None):
        progress("render", "Fitting pages.")
        time.sleep(0.2)
        progress("complete", "PDF ready.")
        return SimpleNamespace(warnings=[])

    monkeypatch.setattr(WorkbookService, "validate_build", lambda self, project: None)
    monkeypatch.setattr(WorkbookService, "build_pdf", fake_build)
    with running_app(tmp_path / "books") as base:
        token = request(base, "/api/session")[1]["token"]
        values = {
            "niche": "number sense", "title": "Job Book", "author": "A. Author",
            "audience": "ages 7-9", "pages": 24, "year": 2026,
        }
        request(base, "/api/projects", method="POST", data=values, token=token)
        first = request(base, "/api/projects/Job_Book/build", method="POST",
                        token=token)[1]["job_id"]
        second = request(base, "/api/projects/Job_Book/build", method="POST",
                         token=token)[1]["job_id"]
        assert first == second
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status, job = request(base, f"/api/jobs/{first}")
            if job["state"] == "complete":
                break
            time.sleep(0.025)
        assert status == 200 and job["state"] == "complete"


def test_complete_manual_book_through_browser(tmp_path):
    root = tmp_path / "books"
    with running_app(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(accept_downloads=True)
            page.goto(base)
            page.locator("#new-book").click()
            page.locator('input[name="niche"]').fill("number sense")
            page.locator('input[name="title"]').fill("Full UI Book")
            page.locator('input[name="author"]').fill("A. Author")
            page.locator('input[name="audience"]').fill("ages 7-9")
            page.locator('input[name="pages"]').fill("24")
            page.locator('#book-form button[type="submit"]').click()
            page.locator("#stage-plan").wait_for()

            project = root / "Full_UI_Book"
            plan = mock.make_plan(
                "number sense", "7-9", 24, seed=37,
                blocks=Workspace(project).selection(),
            )
            pages = mock.write_pages(plan, "number sense", seed=41)
            page.locator('[data-stage="plan"]').click()
            page.locator("#answer-plan").fill(json.dumps(plan))
            page.locator('[data-save="plan"]').click()
            page.locator("#stage-plan.complete").wait_for()

            page.locator('[data-stage="intro"]').click()
            page.locator("#answer-intro").fill(json.dumps(
                mock.write_intro("number sense", "Full UI Book")
            ))
            page.locator('[data-save="intro"]').click()
            page.locator("#stage-intro.complete").wait_for()

            page.locator('[data-stage="content"]').click()
            for number in range(1, 4):
                page.locator(f'[data-batch="{number}"].active').wait_for()
                page.locator("#answer-content").fill(json.dumps({
                    "pages": pages[(number - 1) * 8:number * 8],
                }))
                page.locator('[data-save="content"]').click()
                if number < 3:
                    page.locator(f'[data-batch="{number + 1}"].active').wait_for()
                else:
                    page.locator("#stage-content.complete").wait_for()
            page.locator('[data-stage="build"]').click()
            page.locator("#start-build").click()
            page.locator(".download-card").wait_for(timeout=45000)
            with page.expect_download() as download_info:
                page.get_by_role("link", name="Download PDF").click()
            download = download_info.value
            assert download.suggested_filename == "Full_UI_Book.pdf"
            assert download.path().is_file()
            assert (project / "out" / "builds").is_dir()
        finally:
            browser.close()


def test_browser_resume_marks_completed_batches(tmp_path):
    root = tmp_path / "books"
    created = ready_project(root, batches=1)
    with running_app(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(base)
            page.locator(f'[data-project="{created.project_id}"]').click()
            page.locator('[data-stage="content"]').click()
            page.locator('[data-batch="2"].active').wait_for()
            assert page.locator('[data-batch="1"].complete').count() == 1
            assert page.locator('#answer-content').count() == 1
            page.locator('[data-batch="1"]').click()
            assert page.locator('#answer-content').count() == 0
            assert "saved" in page.locator('#body-content').inner_text()
        finally:
            browser.close()


def test_interrupted_job_and_failed_job_allow_retry(tmp_path, monkeypatch):
    root = tmp_path / "books"
    created = ready_project(root)

    def fail_build(self, project, progress=None):
        raise StudioError("build_failed", "Simulated build error.", stage=Stage.BUILD)

    monkeypatch.setattr(WorkbookService, "build_pdf", fail_build)
    with running_app(root) as base, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(base)
            page.evaluate(
                "([id]) => sessionStorage.setItem('studio-job-' + id, 'missing-job')",
                [created.project_id],
            )
            page.locator(f'[data-project="{created.project_id}"]').click()
            page.locator('[data-stage="build"]').click()
            page.locator('#error-build').wait_for(state="visible")
            assert "interrupted" in page.locator('#error-build').inner_text()
            assert page.locator('#start-build').is_enabled()
            page.locator('#start-build').click()
            page.wait_for_function(
                "document.querySelector('#error-build').textContent.includes('Simulated build error')"
            )
            assert page.locator('#start-build').is_enabled()
        finally:
            browser.close()


def test_api_key_and_generation_use_secured_local_routes(tmp_path):
    root = tmp_path / "books"
    secret = "sk-test-not-a-real-key"

    class MemoryCredentials:
        key = None

        def get(self):
            return self.key

        def set(self, key):
            self.key = key

    class PlanProvider:
        def __init__(self, key):
            assert key == secret

        def generate(self, prompt, *, model, max_tokens, temperature):
            plan = mock.make_plan(
                "number sense", "7-9", 16, seed=37,
                blocks=Workspace(root / "API_Book").selection(),
            )
            return ProviderReply(json.dumps(plan), 11, 22)

    with running_app(
        root, credential_store=MemoryCredentials(), provider_factory=PlanProvider,
    ) as base:
        token = request(base, "/api/session")[1]["token"]
        assert request(base, "/api/settings/anthropic-key")[1] == {
            "configured": False,
        }
        assert request(
            base, "/api/settings/anthropic-key", method="POST",
            data={"key": secret},
        )[0] == 403
        assert request(
            base, "/api/settings/anthropic-key", method="POST",
            data={"key": secret}, token=token,
        )[1] == {"configured": True}
        values = {
            "niche": "number sense", "title": "API Book", "author": "A. Author",
            "audience": "ages 7-9", "pages": 16, "year": 2026,
            "generation_mode": "api",
        }
        assert request(
            base, "/api/projects", method="POST", data=values, token=token,
        )[0] == 200
        status, result = request(
            base, "/api/projects/API_Book/generate", method="POST",
            data={"stage": "plan"}, token=token,
        )
        assert status == 200
        job_id = result["job_id"]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status, job = request(base, f"/api/jobs/{job_id}")
            if job["state"] in ("complete", "error"):
                break
            time.sleep(0.025)
        assert status == 200 and job["state"] == "complete"
        assert job["usage"] == {"input_tokens": 11, "output_tokens": 22}
        assert (root / "API_Book" / "plan.json").is_file()
        assert secret not in json.dumps(job)
        assert secret not in (root / "API_Book" / "meta.json").read_text(
            encoding="utf-8"
        )


def test_an_unexpected_build_crash_shows_its_cause_and_keeps_the_trace(tmp_path, monkeypatch):
    from workbook_studio.service import WorkbookService

    def crash(self, project, progress=None):
        raise RuntimeError("The print browser closed before the PDF was saved")

    monkeypatch.setattr(WorkbookService, "validate_build", lambda self, project: None)
    monkeypatch.setattr(WorkbookService, "build_pdf", crash)
    root = tmp_path / "books"
    with running_app(root) as base:
        token = request(base, "/api/session")[1]["token"]
        values = {"niche": "number sense", "title": "Crash Book", "author": "A. Author",
                  "audience": "ages 7-9", "pages": 24, "year": 2026}
        request(base, "/api/projects", method="POST", data=values, token=token)
        job_id = request(base, "/api/projects/Crash_Book/build", method="POST", token=token)[1]["job_id"]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            job = request(base, f"/api/jobs/{job_id}")[1]
            if job["state"] == "error":
                break
            time.sleep(0.025)
    assert job["message"] == "The build stopped unexpectedly."
    details = "\n".join(job["error"]["details"])
    assert "RuntimeError: The print browser closed" in details and "last-error.txt" in details
    log = (root / "Crash_Book" / "out" / "last-error.txt").read_text(encoding="utf-8")
    assert "Traceback" in log and "RuntimeError" in log


def test_a_locked_pdf_asks_to_close_it_instead_of_crashing(tmp_path, monkeypatch):
    from workbook_studio.service import WorkbookService

    def locked(self, project, progress=None):
        raise PermissionError(13, "The process cannot access the file", "C:/books/out/book.pdf")

    monkeypatch.setattr(WorkbookService, "validate_build", lambda self, project: None)
    monkeypatch.setattr(WorkbookService, "build_pdf", locked)
    with running_app(tmp_path / "books") as base:
        token = request(base, "/api/session")[1]["token"]
        values = {"niche": "number sense", "title": "Locked Book", "author": "A. Author",
                  "audience": "ages 7-9", "pages": 24, "year": 2026}
        request(base, "/api/projects", method="POST", data=values, token=token)
        job_id = request(base, "/api/projects/Locked_Book/build", method="POST", token=token)[1]["job_id"]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            job = request(base, f"/api/jobs/{job_id}")[1]
            if job["state"] == "error":
                break
            time.sleep(0.025)
    assert job["error"]["code"] == "file_in_use"
    assert "book.pdf" in job["error"]["details"][0]
    assert "Close the PDF" in job["error"]["details"][1]
