"""Capture or check hashes for the saved legacy workbook artifacts.

This tool deliberately reads the ignored ``book/`` tree without copying it or
rebuilding anything.  It records the inputs that determine a workbook and the
three core generated artifacts.  Covers and other publishing files are outside
the renderer-preservation boundary and are intentionally omitted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path


SCHEMA_VERSION = 1
REQUIRED_CORE_FILES = (
    "meta.json",
    "plan.json",
    "intro.json",
    "out/book.html",
    "out/book.pdf",
    "out/plan.html",
)
OPTIONAL_CORE_FILES = ("blocks.json",)


def _digest(path: Path) -> dict[str, int | str]:
    sha = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
            size += len(chunk)
    return {"sha256": sha.hexdigest(), "size": size}


def _workspace_files(workspace: Path, content_pages: int) -> list[Path]:
    required = [workspace / name for name in REQUIRED_CORE_FILES]
    missing = [path.relative_to(workspace).as_posix()
               for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError(
            f"{workspace.name}: required legacy files are missing: "
            + ", ".join(missing)
        )

    expected_batches = (content_pages + 7) // 8
    batches = sorted((workspace / "content").glob("batch-*.json"))
    expected_names = {f"batch-{number:02d}.json"
                      for number in range(1, expected_batches + 1)}
    actual_names = {path.name for path in batches if path.is_file()}
    if actual_names != expected_names:
        missing_names = sorted(expected_names - actual_names)
        unexpected_names = sorted(actual_names - expected_names)
        details = []
        if missing_names:
            details.append("missing " + ", ".join(missing_names))
        if unexpected_names:
            details.append("unexpected " + ", ".join(unexpected_names))
        raise ValueError(
            f"{workspace.name}: content batch set is invalid ("
            + "; ".join(details) + ")"
        )

    optional = [workspace / name for name in OPTIONAL_CORE_FILES]
    return required + [path for path in optional if path.is_file()] + batches


def capture(book_root: Path, workspace_names: list[str] | None = None) -> dict:
    book_root = book_root.resolve()
    if workspace_names is None:
        workspaces = sorted(
            path for path in book_root.iterdir()
            if path.is_dir() and (path / "meta.json").is_file()
        )
    else:
        workspaces = []
        for name in workspace_names:
            workspace = (book_root / name).resolve()
            try:
                workspace.relative_to(book_root)
            except ValueError:
                raise ValueError(
                    f"legacy workspace escapes the book root: {name!r}"
                ) from None
            workspaces.append(workspace)

    result: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "purpose": "Immutable hashes of saved legacy workbook inputs and outputs",
        "workspaces": {},
    }
    entries: dict[str, object] = result["workspaces"]  # type: ignore[assignment]

    for workspace in workspaces:
        if not (workspace / "meta.json").is_file():
            raise FileNotFoundError(f"legacy workspace is missing: {workspace}")
        meta = json.loads((workspace / "meta.json").read_text(encoding="utf-8"))
        content_pages = meta.get("pages")
        if not isinstance(content_pages, int) or content_pages < 1:
            raise ValueError(f"{workspace.name}: meta.json has invalid pages")
        files = {
            path.relative_to(workspace).as_posix(): _digest(path)
            for path in _workspace_files(workspace, content_pages)
        }
        entries[workspace.name] = {
            "title": meta.get("title", workspace.name),
            "content_pages": meta.get("pages"),
            "trim": meta.get("trim", "6x9 (legacy default)"),
            "files": files,
        }
    return result


def differences(expected: dict, actual: dict) -> list[str]:
    problems: list[str] = []
    if expected.get("schema_version") != actual.get("schema_version"):
        problems.append("manifest schema version differs")

    expected_workspaces = expected.get("workspaces", {})
    actual_workspaces = actual.get("workspaces", {})
    for name, expected_entry in expected_workspaces.items():
        if name not in actual_workspaces:
            problems.append(f"{name}: workspace is missing")
            continue
        actual_entry = actual_workspaces[name]
        expected_files = expected_entry.get("files", {})
        actual_files = actual_entry.get("files", {})
        for relative, expected_file in expected_files.items():
            if relative not in actual_files:
                problems.append(f"{name}/{relative}: file is missing")
            elif expected_file != actual_files[relative]:
                problems.append(f"{name}/{relative}: content changed")
        for relative in actual_files.keys() - expected_files.keys():
            problems.append(f"{name}/{relative}: unexpected scoped file")
    return problems


def _inside(path: Path, directory: Path) -> bool:
    try:
        path.resolve().relative_to(directory.resolve())
        return True
    except ValueError:
        return False


def _write_json(path: Path, value: dict, *, force: bool = False) -> None:
    if path.exists() and not force:
        raise FileExistsError(
            f"manifest already exists: {path}; pass --force to replace it"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("capture", "check"))
    parser.add_argument("--book-root", type=Path, default=Path("book"))
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("tests/fixtures/legacy-manifest.json"),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace an existing manifest when capturing",
    )
    args = parser.parse_args(argv)

    if args.action == "capture":
        if _inside(args.manifest, args.book_root):
            print(
                "refusing to write a manifest inside the user-owned book tree",
                file=sys.stderr,
            )
            return 1
        try:
            manifest = capture(args.book_root)
            _write_json(args.manifest, manifest, force=args.force)
        except (FileExistsError, FileNotFoundError, ValueError,
                json.JSONDecodeError) as exc:
            print(f"legacy artifact capture failed: {exc}", file=sys.stderr)
            return 1
        print(
            f"captured {len(manifest['workspaces'])} legacy workspaces -> "
            f"{args.manifest}"
        )
        return 0

    try:
        expected = json.loads(args.manifest.read_text(encoding="utf-8"))
        names = list(expected.get("workspaces", {}))
        actual = capture(args.book_root, names)
    except (FileNotFoundError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"legacy artifact check failed: {exc}", file=sys.stderr)
        return 1
    problems = differences(expected, actual)
    if problems:
        print("legacy artifact check failed:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    print(f"legacy artifact check passed ({len(names)} workspaces)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
