#!/usr/bin/env python3
"""Normalize a curated Lucide subset into assets/icons/.

Run once at build time (and again if you change the selection):

    npm i lucide-static svgo
    python3 scripts/prepare_icons.py

Steps, in the order the spec requires:
  1. SVGO strips metadata and compresses paths (skipped with a warning if
     npx/svgo is unavailable).
  2. viewBox is forced to "0 0 24 24".
  3. every fill/stroke colour becomes currentColor.
  4. any file containing a gradient, filter, <image> or <text> is rejected.
  5. stroke-width is stripped from the markup entirely, so the print stroke
     is a single CSS variable (config.ICON_STROKE) rather than 30 files.
  6. assets/icons/index.json is written. That file is what the planner reads,
     so the planner can only name icons that exist.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "node_modules" / "lucide-static" / "icons"
OUT = ROOT / "assets" / "icons"
LICENSE_SRC = ROOT / "node_modules" / "lucide-static" / "LICENSE"

# ~34 icons chosen for counting, sorting and light decoration in a 4-12 book.
# `group` is advisory metadata for the planner prompt, not a code path.
SELECTION: dict[str, list[str]] = {
    # countable objects
    "apple": ["fruit", "counting"],
    "banana": ["fruit", "counting"],
    "cherry": ["fruit", "counting"],
    "carrot": ["vegetable", "counting"],
    "egg": ["food", "counting"],
    "candy": ["treat", "counting"],
    "ice-cream-cone": ["treat", "counting"],
    "star": ["shape", "counting", "reward"],
    "heart": ["shape", "counting"],
    "circle": ["shape", "geometry"],
    "square": ["shape", "geometry"],
    "triangle": ["shape", "geometry"],
    "hexagon": ["shape", "geometry"],
    "diamond": ["shape", "geometry"],
    "fish": ["animal", "counting"],
    "bird": ["animal", "counting"],
    "cat": ["animal"],
    "dog": ["animal"],
    "rabbit": ["animal"],
    "turtle": ["animal"],
    "bug": ["animal", "counting"],
    "leaf": ["nature", "counting"],
    "flower": ["nature", "counting"],
    "tree-pine": ["nature"],
    "sun": ["weather"],
    "cloud": ["weather"],
    "snowflake": ["weather", "counting"],
    "umbrella": ["weather"],
    # objects and props
    "car": ["vehicle", "counting"],
    "bus": ["vehicle"],
    "rocket": ["vehicle"],
    "book-open": ["school"],
    "pencil": ["school"],
    "ruler": ["school", "measure"],
    "clock": ["time", "measure"],
    "key": ["object", "counting"],
    "bell": ["object", "counting"],
    "gift": ["object", "counting"],
    "house": ["place"],
    "backpack": ["school"],
    # decoration / UI furniture used by the renderer itself
    "lightbulb": ["decoration", "tip"],
    "sparkles": ["decoration"],
    "award": ["decoration", "reward"],
    "smile": ["decoration"],
    "check": ["decoration"],
    # coding for kids
    "arrow-up": ["coding", "direction"],
    "arrow-down": ["coding", "direction"],
    "arrow-left": ["coding", "direction"],
    "arrow-right": ["coding", "direction"],
    "rotate-cw": ["coding", "direction", "turn"],
    "rotate-ccw": ["coding", "direction", "turn"],
    "repeat": ["coding", "loop"],
    "flag": ["coding", "goal"],
    "bot": ["coding", "character"],
    "x": ["coding", "stop", "decoration"],
    "code": ["coding", "decoration"],
    "check-check": ["coding", "decoration", "reward"],
}

FORBIDDEN = re.compile(r"<(linearGradient|radialGradient|filter|image|text)\b", re.I)


def run_svgo(src_dir: Path, dst_dir: Path) -> bool:
    npx = shutil.which("npx.cmd" if os.name == "nt" else "npx")
    if npx is None:
        return False
    try:
        subprocess.run(
            [npx, "--no-install", "svgo", "--multipass", "-q",
             "-f", str(src_dir), "-o", str(dst_dir)],
            cwd=ROOT, check=True, capture_output=True, timeout=300,
        )
        return True
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        print(f"  svgo unavailable or failed ({exc.__class__.__name__}); "
              f"continuing without it", file=sys.stderr)
        return False


def normalize(svg: str, name: str) -> str:
    if FORBIDDEN.search(svg):
        raise ValueError(f"{name}: contains a gradient, filter, <image> or <text>")
    svg = re.sub(r'\sviewBox="[^"]*"', "", svg, count=1)
    svg = svg.replace("<svg", '<svg viewBox="0 0 24 24"', 1)
    # colours -> currentColor
    svg = re.sub(r'(fill|stroke)="(?!none\b)[^"]*"', r'\1="currentColor"', svg)
    # stroke geometry belongs to CSS, not to 40 files
    svg = re.sub(r'\sstroke-width="[^"]*"', "", svg)
    svg = re.sub(r"\s*<!--.*?-->\s*", "", svg, flags=re.S)
    return svg.strip()


def inner_markup(svg: str) -> str:
    body = re.sub(r"^<svg[^>]*>", "", svg, count=1, flags=re.S)
    body = re.sub(r"</svg>\s*$", "", body, flags=re.S)
    return body.strip()


def main() -> int:
    if not SRC.is_dir():
        print("lucide-static not installed. Run: npm i lucide-static svgo", file=sys.stderr)
        return 1
    OUT.mkdir(parents=True, exist_ok=True)

    missing = [n for n in SELECTION if not (SRC / f"{n}.svg").exists()]
    if missing:
        print(f"not in lucide-static: {missing}", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        stage_in, stage_out = Path(tmp) / "in", Path(tmp) / "out"
        stage_in.mkdir(); stage_out.mkdir()
        for name in SELECTION:
            shutil.copy(SRC / f"{name}.svg", stage_in / f"{name}.svg")
        used_svgo = run_svgo(stage_in, stage_out)
        source = stage_out if used_svgo else stage_in

        index: dict[str, dict] = {}
        for name in sorted(SELECTION):
            raw = (source / f"{name}.svg").read_text(encoding="utf-8")
            svg = normalize(raw, name)
            (OUT / f"{name}.svg").write_text(svg, encoding="utf-8")
            index[name] = {
                "file": f"{name}.svg",
                "keywords": SELECTION[name],
                "inner": inner_markup(svg),
                "license": "ISC",
                "source": "lucide-static",
            }

    if LICENSE_SRC.exists():
        shutil.copy(LICENSE_SRC, OUT / "LUCIDE-LICENSE.txt")

    # Keep the baseline manifest byte-identical on Windows and other hosts.
    # Path.write_text() translates newlines to CRLF on Windows.
    with (OUT / "index.json").open("w", encoding="utf-8", newline="\n") as output:
        output.write(json.dumps(
            {
                "license": "ISC",
                "license_file": "LUCIDE-LICENSE.txt",
                "attribution": "Icons by Lucide (lucide.dev), used under the ISC License.",
                "svgo": used_svgo,
                "icons": index,
            },
            indent=2,
        ))
    print(f"wrote {len(index)} icons to {OUT} (svgo={used_svgo})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
