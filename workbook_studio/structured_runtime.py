"""Self-contained, opt-in runtime for versioned structured workbook categories.

This deliberately does not touch the published ``kidsbook`` block tables or
renderer. A category owns its BlockRegistry and all accepted JSON is checked
through that registry before it can become a saved book artifact.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import math
import shutil
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from kidsbook import config as C
from kidsbook import export as pdf_export
from kidsbook.fit import browser

from .build import BuildReadiness, BuildResult
from .extension_blocks import BlockRegistry
from .models import BookSpec, GenerationMode, ProjectSnapshot, Stage, StageSnapshot, StageState, StudioError
from .stages import _parse_response
from .storage import (
    atomic_write_json, available_project_path, contained_child,
    project_artifact, remove_creation_directory,
)


class StructuredBook:
    """Trusted style extension point for the structured workbook layout."""

    def __init__(self, runtime: StructuredRuntime, meta: dict, plan: dict,
                 intro: dict, pages: list[dict]):
        self.runtime = runtime
        self.meta = meta
        self.plan = plan
        self.intro = intro
        self.pages = pages

    def extra_css(self) -> str:
        return ""

    def to_html(self) -> str:
        return self.runtime._html(self.meta, self.plan, self.intro, self.pages,
                                  extra_css=self.extra_css())


class StructuredRuntime:
    """A complete CategoryRuntime for simple one-block-per-page definitions.

    The category version is supplied by CategoryDefinition, not baked into this
    class. A new category can be registered with one definition module and its
    own BlockRegistry; no legacy global registration is needed.
    """

    def __init__(self, blocks: BlockRegistry, *, batch_size: int = 8):
        if not isinstance(blocks, BlockRegistry):
            raise ValueError("StructuredRuntime needs a BlockRegistry")
        if type(batch_size) is not int or batch_size < 1 or batch_size > 16:
            raise ValueError("batch_size must be between 1 and 16")
        self.blocks = blocks
        self.batch_size = batch_size
        # Execute every capability on a known-good fixture at startup, for
        # every supported trim, before offering this definition in the UI.
        for block_id in blocks.ids:
            sample = blocks.mock(block_id)
            blocks.render(block_id, sample)
            blocks.answer(block_id, sample)
            for trim in ("6x9", "8.5x11"):
                if blocks.budget(block_id, sample, trim) > C.get_trim(trim).content_h:
                    raise ValueError(f"block {block_id} cannot fit {trim}")

    def fingerprint(self) -> str:
        """Pin local block callbacks and runtime code as well as declarative data."""
        digest = hashlib.sha256()
        digest.update(json.dumps(
            {"blocks": self.blocks.fingerprint(), "batch_size": self.batch_size},
            sort_keys=True, default=str,
        ).encode("utf-8"))
        digest.update(Path(__file__).read_bytes())
        return digest.hexdigest()

    @staticmethod
    def _stage(value: Stage | str) -> Stage:
        try:
            return Stage(value)
        except (ValueError, TypeError):
            raise StudioError("unsupported_stage", "Choose a valid workbook stage.") from None

    @staticmethod
    def _path(project: Path, relative: str, stage: Stage | None = None) -> Path:
        try:
            return project_artifact(project, relative)
        except ValueError:
            raise StudioError("invalid_artifact_path", "A book file points outside its project.",
                              stage=stage) from None

    @classmethod
    def _read(cls, project: Path, relative: str, stage: Stage) -> dict:
        try:
            value = json.loads(cls._path(project, relative, stage).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise StudioError("invalid_saved_answer", f"The saved {stage.value} answer cannot be read.",
                              stage=stage) from None
        if not isinstance(value, dict):
            raise StudioError("invalid_saved_answer", f"The saved {stage.value} answer must be a JSON object.",
                              stage=stage)
        return value

    @staticmethod
    def _meta(project: Path) -> dict:
        try:
            meta = json.loads(StructuredRuntime._path(project, "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise StudioError("invalid_project", "The book details cannot be read.") from None
        if not isinstance(meta, dict) or not isinstance(meta.get("studio"), dict):
            raise StudioError("invalid_project", "The book details are incomplete.")
        if (meta["studio"].get("project_id") != project.name
                or any(not isinstance(meta.get(name), str) or not meta[name].strip()
                       for name in ("niche", "title", "author", "audience", "trim"))
                or type(meta.get("pages")) is not int
                or not 18 <= meta["pages"] <= 822 or meta["pages"] % 2
                or type(meta.get("year")) is not int
                or not 1900 <= meta["year"] <= 2100
                or not isinstance(meta.get("details"), dict)):
            raise StudioError("invalid_project", "The saved book details are invalid.")
        try:
            C.get_trim(meta["trim"])
        except ValueError:
            raise StudioError("invalid_project", "The saved page size is invalid.") from None
        return meta

    def validate_spec(self, spec: BookSpec) -> None:
        if type(spec.pages) is not int or not 18 <= spec.pages <= 822 or spec.pages % 2:
            raise StudioError("invalid_page_count", "Choose an even number of content pages from 18 to 822.",
                              stage=Stage.DETAILS)
        if type(spec.year) is not int or not 1900 <= spec.year <= 2100:
            raise StudioError("invalid_year", "Choose a valid publication year.", stage=Stage.DETAILS)
        try:
            C.get_trim(spec.trim)
        except (TypeError, ValueError):
            raise StudioError("invalid_trim", "Choose a supported page size.", stage=Stage.DETAILS) from None

    @staticmethod
    def _book_type(service, style_data: dict):
        style = service.registry.style(style_data["id"], style_data["version"])
        factory = style.book_factory
        if not isinstance(factory, type) or not issubclass(factory, StructuredBook):
            raise StudioError("invalid_style", "This style does not support structured workbooks.")
        return factory

    def create_project(self, service, spec: BookSpec) -> ProjectSnapshot:
        self.validate_spec(spec)
        self._book_type(service, {"id": spec.style_id, "version": spec.style_version})
        service.projects_root.mkdir(parents=True, exist_ok=True)
        target = available_project_path(service.projects_root, spec.title)
        temporary = contained_child(service.projects_root, f".creating-{uuid.uuid4().hex}")
        temporary.mkdir(exist_ok=False)
        try:
            atomic_write_json(temporary / "meta.json", {
                "niche": spec.niche.strip(), "title": spec.title.strip(),
                "author": spec.author.strip(), "audience": spec.audience.strip(),
                "pages": spec.pages, "year": spec.year, "trim": spec.trim,
                "details": spec.details,
                "studio": service.studio_metadata(spec, target.name),
            })
            service._event(temporary, "project_created", project_id=target.name,
                           generation_mode=GenerationMode(spec.generation_mode).value)
            temporary.rename(target)
        except Exception:
            remove_creation_directory(temporary, service.projects_root)
            raise
        return service.snapshot(target)

    def _validate_plan(self, data: dict, meta: dict) -> dict:
        pages = data.get("pages")
        if set(data) != {"pages"} or not isinstance(pages, list) or len(pages) != meta["pages"]:
            raise StudioError("invalid_response", "The plan needs exactly one entry for every content page.",
                              stage=Stage.PLAN)
        for number, entry in enumerate(pages, 1):
            if (not isinstance(entry, dict) or set(entry) != {"page", "block", "title"}
                    or type(entry.get("page")) is not int or entry["page"] != number
                    or not isinstance(entry.get("title"), str)
                    or not 1 <= len(entry["title"].strip()) <= 100):
                raise StudioError("invalid_response", f"Check plan page {number}.", stage=Stage.PLAN)
            try:
                self.blocks.definition(entry.get("block"))
            except StudioError as exc:
                raise StudioError("invalid_response", f"Plan page {number} uses an unavailable block.",
                                  details=(exc.message,), stage=Stage.PLAN) from None
        return data

    @staticmethod
    def _validate_intro(data: dict) -> dict:
        paragraphs = data.get("paragraphs")
        if (set(data) != {"heading", "paragraphs"}
                or not isinstance(data.get("heading"), str)
                or not 1 <= len(data["heading"].strip()) <= 100
                or not isinstance(paragraphs, list)
                or not 1 <= len(paragraphs) <= 4
                or any(not isinstance(p, str) or not 1 <= len(p.strip()) <= 500 for p in paragraphs)
                or sum(len(p) for p in paragraphs) > 900):
            raise StudioError("invalid_response", "The introduction needs a heading and 1–4 paragraphs.",
                              stage=Stage.INTRO)
        return data

    def _batch_entries(self, plan: dict, batch_number: int | None) -> list[dict]:
        batches = [plan["pages"][i:i + self.batch_size]
                   for i in range(0, len(plan["pages"]), self.batch_size)]
        if type(batch_number) is not int or not 1 <= batch_number <= len(batches):
            raise StudioError("invalid_batch", f"Choose a content batch from 1 to {len(batches)}.",
                              stage=Stage.CONTENT)
        return batches[batch_number - 1]

    def _validate_batch(self, data: dict, expected: list[dict], trim: str) -> dict:
        pages = data.get("pages")
        if set(data) != {"pages"} or not isinstance(pages, list) or len(pages) != len(expected):
            raise StudioError("invalid_response", "This batch needs every planned page in order.",
                              stage=Stage.CONTENT)
        for entry, planned in zip(pages, expected):
            if (not isinstance(entry, dict) or set(entry) != {"page", "block", "content"}
                    or type(entry.get("page")) is not int or entry["page"] != planned["page"]
                    or entry.get("block") != planned["block"]):
                raise StudioError("invalid_response", f"Content page {planned['page']} does not match the plan.",
                                  stage=Stage.CONTENT)
            try:
                self.blocks.validate(entry["block"], entry["content"])
                height = self.blocks.budget(entry["block"], entry["content"], trim)
                if height > C.get_trim(trim).content_h:
                    raise StudioError("block_budget_error", "The block is too tall for the page.")
                self.blocks.render(entry["block"], entry["content"])
                self.blocks.answer(entry["block"], entry["content"])
            except StudioError as exc:
                raise StudioError("invalid_response", f"Check content page {planned['page']}.",
                                  details=exc.details or (exc.message,), stage=Stage.CONTENT) from None
        return data

    def _validated_plan(self, project: Path, meta: dict) -> dict:
        try:
            return self._validate_plan(self._read(project, "plan.json", Stage.PLAN), meta)
        except StudioError as exc:
            raise StudioError("invalid_plan", "A valid plan is needed first.",
                              details=exc.details or (exc.message,), stage=Stage.PLAN) from None

    def get_prompt(self, service, project, stage: Stage | str,
                   *, batch_number: int | None = None) -> str:
        stage = self._stage(stage)
        path = service.resolve_project(project)
        meta = self._meta(path)
        shared = (f"Book: {meta['title']}\nAuthor: {meta['author']}\n"
                  f"Topic/category: {meta['niche']}\nAudience: {meta['audience']}\n"
                  f"Page size: {meta['trim']}\nAdditional details: "
                  f"{json.dumps(meta.get('details', {}), ensure_ascii=False)}\n"
                  "Return one complete JSON object only, without Markdown.\n")
        if stage == Stage.PLAN:
            examples = [
                {"page": i, "block": self.blocks.ids[(i - 1) % len(self.blocks.ids)],
                 "title": f"Page {i} activity"}
                for i in range(1, min(meta["pages"], 2) + 1)
            ]
            return (shared + f"Create a plan for exactly {meta['pages']} numbered content pages. "
                    "Each page has exactly these fields: page (consecutive integer starting at 1), "
                    "block (one of the IDs below), title (short text).\n"
                    f"Available blocks:\n{self.blocks.prompt_contracts}\n"
                    f"Shape example: {json.dumps({'pages': examples}, ensure_ascii=False)}")
        if stage == Stage.BLOCKS:
            raise StudioError("stage_skipped", "This category includes its block choices automatically.",
                              stage=Stage.BLOCKS)
        plan = self._validated_plan(path, meta)
        if stage == Stage.INTRO:
            return (shared + "Write a brief introduction that fits one print page. "
                    "Return {\"heading\": \"...\", \"paragraphs\": [\"...\"]}.\n"
                    "Planned activities:\n" + json.dumps(plan["pages"][:12], ensure_ascii=False))
        if stage == Stage.CONTENT:
            entries = self._batch_entries(plan, batch_number)
            examples = [
                {"page": entry["page"], "block": entry["block"],
                 "content": self.blocks.mock(entry["block"])}
                for entry in entries
            ]
            return (shared + "Fill each planned page in order. Do not add or remove pages. "
                    "For each page return page, block, and content; content must obey its block contract.\n"
                    f"Block contracts:\n{self.blocks.prompt_contracts}\n"
                    f"Planned pages: {json.dumps(entries, ensure_ascii=False)}\n"
                    f"JSON shape with sample block content: {json.dumps({'pages': examples}, ensure_ascii=False)}")
        raise StudioError("unsupported_stage", "This stage has no prompt.")

    def accept_response(self, service, project, stage: Stage | str, payload,
                        *, batch_number: int | None = None) -> ProjectSnapshot:
        stage = self._stage(stage)
        if stage not in (Stage.PLAN, Stage.INTRO, Stage.CONTENT):
            raise StudioError("unsupported_stage", "This stage does not accept an answer.")
        path = service.resolve_project(project)
        meta = self._meta(path)
        data = _parse_response(payload, stage)
        if not isinstance(data, dict):
            raise StudioError("invalid_response", "Paste one complete JSON object.", stage=stage)
        if stage == Stage.PLAN:
            self._validate_plan(data, meta)
            relative = "plan.json"
        else:
            plan = self._validated_plan(path, meta)
            if stage == Stage.INTRO:
                self._validate_intro(data)
                relative = "intro.json"
            else:
                expected = self._batch_entries(plan, batch_number)
                self._validate_batch(data, expected, meta["trim"])
                relative = f"content/batch-{batch_number:02d}.json"
        target = self._path(path, relative, stage)
        if target.exists():
            if self._read(path, relative, stage) == data:
                return service.snapshot(path)
            raise StudioError("already_accepted", "This stage is already saved and will not be overwritten.",
                              stage=stage)
        try:
            atomic_write_json(target, data, replace=False)
        except FileExistsError:
            raise StudioError("already_accepted", "This stage was saved by another run.", stage=stage) from None
        except OSError:
            raise StudioError("save_failed", "The validated answer could not be saved.", stage=stage) from None
        try:
            service._event(path, "answer_accepted", stage=stage.value,
                           batch_number=batch_number)
        except OSError:
            pass
        return service.snapshot(path)

    def _complete(self, project: Path, meta: dict) -> tuple[dict, dict, list[dict], int]:
        plan = self._validated_plan(project, meta)
        intro = self._validate_intro(self._read(project, "intro.json", Stage.INTRO))
        count = math.ceil(meta["pages"] / self.batch_size)
        pages: list[dict] = []
        for number in range(1, count + 1):
            batch = self._read(project, f"content/batch-{number:02d}.json", Stage.CONTENT)
            entries = self._batch_entries(plan, number)
            self._validate_batch(batch, entries, meta["trim"])
            pages.extend(batch["pages"])
        return plan, intro, pages, count

    def validate_build(self, service, project) -> BuildReadiness:
        path = service.resolve_project(project)
        meta = self._meta(path)
        _, _, pages, count = self._complete(path, meta)
        return BuildReadiness(len(pages), len(pages) + 6, count, meta["trim"])

    def _inputs(self, project: Path, batch_count: int) -> dict[str, str]:
        names = ["meta.json", "plan.json", "intro.json"]
        names.extend(f"content/batch-{n:02d}.json" for n in range(1, batch_count + 1))
        return {name: self._hash(self._path(project, name, Stage.BUILD)) for name in names}

    @staticmethod
    def _hash(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _verified_output(self, project: Path, meta: dict, count: int) -> tuple[Path | None, bool]:
        builds = self._path(project, "out/builds", Stage.BUILD)
        if not builds.is_dir():
            return None, False
        candidates = sorted((p for p in builds.iterdir() if p.is_dir() and p.name.startswith("build-")),
                            key=lambda p: p.name, reverse=True)
        if not candidates:
            return None, False
        try:
            inputs = self._inputs(project, count)
        except (OSError, StudioError):
            return None, True
        for candidate in candidates:
            try:
                manifest = json.loads(self._path(project, f"out/builds/{candidate.name}/manifest.json",
                                                 Stage.BUILD).read_text(encoding="utf-8"))
                preflight = manifest.get("preflight", {})
                readiness = manifest.get("readiness", {})
                if (manifest.get("schema_version") != 1
                        or manifest.get("engine") != meta["studio"]["engine"]
                        or manifest.get("category") != meta["studio"]["category"]
                        or manifest.get("style") != meta["studio"]["style"]
                        or manifest.get("definition_fingerprints") != meta["studio"].get("definition_fingerprints")
                        or manifest.get("inputs") != inputs
                        or preflight.get("trim_label") != meta["trim"]
                        or not preflight.get("trim_ok")
                        or not preflight.get("page_count_even")
                        or not preflight.get("fonts_embedded")
                        or preflight.get("margin_violations") != []
                        or type(preflight.get("pages")) is not int
                        or preflight["pages"] != readiness.get("physical_pages")
                        or not 24 <= preflight["pages"] <= 828
                        or any("margin scan skipped" in note
                               for note in preflight.get("notes", []))):
                    continue
                outputs = manifest["outputs"]
                if all(self._hash(self._path(project, f"out/builds/{candidate.name}/{name}", Stage.BUILD)) == outputs[name]
                       for name in ("book.html", "book.pdf", "plan.html", "answers.md")):
                    return candidate / "book.pdf", True
            except (OSError, ValueError, KeyError, TypeError, StudioError):
                continue
        return None, True

    def snapshot(self, service, path, meta: dict) -> ProjectSnapshot:
        path = service.resolve_project(path)
        meta = self._meta(path)
        try:
            mode = GenerationMode(meta["studio"]["generation_mode"])
        except (KeyError, ValueError, TypeError):
            raise StudioError("invalid_project", "The book's generation mode is invalid.") from None
        count = math.ceil(meta["pages"] / self.batch_size)
        plan = None
        plan_error = intro_error = content_error = ""
        plan_file = self._path(path, "plan.json", Stage.PLAN)
        if plan_file.is_file():
            try:
                plan = self._validated_plan(path, meta)
            except StudioError as exc:
                plan_error = exc.message
        intro_file = self._path(path, "intro.json", Stage.INTRO)
        intro_done = False
        if intro_file.is_file():
            try:
                self._validate_intro(self._read(path, "intro.json", Stage.INTRO))
                intro_done = True
            except StudioError as exc:
                intro_error = exc.message
        done: list[int] = []
        if plan:
            for number in range(1, count + 1):
                relative = f"content/batch-{number:02d}.json"
                if self._path(path, relative, Stage.CONTENT).is_file():
                    try:
                        self._validate_batch(self._read(path, relative, Stage.CONTENT),
                                             self._batch_entries(plan, number), meta["trim"])
                        done.append(number)
                    except StudioError as exc:
                        content_error = f"Batch {number}: {exc.message}"
                        break
        content_done = plan is not None and len(done) == count and not content_error
        latest_pdf = None
        stale = False
        if content_done and intro_done:
            latest_pdf, stale = self._verified_output(path, meta, count)
        stages = (
            StageSnapshot(Stage.DETAILS, StageState.COMPLETE),
            StageSnapshot(Stage.BLOCKS, StageState.SKIPPED, message="Block types are built into this category."),
            StageSnapshot(Stage.PLAN, StageState.ERROR if plan_error else
                          StageState.COMPLETE if plan else StageState.READY, message=plan_error),
            StageSnapshot(Stage.INTRO, StageState.ERROR if intro_error else
                          StageState.COMPLETE if intro_done else
                          StageState.READY if plan else StageState.LOCKED, message=intro_error),
            StageSnapshot(Stage.CONTENT, StageState.ERROR if content_error else
                          StageState.COMPLETE if content_done else
                          StageState.READY if plan else StageState.LOCKED,
                          completed=len(done), total=count, message=content_error),
            StageSnapshot(Stage.BUILD, StageState.COMPLETE if latest_pdf else
                          StageState.ERROR if stale else
                          StageState.READY if intro_done and content_done else StageState.LOCKED,
                          message="A previous PDF failed verification." if stale else ""),
        )
        return ProjectSnapshot(path.name, path, str(meta["title"]), str(meta["author"]),
                               True, mode, stages, latest_pdf, tuple(done))

    @staticmethod
    def _font_data() -> tuple[str, str]:
        regular = base64.b64encode((C.FONT_DIR / "ComicNeue-Regular.ttf").read_bytes()).decode("ascii")
        bold = base64.b64encode((C.FONT_DIR / "ComicNeue-Bold.ttf").read_bytes()).decode("ascii")
        return regular, bold

    def _html(self, meta: dict, plan: dict, intro: dict, pages: list[dict],
              extra_css: str = "") -> str:
        trim = C.get_trim(meta["trim"])
        regular, bold = self._font_data()
        page_by_number = {entry["page"]: entry for entry in pages}
        sections = [
            f"<h1>{html.escape(meta['title'])}</h1><p>{html.escape(meta['author'])}</p>",
            f"<h2>Copyright</h2><p>© {meta['year']} {html.escape(meta['author'])}</p>",
            "<h2>Contents</h2>" + "".join(
                f"<p>{entry['page']}. {html.escape(entry['title'])}</p>"
                for entry in plan["pages"][:8])
                + ("<p>More activities follow.</p>" if len(plan["pages"]) > 8 else ""),
            f"<h2>{html.escape(intro['heading'])}</h2>" + "".join(
                f"<p>{html.escape(paragraph)}</p>" for paragraph in intro["paragraphs"]),
            "",
        ]
        for planned in plan["pages"]:
            entry = page_by_number[planned["page"]]
            markup = self.blocks.render(entry["block"], entry["content"])
            sections.append(f"<h2>{html.escape(planned['title'])}</h2>{markup}")
        sections.append("")
        rendered = "".join(
            f'<div class="page {"recto" if i % 2 else "verso"}"><div class="page-inner">{body}</div></div>'
            for i, body in enumerate(sections, 1)
        )
        stylesheet = f"""
        @font-face {{font-family:ComicNeue;src:url(data:font/ttf;base64,{regular}) format('truetype');font-weight:400}}
        @font-face {{font-family:ComicNeue;src:url(data:font/ttf;base64,{bold}) format('truetype');font-weight:700}}
        @page {{size:{trim.trim_w}in {trim.trim_h}in;margin:0}}
        * {{box-sizing:border-box}} html,body {{margin:0;padding:0}}
        body {{font-family:ComicNeue,sans-serif;color:#111}}
        .page {{width:{trim.trim_w}in;height:{trim.trim_h}in;break-after:page;page-break-after:always;
                padding-top:{trim.margin_top + .08}in;padding-bottom:{trim.margin_bottom + .08}in}}
        .page:last-child {{break-after:auto;page-break-after:auto}}
        .page.recto {{padding-left:{trim.margin_inside + .08}in;padding-right:{trim.margin_outside + .08}in}}
        .page.verso {{padding-left:{trim.margin_outside + .08}in;padding-right:{trim.margin_inside + .08}in}}
        .page-inner {{height:100%;overflow:visible}}
        h1 {{font-size:28pt;margin:0 0 18pt}} h2 {{font-size:17pt;margin:0 0 14pt}}
        p {{font-size:12pt;line-height:1.35;margin:0 0 10pt}}
        {self.blocks.css}
        {extra_css}
        """
        return ("<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
                f"<title>{html.escape(meta['title'])}</title><style>{stylesheet}</style>"
                f"</head><body>{rendered}</body></html>")

    def build_pdf(self, service, project, progress=None) -> BuildResult:
        path = service.resolve_project(project)
        meta = self._meta(path)
        plan, intro, pages, count = self._complete(path, meta)
        readiness = BuildReadiness(len(pages), len(pages) + 6, count, meta["trim"])
        input_hashes = self._inputs(path, count)
        builds = self._path(path, "out/builds", Stage.BUILD)
        builds.mkdir(parents=True, exist_ok=True)
        temporary = self._path(path, f"out/builds/.building-{uuid.uuid4().hex}", Stage.BUILD)
        temporary.mkdir(exist_ok=False)
        warnings: list[str] = []
        def report(step: str, message: str) -> None:
            if progress:
                try:
                    progress(step, message)
                except Exception:
                    pass
        try:
            report("render", "Laying out the new workbook category.")
            book_type = self._book_type(service, meta["studio"]["style"])
            document = book_type(self, meta, plan, intro, pages).to_html()
            with browser() as browser_page:
                browser_page.set_content(document, wait_until="load")
                browser_page.evaluate("() => document.fonts.ready")
                overflows = browser_page.evaluate("""() => [...document.querySelectorAll('.page-inner')]
                    .flatMap((node, i) => node.scrollHeight > node.clientHeight + 2 ? [i + 1] : [])""")
                if overflows:
                    raise StudioError("pages_do_not_fit", "Some pages overflow their printable area.",
                                      details=(f"Pages: {overflows}",), stage=Stage.BUILD)
                (temporary / "book.html").write_text(document, encoding="utf-8")
                report("pdf", "Creating the print PDF.")
                pdf_export.export_pdf(browser_page, document, temporary / "book.pdf",
                                      trim=C.get_trim(meta["trim"]))
            plan_html = "<html><body><ol>" + "".join(
                f"<li>{html.escape(entry['title'])} ({html.escape(entry['block'])})</li>"
                for entry in plan["pages"]) + "</ol></body></html>"
            (temporary / "plan.html").write_text(plan_html, encoding="utf-8")
            answers = [f"# Answer key — {meta['title']}", ""]
            for entry in pages:
                answer = self.blocks.answer(entry["block"], entry["content"])
                if answer:
                    answers.extend((f"## Page {entry['page']}", answer, ""))
            (temporary / "answers.md").write_text("\n".join(answers), encoding="utf-8")
            report("preflight", "Checking PDF size, margins, and embedded fonts.")
            preflight = pdf_export.preflight(temporary / "book.pdf", readiness.physical_pages,
                                             trim=C.get_trim(meta["trim"]))
            if preflight.pages > 120:
                bad, notes = pdf_export._margin_scan(temporary / "book.pdf",
                                                     C.get_trim(meta["trim"]), sample_every=1)
                preflight.margin_violations = bad
                preflight.notes = [n for n in preflight.notes if "margin scan sampled" not in n] + notes
            if (not preflight.ok or preflight.pages != readiness.physical_pages
                    or not 24 <= preflight.pages <= 828
                    or (getattr(self, "strict_fonts", False)
                        and bool(preflight.unexpected_fonts))
                    or any("margin scan skipped" in n for n in preflight.notes)):
                raise StudioError("preflight_failed", "The PDF did not pass all print checks.",
                                  details=(preflight.summary(),), stage=Stage.BUILD)
            if self._inputs(path, count) != input_hashes:
                raise StudioError("inputs_changed", "Book content changed during the build.",
                                  stage=Stage.BUILD)
            outputs = {name: self._hash(temporary / name) for name in
                       ("book.html", "book.pdf", "plan.html", "answers.md")}
            manifest = {
                "schema_version": 1, "engine": meta["studio"]["engine"],
                "category": meta["studio"]["category"], "style": meta["studio"]["style"],
                "definition_fingerprints": meta["studio"].get("definition_fingerprints"),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "readiness": asdict(readiness), "inputs": input_hashes,
                "outputs": outputs, "preflight": {**asdict(preflight), "ok": preflight.ok},
            }
            atomic_write_json(temporary / "manifest.json", manifest)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            target = self._path(path, f"out/builds/build-{stamp}-{uuid.uuid4().hex[:12]}", Stage.BUILD)
            temporary.rename(target)
        except Exception as exc:
            if (temporary.exists() and not temporary.is_symlink()
                    and temporary.resolve().parent == builds.resolve()
                    and temporary.name.startswith(".building-")):
                shutil.rmtree(temporary)
            if isinstance(exc, StudioError):
                raise
            raise StudioError("build_failed", "The workbook could not be built; no PDF was published.",
                              details=(str(exc),), stage=Stage.BUILD) from None
        try:
            service._event(path, "build_published", output=f"out/builds/{target.name}")
        except OSError:
            warnings.append("The PDF is saved, but the progress log was not updated.")
        report("complete", "The print PDF is ready.")
        return BuildResult(target, target / "book.pdf", target / "book.html",
                           target / "plan.html", target / "answers.md",
                           preflight.summary(), tuple(warnings))

    @staticmethod
    def generation_settings(stage: Stage) -> tuple[str, int, float]:
        if stage == Stage.PLAN:
            return C.MODEL_PLAN, 12000, 0.5
        if stage == Stage.INTRO:
            return C.MODEL_CONTENT, 1500, 0.5
        if stage == Stage.CONTENT:
            return C.MODEL_CONTENT, 6000, 0.5
        return C.MODEL_PLAN, 500, 0.5
