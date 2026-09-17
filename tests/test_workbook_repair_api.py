"""Overflow-repair routes are local, guarded, and unavailable during jobs."""
from __future__ import annotations

import threading
import urllib.request
from types import SimpleNamespace

from test_workbook_webapp import request, running_app
from workbook_studio import BookSpec, StudioError, WorkbookService


def _create_book(root):
    service = WorkbookService(root)
    return service.create_project(BookSpec(
        niche="number sense", title="Repair API Book", author="A. Author",
        audience="ages 7-9", pages=24, year=2026,
    ))


def test_repair_routes_require_a_report_and_protect_writes(tmp_path, monkeypatch):
    root = tmp_path / "books"
    created = _create_book(root)
    report = {"pages": [57, 63], "batches": [{"batch_number": 7}]}
    current = {"report": None}
    calls = []

    monkeypatch.setattr(
        WorkbookService, "overflow_repair",
        lambda self, project: current["report"],
        raising=False,
    )

    def get_batch(self, project, batch_number):
        if current["report"] is None:
            raise StudioError("repair_unavailable", "There is no overflow repair to edit.")
        assert project == created.project_id
        assert batch_number == 7
        return {"batch_number": 7, "path": "content/batch-07.json",
                "text": '{"pages":[]}', "sha256": "a" * 64, "pages": [57, 63]}

    def revise(self, project, batch_number, text, expected_sha256):
        if current["report"] is None:
            raise StudioError("repair_unavailable", "There is no overflow repair to edit.")
        calls.append((project, batch_number, text, expected_sha256))
        if expected_sha256 == "b" * 64:
            raise StudioError("stale_repair", "Refresh the saved batch before editing.")
        if text == "not JSON":
            raise StudioError("invalid_json", "The revised batch is not valid JSON.")
        current["report"] = {"pages": [63], "batches": [{"batch_number": 7}]}
        return current["report"]

    monkeypatch.setattr(WorkbookService, "repair_batch", get_batch, raising=False)
    monkeypatch.setattr(WorkbookService, "revise_overflow_batch", revise, raising=False)

    with running_app(root) as base:
        token = request(base, "/api/session")[1]["token"]
        endpoint = f"/api/projects/{created.project_id}/repair/batches/7"
        status, result = request(base, f"/api/projects/{created.project_id}/repair")
        assert status == 200 and result == {"repair": None}
        with urllib.request.urlopen(base + f"/api/projects/{created.project_id}/repair") as response:
            assert response.headers["Cache-Control"] == "no-store"
        status, error = request(base, endpoint)
        assert status == 400 and error["error"]["code"] == "repair_unavailable"
        status, error = request(
            base, endpoint, method="POST",
            data={"text": "{}", "expected_sha256": "a" * 64}, token=token,
        )
        assert status == 400 and error["error"]["code"] == "repair_unavailable"

        current["report"] = report
        assert request(base, f"/api/projects/{created.project_id}/repair")[1] == {
            "repair": report,
        }
        assert request(base, endpoint)[1]["sha256"] == "a" * 64
        payload = {"text": '{"pages":[]}', "expected_sha256": "a" * 64}
        assert request(base, endpoint, method="POST", data=payload)[0] == 403
        assert request(
            base, endpoint, method="POST", data=payload, token=token,
            origin="https://untrusted.example",
        )[0] == 403
        assert request(
            base, endpoint, method="POST", data=payload, token=token,
            content_length=16_000_001,
        )[0] == 413
        status, error = request(
            base, endpoint, method="POST", data={"text": "{}"}, token=token,
        )
        assert status == 400 and error["error"]["code"] == "invalid_repair_request"
        status, error = request(
            base, endpoint, method="POST",
            data={"text": "not JSON", "expected_sha256": "a" * 64}, token=token,
        )
        assert status == 400 and error["error"]["code"] == "invalid_json"
        status, error = request(
            base, endpoint, method="POST",
            data={"text": "{}", "expected_sha256": "b" * 64}, token=token,
        )
        assert status == 409 and error["error"]["code"] == "stale_repair"
        status, result = request(base, endpoint, method="POST", data=payload, token=token)
        assert status == 200 and result == {"repair": current["report"]}
        assert calls[-1] == (created.project_id, 7, payload["text"], "a" * 64)


def test_repair_rejects_revision_while_build_is_queued_or_running(tmp_path, monkeypatch):
    root = tmp_path / "books"
    created = _create_book(root)
    release = threading.Event()
    calls = []

    monkeypatch.setattr(WorkbookService, "validate_build", lambda self, project: None)

    def slow_build(self, project, progress=None):
        progress("render", "Fitting pages.")
        release.wait(timeout=5)
        return SimpleNamespace(warnings=[])

    monkeypatch.setattr(WorkbookService, "build_pdf", slow_build)
    monkeypatch.setattr(
        WorkbookService, "revise_overflow_batch",
        lambda self, *args: calls.append(args), raising=False,
    )
    try:
        with running_app(root) as base:
            token = request(base, "/api/session")[1]["token"]
            assert request(
                base, f"/api/projects/{created.project_id}/build", method="POST",
                token=token,
            )[0] == 200
            status, error = request(
                base, f"/api/projects/{created.project_id}/repair/batches/1",
                method="POST", token=token,
                data={"text": "{}", "expected_sha256": "a" * 64},
            )
            assert status == 409 and error["error"]["code"] == "repair_busy"
            assert calls == []
    finally:
        release.set()
