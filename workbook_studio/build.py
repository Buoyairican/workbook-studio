"""Validated inputs for deterministic rendering.

The legacy CLI can render a schema-valid but semantically invalid book. This
gate reconstructs the complete book only after every planning and content
check passes, without changing any accepted input or published output.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from dataclasses import dataclass
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from kidsbook import config as C
from kidsbook import export as export_stage
from kidsbook import fit as fit_stage
from kidsbook import logic, planhtml
from kidsbook.render import Book

from .models import Stage, StudioError
from .stages import ManagedStages
from .storage import atomic_write_json


@dataclass(frozen=True)
class BuildReadiness:
    content_pages: int
    physical_pages: int
    batches: int
    trim: str


@dataclass(frozen=True)
class BuildResult:
    output_dir: Path
    pdf_path: Path
    html_path: Path
    plan_path: Path
    answers_path: Path
    preflight_summary: str
    warnings: tuple[str, ...]


Progress = Callable[[str, str], None]


def load_ready_book(stages: ManagedStages) -> tuple[Book, BuildReadiness]:
    workspace = stages.workspace
    plan = stages._plan()
    stages._artifact("intro.json", Stage.INTRO)
    try:
        intro = workspace.load_intro()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise StudioError(
            "invalid_intro", "A valid introduction is required before building.",
            details=(str(exc),), stage=Stage.INTRO,
        ) from None

    batches = workspace.batches(plan)
    for number in range(1, len(batches) + 1):
        stages._artifact(f"content/batch-{number:02d}.json", Stage.CONTENT)
    try:
        problems = workspace.check_content()
        if problems:
            raise ValueError("; ".join(problems[:8]))
        pages = workspace.load_content()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise StudioError(
            "invalid_content", "Every content batch must pass validation before building.",
            details=(str(exc),), stage=Stage.CONTENT,
        ) from None

    meta = stages.meta
    style = stages.meta["studio"]["style"]
    book_type = stages.service.registry.style(style["id"], style["version"]).book_factory
    book = book_type(
        title=meta["title"], author=meta["author"], niche=meta["niche"],
        plan=plan, pages=pages, intro=intro, year=meta["year"],
        trim=C.get_trim(meta["trim"]),
    )
    return book, BuildReadiness(
        content_pages=len(pages), physical_pages=book.total_pages,
        batches=len(batches), trim=meta["trim"],
    )


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def input_hashes(stages: ManagedStages, batch_count: int) -> dict[str, str | None]:
    names = ["meta.json", "blocks.json", "plan.json", "intro.json"]
    names.extend(f"content/batch-{n:02d}.json" for n in range(1, batch_count + 1))
    result: dict[str, str | None] = {}
    for name in names:
        path = stages._artifact(name, Stage.BUILD)
        result[name] = _hash(path) if path.is_file() else None
    return result


def _answer_key(book: Book) -> str:
    lines = [f"# Answer key — {book.title}", ""]
    for page in book.pages:
        answers = []
        for block in page.get("blocks", []):
            answer = logic.answer_for(block)
            if answer:
                answers.append(f"- **{block.get('block')}** — {answer}")
        if answers:
            lines.extend((f"## Page {page['page']}", *answers, ""))
    return "\n".join(lines)


def build_pdf(stages: ManagedStages, progress: Progress | None = None) -> BuildResult:
    def report(step: str, message: str) -> None:
        if progress:
            try:
                progress(step, message)
            except Exception:
                # A UI listener is informational, never the authority on
                # whether an already-published PDF succeeded.
                pass

    report("validation", "Checking the plan, introduction, and every content page.")
    book, readiness = load_ready_book(stages)
    try:
        source_hashes = input_hashes(stages, readiness.batches)
    except OSError as exc:
        raise StudioError(
            "input_read_failed", "The saved book files could not be read for building.",
            details=(str(exc),), stage=Stage.BUILD,
        ) from None
    temporary: Path | None = None
    warnings: list[str] = []
    try:
        builds = stages._artifact("out/builds", Stage.BUILD)
        builds.mkdir(parents=True, exist_ok=True)
        temporary = stages._artifact(
            f"out/builds/.building-{uuid.uuid4().hex}", Stage.BUILD,
        )
        temporary.mkdir(exist_ok=False)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target = stages._artifact(
            f"out/builds/build-{stamp}-{uuid.uuid4().hex[:12]}", Stage.BUILD,
        )
        report("render", "Laying out and fitting the workbook pages.")
        with fit_stage.browser() as page:
            html, fit_report, fill_report = fit_stage.fit(book, page)
            if fit_report.unfitted:
                from .repair import error_details, record_overflow

                repair = record_overflow(stages, fit_report.unfitted, source_hashes)
                raise StudioError(
                    "pages_do_not_fit", "Some pages still overflow the printable area.",
                    details=error_details(repair), stage=Stage.BUILD,
                )
            (temporary / "book.html").write_text(html, encoding="utf-8")
            report("pdf", "Creating the print PDF.")
            export_stage.export_pdf(
                page, html, temporary / "book.pdf", trim=book.trim,
            )
        (temporary / "plan.html").write_text(
            planhtml.render(book.plan, {
                "title": book.title, "author": book.author, "niche": book.niche,
                "audience": stages.meta["audience"],
            }, fit_report), encoding="utf-8",
        )
        (temporary / "answers.md").write_text(
            _answer_key(book), encoding="utf-8",
        )
        report("preflight", "Checking trim, pages, fonts, and print margins.")
        preflight = export_stage.preflight(
            temporary / "book.pdf", book.total_pages, trim=book.trim,
        )
        if preflight.pages > 120:
            # The legacy CLI samples large books every third page for speed.
            # Studio's print-ready gate checks every page before publishing.
            bad, notes = export_stage._margin_scan(
                temporary / "book.pdf", book.trim, sample_every=1,
            )
            preflight.margin_violations = bad
            preflight.notes = [note for note in preflight.notes
                               if "margin scan sampled" not in note] + notes
        print_ready = (
            preflight.ok
            and preflight.pages == book.total_pages
            and 24 <= preflight.pages <= 828
            and not any("margin scan skipped" in note for note in preflight.notes)
        )
        if not print_ready:
            raise StudioError(
                "preflight_failed", "The PDF did not pass all print checks.",
                details=(preflight.summary(),), stage=Stage.BUILD,
            )
        if fill_report.starved:
            warnings.append(f"Pages with sparse content: {sorted(fill_report.starved)}")
        if preflight.unexpected_fonts:
            warnings.append(
                "Unexpected font substitutions: "
                + ", ".join(sorted(preflight.unexpected_fonts))
            )
        if input_hashes(stages, readiness.batches) != source_hashes:
            raise StudioError(
                "inputs_changed", "Book content changed during the build; no PDF was published.",
                stage=Stage.BUILD,
            )
        manifest = {
            "schema_version": 1,
            "engine": stages.meta["studio"]["engine"],
            "category": stages.meta["studio"]["category"],
            "style": stages.meta["studio"]["style"],
            "definition_fingerprints": stages.meta["studio"].get(
                "definition_fingerprints"
            ),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "readiness": asdict(readiness),
            "inputs": source_hashes,
            "outputs": {name: _hash(temporary / name) for name in (
                "book.html", "book.pdf", "plan.html", "answers.md",
            )},
            "fit": asdict(fit_report),
            "fill": asdict(fill_report),
            "preflight": asdict(preflight),
            "warnings": warnings,
        }
        atomic_write_json(temporary / "manifest.json", manifest)
        temporary.rename(target)
    except Exception as exc:
        # Only our unique private run is disposable. A successful output dir
        # is never removed, even if recording the follow-up event fails.
        if (temporary is not None and temporary.exists()
                and not temporary.is_symlink()
                and builds.resolve() == builds
                and temporary.resolve().parent == builds):
            shutil.rmtree(temporary)
        if isinstance(exc, StudioError):
            raise
        raise StudioError(
            "build_failed", "The workbook could not be built. No PDF was published.",
            details=(str(exc),), stage=Stage.BUILD,
        ) from None

    try:
        stages.service._event(
            stages.path, "build_published", output=f"out/builds/{target.name}",
        )
    except (OSError, ValueError):
        warnings.append("The PDF is saved, but the progress log could not be updated.")
    try:
        from .repair import clear_report

        clear_report(stages)
    except (OSError, StudioError):
        warnings.append("The PDF is saved, but an old overflow notice could not be cleared.")
    report("complete", "The print-ready PDF is ready.")
    return BuildResult(
        output_dir=target,
        pdf_path=target / "book.pdf",
        html_path=target / "book.html",
        plan_path=target / "plan.html",
        answers_path=target / "answers.md",
        preflight_summary=preflight.summary(),
        warnings=tuple(warnings),
    )


def verified_output(stages: ManagedStages, batch_count: int) -> tuple[Path | None, bool]:
    """Find the latest intact output for the current exact input bytes."""
    builds = stages._artifact("out/builds", Stage.BUILD)
    if not builds.is_dir():
        return None, False
    candidates = sorted(
        (path for path in builds.iterdir()
         if path.name.startswith("build-") and path.is_dir()),
        key=lambda path: path.name, reverse=True,
    )
    if not candidates:
        return None, False
    current = input_hashes(stages, batch_count)
    for directory in candidates:
        try:
            manifest_path = stages._artifact(
                f"out/builds/{directory.name}/manifest.json", Stage.BUILD,
            )
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if (
                manifest.get("schema_version") != 1
                or manifest.get("engine") != stages.meta["studio"]["engine"]
                or manifest.get("style") != stages.meta["studio"]["style"]
                or (manifest.get("category") is not None
                    and manifest.get("category") != stages.meta["studio"]["category"])
                or manifest.get("definition_fingerprints") != stages.meta["studio"].get(
                    "definition_fingerprints"
                )
                or manifest.get("inputs") != current
            ):
                continue
            preflight = manifest["preflight"]
            readiness = manifest["readiness"]
            if (
                not preflight["trim_ok"]
                or not preflight["page_count_even"]
                or not preflight["fonts_embedded"]
                or preflight["margin_violations"]
                or preflight["pages"] != readiness["physical_pages"]
                or not 24 <= preflight["pages"] <= 828
                or any("margin scan skipped" in note
                       for note in preflight["notes"])
            ):
                continue
            outputs = manifest["outputs"]
            if all(
                _hash(stages._artifact(
                    f"out/builds/{directory.name}/{name}", Stage.BUILD,
                )) == outputs[name]
                for name in ("book.html", "book.pdf", "plan.html", "answers.md")
            ):
                return directory / "book.pdf", True
        except (OSError, ValueError, KeyError, TypeError, AttributeError, StudioError):
            continue                 # AttributeError: a record that is not a JSON object
    return None, True
