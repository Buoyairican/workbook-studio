"""UI-independent application layer for the local Workbook Studio."""

from .models import (
    BookSpec,
    GenerationMode,
    ProjectSnapshot,
    Stage,
    StageSnapshot,
    StageState,
    StudioError,
)
from .service import WorkbookService
from .build import BuildReadiness, BuildResult

__all__ = [
    "BookSpec",
    "BuildReadiness",
    "BuildResult",
    "GenerationMode",
    "ProjectSnapshot",
    "Stage",
    "StageSnapshot",
    "StageState",
    "StudioError",
    "WorkbookService",
]
