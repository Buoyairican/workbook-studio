"""One acceptance boundary for pasted answers and future API responses.

Only managed projects can be changed. Validation happens completely before an
answer is published, and a published answer is never silently overwritten.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kidsbook import config as C
from kidsbook import content, dedup, icons, planner, select
from kidsbook.profiles import band_for_age
from kidsbook.schema import check_plan, lint_page, validate
from kidsbook.workspace import Workspace

from .models import Stage, StudioError
from .storage import atomic_write_json, atomic_write_text, project_artifact

if TYPE_CHECKING:
    from .service import WorkbookService


_FENCE = re.compile(r"^```(?:json)?[ \t]*\r?\n(.*?)^```[ \t]*\r?$", re.I | re.S | re.M)
_MAX_RESPONSE_CHARS = 8_000_000


def _stage(value: Stage | str) -> Stage:
    try:
        stage = Stage(value)
    except (TypeError, ValueError):
        raise StudioError("unsupported_stage", "Choose a valid generation stage.") from None
    if stage not in (Stage.BLOCKS, Stage.PLAN, Stage.INTRO, Stage.CONTENT):
        raise StudioError("unsupported_stage", "This stage does not accept an LLM answer.")
    return stage


def _parse_response(payload: str | dict, stage: Stage) -> Any:
    if isinstance(payload, str):
        if len(payload) > _MAX_RESPONSE_CHARS:
            raise StudioError("response_too_large", "The pasted answer is too large.", stage=stage)
        text = payload.strip().lstrip("\ufeff")
        if "```" in text:
            matches = list(_FENCE.finditer(text))
            if len(matches) != 1 or "```" in text[:matches[0].start()] + text[matches[0].end():]:
                raise StudioError(
                    "invalid_json", "Paste one complete JSON answer, not several code blocks.",
                    stage=stage,
                )
            text = matches[0].group(1)
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise StudioError(
                "invalid_json", "The pasted answer is not valid JSON.",
                details=(f"Line {exc.lineno}, column {exc.colno}: {exc.msg}",),
                stage=stage,
            ) from None
    return payload


class ManagedStages:
    def __init__(self, service: WorkbookService, project: str | Path):
        self.service = service
        self.path = service.resolve_project(project)
        self.workspace = Workspace(self.path)
        self._artifact("meta.json")
        try:
            self.meta = self.workspace.meta
        except (OSError, ValueError) as exc:
            raise StudioError(
                "invalid_project", "The workbook project metadata cannot be read.",
                details=(str(exc),),
            ) from None
        if not isinstance(self.meta, dict):
            raise StudioError("invalid_project", "The workbook metadata must be a JSON object.")
        studio = self.meta.get("studio")
        if (
            not isinstance(studio, dict)
            or type(studio.get("schema_version")) is not int
            or studio.get("schema_version") != 1
        ):
            raise StudioError(
                "read_only_project",
                "Existing legacy books are read-only here; start a new Studio project.",
            )
        if (
            any(not isinstance(self.meta.get(field), str) for field in (
                "niche", "title", "author", "audience", "age_band", "trim",
            ))
            or isinstance(self.meta.get("pages"), bool)
            or not isinstance(self.meta.get("pages"), int)
            or isinstance(self.meta.get("year"), bool)
            or not isinstance(self.meta.get("year"), int)
        ):
            raise StudioError(
                "invalid_project", "The workbook project details are incomplete or invalid.",
            )
        try:
            C.get_trim(self.meta["trim"])
            if not 1 <= self.meta["pages"] <= 822:
                raise ValueError("content page count is outside the supported range")
            if band_for_age(self.meta["audience"]) != self.meta["age_band"]:
                raise ValueError("the saved age band does not match the audience")
        except ValueError as exc:
            raise StudioError(
                "invalid_project", "The workbook project details need attention.",
                details=(str(exc),),
            ) from None
        from .service import ENGINE_ID, ENGINE_VERSION, STYLE_ID, STYLE_VERSION

        if (
            studio.get("project_id") != self.path.name
            or any(
                not isinstance(studio.get(key), dict)
                or type(studio[key].get("version")) is not int
                for key in ("engine", "category", "style")
            )
            or studio.get("engine") != {"id": ENGINE_ID, "version": ENGINE_VERSION}
            or studio.get("category") != {"id": ENGINE_ID, "version": ENGINE_VERSION}
            or studio.get("style") != {"id": STYLE_ID, "version": STYLE_VERSION}
        ):
            raise StudioError(
                "unsupported_project_version",
                "This project's engine or style version is not supported here.",
            )

    def _artifact(self, relative: str | Path, stage: Stage | None = None) -> Path:
        try:
            return project_artifact(self.path, relative)
        except ValueError as exc:
            raise StudioError(
                "invalid_artifact_path", "A project file points outside its book folder.",
                details=(str(exc),), stage=stage,
            ) from None

    def _selection(self) -> list[str]:
        self._artifact("blocks.json", Stage.BLOCKS)
        try:
            if self.workspace.blocks_path.is_file():
                validate("selection", json.loads(
                    self.workspace.blocks_path.read_text(encoding="utf-8")
                ))
            return self.workspace.selection()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise StudioError(
                "invalid_selection", "The saved block selection needs attention.",
                details=(str(exc),), stage=Stage.BLOCKS,
            ) from None

    def _plan(self) -> dict:
        self._artifact("plan.json", Stage.PLAN)
        self._selection()
        try:
            problems = self.workspace.check_plan()
            if problems:
                raise ValueError("; ".join(problems[:8]))
            return self.workspace.load_plan()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise StudioError(
                "invalid_plan", "A valid plan is required before this step.",
                details=(str(exc),), stage=Stage.PLAN,
            ) from None

    def _batch(self, plan: dict, number: int | None) -> list[dict]:
        batches = self.workspace.batches(plan)
        if (isinstance(number, bool) or not isinstance(number, int)
                or not 1 <= number <= len(batches)):
            raise StudioError(
                "invalid_batch", f"Choose a content batch from 1 to {len(batches)}.",
                stage=Stage.CONTENT,
            )
        return batches[number - 1]

    def prompt(self, stage_value: Stage | str, *, batch_number: int | None = None) -> str:
        stage = _stage(stage_value)
        m = self.meta
        trim = m.get("trim", C.DEFAULT_TRIM)
        if stage is Stage.BLOCKS:
            return select.build_prompt(
                m["niche"], m["title"], m["audience"], m["age_band"],
                m["pages"], trim=trim,
            )
        if stage is Stage.PLAN:
            return planner.build_prompt(
                m["niche"], m["title"], m["author"], m["audience"],
                m["age_band"], m["pages"], trim=trim, blocks=self._selection(),
            )
        plan = self._plan()
        if stage is Stage.INTRO:
            body = content.INTRO_PROMPT.format(
                niche=m["niche"], title=m["title"], audience=m["audience"],
                review=content.review_note(),
            )
            summary = dedup.plan_summary(plan)
            if summary:
                body += ("\n\n## What this book actually covers\n\n"
                         "Use these specifics in your introduction — they make "
                         "it concrete and unique to this book:\n\n" + summary)
            return body
        batch = self._batch(plan, batch_number)
        return content.build_batch_prompt(
            plan, batch, m["niche"], m["title"], m["audience"], trim=trim,
        )

    def accept(
        self, stage_value: Stage | str, payload: str | dict,
        *, batch_number: int | None = None,
    ):
        stage = _stage(stage_value)
        data = _parse_response(payload, stage)
        self._artifact(".studio/events.jsonl", stage)
        if stage is Stage.BLOCKS:
            self._artifact("blocks.json", stage)
            destination = self.workspace.blocks_path
            if self.workspace.plan_path.exists() and not destination.exists():
                raise StudioError(
                    "stage_locked", "The plan already exists. Its block set cannot change.",
                    stage=stage,
                )
            kind = "selection"
        elif stage is Stage.PLAN:
            self._artifact("plan.json", stage)
            destination = self.workspace.plan_path
            kind = "plan"
        elif stage is Stage.INTRO:
            self._plan()
            self._artifact("intro.json", stage)
            destination = self.workspace.intro_path
            kind = "intro"
        else:
            plan = self._plan()
            batch = self._batch(plan, batch_number)
            self._artifact(f"content/batch-{batch_number:02d}.json", stage)
            destination = self.workspace.batch_content(batch_number)
            kind = "batch"

        try:
            validate(kind, data, trim=self.workspace.trim)
            if stage is Stage.BLOCKS:
                problems = select.check(
                    data["blocks"], self.meta["age_band"], self.workspace.trim,
                )
            elif stage is Stage.PLAN:
                if data["age_band"] != self.meta["age_band"]:
                    problems = ["The plan's age band does not match the book audience."]
                else:
                    problems = check_plan(
                        data, self.meta["pages"], set(icons.names()),
                        self._selection(), trim=self.workspace.trim,
                    )
            elif stage is Stage.CONTENT:
                content._align(data["pages"], batch)
                problems = [warning for page in data["pages"]
                            for warning in lint_page(page)]
            else:
                problems = []
            if problems:
                raise ValueError("; ".join(problems[:8]))
        except (ValueError, KeyError, TypeError) as exc:
            raise StudioError(
                "invalid_response", "This answer needs correction before it can be saved.",
                details=(str(exc),), stage=stage,
            ) from None

        if destination.exists():
            try:
                if json.loads(destination.read_text(encoding="utf-8")) == data:
                    try:
                        self._refresh_briefs(stage, data)
                    except (OSError, ValueError, StudioError) as exc:
                        raise StudioError(
                            "saved_followup_failed",
                            "The answer is saved, but its next prompt could not be repaired.",
                            details=(str(exc),), stage=stage,
                        ) from None
                    return self.service.snapshot(self.path)
            except (OSError, ValueError):
                pass
            raise StudioError(
                "already_accepted", "This step already has a saved answer; it was not overwritten.",
                details=(str(destination),), stage=stage,
            )
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(destination, data, replace=False)
        except FileExistsError:
            raise StudioError(
                "already_accepted", "Another answer was saved first; this one was not overwritten.",
                details=(str(destination),), stage=stage,
            ) from None
        except OSError as exc:
            raise StudioError(
                "save_failed", "The answer could not be saved. Existing work is unchanged.",
                details=(str(exc),), stage=stage,
            ) from None
        try:
            self.service._event(
                self.path, "answer_accepted", stage=stage.value,
                batch_number=batch_number if stage is Stage.CONTENT else None,
            )
            self._refresh_briefs(stage, data)
        except (OSError, ValueError, StudioError) as exc:
            raise StudioError(
                "saved_followup_failed",
                "The answer was saved, but its progress log or next prompt could not "
                "be updated. Reopen the project to resume.",
                details=(str(exc),), stage=stage,
            ) from None
        return self.service.snapshot(self.path)

    def _refresh_briefs(self, stage: Stage, data: dict) -> None:
        if stage is Stage.BLOCKS:
            self._write_brief("01-plan-brief.md", Stage.PLAN, self.workspace.plan_path)
        elif stage is Stage.PLAN:
            self._write_brief("02-intro-brief.md", Stage.INTRO, self.workspace.intro_path)
            for number, _ in enumerate(self.workspace.batches(data), 1):
                self._write_brief(
                    f"batches/batch-{number:02d}.md", Stage.CONTENT,
                    self.workspace.batch_content(number), batch_number=number,
                )

    def _write_brief(
        self, name: str, stage: Stage, answer_path: Path,
        *, batch_number: int | None = None,
    ) -> None:
        prompt = self.prompt(stage, batch_number=batch_number)
        brief_path = self._artifact(name, stage)
        note = (
            f"<!-- Answer this by writing {answer_path} — JSON only, "
            "no prose, no fence. -->\n\n"
        )
        atomic_write_text(brief_path, note + prompt)
