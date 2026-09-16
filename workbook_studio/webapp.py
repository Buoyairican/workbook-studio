"""Loopback-only browser interface for the local workbook service."""
from __future__ import annotations

import secrets
import os
import threading
import uuid
from contextlib import asynccontextmanager
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .models import BookSpec, ProjectSnapshot, StudioError
from .service import WorkbookService


ASSETS = Path(__file__).resolve().parent / "web"


def _snapshot_data(project: ProjectSnapshot) -> dict:
    return {
        "id": project.project_id,
        "title": project.title,
        "author": project.author,
        "managed": project.managed,
        "generation_mode": project.generation_mode.value if project.generation_mode else None,
        "stages": [
            {"stage": stage.stage.value, "state": stage.state.value,
             "completed": stage.completed, "total": stage.total,
             "message": stage.message}
            for stage in project.stages
        ],
        "latest_pdf": bool(project.latest_pdf),
        "completed_batches": list(project.completed_batches),
    }


def create_app(projects_root: Path) -> FastAPI:
    service = WorkbookService(projects_root)
    token = secrets.token_urlsafe(32)
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="workbook-build")
    jobs: dict[str, dict] = {}
    job_lock = threading.Lock()
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            executor.shutdown(wait=False, cancel_futures=False)

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"],
    )
    app.mount("/assets", StaticFiles(directory=ASSETS), name="assets")

    @app.exception_handler(StudioError)
    async def studio_error(request: Request, exc: StudioError):
        status = 404 if exc.code == "project_not_found" else 400
        if exc.code in ("already_accepted", "stage_locked"):
            status = 409
        return JSONResponse(status_code=status, content={"error": exc.as_dict()})

    @app.middleware("http")
    async def local_request_guard(request: Request, call_next):
        if request.client and request.client.host not in ("127.0.0.1", "::1", "testclient"):
            return JSONResponse(status_code=403, content={"error": "Local access only."})
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            expected_origin = f"{request.url.scheme}://{request.headers.get('host')}"
            if origin and origin != expected_origin:
                return JSONResponse(status_code=403, content={"error": "Use the Studio window to make changes."})
            if request.headers.get("x-studio-token") != token:
                return JSONResponse(status_code=403, content={"error": "Reload Studio and try again."})
            if request.url.path.endswith("/answers") or "/answers/" in request.url.path:
                try:
                    if int(request.headers.get("content-length", "0")) > 16_000_000:
                        return JSONResponse(status_code=413, content={"error": "The answer is too large."})
                except ValueError:
                    return JSONResponse(status_code=400, content={"error": "Invalid request size."})
        return await call_next(request)

    @app.get("/")
    def home():
        return FileResponse(ASSETS / "index.html", media_type="text/html")

    @app.get("/api/session")
    def session():
        return JSONResponse(
            {"app": "workbook-studio", "token": token},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/projects")
    def projects():
        return {"projects": [_snapshot_data(project)
                             for project in service.list_projects()]}

    @app.post("/api/projects")
    async def create_project(request: Request):
        try:
            values = await request.json()
            if not isinstance(values, dict):
                raise ValueError("expected a book details object")
            allowed = set(BookSpec.__dataclass_fields__)
            spec = BookSpec(**{key: value for key, value in values.items()
                               if key in allowed})
        except (TypeError, ValueError) as exc:
            raise StudioError(
                "invalid_book_details", "Please check the book details and try again.",
                details=(str(exc),),
            ) from None
        return _snapshot_data(service.create_project(spec))

    @app.get("/api/projects/{project_id}")
    def project(project_id: str):
        return _snapshot_data(service.snapshot(project_id))

    @app.get("/api/projects/{project_id}/prompts/{stage}")
    def prompt(project_id: str, stage: str, batch_number: int | None = None):
        return {"prompt": service.get_prompt(
            project_id, stage, batch_number=batch_number,
        )}

    @app.post("/api/projects/{project_id}/answers/{stage}")
    async def accept(project_id: str, stage: str, request: Request,
                     batch_number: int | None = None):
        try:
            if len(await request.body()) > 16_000_000:
                raise HTTPException(status_code=413, detail="The answer is too large.")
            body = await request.json()
        except ValueError:
            raise StudioError("invalid_json", "Paste one complete JSON answer.") from None
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            raise StudioError("invalid_json", "Paste one complete JSON answer.")
        return _snapshot_data(service.accept_response(
            project_id, stage, body["text"], batch_number=batch_number,
        ))

    @app.post("/api/projects/{project_id}/build")
    def start_build(project_id: str):
        service.validate_build(project_id)
        with job_lock:
            for job_id, job in jobs.items():
                if job["project_id"] == project_id and job["state"] in (
                    "queued", "running",
                ):
                    return {"job_id": job_id}
            job_id = uuid.uuid4().hex
            jobs[job_id] = {
                "project_id": project_id, "state": "queued",
                "step": "queued", "message": "Waiting to build your workbook.",
                "error": None, "warnings": [],
            }

        def progress(step: str, message: str) -> None:
            with job_lock:
                jobs[job_id].update(state="running", step=step, message=message)

        def work() -> None:
            try:
                result = service.build_pdf(project_id, progress=progress)
                with job_lock:
                    jobs[job_id].update(
                        state="complete", step="complete", message="PDF ready to open.",
                        warnings=list(result.warnings),
                    )
            except StudioError as exc:
                with job_lock:
                    jobs[job_id].update(state="error", error=exc.as_dict(),
                                        message=exc.message)
            except Exception as exc:
                with job_lock:
                    jobs[job_id].update(
                        state="error", message="The build stopped unexpectedly.",
                        error={"code": "unexpected_error",
                               "message": "The build stopped unexpectedly.",
                               "details": [str(exc)], "stage": "build"},
                    )

        executor.submit(work)
        return {"job_id": job_id}

    @app.get("/api/jobs/{job_id}")
    def job_status(job_id: str):
        with job_lock:
            if job_id not in jobs:
                raise HTTPException(status_code=404, detail="Build job not found.")
            return dict(jobs[job_id])

    @app.get("/api/projects/{project_id}/pdf")
    def pdf(project_id: str):
        path = service.latest_pdf(project_id)
        if path is None:
            raise HTTPException(status_code=404, detail="No verified PDF is ready yet.")
        return FileResponse(
            path, media_type="application/pdf",
            filename=service.resolve_project(project_id).name + ".pdf",
        )

    @app.get("/api/projects/{project_id}/preview")
    def preview(project_id: str):
        path = service.latest_pdf(project_id)
        if path is None:
            raise HTTPException(status_code=404, detail="No verified preview is ready yet.")
        # HTML is generated by the deterministic renderer; serving it as a
        # download avoids script execution in the Studio application's origin.
        return FileResponse(
            path.with_name("book.html"), media_type="text/html",
            filename="book-preview.html",
        )

    @app.get("/api/projects/{project_id}/preview-inline")
    def preview_inline(project_id: str):
        path = service.latest_pdf(project_id)
        if path is None:
            raise HTTPException(status_code=404, detail="No verified preview is ready yet.")
        return FileResponse(
            path.with_name("book.html"), media_type="text/html",
            content_disposition_type="inline", filename="book-preview.html",
            headers={
                "Content-Security-Policy": (
                    "sandbox; default-src 'none'; style-src 'unsafe-inline'; "
                    "img-src 'self' data:; font-src data:"
                ),
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.post("/api/projects/{project_id}/open-folder")
    def open_output_folder(project_id: str):
        path = service.latest_pdf(project_id)
        if path is None:
            raise HTTPException(status_code=404, detail="No verified output folder is ready yet.")
        try:
            os.startfile(str(path.parent))
        except (AttributeError, OSError) as exc:
            raise StudioError(
                "open_folder_failed", "The output folder could not be opened.",
                details=(str(exc),),
            ) from None
        return {"message": "Output folder opened."}

    @app.post("/api/quit")
    def quit_studio():
        callback = getattr(app.state, "stop_server", None)
        if callback:
            threading.Timer(0.3, callback).start()
        return {"message": "Workbook Studio is closing. Your work is saved."}

    return app
