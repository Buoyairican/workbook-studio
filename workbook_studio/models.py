"""Stable data contracts shared by the future GUI and generation adapters."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from pathlib import Path


class GenerationMode(str, Enum):
    MANUAL = "manual"
    API = "api"


class Stage(str, Enum):
    DETAILS = "details"
    BLOCKS = "blocks"
    PLAN = "plan"
    INTRO = "intro"
    CONTENT = "content"
    BUILD = "build"


class StageState(str, Enum):
    LOCKED = "locked"
    READY = "ready"
    SKIPPED = "skipped"
    COMPLETE = "complete"
    ERROR = "error"


@dataclass(frozen=True)
class BookSpec:
    niche: str
    title: str
    author: str
    audience: str
    pages: int = 80
    year: int = field(default_factory=lambda: date.today().year)
    trim: str = "6x9"
    generation_mode: GenerationMode = GenerationMode.MANUAL
    category_id: str = "legacy-workbook"
    category_version: int = 1
    style_id: str = "legacy-monochrome-comic-neue"
    style_version: int = 1
    details: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class StageSnapshot:
    stage: Stage
    state: StageState
    completed: int = 0
    total: int = 1
    message: str = ""


@dataclass(frozen=True)
class ProjectSnapshot:
    project_id: str
    path: Path
    title: str
    author: str
    managed: bool
    generation_mode: GenerationMode | None
    stages: tuple[StageSnapshot, ...]
    latest_pdf: Path | None = None
    completed_batches: tuple[int, ...] = ()


class StudioError(Exception):
    """An error safe to present in plain language while retaining detail."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: tuple[str, ...] = (),
        stage: Stage | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        self.stage = stage

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "details": list(self.details),
            "stage": self.stage.value if self.stage else None,
        }
