"""One-shot environment setup and health check.

Exists so an agent runs one command instead of four, and so a failure names
the fix instead of a stack trace.
"""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

from . import config as C

ROOT = C.ROOT_DIR
PY_DEPS = ["jsonschema", "playwright", "pikepdf", "pypdfium2", "numpy"]


def _run(cmd: list[str], label: str) -> tuple[bool, str]:
    try:
        p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=900)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"{label}: {exc.__class__.__name__}"
    if p.returncode != 0:
        tail = (p.stderr or p.stdout).strip().splitlines()[-3:]
        return False, f"{label}: exit {p.returncode}\n    " + "\n    ".join(tail)
    return True, f"{label}: ok"


def _chromium_path() -> str | None:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            path = pw.chromium.executable_path
        return path if Path(path).exists() else None
    except Exception:
        return None


def checks() -> list[tuple[str, bool, str]]:
    rows: list[tuple[str, bool, str]] = []
    missing_py = [m for m in PY_DEPS if importlib.util.find_spec(m) is None]
    rows.append(("python packages", not missing_py,
                 f"missing: {', '.join(missing_py)}" if missing_py else ""))
    rows.append(("chromium", _chromium_path() is not None,
                 "run: python3 -m playwright install chromium"))
    rows.append(("lucide-static", (ROOT / "node_modules" / "lucide-static").is_dir(),
                 "run: npm i lucide-static svgo"))
    index = C.ICON_DIR / "index.json"
    rows.append(("icon library", index.exists(),
                 "run: python3 scripts/prepare_icons.py"))
    fonts = [C.FONT_DIR / "ComicNeue-Regular.ttf", C.FONT_DIR / "ComicNeue-Bold.ttf"]
    rows.append(("interior font", all(f.exists() for f in fonts),
                 "assets/fonts/ComicNeue-*.ttf are missing from the repo"))
    return rows


def doctor() -> int:
    ok = True
    for name, passed, hint in checks():
        print(f"  [{'x' if passed else ' '}] {name}" + ("" if passed else f"   — {hint}"),
              file=sys.stderr)
        ok = ok and passed
    if ok:
        print("  environment is ready", file=sys.stderr)
    return 0 if ok else 1


def setup() -> int:
    steps: list[tuple[str, list[str]]] = []
    if not (ROOT / "node_modules" / "lucide-static").is_dir():
        npm = shutil.which("npm")
        if not npm:
            print("npm not found — install Node.js first", file=sys.stderr)
            return 1
        steps.append(("npm i lucide-static svgo", [npm, "i", "lucide-static", "svgo"]))
    missing_py = [m for m in PY_DEPS if importlib.util.find_spec(m) is None]
    if missing_py:
        steps.append(("pip install", [sys.executable, "-m", "pip", "install",
                                      "--break-system-packages", "--quiet", *missing_py]))
    if _chromium_path() is None:
        steps.append(("playwright install chromium",
                      [sys.executable, "-m", "playwright", "install", "chromium"]))

    for label, cmd in steps:
        ok, msg = _run(cmd, label)
        print("  " + msg, file=sys.stderr)
        if not ok:
            return 1

    if not (C.ICON_DIR / "index.json").exists() or steps:
        ok, msg = _run([sys.executable, "scripts/prepare_icons.py"], "prepare icons")
        print("  " + msg, file=sys.stderr)
        if not ok:
            return 1

    return doctor()
