"""Capture or verify the deterministic renderer's current behavior.

The legacy manifest protects saved user artifacts.  This separate baseline
builds synthetic fixed-seed books in a temporary directory, records the exact
fitted HTML hash, and stores compact grayscale fingerprints for representative
PDF pages.  PDF bytes are intentionally not hashed because browser metadata and
object serialization are not a visual contract.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.metadata
import json
import platform
import sys
import tempfile
import zlib
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kidsbook import config as C
from kidsbook import export as export_stage
from kidsbook import fit as fit_stage
from kidsbook import mock
from kidsbook.render import Book


SCHEMA_VERSION = 1
CONTENT_PAGES = 12
PLAN_SEED = 37
CONTENT_SEED = 41
RENDER_SCALE = 2.0
RENDER_DPI = int(72 * RENDER_SCALE)
FINGERPRINT_SIDE = 96
MEAN_DELTA_LIMIT = 0.75
CHANGED_CELL_LIMIT = 0.005
CELL_DELTA_THRESHOLD = 12
PHYSICAL_PAGES = (1, 3, 6, 11, 17)
TRIMS = ("6x9", "8.5x11")
PACKAGES = ("jsonschema", "numpy", "pikepdf", "playwright", "pypdfium2")

# Freeze the catalogue offered to the mock planner.  Adding a new block later
# must not silently change this legacy-engine fixture through list ordering.
BLOCKS = (
    "explain",
    "problem-grid",
    "count-objects",
    "match-columns",
    "read-passage",
    "draw-frame",
    "maze-path",
    "odd-one-out",
    "matrix-reasoning",
    "mini-sudoku",
    "function-machine",
    "word-search",
)


def _sha256(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _jsonable(value):
    """Normalize integer dictionary keys exactly as JSON persistence does."""
    return json.loads(json.dumps(value))


def _environment(root: Path, browser_version: str) -> dict:
    return {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "browser": browser_version,
        "packages": {
            name: importlib.metadata.version(name) for name in PACKAGES
        },
        "package_lock_sha256": _sha256(root / "package-lock.json"),
        "requirements_lock_sha256": _sha256(root / "requirements-lock.txt"),
        "icon_index_sha256": _sha256(C.ICON_DIR / "index.json"),
        "font_sha256": {
            path.name: _sha256(path)
            for path in sorted(C.FONT_DIR.glob("ComicNeue-*.ttf"))
        },
    }


def _book(trim_label: str) -> Book:
    plan = mock.make_plan(
        "number sense",
        "7-9",
        CONTENT_PAGES,
        seed=PLAN_SEED,
        trim=trim_label,
        blocks=list(BLOCKS),
    )
    pages = mock.write_pages(plan, "number sense", seed=CONTENT_SEED)
    return Book(
        title="Current Engine Baseline",
        author="Regression Fixture",
        niche="number sense",
        plan=plan,
        pages=pages,
        intro=mock.write_intro("number sense", "Current Engine Baseline"),
        year=2026,
        trim=C.get_trim(trim_label),
    )


def _downsample(grayscale: np.ndarray, side: int) -> np.ndarray:
    if grayscale.ndim == 3:
        grayscale = grayscale[..., 0]
    height, width = grayscale.shape
    y_edges = np.linspace(0, height, side + 1, dtype=int)
    x_edges = np.linspace(0, width, side + 1, dtype=int)
    reduced = np.empty((side, side), dtype=np.uint8)
    for y in range(side):
        for x in range(side):
            cell = grayscale[
                y_edges[y]:y_edges[y + 1], x_edges[x]:x_edges[x + 1]
            ]
            reduced[y, x] = int(round(float(cell.mean())))
    return reduced


def _fingerprints(pdf_path: Path) -> dict[str, dict]:
    document = pdfium.PdfDocument(str(pdf_path))
    try:
        result: dict[str, dict] = {}
        for physical_page in PHYSICAL_PAGES:
            if physical_page > len(document):
                raise ValueError(
                    f"fixture has {len(document)} pages; cannot fingerprint "
                    f"page {physical_page}"
                )
            bitmap = document[physical_page - 1].render(
                scale=RENDER_SCALE, grayscale=True
            )
            pixels = np.asarray(bitmap.to_pil())
            if pixels.ndim == 3:
                pixels = pixels[..., 0]
            reduced = _downsample(pixels, FINGERPRINT_SIDE)
            packed = zlib.compress(reduced.tobytes(), level=9)
            quantized = (pixels >> 4).astype(np.uint8)
            result[str(physical_page)] = {
                "source_shape": list(pixels.shape[:2]),
                "side": FINGERPRINT_SIDE,
                "ink_pixels": int((pixels < 240).sum()),
                "quantized_sha256": hashlib.sha256(
                    quantized.tobytes()
                ).hexdigest(),
                "pixels_zlib_base64": base64.b64encode(packed).decode("ascii"),
            }
        return result
    finally:
        document.close()


def capture(root: Path) -> dict:
    output: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "fixture": {
            "age_band": "7-9",
            "fingerprint": {
                "algorithm": "grayscale-v1: 4-bit full-page hash plus averaged grid",
                "changed_cell_limit": CHANGED_CELL_LIMIT,
                "cell_delta_threshold": CELL_DELTA_THRESHOLD,
                "dpi": RENDER_DPI,
                "mean_delta_limit": MEAN_DELTA_LIMIT,
                "render_scale": RENDER_SCALE,
                "side": FINGERPRINT_SIDE,
            },
            "blocks": list(BLOCKS),
            "content_pages": CONTENT_PAGES,
            "content_seed": CONTENT_SEED,
            "physical_pages": list(PHYSICAL_PAGES),
            "plan_seed": PLAN_SEED,
        },
        "trims": {},
    }

    with tempfile.TemporaryDirectory(prefix="kidsbook-baseline-") as temporary:
        temp_root = Path(temporary)
        with fit_stage.browser() as page:
            browser = page.context.browser
            browser_version = browser.version if browser is not None else "unknown"
            output["environment"] = _environment(root, browser_version)
            trims: dict[str, object] = output["trims"]  # type: ignore[assignment]
            for trim_label in TRIMS:
                book = _book(trim_label)
                html, fit_report, fill_report = fit_stage.fit(book, page)
                pdf_path = temp_root / f"{trim_label}.pdf"
                export_stage.export_pdf(page, html, pdf_path, trim=book.trim)
                trims[trim_label] = {
                    "html_bytes": len(html.encode("utf-8")),
                    "html_sha256": _sha256_text(html),
                    "physical_page_count": book.total_pages,
                    "fit_report": _jsonable(asdict(fit_report)),
                    "fill_report": _jsonable(asdict(fill_report)),
                    "raster_fingerprints": _fingerprints(pdf_path),
                }
    return output


def _decode_fingerprint(value: dict) -> np.ndarray:
    packed = base64.b64decode(value["pixels_zlib_base64"])
    pixels = zlib.decompress(packed)
    side = value["side"]
    if len(pixels) != side * side:
        raise ValueError(
            f"fingerprint contains {len(pixels)} pixels, expected {side * side}"
        )
    return np.frombuffer(pixels, dtype=np.uint8).reshape(side, side)


def differences(expected: dict, actual: dict) -> list[str]:
    problems: list[str] = []
    if expected.get("schema_version") != actual.get("schema_version"):
        problems.append("baseline schema version differs")
    if expected.get("fixture") != actual.get("fixture"):
        problems.append("fixture definition differs")
    if expected.get("environment") != actual.get("environment"):
        problems.append("baseline environment differs")

    expected_trims = expected.get("trims", {})
    actual_trims = actual.get("trims", {})
    for trim_label in TRIMS:
        if trim_label not in expected_trims or trim_label not in actual_trims:
            problems.append(f"{trim_label}: baseline data is missing")
            continue
        expected_trim = expected_trims[trim_label]
        actual_trim = actual_trims[trim_label]
        for field in (
            "html_bytes",
            "html_sha256",
            "physical_page_count",
            "fit_report",
            "fill_report",
        ):
            if expected_trim.get(field) != actual_trim.get(field):
                problems.append(f"{trim_label}: {field} differs")

        expected_pages = expected_trim.get("raster_fingerprints", {})
        actual_pages = actual_trim.get("raster_fingerprints", {})
        required_pages = {str(page) for page in PHYSICAL_PAGES}
        if set(expected_pages) != required_pages:
            problems.append(f"{trim_label}: expected raster page set differs")
            continue
        if set(actual_pages) != required_pages:
            problems.append(f"{trim_label}: actual raster page set differs")
            continue
        for page_number, expected_page in expected_pages.items():
            actual_page = actual_pages.get(page_number)
            if actual_page is None:
                problems.append(
                    f"{trim_label}: raster page {page_number} is missing"
                )
                continue
            if expected_page.get("source_shape") != actual_page.get("source_shape"):
                problems.append(
                    f"{trim_label}: raster page {page_number} shape differs"
                )
                continue
            for field in ("ink_pixels", "quantized_sha256"):
                if expected_page.get(field) != actual_page.get(field):
                    problems.append(
                        f"{trim_label}: raster page {page_number} {field} differs"
                    )
            try:
                left = _decode_fingerprint(expected_page).astype(np.int16)
                right = _decode_fingerprint(actual_page).astype(np.int16)
            except (KeyError, TypeError, ValueError, zlib.error) as exc:
                problems.append(
                    f"{trim_label}: raster page {page_number} is invalid: {exc}"
                )
                continue
            delta = np.abs(left - right)
            mean_delta = float(delta.mean())
            changed_ratio = float((delta > CELL_DELTA_THRESHOLD).mean())
            if (mean_delta > MEAN_DELTA_LIMIT
                    or changed_ratio > CHANGED_CELL_LIMIT):
                problems.append(
                    f"{trim_label}: raster page {page_number} differs "
                    f"(mean delta {mean_delta:.2f}, "
                    f"changed {changed_ratio:.1%})"
                )
    return problems


def _write(path: Path, value: dict, *, force: bool) -> None:
    if path.exists() and not force:
        raise FileExistsError(
            f"baseline already exists: {path}; pass --force to replace it"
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
    parser.add_argument(
        "--baseline",
        type=Path,
        default=Path("tests/fixtures/current-engine-baseline.json"),
    )
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    root = ROOT

    try:
        if args.action == "capture":
            allowed = (root / "tests" / "fixtures").resolve()
            try:
                args.baseline.resolve().relative_to(allowed)
            except ValueError:
                print(
                    "refusing to write a baseline outside tests/fixtures",
                    file=sys.stderr,
                )
                return 1
            if args.baseline.exists() and not args.force:
                raise FileExistsError(
                    f"baseline already exists: {args.baseline}; "
                    "pass --force to replace it"
                )
            actual = capture(root)
            _write(args.baseline, actual, force=args.force)
            print(f"captured current-engine baseline -> {args.baseline}")
            return 0
        expected = json.loads(args.baseline.read_text(encoding="utf-8"))
        actual = capture(root)
    except (FileExistsError, FileNotFoundError, OSError, ValueError,
            json.JSONDecodeError) as exc:
        print(f"current-engine baseline failed: {exc}", file=sys.stderr)
        return 1

    problems = differences(expected, actual)
    if problems:
        print("current-engine baseline check failed:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    print("current-engine baseline check passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
