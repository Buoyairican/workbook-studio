"""Bring Studio up to date from GitHub each time it is opened.

The desktop icon runs this before Studio starts.  It does what ``git pull``
does, but only when that is safe:

- the folder is a git copy, git is installed, and GitHub can be reached in time;
- the newest version simply follows this one (nothing was committed on this PC);
- none of Studio's own files were changed on this PC.

Otherwise Studio opens as it is, and says why when that needs the person's
attention.  Books live in ``book/``, which git ignores, so an update never
touches them.  When the update brings new Python or icon packages, they are
installed too, as the installer would.

Put a file called ``no-auto-update.txt`` next to the launcher to switch this off.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RECORD = ROOT / ".studio-update.json"
OFF_SWITCH = ROOT / "no-auto-update.txt"
FETCH_SECONDS = 45
INSTALL_SECONDS = 900


def _run(command: list[str], timeout: float) -> tuple[int, str]:
    """Run a command in Studio's folder without a console window; (exit code, output)."""
    options = {"cwd": str(ROOT), "capture_output": True, "text": True, "timeout": timeout,
               "env": {**os.environ, "GIT_TERMINAL_PROMPT": "0"}, "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW
        options["shell"] = command[0] == "npm"         # npm is a .cmd file on Windows
    try:
        done = subprocess.run(command, **options)
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, str(exc)
    return done.returncode, (done.stdout or "") + (done.stderr or "")


def _git(*args: str, timeout: float = 30) -> tuple[int, str]:
    return _run(["git", *args], timeout)


def _python() -> str:
    """The console Python next to the one running (pythonw cannot show pip's output)."""
    here = Path(sys.executable)
    console = here.with_name("python.exe") if here.name.lower() == "pythonw.exe" else here
    return str(console if console.exists() else here)


def _result(state: str, message: str = "", **extra) -> dict:
    return {"state": state, "message": message, "at": time.time(), **extra}


def _save(result: dict) -> dict:
    try:
        RECORD.write_text(json.dumps(result, indent=2), encoding="utf-8")
    except OSError:
        pass
    return result


def _install_new_packages(changed: list[str]) -> list[str]:
    """Install what the update needs, as the installer does; plain warnings for what failed."""
    warnings = []
    if any(name.startswith("requirements") and name.endswith(".txt") for name in changed):
        code, output = _run([_python(), "-m", "pip", "install", "--disable-pip-version-check",
                             "-r", "requirements-studio.txt"], INSTALL_SECONDS)
        if code != 0:
            warnings.append("Its new Python packages could not be installed.")
    icons = any(name in ("package.json", "package-lock.json", "scripts/prepare_icons.py")
                for name in changed)
    if any(name in ("package.json", "package-lock.json") for name in changed):
        code, _ = _run(["npm", "install"], INSTALL_SECONDS)
        if code != 0:
            warnings.append("Its new icon packages could not be installed.")
            icons = False
    if icons:
        code, _ = _run([_python(), "scripts/prepare_icons.py"], INSTALL_SECONDS)
        if code != 0:
            warnings.append("Its icons could not be prepared.")
    return warnings


def update() -> dict:
    """Update this copy of Studio if that is safe; what happened, also saved for Studio to show.

    state is "updated", "current" (already the newest), "skipped" (not a git copy,
    switched off, or GitHub not reachable: nothing to tell the person) or
    "blocked" (an update exists but could not be applied safely: tell them).
    """
    if os.environ.get("WORKBOOK_STUDIO_NO_UPDATE") or OFF_SWITCH.exists():
        return _result("skipped", "Automatic updates are switched off.")
    if not (ROOT / ".git").exists():
        return _result("skipped", "This copy of Studio was not made with git.")
    code, upstream = _git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if code != 0 or "/" not in upstream.strip():
        return _result("skipped", "Git is not installed, or this copy does not follow GitHub.")
    remote, branch = upstream.strip().split("/", 1)
    code, _ = _git("fetch", "--quiet", remote, branch, timeout=FETCH_SECONDS)
    if code != 0:
        return _result("skipped", "GitHub could not be reached, so Studio opened as it is.")
    code, behind = _git("rev-list", "--count", "HEAD..@{u}")
    if code != 0 or not behind.strip().isdigit():
        return _result("skipped", "Studio could not compare its version with GitHub.")
    if int(behind) == 0:
        return _save(_result("current", "Studio is up to date."))
    code, _ = _git("merge-base", "--is-ancestor", "HEAD", "@{u}")
    if code != 0:
        return _save(_result(
            "blocked", "A new version of Studio is on GitHub, but this copy has its own saved "
            "changes, so it was not updated automatically. Ask Claude to bring it up to date."))
    code, dirty = _git("status", "--porcelain", "--untracked-files=no")
    if code != 0 or dirty.strip():
        names = [line[3:] for line in dirty.splitlines() if line.strip()][:5]
        return _save(_result(
            "blocked", "A new version of Studio is on GitHub, but some of Studio's files were "
            "changed on this PC, so it was not updated automatically. Ask Claude to bring it up "
            "to date.", files=names))
    _, before = _git("rev-parse", "HEAD")
    code, output = _git("merge", "--ff-only", "--quiet", "@{u}", timeout=120)
    if code != 0:
        return _save(_result("blocked", "Studio could not update itself. Your current version "
                             "is open. Ask Claude to bring it up to date.",
                             detail=output.strip()[-400:]))
    _, after = _git("rev-parse", "HEAD")
    _, names = _git("diff", "--name-only", before.strip(), after.strip())
    changed = [name.strip() for name in names.splitlines() if name.strip()]
    warnings = _install_new_packages(changed)
    message = "Studio updated itself to the newest version."
    if warnings:
        message += (" " + " ".join(warnings) + " Double-click \"Install Workbook Studio.cmd\" "
                    "once to finish the update.")
    return _save(_result("updated", message, changes=int(behind),
                         previous=before.strip()[:12], current=after.strip()[:12]))


def recent(seconds: float = 900) -> dict | None:
    """The last update that needs telling, if it happened in the last ``seconds``."""
    try:
        record = json.loads(RECORD.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (not isinstance(record, dict) or record.get("state") not in ("updated", "blocked")
            or not isinstance(record.get("at"), (int, float))
            or time.time() - record["at"] > seconds):
        return None
    return {key: record[key] for key in ("state", "message", "at") if key in record}
