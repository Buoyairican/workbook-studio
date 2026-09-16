"""Visual and fitted-HTML characterization for the current renderer."""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

from scripts import current_engine_baseline as current


ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "tests" / "fixtures" / "current-engine-baseline.json"


def test_current_engine_matches_the_recorded_baseline():
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            str(ROOT / "scripts" / "current_engine_baseline.py"),
            "check",
            "--baseline",
            str(BASELINE),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_current_engine_baseline_requires_every_selected_raster_page():
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    incomplete = copy.deepcopy(baseline)
    del incomplete["trims"]["6x9"]["raster_fingerprints"]["17"]

    problems = current.differences(incomplete, baseline)
    assert "6x9: expected raster page set differs" in problems
