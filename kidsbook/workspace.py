"""The workspace.

Stages 1 and 2 are prompts. Whether those prompts are sent to the Messages API
or written to disk for an agent to answer changes nothing about the
architecture: the answer is still JSON, and the renderer still owns every tag.

This module writes the same prompts `planner.py` and `content.py` would have
sent, into a directory, and reads back the JSON that lands next to them.

    book/
      meta.json            what was asked for
      01-plan-brief.md     stage 1 prompt
      plan.json            <- the agent writes this
      02-intro-brief.md    intro prompt
      intro.json           <- the agent writes this
      batches/batch-01.md  stage 2 prompt, 8 pages each
      content/batch-01.json<- the agent writes these
      out/                 book.html, book.pdf, plan.html
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from . import config as C
from . import content as content_stage
from . import dedup
from . import planner
from . import select as select_stage
from .copytext import REVIEW_SENTENCE
from .profiles import band_for_age
from .schema import SchemaError, check_plan, lint_page, validate
from . import icons


def _read_json(path: Path):
    if not path.exists():
        raise FileNotFoundError(f"{path} does not exist yet")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}: not valid JSON — {exc}") from None


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@dataclass
class Workspace:
    root: Path

    # ------------------------------------------------------------- paths
    @property
    def meta_path(self) -> Path: return self.root / "meta.json"
    @property
    def blocks_path(self) -> Path: return self.root / "blocks.json"
    @property
    def plan_path(self) -> Path: return self.root / "plan.json"
    @property
    def intro_path(self) -> Path: return self.root / "intro.json"
    @property
    def batch_dir(self) -> Path: return self.root / "batches"
    @property
    def content_dir(self) -> Path: return self.root / "content"
    @property
    def out_dir(self) -> Path: return self.root / "out"

    def batch_brief(self, n: int) -> Path:
        return self.batch_dir / f"batch-{n:02d}.md"

    def batch_content(self, n: int) -> Path:
        return self.content_dir / f"batch-{n:02d}.json"

    # -------------------------------------------------------------- meta
    @property
    def meta(self) -> dict:
        return _read_json(self.meta_path)

    def init(self, niche: str, title: str, author: str, audience: str,
             pages: int, year: int | None = None,
             catalog: dedup.Catalog | None = None,
             trim: str = C.DEFAULT_TRIM) -> dict:
        C.get_trim(trim)  # validate early
        meta = {
            "niche": niche,
            "title": title,
            "author": author,
            "audience": audience,
            "age_band": band_for_age(audience),
            "pages": pages,
            "year": year or date.today().year,
            "trim": trim,
        }
        _write(self.meta_path, json.dumps(meta, indent=2))
        self.write_blocks_brief(meta)
        self.write_plan_brief(meta)
        self.write_intro_brief(meta, catalog=catalog)
        return meta

    # ----------------------------------------------------------- stage 0
    def write_blocks_brief(self, meta: dict | None = None) -> Path:
        m = meta or self.meta
        body = select_stage.build_prompt(
            m["niche"], m["title"], m["audience"], m["age_band"],
            m["pages"], trim=m.get("trim", C.DEFAULT_TRIM))
        return _write(
            self.root / "00-blocks-brief.md",
            f"<!-- Answer this by writing {self.blocks_path} — JSON only, "
            f"no prose, no fence. Optional: skip it and the pipeline picks a "
            f"working set by keyword instead. -->\n\n" + body,
        )

    def selection(self) -> list[str]:
        """The working block set: chosen if blocks.json is there, else auto.

        Answering the stage-0 brief is optional. Skipping it costs one call's
        worth of judgement, not a broken book — `select.auto` always returns
        a set stage 1 can plan with.
        """
        m = self.meta
        trim = m.get("trim", C.DEFAULT_TRIM)
        if self.blocks_path.exists():
            data = _read_json(self.blocks_path)
            chosen = data.get("blocks", []) if isinstance(data, dict) else data
            problems = select_stage.check(chosen, m["age_band"], trim)
            if problems:
                raise ValueError(
                    "blocks.json is not usable:\n"
                    + "\n".join(f"  - {x}" for x in problems))
            return chosen
        return select_stage.auto(m["niche"], m["age_band"], trim)

    # ----------------------------------------------------------- stage 1
    def write_plan_brief(self, meta: dict | None = None) -> Path:
        m = meta or self.meta
        body = planner.build_prompt(
            m["niche"], m["title"], m["author"], m["audience"],
            m["age_band"], m["pages"], trim=m.get("trim", C.DEFAULT_TRIM),
            blocks=self.selection(),
        )
        return _write(
            self.root / "01-plan-brief.md",
            f"<!-- Answer this by writing {self.plan_path} — JSON only, "
            f"no prose, no fence. -->\n\n" + body,
        )

    @property
    def trim(self) -> str:
        try:
            return self.meta.get("trim", C.DEFAULT_TRIM)
        except FileNotFoundError:
            return C.DEFAULT_TRIM

    def load_plan(self) -> dict:
        plan = _read_json(self.plan_path)
        validate("plan", plan, trim=self.trim)
        return plan

    def check_plan(self) -> list[str]:
        m = self.meta
        plan = self.load_plan()
        if plan["age_band"] != m["age_band"]:
            return [f"age_band is {plan['age_band']!r}; the audience "
                    f"{m['audience']!r} maps to {m['age_band']!r}"]
        return check_plan(plan, m["pages"], set(icons.names()),
                          self.selection(),
                          trim=m.get("trim", C.DEFAULT_TRIM))

    # ----------------------------------------------------------- stage 2
    def batches(self, plan: dict | None = None) -> list[list[dict]]:
        entries = (plan or self.load_plan())["pages"]
        return [entries[i:i + C.CONTENT_BATCH]
                for i in range(0, len(entries), C.CONTENT_BATCH)]

    def write_batch_briefs(self,
                           catalog: dedup.Catalog | None = None) -> list[Path]:
        m = self.meta
        plan = self.load_plan()
        banned = ""
        if catalog is not None:
            block = dedup.banned_phrase_block(catalog)
            if block:
                banned = (
                    "\n\n## Phrases to avoid\n\n"
                    "These phrases already appear in other published workbooks "
                    "in this catalog. Do not use them or close paraphrases:\n\n"
                    + block
                )
        written = []
        for n, batch in enumerate(self.batches(plan), 1):
            body = content_stage.build_batch_prompt(
                plan, batch, m["niche"], m["title"], m["audience"],
                trim=m.get("trim", C.DEFAULT_TRIM))
            written.append(_write(
                self.batch_brief(n),
                f"<!-- Answer this by writing {self.batch_content(n)} — "
                f"JSON only, no prose, no fence. -->\n\n" + body + banned,
            ))
        return written

    def write_intro_brief(self, meta: dict | None = None,
                          catalog: dedup.Catalog | None = None) -> Path:
        m = meta or self.meta
        body = content_stage.INTRO_PROMPT.format(
            niche=m["niche"], title=m["title"], audience=m["audience"],
            review=content_stage.review_note())

        extras: list[str] = []

        if self.plan_path.exists():
            try:
                plan = self.load_plan()
                summary = dedup.plan_summary(plan)
                if summary:
                    extras.append(
                        "## What this book actually covers\n\n"
                        "Use these specifics in your introduction — they make "
                        "it concrete and unique to this book:\n\n" + summary
                    )
            except (SchemaError, ValueError):
                pass

        if catalog is not None:
            banned = dedup.banned_phrase_block(catalog)
            if banned:
                extras.append(
                    "## Phrases to avoid\n\n"
                    "These phrases already appear in other published workbooks "
                    "in this catalog. Do not use them or close paraphrases:\n\n"
                    + banned
                )

        if extras:
            body = body + "\n\n" + "\n\n".join(extras)

        return _write(
            self.root / "02-intro-brief.md",
            f"<!-- Answer this by writing {self.intro_path} — JSON only, "
            f"no prose, no fence. -->\n\n" + body,
        )

    def load_intro(self) -> dict:
        intro = _read_json(self.intro_path)
        validate("intro", intro)
        return intro

    def check_content(self) -> list[str]:
        """Validate every batch file: schema, page order, planned blocks."""
        plan = self.load_plan()
        trim_label = self.meta.get("trim", C.DEFAULT_TRIM)
        problems: list[str] = []
        pages: list[dict] = []
        for n, batch in enumerate(self.batches(plan), 1):
            path = self.batch_content(n)
            if not path.exists():
                problems.append(f"{path.name}: missing (pages "
                                f"{batch[0]['page']}-{batch[-1]['page']})")
                continue
            try:
                data = _read_json(path)
                validate("batch", data, trim=trim_label)
                content_stage._align(data["pages"], batch)
                pages.extend(data["pages"])
            except (SchemaError, ValueError, FileNotFoundError) as exc:
                problems.append(f"{path.name}: {exc}")
        if not problems:
            for page in pages:
                problems.extend(f"LINT {w}" for w in lint_page(page))
        if not problems:
            planned = {e["page"] for e in plan["pages"]}
            got = {p["page"] for p in pages}
            if planned != got:
                problems.append(f"missing pages: {sorted(planned - got)}")
        return problems

    def load_content(self) -> list[dict]:
        plan = self.load_plan()
        pages: list[dict] = []
        for n, _ in enumerate(self.batches(plan), 1):
            pages.extend(_read_json(self.batch_content(n))["pages"])
        return sorted(pages, key=lambda p: p["page"])

    # ------------------------------------------------------------ status
    def status(self) -> list[tuple[str, bool, str]]:
        rows: list[tuple[str, bool, str]] = []
        has_meta = self.meta_path.exists()
        rows.append(("meta.json", has_meta, "run `kidsbook init` first"))
        if not has_meta:
            return rows
        rows.append(("blocks.json (optional)", self.blocks_path.exists(),
                     "answer 00-blocks-brief.md, or skip it and the pipeline "
                     "picks the block set by keyword"))
        plan_ok = self.plan_path.exists()
        rows.append(("plan.json", plan_ok, "answer 01-plan-brief.md"))
        rows.append(("intro.json", self.intro_path.exists(),
                     "answer 02-intro-brief.md"))
        if plan_ok:
            try:
                total = len(self.batches())
                done = sum(1 for n in range(1, total + 1)
                           if self.batch_content(n).exists())
                rows.append((f"content batches ({done}/{total})", done == total,
                             "answer the briefs in batches/"))
            except (SchemaError, ValueError) as exc:
                rows.append(("content batches", False, f"plan unreadable: {exc}"))
        return rows
