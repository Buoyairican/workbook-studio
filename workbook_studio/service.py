"""Safe application seam around the existing workbook pipeline.

Owns project creation, discovery, exact-path resolution and status, and every
change to a book, from accepted answers and page edits to PDF builds, forks
and deletion.  Content generation lives in ``generation``; legacy books can be
listed and deleted but never changed.
"""
from __future__ import annotations

import json
import re
import math
import os
import threading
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
from .definitions import (
    LEGACY_CATEGORY_ID, LEGACY_CATEGORY_VERSION,
    LEGACY_STYLE_ID, LEGACY_STYLE_VERSION, default_registry,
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
ENGINE_ID = LEGACY_CATEGORY_ID
ENGINE_VERSION = LEGACY_CATEGORY_VERSION
STYLE_ID = LEGACY_STYLE_ID
STYLE_VERSION = LEGACY_STYLE_VERSION


_FORK_SUFFIX = re.compile(r"\s+—\s+(?:V(\d+)(?:\.(\d+))?|new version)$")


def fork_title(title: str, taken: set[str] = frozenset()) -> str:
    """Name a fork: "Book" -> "Book — V2", "Book — V2" -> "Book — V2.2" -> "Book — V2.3".

    The first free number is used, so forking the same book twice never
    repeats a title.  Books from before this naming ("— new version") count as V2.
    """
    match = _FORK_SUFFIX.search(title)
    if not match:
        base, names = title, (f"V{n}" for n in range(2, 1000))
    else:
        base = title[:match.start()]
        major = match.group(1) or "2"
        minor = int(match.group(2) or 1)
        names = (f"V{major}.{n}" for n in range(minor + 1, minor + 1000))
    for name in names:
        candidate = f"{base} — {name}"
        if candidate not in taken:
            return candidate
    return f"{base} — copy"


class WorkbookService:
    def __init__(self, projects_root: Path, *, registry=None):
        self.projects_root = projects_root.resolve()
        from .print_browser import install

        install()            # big picture books must not crash the print browser
        from .block_grid import install as install_grid
        from .pdf_slim import install as install_slim

        install_grid()       # classic blocks may carry a dot-grid layout
        install_slim()       # smaller print PDFs: pictures kept at 300 per inch
        from .runtime_safety import install as install_runtime_safety

        install_runtime_safety()   # a damaged build record never stops a book opening
        base_registry = registry or default_registry()
        self.guided_manager = None
        # project name -> (registry, file signature, snapshot); see snapshot().
        self._snapshots: dict[str, tuple] = {}
        self._snapshot_lock = threading.Lock()
        self._book_locks: dict[str, threading.Lock] = {}
        # Book checks saved on disk, for the real Library only (snapshot_disk);
        # (registry, Library identity when it was loaded).
        self._saved_checks = None
        self._registry_library: tuple | None = None
        if registry is None:
            from .guided_manager import GuidedManager
            from .snapshot_disk import SavedChecks

            self.guided_manager = GuidedManager(self.projects_root, base_registry)
            self._saved_checks = SavedChecks(self.projects_root)
            self._load_registry()
        else:
            self.registry = base_registry

    def _load_registry(self) -> None:
        from .snapshot_disk import library_identity

        before = library_identity(self.projects_root)
        registry = self.guided_manager.registry()
        after = library_identity(self.projects_root)
        self.registry = registry
        self._registry_library = (registry, before if before == after else None)

    def reload_guided_registry(self) -> None:
        if self.guided_manager is not None:
            self._load_registry()

    def _saved_check_key(self, registry) -> str | None:
        """What a saved book check must have been made with to be reused now."""
        stamp = self._registry_library
        if self._saved_checks is None or stamp is None or stamp[0] is not registry or not stamp[1]:
            return None
        from .snapshot_disk import library_identity

        if library_identity(self.projects_root) != stamp[1]:
            return None                  # the Library changed since it was loaded
        program = self._saved_checks.program()
        return f"{program}:{stamp[1]}" if program else None

    def public_definitions(self) -> dict:
        if self.guided_manager is None:
            return self.registry.public_catalog()
        return self.guided_manager.public_catalog(self.registry)

    def _category_for_project(self, project: str | Path):
        path = self.resolve_project(project)
        try:
            meta = json.loads((path / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise StudioError(
                "invalid_project", "The workbook project metadata cannot be read.",
                details=(str(exc),),
            ) from None
        studio = meta.get("studio") if isinstance(meta, dict) else None
        if not isinstance(studio, dict):
            raise StudioError(
                "read_only_project", "Existing legacy books are read-only here.",
            )
        category_data = studio.get("category", {})
        style_data = studio.get("style", {})
        if not isinstance(category_data, dict) or not isinstance(style_data, dict):
            raise StudioError(
                "unsupported_project_version", "This project's definition is invalid.",
            )
        try:
            category, style = self.registry.pair(
                category_data.get("id"), category_data.get("version"),
                style_data.get("id"), style_data.get("version"),
            )
        except StudioError as exc:
            raise StudioError(
                "unsupported_project_version", exc.message,
            ) from None
        if studio.get("engine") != {
            "id": category.engine_id, "version": category.engine_version,
        }:
            raise StudioError(
                "unsupported_project_version", "This project's engine version is invalid.",
            )
        stored_pins = studio.get("definition_fingerprints")
        if stored_pins is None and (
            category.key != (ENGINE_ID, ENGINE_VERSION)
            or style.key != (STYLE_ID, STYLE_VERSION)
        ):
            raise StudioError(
                "definition_changed",
                "This extension's saved identity is missing. The book is read-only.",
            )
        try:
            current_pins = self.registry.fingerprints(category, style)
        except (OSError, ValueError, TypeError):
            raise StudioError(
                "definition_changed", "This extension cannot be verified. The book is read-only.",
            ) from None
        if stored_pins is not None and stored_pins != current_pins:
            raise StudioError(
                "definition_changed",
                "This book's category or style definition changed without a new version. "
                "Its files remain untouched.",
            )
        if category.runtime is not None:
            from .activity_check import prepare

            prepare(category.runtime)
        return category

    def get_prompt(
        self, project: str | Path, stage: Stage | str,
        *, batch_number: int | None = None,
    ) -> str:
        category = self._category_for_project(project)
        if category.runtime is not None:
            prompt = category.runtime.get_prompt(
                self, project, stage, batch_number=batch_number,
            )
            from .block_checks import writer_notes
            from .word_chains import HINT, uses_chains

            if str(getattr(stage, "value", stage)) == "content":
                # The blocks' own rules and the fields Studio works out itself.
                hints = [HINT] if uses_chains(category.runtime) else []
                hints += [notes for notes in [writer_notes(category.runtime)] if notes]
                for hint in hints:
                    prompt = prompt.replace("Block contracts:", hint + "\nBlock contracts:", 1) \
                        if "Block contracts:" in prompt else prompt + "\n" + hint
            return prompt
        return ManagedStages(self, project).prompt(stage, batch_number=batch_number)

    def accept_response(
        self, project: str | Path, stage: Stage | str,
        payload: str | dict, *, batch_number: int | None = None,
    ) -> ProjectSnapshot:
        self._forget_snapshot(project)
        category = self._category_for_project(project)
        if category.runtime is not None:
            from .answer_space import for_format_book
            from .plan_variety import rescue_outline

            payload = rescue_outline(category.runtime, self, project, stage, payload)
            payload = for_format_book(category.runtime, stage, payload)
            self._check_chains(category.runtime, stage, payload)
            return category.runtime.accept_response(
                self, project, stage, payload, batch_number=batch_number,
            )
        return ManagedStages(self, project).accept(
            stage, payload, batch_number=batch_number,
        )

    @staticmethod
    def _check_chains(runtime, stage, payload) -> None:
        """Refuse "change one letter" steps a child cannot do, in any activity."""
        from .stages import _parse_response
        from .word_chains import batch_problems

        if str(getattr(stage, "value", stage)) != "content":
            return
        try:
            data = _parse_response(payload, Stage.CONTENT)
        except StudioError:
            return                      # the runtime explains unreadable answers
        problems = batch_problems(runtime, data)
        if problems:
            raise StudioError("invalid_response",
                              "Some pages need changes before they can be saved.",
                              details=tuple(problems[:25]), stage=Stage.CONTENT)

    def validate_build(self, project: str | Path):
        """Check all build inputs without rendering or touching the output."""
        from .build import load_ready_book

        category = self._category_for_project(project)
        if category.runtime is not None:
            return category.runtime.validate_build(self, project)
        _, readiness = load_ready_book(ManagedStages(self, project))
        return readiness

    def build_pdf(self, project: str | Path, progress=None):
        """Publish a versioned PDF only after all input and print checks pass."""
        from .build import build_pdf
        from .repair import project_lock

        self._forget_snapshot(project)
        category = self._category_for_project(project)
        if category.runtime is not None:
            result = category.runtime.build_pdf(self, project, progress=progress)
            output = getattr(result, "output_dir", None)
            if isinstance(output, Path) and output.parent.name == "builds":
                self._replace_older_builds(output)
            return result
        stages = ManagedStages(self, project)
        with project_lock(stages):
            return build_pdf(stages, progress=progress)

    @staticmethod
    def _replace_older_builds(output_dir: Path) -> None:
        """A new PDF that passed every check replaces the ones made before it.

        A folder Windows keeps open (a PDF viewer showing the old book) cannot
        be moved; it simply stays and is removed after a later build.
        """
        import shutil

        folder = output_dir.parent
        for old in folder.iterdir():
            if old == output_dir or old.is_symlink() or not old.is_dir():
                continue
            if old.name.startswith("build-"):
                retired = folder / f".retired-{uuid.uuid4().hex}"
                try:
                    old.rename(retired)
                except OSError:
                    continue
            elif old.name.startswith(".retired-"):
                retired = old
            else:
                continue
            shutil.rmtree(retired, ignore_errors=True)

    # --- changing saved pages (batch_editor) ----------------------------------------------

    def page_overview(self, project: str | Path, query: str = "") -> dict:
        """The book's batches and the pages matching a search, if its pages can be edited."""
        from .batch_editor import overview

        try:
            return overview(self, project, query)
        except StudioError as exc:
            if exc.code in ("editing_not_supported", "invalid_plan", "read_only_project"):
                return {"supported": False, "message": exc.message}
            raise

    def open_page_batch(self, project: str | Path, batch_number: int) -> dict:
        from .batch_editor import open_batch

        return open_batch(self, project, batch_number)

    def save_page_batch(self, project: str | Path, batch_number: int, text: str,
                        expected_sha256: str) -> dict:
        from .batch_editor import save_batch

        self._forget_snapshot(project)
        return save_batch(self, project, batch_number, text, expected_sha256)

    def undo_page_batch(self, project: str | Path, batch_number: int,
                        expected_sha256: str) -> dict:
        from .batch_editor import undo_batch

        self._forget_snapshot(project)
        return undo_batch(self, project, batch_number, expected_sha256)

    def page_batch_prompt(self, project: str | Path, batch_number: int, request: str,
                          draft: str | None = None) -> str:
        from .batch_editor import rewrite_prompt

        return rewrite_prompt(self, project, batch_number, request, draft)

    def activity_problems(self, project: str | Path) -> list[dict]:
        """Activities of this book's format whose own examples cannot be saved and printed."""
        from .activity_check import report

        runtime = self._category_for_project(project).runtime
        return report(runtime) if runtime is not None else []

    def promises_status(self, project: str | Path) -> dict:
        """The book's promises and the pages reserved for them, if its format has them."""
        runtime = self._category_for_project(project).runtime
        if runtime is None or not hasattr(runtime, "promises_status"):
            return {"supported": False}
        return runtime.promises_status(self, project)

    def save_promises(self, project: str | Path, text: str) -> dict:
        runtime = self._category_for_project(project).runtime
        if runtime is None or not hasattr(runtime, "save_promises"):
            raise StudioError("promises_not_used",
                              "Book promises need a Book Format version made after this update.")
        return runtime.save_promises(self, project, text)

    def title_pdf_status(self, project: str | Path) -> dict:
        """Whether this book needs its own title-page PDF, and whether it has one."""
        category = self._category_for_project(project)
        runtime = category.runtime
        if runtime is None or not hasattr(runtime, "title_pdf_status"):
            return {"required": False, "uploaded": False}
        return runtime.title_pdf_status(self, project)

    def save_title_pdf(self, project: str | Path, raw: bytes) -> dict:
        self._forget_snapshot(project)
        category = self._category_for_project(project)
        runtime = category.runtime
        if runtime is None or not hasattr(runtime, "save_title_pdf"):
            raise StudioError("title_pdf_not_used", "This book's format makes its own title page.")
        return runtime.save_title_pdf(self, project, raw)

    def title_pdf_path(self, project: str | Path) -> Path | None:
        from .format_v2_book_title import BOOK_TITLE_PDF

        if not self.title_pdf_status(project).get("uploaded"):
            return None
        return self.resolve_project(project) / BOOK_TITLE_PDF

    def latest_pdf(self, project: str | Path) -> Path | None:
        """Return only a verified PDF matching the current saved inputs."""
        return self.snapshot(project).latest_pdf

    def _require_repair_support(self, project: str | Path, stage: Stage) -> None:
        """Saved-batch repair exists only for categories without their own runtime."""
        if self._category_for_project(project).runtime is not None:
            raise StudioError(
                "unsupported_repair", "This category does not support saved-batch repair yet.",
                stage=stage,
            )

    def overflow_repair(self, project: str | Path) -> dict | None:
        """Return the current failed-fit diagnosis, if one exists."""
        from .repair import load_report

        self._require_repair_support(project, Stage.BUILD)
        return load_report(ManagedStages(self, project))

    def repair_batch(self, project: str | Path, batch_number: int) -> dict:
        """Open exactly one listed batch with its optimistic-lock checksum."""
        from .repair import repair_batch

        self._require_repair_support(project, Stage.CONTENT)
        return repair_batch(ManagedStages(self, project), batch_number)

    def revise_overflow_batch(
        self, project: str | Path, batch_number: int, text: str,
        expected_sha256: str,
    ) -> dict:
        """Validate a complete batch and keep the exact prior version."""
        from .repair import project_lock, revise_batch

        self._forget_snapshot(project)
        self._require_repair_support(project, Stage.CONTENT)
        stages = ManagedStages(self, project)
        with project_lock(stages):
            return revise_batch(stages, batch_number, text, expected_sha256)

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
        category, _ = self.registry.pair(
            spec.category_id, spec.category_version,
            spec.style_id, spec.style_version,
        )
        if not isinstance(spec.details, dict):
            raise StudioError(
                "invalid_book_details", "Custom book details must be a form object.",
                stage=Stage.DETAILS,
            )
        if set(spec.details) - {field.name for field in category.fields}:
            raise StudioError(
                "invalid_book_details", "This category does not use those custom details.",
                stage=Stage.DETAILS,
            )
        for field in category.fields:
            value = spec.details.get(field.name)
            if field.required and (value is None or str(value).strip() == ""):
                raise StudioError(
                    "missing_book_details", f"Enter {field.label}.", stage=Stage.DETAILS,
                )
            if value is not None and field.kind == "number" and (
                isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise StudioError(
                    "invalid_book_details", f"{field.label} must be a number.",
                    stage=Stage.DETAILS,
                )
            if value is not None and field.kind == "text" and (
                not isinstance(value, str) or len(value) > 2000
                or any(unicodedata.category(char).startswith("C") for char in value)
            ):
                raise StudioError(
                    "invalid_book_details", f"Check {field.label}.",
                    stage=Stage.DETAILS,
                )
            if value is not None and field.kind == "select" and (
                not isinstance(value, str)
                or value not in {option[0] for option in field.options}
            ):
                raise StudioError(
                    "invalid_book_details", f"Choose a valid {field.label}.",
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
        if category.runtime is not None:
            category.runtime.validate_spec(spec)
            return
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

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _journal_path(project_path: Path) -> Path:
        return project_artifact(project_path, ".studio/events.jsonl")

    def studio_metadata(self, spec: BookSpec, project_id: str) -> dict:
        """Pinned identity for an extension's new project metadata."""
        category, style = self.registry.pair(
            spec.category_id, spec.category_version,
            spec.style_id, spec.style_version,
        )
        return {
            "schema_version": STUDIO_SCHEMA_VERSION,
            "project_id": project_id,
            "created_at": self._now(),
            "generation_mode": GenerationMode(spec.generation_mode).value,
            "engine": {"id": category.engine_id,
                       "version": category.engine_version},
            "category": {"id": spec.category_id,
                         "version": spec.category_version},
            "style": {"id": spec.style_id, "version": spec.style_version},
            "definition_fingerprints": self.registry.fingerprints(category, style),
        }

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
        if (self.guided_manager is not None
                and (spec.category_id, spec.category_version)
                not in self.guided_manager.base_registry.categories):
            with self.guided_manager.lifecycle():
                self.guided_manager.ensure_available(
                    spec.category_id, spec.category_version,
                )
                return self._create_project(spec)
        return self._create_project(spec)

    def _create_project(self, spec: BookSpec) -> ProjectSnapshot:
        self._validate_spec(spec)
        category, _ = self.registry.pair(
            spec.category_id, spec.category_version,
            spec.style_id, spec.style_version,
        )
        if category.runtime is not None:
            return category.runtime.create_project(self, spec)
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
            meta["studio"] = self.studio_metadata(spec, target.name)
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

    def fork_preview(self, project: str | Path, category_id: str,
                     category_version: int) -> dict:
        """What differs from the chosen format version, and whether pages can be kept."""
        from .fork_carry import compare

        return compare(self, project, category_id, category_version)

    def fork_keeping_pages(self, project: str | Path, category_id: str,
                           category_version: int) -> tuple[ProjectSnapshot, dict]:
        """Fork, then carry plan, introduction and pages through the new version's checks."""
        from .fork_carry import carry, compare

        preview = compare(self, project, category_id, category_version)
        if not preview.get("keep_possible"):
            raise StudioError("cannot_keep_pages", "This book's pages cannot be kept with that "
                              "format version.", details=(preview.get("reason", ""),))
        created = self.fork_project(project, category_id, category_version)
        report = carry(self, project, created.path)
        return self.snapshot(created.path), report

    def _project_titles(self) -> set[str]:
        titles = set()
        if self.projects_root.is_dir():
            for child in self.projects_root.iterdir():
                try:
                    titles.add(json.loads((child / "meta.json").read_text(encoding="utf-8"))["title"])
                except (OSError, ValueError, TypeError, KeyError):
                    continue
        return titles

    def fork_project(
        self, project: str | Path, category_id: str, category_version: int,
    ) -> ProjectSnapshot:
        """Start a new revision with old files/PDFs untouched.

        Plan and content are not copied here: category contracts may have
        changed, so copying accepted JSON unchecked would risk a subtly broken
        book.  ``fork_keeping_pages`` carries them through the new version's
        checks instead.
        """
        source = self.resolve_project(project)
        self._category_for_project(source)
        try:
            meta = json.loads((source / "meta.json").read_text(encoding="utf-8"))
            studio = meta["studio"]
            category = self.registry.category(category_id, category_version)
            styles = [style for style in self.registry.styles.values()
                      if self.registry.compatible(category, style)]
            if not styles:
                raise StudioError("incompatible_definition", "This category has no available print style.")
            style = styles[0]
            spec = BookSpec(
                niche=meta["niche"], title=fork_title(meta["title"], self._project_titles()),
                author=meta["author"], audience=meta["audience"],
                pages=meta["pages"], year=meta["year"], trim=meta["trim"],
                generation_mode=studio["generation_mode"],
                category_id=category_id, category_version=category_version,
                style_id=style.id, style_version=style.version,
            )
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise StudioError(
                "invalid_project", "The original book details cannot be used for a new version.",
                details=(str(exc),),
            ) from None
        created = self.create_project(spec)
        try:
            self._event(created.path, "project_forked", source_project_id=source.name)
        except OSError:
            pass  # The new project is already durable and usable.
        return created

    def delete_project(self, project: str | Path) -> Path:
        """Take a book out of the list without erasing anything.

        The book folder moves into the hidden ``.deleted`` folder.  Windows
        refuses to move a folder while any file in it is open (a PDF viewer,
        File Explorer, OneDrive or antivirus), so Studio retries briefly and
        then hides the book in place instead: its ``meta.json`` is renamed to
        ``meta.deleted.json``, which removes it from the list.  Moving the
        folder back out of ``.deleted``, or renaming that file back, restores
        the book.
        """
        import time

        path = self.resolve_project(project)
        bin_folder = self.projects_root / ".deleted"
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = bin_folder / f"{path.name}-{stamp}"
        suffix = 1
        while target.exists():
            suffix += 1
            target = bin_folder / f"{path.name}-{stamp}-{suffix}"
        problem = None
        for attempt in range(4):
            try:
                bin_folder.mkdir(exist_ok=True)
                path.rename(target)
                return target
            except OSError as exc:
                problem = exc
                time.sleep(0.25 * (attempt + 1))
        try:
            (path / "meta.json").rename(path / "meta.deleted.json")
            return path / "meta.deleted.json"
        except OSError as exc:
            raise StudioError(
                "delete_failed",
                "Windows would not let Studio delete this book because one of its files is "
                "open. Close its PDF and any File Explorer window showing its folder, then "
                "try again.",
                details=(str(problem), str(exc)),
            ) from None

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
        try:
            found = path.is_dir() and (path / "meta.json").is_file()
        except OSError:          # a name too long for the disk, for example
            found = False
        if not found:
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
        try:
            children = list(self.projects_root.iterdir())
        except OSError:
            return ()
        for child in children:
            try:
                if child.name.startswith(".") or not (child / "meta.json").is_file():
                    continue
            except OSError:
                continue
            try:
                try:
                    projects.append(self.snapshot(child))
                except StudioError:
                    raise
                except Exception as unexpected:
                    # One damaged book must never hide the others: show it
                    # with the problem, and keep the details for Claude.
                    from .error_log import record
                    record(self.projects_root, unexpected, f"checking book {child.name}")
                    raise StudioError(
                        "project_unreadable", "Studio could not read this book's files.",
                        details=(f"{type(unexpected).__name__}: {unexpected}"[:300],),
                    ) from None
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

    @staticmethod
    def _files_signature(path: Path) -> tuple:
        """Every file in a book folder with its size and change time.

        Checking a book reads and re-validates all of its saved answers, which
        takes seconds across a shelf of finished books.  The result depends
        only on these files and on the loaded formats, so it is reused until
        one of them changes.
        """
        entries = []
        pending = [path]
        while pending:
            folder = pending.pop()
            with os.scandir(folder) as scan:
                for entry in scan:
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(entry.path)
                    else:
                        info = entry.stat(follow_symlinks=False)
                        entries.append((entry.path, info.st_size, info.st_mtime_ns))
        return tuple(sorted(entries))

    def snapshot(self, project: str | Path) -> ProjectSnapshot:
        path = self.resolve_project(project)
        registry = self.registry
        try:
            signature = self._files_signature(path)
        except OSError:
            return self._snapshot(path)
        with self._snapshot_lock:
            book_lock = self._book_locks.setdefault(path.name, threading.Lock())
        # One check per book at a time: a second caller (the book list while
        # the start-up warm-up is checking that book) waits and reuses it.
        with book_lock:
            with self._snapshot_lock:
                cached = self._snapshots.get(path.name)
            if cached and cached[0] is registry and cached[1] == signature:
                return cached[2]
            key = self._saved_check_key(registry)
            result = self._saved_checks.get(path.name, signature, key) if key else None
            if result is None:
                result = self._snapshot(path)
                if key and key == self._saved_check_key(registry):
                    self._saved_checks.put(path.name, signature, key, result)
            with self._snapshot_lock:
                self._snapshots[path.name] = (registry, signature, result)
            return result

    def _forget_snapshot(self, project: str | Path) -> None:
        """Drop a book's remembered check whenever Studio changes that book."""
        with self._snapshot_lock:
            self._snapshots.pop(Path(project).name, None)
        if self._saved_checks is not None:
            self._saved_checks.forget(Path(project).name)

    def warm_up(self) -> None:
        """Check every book and Book Format once in the background, so first clicks are instant."""
        def run():
            for warm in (self.list_projects, self.public_definitions):
                try:
                    warm()
                except Exception:   # a warm-up never matters for correctness
                    pass

        threading.Thread(target=run, name="studio-warm-up", daemon=True).start()

    @staticmethod
    def _after_edits(path: Path, snapshot: ProjectSnapshot) -> ProjectSnapshot:
        """After pages are changed, the old PDF no longer matches: say so plainly.

        The book's own check reports that as a PDF that "failed verification",
        which is true but alarming when the person just edited a page.
        """
        from dataclasses import replace

        from .batch_editor import edited_after_last_pdf

        build = snapshot.stages[-1] if snapshot.stages else None
        if (build is None or build.stage != Stage.BUILD or build.state != StageState.ERROR
                or snapshot.latest_pdf is not None or not edited_after_last_pdf(path)):
            return snapshot
        ready = replace(build, state=StageState.READY,
                        message="You changed pages after the last PDF. Make a new PDF to "
                                "include your changes.")
        return replace(snapshot, stages=(*snapshot.stages[:-1], ready))

    def _snapshot(self, path: Path) -> ProjectSnapshot:
        try:
            meta = json.loads((path / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:    # ValueError: bad JSON or unreadable bytes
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
            category = self._category_for_project(path)
            if category.runtime is not None:
                return self._after_edits(path, category.runtime.snapshot(self, path, meta))
            try:
                generation_mode = GenerationMode(studio.get("generation_mode"))
            except (TypeError, ValueError):
                pass                    # an unreadable mode stays None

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
