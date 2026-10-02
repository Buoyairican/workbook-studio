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
from .block_grid import install as _install_grid
from .block_checks import install as _install_checks

_install_grid()           # register the dot grid before anything reads the block pieces
_install_checks()         # blocks may carry their own rules as small formulas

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
