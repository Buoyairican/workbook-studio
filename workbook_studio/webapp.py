"""Loopback-only browser interface for the local workbook service."""
from __future__ import annotations

import functools
import json
import secrets
import os
import threading
import uuid
from contextlib import asynccontextmanager
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.concurrency import run_in_threadpool

from .models import BookSpec, ProjectSnapshot, StudioError
from .generation import AnthropicProvider, WindowsCredentialStore, run_generation
from .service import WorkbookService


def _unfenced(payload: str) -> str:
    """Accept a package pasted with or without one surrounding Markdown fence."""
    payload = payload.strip()
    if payload.startswith("```") and payload.endswith("```"):
        lines = payload.splitlines()
        if len(lines) >= 3:
            payload = "\n".join(lines[1:-1]).strip()
    return payload


ASSETS = Path(__file__).resolve().parent / "web"


async def _limited_body(request: Request, maximum: int) -> bytes:
    """Read a request without trusting Content-Length or buffering past its cap."""
    value = bytearray()
    async for chunk in request.stream():
        if len(value) + len(chunk) > maximum:
            raise HTTPException(status_code=413, detail="The request is too large.")
        value.extend(chunk)
    return bytes(value)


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


def create_app(projects_root: Path, *, provider_factory=None, credential_store=None,
               registry=None) -> FastAPI:
    service = WorkbookService(projects_root, registry=registry)
    credential_store = credential_store or WindowsCredentialStore()
    provider_factory = provider_factory or AnthropicProvider
    token = secrets.token_urlsafe(32)
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="workbook-build")
    jobs: dict[str, dict] = {}
    cancellations: dict[str, threading.Event] = {}
    job_lock = threading.Lock()
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            with job_lock:
                for stop in cancellations.values():
                    stop.set()
            executor.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"],
    )
    app.mount("/assets", StaticFiles(directory=ASSETS), name="assets")

    @app.exception_handler(StudioError)
    async def studio_error(request: Request, exc: StudioError):
        status = 404 if exc.code == "project_not_found" else 400
        if exc.code in ("already_accepted", "stage_locked", "repair_busy", "stale_repair"):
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
            if (request.url.path.endswith("/answers") or "/answers/" in request.url.path
                    or "/repair/batches/" in request.url.path
                    or request.url.path.startswith("/api/library/")):
                try:
                    if request.url.path.startswith("/api/library/v2/title-pdfs"):
                        limit = 20 * 1024 * 1024
                    elif request.url.path.startswith("/api/library/v2/fonts"):
                        limit = 10 * 1024 * 1024
                    elif request.url.path.startswith("/api/library/pictures/bulk"):
                        # PNG bytes travel as base64 in one batch. Each image is
                        # independently capped and normalized by the picture store.
                        limit = 64 * 1024 * 1024
                    else:
                        limit = 4_000_000 if request.url.path.startswith("/api/library/") else 16_000_000
                    declared = int(request.headers.get("content-length", "0"))
                    if declared < 0:
                        return JSONResponse(status_code=400, content={"error": "Invalid request size."})
                    if declared > limit:
                        return JSONResponse(status_code=413, content={"error": "The request is too large."})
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

    @app.get("/api/definitions")
    def definitions():
        return service.public_definitions()

    @app.get("/api/library")
    def library():
        if service.guided_manager is None:
            raise StudioError("library_unavailable", "The Guided Library is unavailable in this session.")
        return JSONResponse(service.guided_manager.catalog(),
                            headers={"Cache-Control": "no-store"})

    @app.post("/api/library/{kind}")
    async def publish_library_definition(kind: str, request: Request):
        kind = {"icons": "icon", "blocks": "block", "categories": "category"}.get(kind, kind)
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Guided Library is unavailable in this session.")
        try:
            body = json.loads(await _limited_body(request, 1_000_000))
        except ValueError:
            raise StudioError("invalid_library_definition", "Check the definition and try again.") from None
        if (not isinstance(body, dict) or set(body) != {"id", "label", "spec"}
                or not isinstance(body["id"], str)
                or not isinstance(body["label"], str)
                or not isinstance(body["spec"], dict)):
            raise StudioError("invalid_library_definition", "Complete every required definition field.")
        try:
            record = await run_in_threadpool(
                manager.publish, kind, body["id"], body["label"], body["spec"],
            )
        except (ValueError, TypeError) as exc:
            raise StudioError("invalid_library_definition", "This definition needs correction.",
                              details=(str(exc),)) from None
        service.reload_guided_registry()
        return JSONResponse(record, headers={"Cache-Control": "no-store"})

    @app.post("/api/library/icons/bulk")
    async def publish_bulk_library_icons(request: Request):
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Guided Library is unavailable in this session.")
        try:
            body = json.loads(await _limited_body(request, 4_000_000))
        except ValueError:
            raise StudioError("invalid_bulk_icon", "The selected icons could not be read.") from None
        if (not isinstance(body, dict) or set(body) != {"files", "license", "attribution", "source"}
                or not isinstance(body.get("files"), list)):
            raise StudioError("invalid_bulk_icon", "Choose icons and complete their shared details.")
        result = await run_in_threadpool(
            manager.publish_bulk_icons, body["files"], license=body.get("license"),
            attribution=body.get("attribution"), source=body.get("source"),
        )
        service.reload_guided_registry()
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.post("/api/library/pictures/bulk")
    async def publish_bulk_library_pictures(request: Request):
        """Import transparent PNG workbook pictures as immutable assets."""
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        try:
            body = json.loads(await _limited_body(request, 64 * 1024 * 1024))
        except (ValueError, UnicodeError, json.JSONDecodeError):
            raise StudioError("invalid_bulk_picture", "The selected pictures could not be read.") from None
        if (not isinstance(body, dict)
                or set(body) != {"files", "license", "attribution", "source"}
                or not isinstance(body.get("files"), list)):
            raise StudioError(
                "invalid_bulk_picture",
                "Choose PNG pictures and complete their shared details.",
            )
        result = await run_in_threadpool(
            manager.publish_bulk_pictures,
            body["files"],
            license=body.get("license"),
            attribution=body.get("attribution"),
            source=body.get("source"),
        )
        service.reload_guided_registry()
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.get("/api/library/pictures/{definition_id}/{version}/preview")
    async def preview_library_picture(definition_id: str, version: int):
        """Return one verified normalized PNG without exposing storage paths."""
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        record = await run_in_threadpool(
            manager.format_store.get, "asset", definition_id, version,
        )
        spec = record.get("spec", {})
        if (spec.get("purpose") != "workbook-picture"
                or spec.get("media_type") != "image/png"):
            raise StudioError("picture_not_found", "That workbook picture is not available.")
        raw = await run_in_threadpool(
            manager.format_store.read_blob, "asset", definition_id, version,
        )
        return Response(
            content=raw,
            media_type="image/png",
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": "inline",
            },
        )

    @app.post("/api/library/pictures/{definition_id}/{version}/enabled")
    async def set_library_picture_enabled(definition_id: str, version: int,
                                          request: Request):
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        try:
            body = json.loads(await _limited_body(request, 256))
        except ValueError:
            raise StudioError("invalid_picture_state", "Choose enabled or disabled.") from None
        if (not isinstance(body, dict) or set(body) != {"enabled"}
                or type(body.get("enabled")) is not bool):
            raise StudioError("invalid_picture_state", "Choose enabled or disabled.")
        record = await run_in_threadpool(
            manager.set_picture_enabled,
            definition_id, version, body["enabled"],
        )
        service.reload_guided_registry()
        return JSONResponse(record, headers={"Cache-Control": "no-store"})

    @app.delete("/api/library/pictures/{definition_id}/{version}")
    async def delete_library_picture(definition_id: str, version: int):
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        removed = await run_in_threadpool(
            manager.delete_picture, definition_id, version,
        )
        service.reload_guided_registry()
        return JSONResponse({"removed": removed}, headers={"Cache-Control": "no-store"})

    @app.post("/api/library/blocks/import-package")
    async def import_block_package(request: Request):
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        try:
            body = json.loads(await _limited_body(request, 600_000))
        except ValueError:
            raise StudioError("invalid_block_package", "Paste one complete block package.") from None
        approved = body.get("approved_fingerprint") if isinstance(body, dict) else None
        if (not isinstance(body, dict)
                or set(body) - {"approved_fingerprint"} != {"package"}
                or not isinstance(body["package"], str)
                or (approved is not None and not isinstance(approved, str))):
            raise StudioError("invalid_block_package", "Paste one complete block package.")
        record = await run_in_threadpool(
            functools.partial(manager.publish_block_package, _unfenced(body["package"]),
                              approved_fingerprint=approved))
        service.reload_guided_registry()
        return JSONResponse(record, headers={"Cache-Control": "no-store"})

    @app.post("/api/library/blocks/preview")
    async def preview_block_package(request: Request):
        """Print-test a pasted package at every age and return its pictures."""
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        try:
            body = json.loads(await _limited_body(request, 600_000))
        except ValueError:
            raise StudioError("invalid_block_package", "Paste one complete block package.") from None
        if not isinstance(body, dict) or set(body) != {"package"} or not isinstance(body["package"], str):
            raise StudioError("invalid_block_package", "Paste one complete block package.")
        result = await run_in_threadpool(manager.preview_block_package, _unfenced(body["package"]))
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.post("/api/library/blocks/starter-pack")
    async def install_starter_blocks():
        """Add Studio's ready-made blocks, each after its own print test."""
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        result = await run_in_threadpool(manager.install_starter_blocks)
        service.reload_guided_registry()
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.post("/api/library/blocks/classic-pack")
    async def install_classic_blocks():
        """Add the original engine's classic blocks, each after its own print test."""
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        result = await run_in_threadpool(manager.install_classic_blocks)
        service.reload_guided_registry()
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.post("/api/library/blocks/{definition_id}/{version}/retest")
    async def retest_block_package(definition_id: str, version: int):
        """Re-run the private fit test without changing the saved block version."""
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        record = await run_in_threadpool(
            manager.retest_block_package, definition_id, version,
        )
        service.reload_guided_registry()
        return JSONResponse(record, headers={"Cache-Control": "no-store"})

    @app.post("/api/library/blocks/prompt")
    async def create_block_package_prompt(request: Request):
        from .block_lab import BlockPromptInputError, build_block_ai_prompt

        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        try:
            body = json.loads(await _limited_body(request, 16_000))
        except ValueError:
            raise StudioError("invalid_block_prompt_input", "Complete the Block Lab form.") from None
        expected = {"id", "label", "size", "goal", "trims"}
        if not isinstance(body, dict) or set(body) != expected or not isinstance(body.get("trims"), list):
            raise StudioError("invalid_block_prompt_input", "Complete the Block Lab form.")
        assets = manager.block_lab_assets()
        next_version = manager.store.next_version("block", body.get("id", ""))
        orders = [record.get("spec", {}).get("order") for record in manager.store.list("block")]
        next_order = max((value for value in orders if type(value) is int), default=99) + 1
        try:
            prompt = build_block_ai_prompt(
                block_id=body["id"], label=body["label"], size=body["size"],
                goal=body["goal"], trims=body["trims"],
                icons=[{key: item[key] for key in ("id", "version", "label", "keywords")
                        if key in item} for item in assets["icons"]],
                pictures=[{key: item[key] for key in ("id", "version", "label", "keywords")
                          if key in item} for item in assets.get("pictures", [])],
                fonts=[{key: item[key] for key in ("id", "version", "label", "keywords")
                        if key in item} for item in assets["fonts"]],
                version=next_version, order=next_order,
            )
        except BlockPromptInputError as exc:
            raise StudioError("invalid_block_prompt_input", exc.message,
                              details=(f"Field: {exc.field}",)) from None
        return JSONResponse(
            {"prompt": prompt, "version": next_version, "order": next_order,
             "icon_count": len(assets["icons"]),
             "picture_count": len(assets.get("pictures", [])),
             "font_count": len(assets["fonts"])},
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/library/v2/fonts")
    async def import_format_font(request: Request):
        """Import one raw, strictly validated static font for Book Format V2."""
        from .format_v2_assets import (
            AssetDependencyError, AssetValidationError, MAX_FONT_BYTES,
        )

        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        definition_id = request.query_params.get("id", "")
        label = request.query_params.get("label", "")
        raw = await _limited_body(request, MAX_FONT_BYTES)
        if len(raw) > MAX_FONT_BYTES:
            raise HTTPException(status_code=413, detail="The font is larger than 10 MiB.")
        try:
            record = await run_in_threadpool(
                manager.format_store.import_font, definition_id, label, raw,
            )
        except AssetValidationError as exc:
            raise StudioError("invalid_format_font", str(exc), details=(exc.code,)) from None
        except AssetDependencyError as exc:
            raise StudioError("font_validation_unavailable", str(exc),
                              details=(exc.dependency,)) from None
        return JSONResponse(record, headers={"Cache-Control": "no-store"})

    @app.post("/api/library/v2/title-pdfs")
    async def import_format_title_pdf(request: Request):
        """Import one raw, exact-trim, static PDF title page for Book Format V2."""
        from .format_v2_assets import AssetValidationError, MAX_TITLE_PDF_BYTES

        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        definition_id = request.query_params.get("id", "")
        label = request.query_params.get("label", "")
        trim = request.query_params.get("trim", "")
        raw = await _limited_body(request, MAX_TITLE_PDF_BYTES)
        if len(raw) > MAX_TITLE_PDF_BYTES:
            raise HTTPException(status_code=413, detail="The title PDF is larger than 20 MiB.")
        try:
            record = await run_in_threadpool(
                manager.format_store.import_title_pdf,
                definition_id, label, trim, raw,
            )
        except AssetValidationError as exc:
            raise StudioError("invalid_title_pdf", str(exc), details=(exc.code,)) from None
        return JSONResponse(record, headers={"Cache-Control": "no-store"})

    @app.post("/api/library/v2/formats")
    async def publish_format_v2(request: Request):
        """Validate and privately prove a complete Book Format before activation."""
        from .format_v2_schema import FormatV2ValidationError

        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        try:
            raw = await _limited_body(request, 1_000_000)
            body = json.loads(raw)
        except (ValueError, UnicodeError, json.JSONDecodeError):
            raise StudioError("invalid_book_format_v2", "Complete the Book Format wizard.") from None
        if (not isinstance(body, dict) or set(body) != {"id", "label", "spec"}
                or not isinstance(body.get("id"), str)
                or not isinstance(body.get("label"), str)
                or not isinstance(body.get("spec"), dict)):
            raise StudioError("invalid_book_format_v2", "Complete the Book Format wizard.")
        try:
            record = await run_in_threadpool(
                manager.publish_format_v2,
                body["id"], body["label"], body["spec"],
            )
        except FormatV2ValidationError as exc:
            raise StudioError(
                "invalid_book_format_v2",
                "This Book Format needs correction before it can be tested.",
                details=tuple(
                    f"{item.path}: {item.message}"
                    + (f" Hint: {item.hint}" if item.hint else "")
                    for item in exc.diagnostics
                ),
            ) from None
        service.reload_guided_registry()
        return JSONResponse(record, headers={"Cache-Control": "no-store"})

    @app.post("/api/library/v2/formats/{definition_id}/{version}/enabled")
    async def set_format_v2_enabled(definition_id: str, version: int,
                                    request: Request):
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        try:
            body = json.loads(await _limited_body(request, 256))
        except ValueError:
            raise StudioError("invalid_library_state", "Choose enabled or disabled.") from None
        if not isinstance(body, dict) or set(body) != {"enabled"} or type(body["enabled"]) is not bool:
            raise StudioError("invalid_library_state", "Choose enabled or disabled.")
        record = await run_in_threadpool(
            manager.set_format_v2_enabled,
            definition_id, version, body["enabled"],
        )
        service.reload_guided_registry()
        return JSONResponse(record, headers={"Cache-Control": "no-store"})

    @app.delete("/api/library/v2/formats/{definition_id}/{version}")
    async def delete_format_v2(definition_id: str, version: int):
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        removed = await run_in_threadpool(
            manager.delete_format_v2, definition_id, version,
        )
        service.reload_guided_registry()
        return JSONResponse(
            {"removed": removed}, headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/library/{kind}/{definition_id}/{version}/enabled")
    async def set_library_enabled(kind: str, definition_id: str, version: int,
                                  request: Request):
        kind = {"icons": "icon", "blocks": "block", "categories": "category"}.get(kind, kind)
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Guided Library is unavailable in this session.")
        try:
            body = json.loads(await _limited_body(request, 256))
        except ValueError:
            raise StudioError("invalid_library_state", "Choose enabled or disabled.") from None
        if not isinstance(body, dict) or set(body) != {"enabled"} or type(body["enabled"]) is not bool:
            raise StudioError("invalid_library_state", "Choose enabled or disabled.")
        try:
            record = await run_in_threadpool(
                manager.set_enabled, kind, definition_id, version, body["enabled"],
            )
        except (ValueError, TypeError) as exc:
            raise StudioError("invalid_library_definition", "This definition needs correction.",
                              details=(str(exc),)) from None
        service.reload_guided_registry()
        return JSONResponse(record, headers={"Cache-Control": "no-store"})

    @app.delete("/api/library/{kind}/{definition_id}/{version}")
    def delete_library_definition(kind: str, definition_id: str, version: int):
        kind = {"icons": "icon", "blocks": "block", "categories": "category"}.get(kind, kind)
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Guided Library is unavailable in this session.")
        deleted = manager.delete(kind, definition_id, version)
        service.reload_guided_registry()
        return {"deleted": deleted}

    @app.get("/api/settings/anthropic-key")
    def key_status():
        return JSONResponse(
            {"configured": bool(credential_store.get())},
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/settings/anthropic-key")
    async def set_key(request: Request):
        try:
            body = json.loads(await _limited_body(request, 8192))
        except ValueError:
            raise StudioError("invalid_api_key", "Enter a valid API key.") from None
        if not isinstance(body, dict):
            raise StudioError("invalid_api_key", "Enter a valid API key.")
        credential_store.set(body.get("key"))
        return JSONResponse(
            {"configured": True}, headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/projects")
    async def create_project(request: Request):
        try:
            values = json.loads(await _limited_body(request, 65_536))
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

    @app.post("/api/projects/{project_id}/fork")
    async def fork_project(project_id: str, request: Request):
        try:
            body = json.loads(await _limited_body(request, 4096))
        except ValueError:
            raise StudioError("invalid_book_details", "Choose a category for the new version.") from None
        if (not isinstance(body, dict) or set(body) != {"category_id", "category_version"}
                or not isinstance(body["category_id"], str)
                or type(body["category_version"]) is not int):
            raise StudioError("invalid_book_details", "Choose a category for the new version.")
        return _snapshot_data(service.fork_project(
            project_id, body["category_id"], body["category_version"],
        ))

    @app.get("/api/projects/{project_id}/prompts/{stage}")
    def prompt(project_id: str, stage: str, batch_number: int | None = None):
        return {"prompt": service.get_prompt(
            project_id, stage, batch_number=batch_number,
        )}

    @app.post("/api/projects/{project_id}/answers/{stage}")
    async def accept(project_id: str, stage: str, request: Request,
                     batch_number: int | None = None):
        try:
            body = json.loads(await _limited_body(request, 16_000_000))
        except ValueError:
            raise StudioError("invalid_json", "Paste one complete JSON answer.") from None
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            raise StudioError("invalid_json", "Paste one complete JSON answer.")
        return _snapshot_data(service.accept_response(
            project_id, stage, body["text"], batch_number=batch_number,
        ))

    @app.get("/api/projects/{project_id}/repair")
    def repair_report(project_id: str):
        return JSONResponse(
            {"repair": service.overflow_repair(project_id)},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/projects/{project_id}/repair/batches/{batch_number}")
    def repair_batch(project_id: str, batch_number: int):
        return JSONResponse(
            service.repair_batch(project_id, batch_number),
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/projects/{project_id}/repair/batches/{batch_number}")
    async def revise_repair_batch(project_id: str, batch_number: int,
                                  request: Request):
        try:
            body = json.loads(await _limited_body(request, 16_000_000))
        except ValueError:
            raise StudioError(
                "invalid_repair_request", "Paste one complete JSON batch and try again.",
            ) from None
        if (not isinstance(body, dict) or not isinstance(body.get("text"), str)
                or not isinstance(body.get("expected_sha256"), str)):
            raise StudioError(
                "invalid_repair_request", "Paste one complete JSON batch and try again.",
            )
        with job_lock:
            if any(job["project_id"] == project_id and job["state"] in (
                "queued", "running",
            ) for job in jobs.values()):
                raise StudioError(
                    "repair_busy", "Wait for the current job to finish before revising pages.",
                )
            report = service.revise_overflow_batch(
                project_id, batch_number, body["text"], body["expected_sha256"],
            )
        return JSONResponse(
            {"repair": report}, headers={"Cache-Control": "no-store"},
        )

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
                "error": None, "warnings": [], "completed": 0, "total": 1,
                "usage": {"input_tokens": 0, "output_tokens": 0},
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
                               "details": [], "stage": "build"},
                    )

        executor.submit(work)
        return {"job_id": job_id}

    @app.post("/api/projects/{project_id}/generate")
    async def start_generation(project_id: str, request: Request):
        try:
            body = json.loads(await _limited_body(request, 256))
        except ValueError:
            raise StudioError("unsupported_stage", "Choose a valid generation step.") from None
        selected = body.get("stage") if isinstance(body, dict) else None
        if selected not in ("all", "blocks", "plan", "intro", "content", "build"):
            raise StudioError("unsupported_stage", "Choose a valid generation step.")
        snapshot = service.snapshot(project_id)
        if not snapshot.managed or snapshot.generation_mode.value != "api":
            raise StudioError(
                "api_mode_required", "This book was set up for manual ChatGPT mode."
            )
        if selected != "build" and not credential_store.get():
            raise StudioError(
                "api_key_required", "Save an API key in API settings before generating."
            )
        with job_lock:
            for job_id, job in jobs.items():
                if job["project_id"] == project_id and job["state"] in (
                    "queued", "running",
                ):
                    return {"job_id": job_id}
            job_id = uuid.uuid4().hex
            stop = threading.Event()
            cancellations[job_id] = stop
            jobs[job_id] = {
                "project_id": project_id, "state": "queued",
                "step": "queued", "message": "Waiting to generate your book.",
                "error": None, "warnings": [], "completed": 0, "total": 0,
                "usage": {"input_tokens": 0, "output_tokens": 0},
            }

        def progress(step: str, message: str, completed: int, total: int,
                     input_tokens: int, output_tokens: int) -> None:
            with job_lock:
                jobs[job_id].update(
                    state="running", step=step, message=message,
                    completed=completed, total=total,
                    usage={"input_tokens": input_tokens,
                           "output_tokens": output_tokens},
                )

        def work() -> None:
            try:
                provider = None
                if selected != "build":
                    key = credential_store.get()
                    if not key:
                        raise StudioError("api_key_required", "The saved API key is missing.")
                    provider = provider_factory(key)
                run_generation(
                    service, project_id, selected, provider,
                    cancel=stop, progress=progress,
                )
                with job_lock:
                    jobs[job_id].update(
                        state="complete", step="complete",
                        message="Selected work is complete. Your answers are saved.",
                    )
            except StudioError as exc:
                with job_lock:
                    jobs[job_id].update(
                        state="cancelled" if exc.code == "generation_cancelled" else "error",
                        error=exc.as_dict(), message=exc.message,
                    )
            except Exception:
                with job_lock:
                    jobs[job_id].update(
                        state="error", message="Generation stopped unexpectedly.",
                        error={"code": "unexpected_error",
                               "message": "Generation stopped unexpectedly.",
                               "details": [], "stage": None},
                    )
            finally:
                with job_lock:
                    cancellations.pop(job_id, None)

        executor.submit(work)
        return {"job_id": job_id}

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str):
        with job_lock:
            if job_id not in jobs:
                raise HTTPException(status_code=404, detail="Job not found.")
            stop = cancellations.get(job_id)
            if stop and jobs[job_id]["state"] in ("queued", "running"):
                stop.set()
                jobs[job_id]["message"] = "Stopping after the current step…"
        return {"message": "Stop requested. Accepted work remains saved."}

    @app.get("/api/jobs/{job_id}")
    def job_status(job_id: str):
        with job_lock:
            if job_id not in jobs:
                raise HTTPException(status_code=404, detail="Job not found.")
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
