"""Safe application seam around the existing workbook pipeline.

This first slice owns project creation, discovery, exact-path resolution, and
status. It does not generate content, render, or modify legacy workspaces.
"""
from __future__ import annotations

import json
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path

from kidsbook import config as C
from kidsbook import content as content_stage
from kidsbook.schema import SchemaError, lint_page, validate
from kidsbook.profiles import band_for_age
from kidsbook.workspace import Workspace

from .models import (
    BookSpec,
    GenerationMode,
    ProjectSnapshot,
    Stage,
    StageSnapshot,
    StageState,
    StudioError,
)
from .storage import (
    append_json_line,
    atomic_write_json,
    atomic_write_text,
    available_project_path,
    contained_child,
    project_artifact,
    remove_creation_directory,
)
from .stages import ManagedStages


STUDIO_SCHEMA_VERSION = 1
ENGINE_ID = "legacy-workbook"
ENGINE_VERSION = 1
STYLE_ID = "legacy-monochrome-comic-neue"
STYLE_VERSION = 1


class WorkbookService:
    def __init__(self, projects_root: Path):
        self.projects_root = projects_root.resolve()

    def get_prompt(
        self, project: str | Path, stage: Stage | str,
        *, batch_number: int | None = None,
    ) -> str:
        return ManagedStages(self, project).prompt(stage, batch_number=batch_number)

    def accept_response(
        self, project: str | Path, stage: Stage | str,
        payload: str | dict, *, batch_number: int | None = None,
    ) -> ProjectSnapshot:
        return ManagedStages(self, project).accept(
            stage, payload, batch_number=batch_number,
        )

    def validate_build(self, project: str | Path):
        """Check all build inputs without rendering or touching the output."""
        from .build import load_ready_book

        _, readiness = load_ready_book(ManagedStages(self, project))
        return readiness

    def build_pdf(self, project: str | Path, progress=None):
        """Publish a versioned PDF only after all input and print checks pass."""
        from .build import build_pdf

        return build_pdf(ManagedStages(self, project), progress=progress)

    def latest_pdf(self, project: str | Path) -> Path | None:
        """Return only a verified PDF matching the current saved inputs."""
        return self.snapshot(project).latest_pdf

    def _validate_spec(self, spec: BookSpec) -> None:
        text_fields = (
            ("book category", spec.niche),
            ("title", spec.title),
            ("author", spec.author),
            ("target age or grade", spec.audience),
        )
        missing = [
            label
            for label, value in text_fields
            if not isinstance(value, str) or not value.strip()
        ]
        if missing:
            raise StudioError(
                "missing_book_details",
                "Please complete the required book details.",
                details=tuple(f"Missing {label}." for label in missing),
                stage=Stage.DETAILS,
            )
        invalid_text = [
            label
            for label, value in text_fields
            if any(unicodedata.category(char).startswith("C") for char in value)
        ]
        if invalid_text:
            raise StudioError(
                "invalid_text",
                "Book details cannot contain control characters.",
                details=tuple(f"Check {label}." for label in invalid_text),
                stage=Stage.DETAILS,
            )
        if (
            isinstance(spec.pages, bool)
            or not isinstance(spec.pages, int)
            or not 1 <= spec.pages <= 822
        ):
            raise StudioError(
                "invalid_page_count",
                "Choose a content page count between 1 and 822.",
                stage=Stage.DETAILS,
            )
        if (
            isinstance(spec.year, bool)
            or not isinstance(spec.year, int)
            or not 1900 <= spec.year <= 2100
        ):
            raise StudioError(
                "invalid_year",
                "Choose a publication year between 1900 and 2100.",
                stage=Stage.DETAILS,
            )
        try:
            if not isinstance(spec.trim, str):
                raise ValueError("page size must be a supported label")
            C.get_trim(spec.trim)
            band_for_age(spec.audience)
        except ValueError as exc:
            raise StudioError(
                "invalid_book_details",
                "The page size or target age could not be understood.",
                details=(str(exc),),
                stage=Stage.DETAILS,
            ) from None
        if (
            spec.category_id != ENGINE_ID
            or type(spec.category_version) is not int
            or spec.category_version != ENGINE_VERSION
        ):
            raise StudioError(
                "unsupported_category",
                "This version can create books with the legacy workbook engine only.",
                stage=Stage.DETAILS,
            )
        if (
            spec.style_id != STYLE_ID
            or type(spec.style_version) is not int
            or spec.style_version != STYLE_VERSION
        ):
            raise StudioError(
                "unsupported_style",
                "This version can create books with the legacy monochrome style only.",
                stage=Stage.DETAILS,
            )
        try:
            GenerationMode(spec.generation_mode)
        except (TypeError, ValueError):
            raise StudioError(
                "unsupported_generation_mode",
                "Choose manual ChatGPT mode or automatic API mode.",
                stage=Stage.DETAILS,
            ) from None

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _journal_path(project_path: Path) -> Path:
        return project_artifact(project_path, ".studio/events.jsonl")

    def _event(self, project_path: Path, kind: str, **data) -> None:
        append_json_line(
            self._journal_path(project_path),
            {
                "event_id": str(uuid.uuid4()),
                "kind": kind,
                "schema_version": STUDIO_SCHEMA_VERSION,
                "timestamp": self._now(),
                **data,
            },
        )

    def create_project(self, spec: BookSpec) -> ProjectSnapshot:
        self._validate_spec(spec)
        generation_mode = GenerationMode(spec.generation_mode)
        self.projects_root.mkdir(parents=True, exist_ok=True)
        target = available_project_path(self.projects_root, spec.title)
        temporary = contained_child(
            self.projects_root, f".creating-{uuid.uuid4().hex}"
        )
        temporary.mkdir(exist_ok=False)

        try:
            workspace = Workspace(temporary)
            meta = workspace.init(
                spec.niche.strip(),
                spec.title.strip(),
                spec.author.strip(),
                spec.audience.strip(),
                spec.pages,
                spec.year,
                trim=spec.trim,
            )
            meta["studio"] = {
                "schema_version": STUDIO_SCHEMA_VERSION,
                "project_id": target.name,
                "created_at": self._now(),
                "generation_mode": generation_mode.value,
                "engine": {"id": ENGINE_ID, "version": ENGINE_VERSION},
                "category": {
                    "id": spec.category_id,
                    "version": spec.category_version,
                },
                "style": {"id": STYLE_ID, "version": STYLE_VERSION},
            }
            atomic_write_json(workspace.meta_path, meta)
            # Workspace.init writes absolute answer paths into the brief
            # headers. Publish prompts that point to the final project, not
            # the private directory that will disappear at rename.
            for brief_name in (
                "00-blocks-brief.md",
                "01-plan-brief.md",
                "02-intro-brief.md",
            ):
                brief_path = temporary / brief_name
                brief = brief_path.read_text(encoding="utf-8")
                if str(temporary) not in brief:
                    raise RuntimeError(f"brief has no project path: {brief_name}")
                atomic_write_text(
                    brief_path, brief.replace(str(temporary), str(target))
                )
            self._event(
                temporary,
                "project_created",
                project_id=target.name,
                generation_mode=generation_mode.value,
            )
            temporary.rename(target)
        except Exception:
            remove_creation_directory(temporary, self.projects_root)
            raise

        return self.snapshot(target)

    def resolve_project(self, project: str | Path) -> Path:
        try:
            path = contained_child(self.projects_root, project)
        except ValueError as exc:
            raise StudioError(
                "invalid_project_path",
                "That project path is outside the Workbook Studio folder.",
                details=(str(exc),),
            ) from None
        if path.parent != self.projects_root:
            raise StudioError(
                "invalid_project_path",
                "Workbook projects must be direct children of the project folder.",
            )
        if not path.is_dir() or not (path / "meta.json").is_file():
            raise StudioError(
                "project_not_found",
                "The selected workbook project could not be found.",
                details=(str(path),),
            )
        return path

    def list_projects(self) -> tuple[ProjectSnapshot, ...]:
        if not self.projects_root.is_dir():
            return ()
        projects = []
        for child in self.projects_root.iterdir():
            if child.name.startswith(".") or not (child / "meta.json").is_file():
                continue
            try:
                projects.append(self.snapshot(child))
            except StudioError as exc:
                projects.append(ProjectSnapshot(
                    project_id=child.name,
                    path=child,
                    title=child.name,
                    author="",
                    managed=False,
                    generation_mode=None,
                    stages=(
                        StageSnapshot(
                            Stage.DETAILS, StageState.ERROR,
                            message=f"{exc.message} {' '.join(exc.details)}".strip(),
                        ),
                        *(StageSnapshot(stage, StageState.LOCKED) for stage in (
                            Stage.BLOCKS, Stage.PLAN, Stage.INTRO,
                            Stage.CONTENT, Stage.BUILD,
                        )),
                    ),
                ))
        return tuple(sorted(projects, key=lambda item: item.title.casefold()))

    def snapshot(self, project: str | Path) -> ProjectSnapshot:
        path = self.resolve_project(project)
        try:
            meta = json.loads((path / "meta.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise StudioError(
                "invalid_project",
                "The workbook project metadata cannot be read.",
                details=(str(exc),),
            ) from None
        if not isinstance(meta, dict):
            raise StudioError(
                "invalid_project",
                "The workbook project metadata must be a JSON object.",
            )

        studio = meta.get("studio") if isinstance(meta.get("studio"), dict) else None
        managed = bool(studio and studio.get("schema_version") == STUDIO_SCHEMA_VERSION)
        generation_mode = None
        if managed:
            try:
                generation_mode = GenerationMode(studio.get("generation_mode"))
            except (TypeError, ValueError):
                generation_mode = None

        try:
            content_pages = int(meta.get("pages", 0))
        except (TypeError, ValueError):
            content_pages = 0
        expected_batches = (
            (content_pages + C.CONTENT_BATCH - 1) // C.CONTENT_BATCH
            if content_pages > 0 else 0
        )
        workspace = Workspace(path)

        blocks_path = path / "blocks.json"
        blocks_valid = False
        blocks_message = "Optional: automatic keyword selection is available."
        if blocks_path.is_file():
            try:
                if managed:
                    blocks_data = json.loads(
                        blocks_path.read_text(encoding="utf-8")
                    )
                    validate("selection", blocks_data, trim=workspace.trim)
                workspace.selection()
                blocks_valid = True
                blocks_message = ""
            except (
                FileNotFoundError,
                json.JSONDecodeError,
                KeyError,
                OSError,
                TypeError,
                ValueError,
            ) as exc:
                blocks_message = str(exc)
        elif (path / "plan.json").exists():
            blocks_message = "Skipped; the plan uses the automatic keyword block set."

        plan_path = path / "plan.json"
        plan_valid = False
        plan_message = ""
        plan = None
        if plan_path.is_file():
            try:
                if blocks_path.is_file() and not blocks_valid:
                    raise ValueError("The saved block selection must be fixed first.")
                plan_problems = workspace.check_plan()
                if plan_problems:
                    plan_message = "; ".join(plan_problems[:3])
                else:
                    plan = workspace.load_plan()
                    plan_valid = True
            except (SchemaError, FileNotFoundError, KeyError, OSError,
                    TypeError, ValueError) as exc:
                plan_message = str(exc)

        intro_path = path / "intro.json"
        intro_valid = False
        intro_message = ""
        if intro_path.is_file():
            try:
                workspace.load_intro()
                intro_valid = True
            except (SchemaError, FileNotFoundError, OSError, ValueError) as exc:
                intro_message = str(exc)

        completed_batches = 0
        completed_batch_numbers = []
        content_error = ""
        if plan_valid and plan is not None:
            batches = workspace.batches(plan)
            for number, expected in enumerate(batches, 1):
                batch_path = workspace.batch_content(number)
                if not batch_path.is_file():
                    continue
                try:
                    data = json.loads(batch_path.read_text(encoding="utf-8"))
                    validate("batch", data, trim=workspace.trim)
                    content_stage._align(data["pages"], expected)
                    lint = [warning for page in data["pages"]
                            for warning in lint_page(page)]
                    if lint:
                        raise ValueError("; ".join(lint[:3]))
                    completed_batches += 1
                    completed_batch_numbers.append(number)
                except (SchemaError, OSError, ValueError,
                        json.JSONDecodeError) as exc:
                    content_error = f"batch-{number:02d}.json: {exc}"
                    break
        content_done = (
            plan_valid and expected_batches > 0
            and completed_batches == expected_batches and not content_error
        )
        pdf_found = (path / "out" / "book.pdf").is_file()
        latest_pdf = None
        stale_build = False
        if managed and plan_valid and intro_valid and content_done:
            try:
                from .build import verified_output

                latest_pdf, stale_build = verified_output(
                    ManagedStages(self, path), expected_batches,
                )
            except StudioError:
                stale_build = True

        stages = (
            StageSnapshot(Stage.DETAILS, StageState.COMPLETE),
            StageSnapshot(
                Stage.BLOCKS,
                (StageState.COMPLETE if blocks_valid else StageState.ERROR)
                if blocks_path.is_file()
                else (StageState.SKIPPED if plan_path.exists() else StageState.READY),
                message=blocks_message,
            ),
            StageSnapshot(
                Stage.PLAN,
                (StageState.COMPLETE if plan_valid else StageState.ERROR)
                if plan_path.is_file() else StageState.READY,
                message=plan_message,
            ),
            StageSnapshot(
                Stage.INTRO,
                (StageState.COMPLETE if intro_valid else StageState.ERROR)
                if intro_path.is_file()
                else (StageState.READY if plan_valid else StageState.LOCKED),
                message=intro_message,
            ),
            StageSnapshot(
                Stage.CONTENT,
                StageState.ERROR if content_error
                else (StageState.COMPLETE if content_done
                      else (StageState.READY if plan_valid else StageState.LOCKED)),
                completed=completed_batches,
                total=expected_batches,
                message=content_error,
            ),
            StageSnapshot(
                Stage.BUILD,
                StageState.COMPLETE if latest_pdf
                else (StageState.ERROR if stale_build else
                      (StageState.READY if intro_valid and content_done
                       else StageState.LOCKED)),
                message=(
                    "A previous PDF no longer matches this book or failed verification."
                    if stale_build and not latest_pdf else
                    "An existing PDF was found, but this service has not "
                    "verified its build yet." if pdf_found and not latest_pdf else ""
                ),
            ),
        )
        return ProjectSnapshot(
            project_id=path.name,
            path=path,
            title=str(meta.get("title", path.name)),
            author=str(meta.get("author", "")),
            managed=managed,
            generation_mode=generation_mode,
            stages=stages,
            latest_pdf=latest_pdf,
            completed_batches=tuple(completed_batch_numbers),
        )
