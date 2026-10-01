"""Loopback-only browser interface for the local workbook service."""
from __future__ import annotations

import functools
import json
import secrets
import sys
import os
import threading
import time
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
    from . import code_version as versions

    started_version = versions.code_version()
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="workbook-build")
    jobs: dict[str, dict] = {}
    cancellations: dict[str, threading.Event] = {}
    job_lock = threading.Lock()
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        service.warm_up()      # check every book now, before the first click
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

    # Long Library work (print tests, activation, installing block packs) is
    # tracked here so it is safe to close or reload the Studio window while it
    # runs: the work, and the registry reload that makes its result visible,
    # finish in their worker thread even if the request that started them is
    # gone, and a reopened window can show what is still running.  Print tests
    # start a browser each, so they run one at a time, and the same job cannot
    # be started twice.
    library_tasks: dict[str, dict] = {}
    library_task_lock = threading.Lock()
    proof_gate = threading.Lock()

    async def library_task(key: str, label: str, work, done, *, progress: bool = False):
        """Run long Library work in the background; ``done`` may be a function
        of the result, and with ``progress`` the work gets a callback that
        updates the label the activity banner shows."""
        now = time.time()
        with library_task_lock:
            for old_key in [name for name, item in library_tasks.items()
                            if item["finished"] and now - item["finished"] > 1800]:
                del library_tasks[old_key]
            current = library_tasks.get(key)
            if current and current["state"] in ("waiting", "running"):
                raise StudioError(
                    "library_task_running",
                    f"{label} is still running in the background. Studio shows the "
                    "result here when it finishes; you can keep working meanwhile.")
            entry = {"key": key, "label": label, "state": "waiting", "message": "",
                     "started": now, "finished": None}
            library_tasks[key] = entry

        def finish(state: str, message: str) -> None:
            with library_task_lock:
                entry.update(state=state, message=message, finished=time.time())

        def run():
            with proof_gate:
                with library_task_lock:
                    entry["state"] = "running"
                try:
                    if progress:
                        def update(text: str) -> None:
                            with library_task_lock:
                                entry["label"] = text
                        result = work(update)
                    else:
                        result = work()
                except StudioError as exc:
                    finish("error", "\n".join((exc.message, *exc.details)))
                    raise
                except Exception as exc:
                    finish("error", f"{label} stopped: {exc}")
                    raise
                try:
                    service.reload_guided_registry()
                finally:
                    finish("complete", done(result) if callable(done) else done)
                return result

        return await run_in_threadpool(run)

    async def then_reload(work, *args, **kwargs):
        """Run a quick Library change and its registry reload as one unit."""
        def run():
            try:
                return work(*args, **kwargs)
            finally:
                service.reload_guided_registry()
        return await run_in_threadpool(run)

    @app.get("/api/library/activity")
    def library_activity():
        now = time.time()
        with library_task_lock:
            items = [{**item, "seconds": round(now - item["started"])}
                     for item in library_tasks.values()]
        items.sort(key=lambda item: item["started"])
        return JSONResponse({"tasks": items}, headers={"Cache-Control": "no-store"})

    @app.exception_handler(StudioError)
    async def studio_error(request: Request, exc: StudioError):
        status = 404 if exc.code == "project_not_found" else 400
        if exc.code in ("already_accepted", "stage_locked", "repair_busy", "stale_repair",
                        "library_task_running"):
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
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/assets/"):
            # After an update the browser must fetch the new page and scripts
            # instead of reusing yesterday's copy from its cache.
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/")
    def home():
        return FileResponse(ASSETS / "index.html", media_type="text/html")

    @app.get("/api/session")
    async def session():
        current = await run_in_threadpool(versions.code_version)
        return JSONResponse(
            {"app": "workbook-studio", "token": token, "version": started_version,
             "outdated": current != started_version},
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
        def publish():
            try:
                return manager.publish(kind, body["id"], body["label"], body["spec"])
            except (ValueError, TypeError) as exc:
                raise StudioError("invalid_library_definition", "This definition needs correction.",
                                  details=(str(exc),)) from None
        record = await library_task(f"publish:{kind}:{body['id']}", f"Testing {body['label']}",
                                    publish, f"{body['label']} was tested and saved.")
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
        result = await then_reload(
            manager.publish_bulk_icons, body["files"], license=body.get("license"),
            attribution=body.get("attribution"), source=body.get("source"),
        )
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
        result = await then_reload(
            manager.publish_bulk_pictures,
            body["files"],
            license=body.get("license"),
            attribution=body.get("attribution"),
            source=body.get("source"),
        )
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
        record = await then_reload(
            manager.set_picture_enabled,
            definition_id, version, body["enabled"],
        )
        return JSONResponse(record, headers={"Cache-Control": "no-store"})

    @app.post("/api/library/pictures/bulk-delete")
    async def delete_library_pictures(request: Request):
        """Remove many pictures; each one still passes the in-use checks."""
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        try:
            body = json.loads(await _limited_body(request, 200_000))
        except ValueError:
            raise StudioError("invalid_picture_selection", "Choose the pictures to remove.") from None
        items = body.get("items") if isinstance(body, dict) else None
        if (not isinstance(items, list) or not 1 <= len(items) <= 2000
                or any(not isinstance(item, dict) or set(item) != {"id", "version"}
                       or not isinstance(item["id"], str) or type(item["version"]) is not int
                       for item in items)):
            raise StudioError("invalid_picture_selection", "Choose the pictures to remove.")

        def remove_all():
            removed, failed = [], []
            for item in items:
                try:
                    manager.delete_picture(item["id"], item["version"])
                    removed.append(item)
                except StudioError as exc:
                    failed.append({**item, "message": " ".join((exc.message, *exc.details))})
            return {"removed": removed, "failed": failed}

        result = await then_reload(remove_all)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.delete("/api/library/pictures/{definition_id}/{version}")
    async def delete_library_picture(definition_id: str, version: int):
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        removed = await then_reload(
            manager.delete_picture, definition_id, version,
        )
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
        record = await library_task(
            "block-save", "Saving a block",
            functools.partial(manager.publish_block_package, _unfenced(body["package"]),
                              approved_fingerprint=approved),
            "The block was print-tested and saved.")
        return JSONResponse(record, headers={"Cache-Control": "no-store"})

    @app.get("/api/library/blocks/grid-font")
    async def block_grid_font():
        """The book font, so the dot-grid preview measures like the printed page."""
        path = Path(__file__).resolve().parent.parent / "assets" / "fonts" / "ComicNeue-Bold.ttf"
        if not path.is_file():
            raise StudioError("font_missing", "The book font is missing.")
        return FileResponse(path, media_type="font/ttf", headers={"Cache-Control": "max-age=86400"})

    @app.post("/api/library/blocks/grid")
    async def block_grid_preview(request: Request):
        """A classic block's parts on the dot grid, ready for a new version's preview."""
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        try:
            body = json.loads(await _limited_body(request, 100_000))
        except ValueError:
            raise StudioError("invalid_grid", "The dot grid must be JSON.") from None
        if not isinstance(body, dict) or not isinstance(body.get("id"), str) or "grid" not in body:
            raise StudioError("invalid_grid", "Send the block id and its grid.")
        result = await run_in_threadpool(manager.grid_preview, body["id"], body["grid"])
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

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
        result = await library_task(
            "block-preview", "The block preview",
            functools.partial(manager.preview_block_package, _unfenced(body["package"])),
            "The block preview finished. Test it again to see the pictures.")
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.post("/api/library/blocks/starter-pack")
    async def install_starter_blocks():
        """Add Studio's ready-made blocks, each after its own print test."""
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        result = await library_task(
            "starter-pack", "Adding starter blocks", manager.install_starter_blocks,
            "The starter blocks were tested and added.")
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.post("/api/library/blocks/classic-pack")
    async def install_classic_blocks():
        """Add the original engine's classic blocks, each after its own print test."""
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        result = await library_task(
            "classic-pack", "Adding classic blocks", manager.install_classic_blocks,
            "The classic blocks were tested and added.")
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.post("/api/library/retest-all/{kind}")
    async def retest_all(kind: str):
        """Retest every item marked "Needs retest": blocks, icons, or Book
        Formats (formats retest the icons and blocks they need first).  One
        failure never stops the rest; the summary names each failure."""
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        if kind not in ("blocks", "icons", "formats"):
            raise StudioError("invalid_library_kind", "Choose blocks, icons or formats.")
        steps = {"icons": ("icons",), "blocks": ("blocks",),
                 "formats": ("icons", "blocks", "formats")}[kind]

        def pending(step: str) -> list[tuple[str, str, int]]:
            catalog = manager.catalog()
            if step == "icons":
                return [(step, item["id"], item["version"]) for item in catalog.get("icons", [])
                        if item.get("enabled") and not item.get("active")]
            if step == "blocks":
                return [(step, item["id"], item["version"]) for item in catalog.get("blocks", [])
                        if (item.get("spec") or {}).get("schema_version") == 2
                        and item.get("available_for_formats") is False]
            return [(step, item["id"], item["version"])
                    for item in (catalog.get("format_v2") or {}).get("formats", [])
                    if item.get("enabled") and not item.get("active")]

        def work(update):
            passed, failed = [], []
            for step in steps:
                items = pending(step)
                for number, (item_kind, identifier, version) in enumerate(items, 1):
                    name = {"icons": "icon", "blocks": "block", "formats": "Book Format"}[item_kind]
                    update(f"Retesting {name}s: {number} of {len(items)} ({identifier})")
                    try:
                        if item_kind == "icons":
                            manager.set_enabled("icon", identifier, version, True)
                        elif item_kind == "blocks":
                            manager.retest_block_package(identifier, version)
                        else:
                            manager.set_format_v2_enabled(identifier, version, True)
                        passed.append(f"{identifier} v{version}")
                    except StudioError as exc:
                        failed.append({"kind": name, "id": identifier, "version": version,
                                       "message": " ".join((exc.message, *exc.details))})
                    except (ValueError, TypeError) as exc:
                        failed.append({"kind": name, "id": identifier, "version": version,
                                       "message": str(exc)})
            return {"passed": passed, "failed": failed}

        def summary(result) -> str:
            if not result["passed"] and not result["failed"]:
                return "Nothing needed a retest."
            text = f"{len(result['passed'])} passed their retest."
            if result["failed"]:
                text += f" {len(result['failed'])} did not: " + "; ".join(
                    f"{item['id']} v{item['version']}" for item in result["failed"]) + "."
            return text

        result = await library_task(f"retest-all:{kind}", f"Retesting all {kind}", work, summary,
                                    progress=True)
        return JSONResponse({**result, "summary": summary(result)},
                            headers={"Cache-Control": "no-store"})

    @app.post("/api/library/blocks/{definition_id}/{version}/retest")
    async def retest_block_package(definition_id: str, version: int):
        """Re-run the private fit test without changing the saved block version."""
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        record = await library_task(
            f"block-retest:{definition_id}@{version}",
            f"The print test of block {definition_id} v{version}",
            functools.partial(manager.retest_block_package, definition_id, version),
            f"Block {definition_id} v{version} passed its print test.")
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
        if (not isinstance(body, dict) or not expected <= set(body) <= expected | {"placement"}
                or not isinstance(body.get("trims"), list)):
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
                placement=body.get("placement", "auto"),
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
            record = await library_task(
                f"format-publish:{body['id']}", f"The print test of {body['label']}",
                functools.partial(manager.publish_format_v2,
                                  body["id"], body["label"], body["spec"]),
                f"{body['label']} was tested and activated.")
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
        record = await library_task(
            f"format-enable:{definition_id}@{version}",
            f"{'Testing' if body['enabled'] else 'Disabling'} Book Format {definition_id} v{version}",
            functools.partial(manager.set_format_v2_enabled,
                              definition_id, version, body["enabled"]),
            f"Book Format {definition_id} v{version} was "
            f"{'tested and activated' if body['enabled'] else 'disabled'}.")
        return JSONResponse(record, headers={"Cache-Control": "no-store"})

    @app.delete("/api/library/v2/formats/{definition_id}/{version}")
    async def delete_format_v2(definition_id: str, version: int):
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        removed = await then_reload(
            manager.delete_format_v2, definition_id, version,
        )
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
        def set_enabled():
            try:
                return manager.set_enabled(kind, definition_id, version, body["enabled"])
            except (ValueError, TypeError) as exc:
                raise StudioError("invalid_library_definition", "This definition needs correction.",
                                  details=(str(exc),)) from None
        record = await library_task(
            f"enable:{kind}:{definition_id}@{version}",
            f"{'Testing' if body['enabled'] else 'Disabling'} {definition_id} v{version}",
            set_enabled, f"{definition_id} v{version} was updated.")
        return JSONResponse(record, headers={"Cache-Control": "no-store"})

    @app.post("/api/library/{kind}/bulk-delete")
    async def delete_library_definitions(kind: str, request: Request):
        """Remove many icons or blocks; each one still passes the in-use checks."""
        kind = {"icons": "icon", "blocks": "block"}.get(kind)
        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        try:
            body = json.loads(await _limited_body(request, 200_000))
        except ValueError:
            raise StudioError("invalid_library_selection", "Choose the items to remove.") from None
        items = body.get("items") if isinstance(body, dict) else None
        if (kind is None or not isinstance(items, list) or not 1 <= len(items) <= 2000
                or any(not isinstance(item, dict) or set(item) != {"id", "version"}
                       or not isinstance(item["id"], str) or type(item["version"]) is not int
                       for item in items)):
            raise StudioError("invalid_library_selection", "Choose the items to remove.")

        def remove_all():
            removed, failed = [], []
            for item in items:
                try:
                    manager.delete(kind, item["id"], item["version"])
                    removed.append(item)
                except StudioError as exc:
                    failed.append({**item, "message": " ".join((exc.message, *exc.details))})
            return {"removed": removed, "failed": failed}

        result = await then_reload(remove_all)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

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

    @app.get("/api/settings/ai")
    def ai_settings_status():
        from . import ai_providers

        return JSONResponse(ai_providers.public(credential_store, projects_root),
                            headers={"Cache-Control": "no-store"})

    @app.post("/api/settings/ai")
    async def save_ai_settings(request: Request):
        from . import ai_providers

        try:
            body = json.loads(await _limited_body(request, 16_384))
        except ValueError:
            body = None
        if not isinstance(body, dict) or not isinstance(body.get("provider"), str):
            raise StudioError("invalid_provider", "Choose an AI provider from the list.")
        provider = body["provider"]
        if provider not in ai_providers.PROVIDERS:
            raise StudioError("invalid_provider", "Choose an AI provider from the list.")
        key = body.get("key") if isinstance(body.get("key"), str) else ""
        if key.strip():
            ai_providers.set_key(credential_store, provider, key)
        elif (ai_providers.PROVIDERS[provider]["needs_key"]
              and not ai_providers.ready(credential_store, {"provider": provider})):
            raise StudioError("invalid_api_key", "Paste the API key for this provider.")
        ai_providers.save(projects_root, provider, str(body.get("model") or ""),
                          str(body.get("base_url") or ""))
        return JSONResponse(ai_providers.public(credential_store, projects_root),
                            headers={"Cache-Control": "no-store"})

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

    @app.delete("/api/projects/{project_id}")
    def delete_project(project_id: str):
        with job_lock:
            if any(job["project_id"] == project_id and job["state"] in ("queued", "running")
                   for job in jobs.values()):
                raise StudioError("project_busy",
                                  "This book is building or writing right now. Wait for it to "
                                  "finish, or stop it, then delete it.")
            moved = service.delete_project(project_id)
        return {"deleted": project_id, "moved_to": str(moved)}

    @app.post("/api/projects/{project_id}/fork")
    async def fork_project(project_id: str, request: Request):
        try:
            body = json.loads(await _limited_body(request, 4096))
        except ValueError:
            raise StudioError("invalid_book_details", "Choose a category for the new version.") from None
        if (not isinstance(body, dict)
                or not {"category_id", "category_version"} <= set(body)
                or not set(body) <= {"category_id", "category_version", "keep_content"}
                or not isinstance(body["category_id"], str)
                or type(body["category_version"]) is not int
                or not isinstance(body.get("keep_content", False), bool)):
            raise StudioError("invalid_book_details", "Choose a category for the new version.")
        if body.get("keep_content"):
            with job_lock:
                if any(job["project_id"] == project_id and job["state"] in ("queued", "running")
                       for job in jobs.values()):
                    raise StudioError("project_busy", "This book is building or writing right "
                                      "now. Wait for it to finish, then fork it.")
            snapshot, report = await run_in_threadpool(
                service.fork_keeping_pages, project_id, body["category_id"],
                body["category_version"])
            return {**_snapshot_data(snapshot), "carried": report}
        return _snapshot_data(service.fork_project(
            project_id, body["category_id"], body["category_version"],
        ))

    @app.get("/api/projects/{project_id}/fork-preview")
    def fork_preview(project_id: str, category_id: str, category_version: int):
        return JSONResponse(service.fork_preview(project_id, category_id, category_version),
                            headers={"Cache-Control": "no-store"})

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
        from . import ai_providers

        ai = ai_providers.load(projects_root)
        if selected != "build" and not ai_providers.ready(credential_store, ai):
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
                    key = ai_providers.get_key(credential_store, ai["provider"])
                    if not key and ai_providers.PROVIDERS[ai["provider"]]["needs_key"]:
                        raise StudioError("api_key_required", "The saved API key is missing.")
                    provider = ai_providers.make_provider(ai, key, provider_factory)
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

    # --- changing saved pages ---------------------------------------------------------------

    def _page_body(raw: bytes, *fields: str) -> dict:
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        if not isinstance(body, dict) or any(not isinstance(body.get(name), str) for name in fields):
            raise StudioError("invalid_edit_request", "Studio could not read that change. "
                              "Reload the page and try again.")
        return body

    def _refuse_while_busy(project_id: str) -> None:
        if any(job["project_id"] == project_id and job["state"] in ("queued", "running")
               for job in jobs.values()):
            raise StudioError("book_busy", "This book is building or writing right now. Wait "
                              "for it to finish, then change its pages.")

    @app.get("/api/projects/{project_id}/pages")
    def page_overview(project_id: str, q: str = ""):
        return JSONResponse(service.page_overview(project_id, q),
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/projects/{project_id}/pages/batches/{batch_number}")
    def open_page_batch(project_id: str, batch_number: int):
        return JSONResponse(service.open_page_batch(project_id, batch_number),
                            headers={"Cache-Control": "no-store"})

    @app.post("/api/projects/{project_id}/pages/batches/{batch_number}")
    async def save_page_batch(project_id: str, batch_number: int, request: Request):
        body = _page_body(await _limited_body(request, 16_000_000), "text", "expected_sha256")
        with job_lock:
            _refuse_while_busy(project_id)
            result = service.save_page_batch(project_id, batch_number, body["text"],
                                             body["expected_sha256"])
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.post("/api/projects/{project_id}/pages/batches/{batch_number}/undo")
    async def undo_page_batch(project_id: str, batch_number: int, request: Request):
        body = _page_body(await _limited_body(request, 4096), "expected_sha256")
        with job_lock:
            _refuse_while_busy(project_id)
            result = service.undo_page_batch(project_id, batch_number, body["expected_sha256"])
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.post("/api/projects/{project_id}/pages/batches/{batch_number}/prompt")
    async def page_batch_prompt(project_id: str, batch_number: int, request: Request):
        body = _page_body(await _limited_body(request, 16_000_000), "request")
        draft = body.get("text") if isinstance(body.get("text"), str) else None
        return {"prompt": service.page_batch_prompt(project_id, batch_number,
                                                    body["request"], draft)}

    @app.get("/api/projects/{project_id}/activity-check")
    def activity_check(project_id: str):
        return JSONResponse({"problems": service.activity_problems(project_id)},
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/projects/{project_id}/format")
    def book_format(project_id: str):
        path = service.resolve_project(project_id)
        try:
            category = json.loads((path / "meta.json").read_text(encoding="utf-8"))["studio"]["category"]
            return {"id": category["id"], "version": category["version"]}
        except (OSError, ValueError, KeyError, TypeError):
            return {"id": None, "version": None}

    @app.get("/api/projects/{project_id}/carried")
    def carried_report(project_id: str):
        from .fork_carry import load_report

        return JSONResponse({"report": load_report(service.resolve_project(project_id))},
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/projects/{project_id}/promises")
    def promises_status(project_id: str):
        return JSONResponse(service.promises_status(project_id),
                            headers={"Cache-Control": "no-store"})

    @app.post("/api/projects/{project_id}/promises")
    async def save_promises(project_id: str, request: Request):
        try:
            body = json.loads(await _limited_body(request, 20_000))
        except ValueError:
            raise StudioError("invalid_promises", "Check the book promises.") from None
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            raise StudioError("invalid_promises", "Check the book promises.")
        return JSONResponse(service.save_promises(project_id, body["text"]),
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/projects/{project_id}/title-pdf")
    def title_pdf_status(project_id: str):
        return JSONResponse(service.title_pdf_status(project_id),
                            headers={"Cache-Control": "no-store"})

    @app.post("/api/projects/{project_id}/title-pdf")
    async def upload_title_pdf(project_id: str, request: Request):
        """Save this book's own one-page title PDF after the print checks."""
        from .format_v2_assets import MAX_TITLE_PDF_BYTES

        raw = await _limited_body(request, MAX_TITLE_PDF_BYTES)
        with job_lock:
            if any(job["project_id"] == project_id and job["state"] in ("queued", "running")
                   for job in jobs.values()):
                raise StudioError("repair_busy",
                                  "Wait for the PDF to finish before changing the title page.")
        status = await run_in_threadpool(service.save_title_pdf, project_id, raw)
        return JSONResponse(status, headers={"Cache-Control": "no-store"})

    @app.get("/api/projects/{project_id}/title-pdf/file")
    def title_pdf_file(project_id: str):
        path = service.title_pdf_path(project_id)
        if path is None:
            raise HTTPException(status_code=404, detail="No title page has been uploaded yet.")
        return FileResponse(path, media_type="application/pdf",
                            content_disposition_type="inline", filename="title-page.pdf",
                            headers={"Cache-Control": "no-store",
                                     "X-Content-Type-Options": "nosniff"})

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

    @app.post("/api/claude-project/export")
    def export_claude_project():
        """Write the Claude Project files next to the books folder and open it."""
        from .project_export import export

        manager = service.guided_manager
        if manager is None:
            raise StudioError("library_unavailable", "The Studio Library is unavailable in this session.")
        try:
            folder = export(manager=manager)
        except OSError as exc:
            raise StudioError("claude_export_failed", "The Claude Project files could not be saved.",
                              details=(str(exc),)) from None
        opened = False
        if sys.platform.startswith("win"):
            try:
                os.startfile(str(folder))
                opened = True
            except OSError:
                pass
        return {"folder": str(folder), "opened": opened,
                "files": sorted(path.name for path in folder.iterdir() if path.is_file())}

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

    @app.post("/api/restart")
    def restart_studio():
        """Start the updated Studio in place of this one (after an update on disk)."""
        import subprocess

        with job_lock:
            if any(job["state"] in ("queued", "running") for job in jobs.values()):
                raise StudioError("studio_busy", "A book is building or writing right now. "
                                  "Wait for it to finish, then restart Studio.")
        options = {"cwd": str(Path(__file__).resolve().parent.parent),
                   "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                   "stderr": subprocess.DEVNULL}
        if os.name == "nt":
            options["creationflags"] = (subprocess.DETACHED_PROCESS
                                        | subprocess.CREATE_NEW_PROCESS_GROUP)
        else:
            options["start_new_session"] = True
        try:
            subprocess.Popen([sys.executable, "-m", "workbook_studio.launch", "--replace",
                              "--no-browser"], **options)
        except OSError as exc:
            raise StudioError("restart_failed", "Studio could not restart itself. Click Quit "
                              "Studio, then open it again from the desktop icon.",
                              details=(str(exc),)) from None
        callback = getattr(app.state, "stop_server", None)
        if callback:
            threading.Timer(0.5, callback).start()
        return {"message": "Studio is restarting with the update."}

    @app.post("/api/quit")
    def quit_studio():
        callback = getattr(app.state, "stop_server", None)
        if callback:
            threading.Timer(0.3, callback).start()
        return {"message": "Workbook Studio is closing. Your work is saved."}

    return app
