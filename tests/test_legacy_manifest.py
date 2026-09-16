"""Guard the saved books without rebuilding or modifying them."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import snapshot_legacy as legacy


ROOT = Path(__file__).resolve().parent.parent
BOOK_ROOT = ROOT / "book"
MANIFEST = ROOT / "tests" / "fixtures" / "legacy-manifest.json"


def test_saved_legacy_artifacts_match_the_recorded_manifest():
    assert BOOK_ROOT.is_dir(), "the recorded user-owned legacy books are missing"

    expected = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert len(expected["workspaces"]) == 6

    result = subprocess.run(
        [
            sys.executable,
            "-B",
            str(ROOT / "scripts" / "snapshot_legacy.py"),
            "check",
            "--book-root",
            str(BOOK_ROOT),
            "--manifest",
            str(MANIFEST),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def _fake_workspace(book_root: Path, *, pages: int = 9) -> Path:
    workspace = book_root / "Example_Book"
    for relative, content in {
        "meta.json": json.dumps({"title": "Example", "pages": pages}),
        "plan.json": "{}",
        "intro.json": "{}",
        "out/book.html": "<html></html>",
        "out/book.pdf": "fake-pdf",
        "out/plan.html": "<html></html>",
    }.items():
        path = workspace / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    for number in range(1, (pages + 7) // 8 + 1):
        path = workspace / "content" / f"batch-{number:02d}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}", encoding="utf-8")
    return workspace


def test_capture_requires_the_exact_content_batch_names(tmp_path):
    book_root = tmp_path / "book"
    workspace = _fake_workspace(book_root)
    (workspace / "content" / "batch-02.json").rename(
        workspace / "content" / "batch-99.json"
    )

    with pytest.raises(ValueError, match="batch-02.json"):
        legacy.capture(book_root)


def test_comparison_reports_changed_missing_and_unexpected_files(tmp_path):
    book_root = tmp_path / "book"
    workspace = _fake_workspace(book_root)
    expected = legacy.capture(book_root)

    (workspace / "plan.json").write_text('{"changed": true}', encoding="utf-8")
    (workspace / "intro.json").unlink()
    (workspace / "blocks.json").write_text("{}", encoding="utf-8")

    # Required-file validation is intentionally earlier and louder than hashes.
    with pytest.raises(FileNotFoundError, match="intro.json"):
        legacy.capture(book_root, [workspace.name])

    (workspace / "intro.json").write_text("{}", encoding="utf-8")
    actual = legacy.capture(book_root, [workspace.name])
    problems = legacy.differences(expected, actual)
    assert any("plan.json: content changed" in problem for problem in problems)
    assert any("blocks.json: unexpected scoped file" in problem
               for problem in problems)


def test_capture_rejects_path_escape(tmp_path):
    book_root = tmp_path / "book"
    book_root.mkdir()
    with pytest.raises(ValueError, match="escapes the book root"):
        legacy.capture(book_root, ["../outside"])


def test_capture_will_not_replace_a_manifest_without_force(tmp_path, capsys):
    book_root = tmp_path / "book"
    _fake_workspace(book_root)
    manifest = tmp_path / "legacy.json"
    manifest.write_text("keep-me", encoding="utf-8")

    result = legacy.main([
        "capture", "--book-root", str(book_root), "--manifest", str(manifest)
    ])
    assert result == 1
    assert manifest.read_text(encoding="utf-8") == "keep-me"
    assert "--force" in capsys.readouterr().err


def test_capture_will_not_write_inside_the_book_tree(tmp_path, capsys):
    book_root = tmp_path / "book"
    workspace = _fake_workspace(book_root)
    result = legacy.main([
        "capture",
        "--book-root",
        str(book_root),
        "--manifest",
        str(workspace / "meta.json"),
        "--force",
    ])
    assert result == 1
    assert "refusing" in capsys.readouterr().err
