"""CLI.

Default workflow (no API key — an agent such as Claude Code answers the
briefs on disk):

    python3 -m kidsbook init "counting to 20 | Count With Me | A. Ennaciri | 5-6"
    #   ... agent writes book/plan.json
    python3 -m kidsbook plan          # validate, then emit the batch briefs
    #   ... agent writes book/content/batch-NN.json and book/intro.json
    python3 -m kidsbook content       # validate every batch
    python3 -m kidsbook build         # render, fit, export, preflight

Other paths:

    python3 -m kidsbook mock "..." --pages 20   # offline, no agent, no key
    python3 -m kidsbook api  "..." --pages 80   # stages 1+2 via the API
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path

from . import config as C
from . import dedup
from . import export as export_stage
from . import fit as fit_stage
from . import planhtml
from .profiles import band_for_age
from .render import Book
from .schema import SchemaError
from .workspace import Workspace

log = lambda m: print(m, file=sys.stderr, flush=True)  # noqa: E731

_BOOK_ROOT = Path("book")
_CATALOG_DEFAULT = Path("catalog.json")


def _sanitize_title(title: str) -> str:
    return title.strip().replace(" ", "_")


def _resolve_dir(d: Path) -> Path:
    if (d / "meta.json").exists():
        return d
    candidates = sorted(
        d.glob("*/meta.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if candidates:
        return candidates[0].parent
    return d


def split_spec(spec: str) -> tuple[str, str, str, str]:
    parts = [p.strip() for p in spec.split("|")]
    if len(parts) != 4:
        raise SystemExit('spec must be "niche | title | author | age"')
    return parts[0], parts[1], parts[2], parts[3]


# ------------------------------------------------------------------ build
def build(ws: Workspace, *, no_pdf: bool = False) -> int:
    meta = ws.meta
    trim = C.get_trim(meta.get("trim", C.DEFAULT_TRIM))
    plan = ws.load_plan()
    pages = ws.load_content()
    intro = ws.load_intro()

    book = Book(title=meta["title"], author=meta["author"], niche=meta["niche"],
                plan=plan, pages=pages, intro=intro, year=meta["year"],
                trim=trim)

    out = ws.out_dir
    out.mkdir(parents=True, exist_ok=True)

    with fit_stage.browser() as page:
        log("[fit]     measuring")
        html, report, fill_report = fit_stage.fit(book, page)
        (out / "book.html").write_text(html, encoding="utf-8")
        log(f"[fit]     {report.summary()}")
        log(f"[fill]    {fill_report.summary()}")
        if not no_pdf:
            export_stage.export_pdf(page, html, out / "book.pdf", trim=trim)
            log(f"[pdf]     {out / 'book.pdf'}")

    (out / "plan.html").write_text(
        planhtml.render(plan, {
            "title": meta["title"], "author": meta["author"],
            "niche": meta["niche"], "audience": meta["audience"],
        }, report),
        encoding="utf-8",
    )

    status = 0
    if not no_pdf:
        pre = export_stage.preflight(out / "book.pdf", book.total_pages,
                                     trim=trim)
        log("[preflight]\n" + pre.summary())
        if not pre.ok:
            status = 2
    if report.unfitted:
        log(f"[warn]    bottom of the density ladder: {report.unfitted}")
    if fill_report.starved:
        log(f"[warn]    pages that cannot fill {trim.label} with their current "
            f"blocks: {sorted(fill_report.starved)}")
    return status


# ------------------------------------------------------------- subcommands
def cmd_init(args) -> int:
    niche, title, author, age = split_spec(args.spec)
    target = args.dir / _sanitize_title(title)
    cat = dedup.Catalog.load(args.catalog)
    ws = Workspace(target)
    meta = ws.init(niche, title, author, age, args.pages, args.year,
                   catalog=cat, trim=args.trim)
    log(f"[init]    {meta['title']!r} — {meta['pages']} content pages, "
        f"band {meta['age_band']}, trim {meta['trim']}")
    if cat.books:
        log(f"[init]    catalog loaded: {len(cat.books)} books, "
            f"{len(cat.recurring_phrases)} banned phrases injected")
    log(f"[next]    answer {ws.root / '00-blocks-brief.md'} by writing "
        f"{ws.blocks_path} (optional — skip it and the block set is picked "
        f"by keyword), then run: python3 -m kidsbook blocks")
    log(f"[next]    answer {ws.root / '01-plan-brief.md'} "
        f"by writing {ws.plan_path}")
    log(f"[next]    answer {ws.root / '02-intro-brief.md'} "
        f"by writing {ws.intro_path}")
    return 0


def cmd_blocks(args) -> int:
    """Validate the stage-0 block selection and rebuild the plan brief."""
    from . import select as select_stage
    ws = Workspace(_resolve_dir(args.dir))
    m = ws.meta
    try:
        chosen = ws.selection()
    except (ValueError, FileNotFoundError) as exc:
        log(f"[blocks]  REJECTED\n{exc}")
        return 1
    source = "blocks.json" if ws.blocks_path.exists() else "keyword fallback"
    log(f"[blocks]  OK — {source}: "
        + select_stage.summary({"blocks": chosen}, m["age_band"],
                               m.get("trim", C.DEFAULT_TRIM)))
    for b in sorted(chosen):
        log(f"          {b}")
    ws.write_plan_brief()
    log(f"[next]    answer {ws.root / '01-plan-brief.md'} by writing "
        f"{ws.plan_path}")
    return 0


def cmd_answers(args) -> int:
    """Write an answer key for every page the pipeline can solve.

    Its real job is not the key. It is a cheap way to read back what each
    page is actually asking: a block that cannot state its own answer is
    usually a block that never asked a question.
    """
    from . import logic
    ws = Workspace(_resolve_dir(args.dir))
    pages = ws.load_content()
    lines = [f"# Answer key — {ws.meta['title']}", ""]
    solved = unsolved = 0
    for page in pages:
        rows = []
        for b in page.get("blocks", []):
            answer = logic.answer_for(b)
            if answer:
                solved += 1
                rows.append(f"- **{b.get('block')}** — {answer}")
            else:
                unsolved += 1
        if rows:
            lines.append(f"## Page {page['page']}")
            lines.extend(rows)
            lines.append("")
    out = ws.out_dir
    out.mkdir(parents=True, exist_ok=True)
    (out / "answers.md").write_text("\n".join(lines), encoding="utf-8")
    log(f"[answers] {solved} blocks with a computed answer, "
        f"{unsolved} open-ended -> {out / 'answers.md'}")
    return 0


def cmd_plan(args) -> int:
    ws = Workspace(_resolve_dir(args.dir))
    try:
        problems = ws.check_plan()
    except (SchemaError, ValueError, FileNotFoundError) as exc:
        log(f"[plan]    REJECTED\n{exc}")
        return 1
    if problems:
        log("[plan]    REJECTED — fix plan.json and run this again:")
        for p in problems:
            log(f"          - {p}")
        return 1
    plan = ws.load_plan()
    cat = dedup.Catalog.load(args.catalog)
    ws.write_intro_brief(catalog=cat)
    briefs = ws.write_batch_briefs(catalog=cat)
    log(f"[plan]    OK — {plan['book_type']} book, {len(plan['pages'])} pages, "
        f"{len(plan['sections'])} sections, TOC {plan['toc_title']!r}")
    if cat.books:
        log(f"[plan]    catalog: {len(cat.recurring_phrases)} banned phrases "
            f"injected into briefs")
    log(f"[next]    answer the {len(briefs)} briefs in {ws.batch_dir}/ "
        f"by writing {ws.content_dir}/batch-NN.json")
    return 0


def cmd_content(args) -> int:
    ws = Workspace(_resolve_dir(args.dir))
    try:
        problems = ws.check_content()
    except (SchemaError, ValueError, FileNotFoundError) as exc:
        log(f"[content] REJECTED\n{exc}")
        return 1
    if problems:
        log("[content] REJECTED — fix only the named files and run this again:")
        for p in problems:
            log(f"          - {p}")
        return 1
    log(f"[content] OK — {len(ws.load_content())} pages")
    if not ws.intro_path.exists():
        log("[next]    still missing intro.json (see 02-intro-brief.md)")
        return 1
    log("[next]    python3 -m kidsbook build")
    return 0


def cmd_build(args) -> int:
    ws = Workspace(_resolve_dir(args.dir))
    try:
        return build(ws, no_pdf=args.no_pdf)
    except (SchemaError, ValueError, FileNotFoundError) as exc:
        log(f"[build]   REJECTED\n{exc}")
        return 1


def cmd_setup(args) -> int:
    from .setup import setup
    return setup()


def cmd_doctor(args) -> int:
    from .setup import doctor
    return doctor()


def cmd_status(args) -> int:
    ws = Workspace(_resolve_dir(args.dir))
    for name, done, hint in ws.status():
        log(f"  [{'x' if done else ' '}] {name}" + ("" if done else f"   — {hint}"))
    return 0


def _report_findings(findings: list[dedup.Finding]) -> tuple[int, int]:
    fails = [f for f in findings if f.level == "FAIL"]
    warns = [f for f in findings if f.level == "WARN"]
    for f in findings:
        log(f"          {f.line()}")
    return len(fails), len(warns)


def cmd_check(args) -> int:
    ws = Workspace(_resolve_dir(args.dir))
    cat = dedup.Catalog.load(args.catalog)
    title = ws.meta["title"]
    key = _sanitize_title(title)

    try:
        entry = dedup.extract_early(ws)
    except (FileNotFoundError, ValueError) as exc:
        log(f"[check]   cannot extract — {exc}")
        return 1

    intra = dedup.check_intra(entry, key)
    cross = dedup.check_cross(entry, key, cat, early=True)
    findings = intra + cross

    if not findings:
        log(f"[check]   OK — {title!r} vs {len(cat.books)} catalog books")
        return 0

    log(f"[check]   {title!r} vs {len(cat.books)} catalog books:")
    fails, warns = _report_findings(findings)
    if fails:
        log(f"[check]   BLOCKED — {fails} failure(s), {warns} warning(s)")
        return 1
    log(f"[check]   PASSED with {warns} warning(s)")
    return 0


def cmd_publish(args) -> int:
    ws = Workspace(_resolve_dir(args.dir))
    cat = dedup.Catalog.load(args.catalog)
    title = ws.meta["title"]
    key = _sanitize_title(title)

    try:
        entry = dedup.extract_from_workspace(ws)
    except (FileNotFoundError, ValueError) as exc:
        log(f"[publish] cannot extract — {exc}")
        return 1

    intra = dedup.check_intra(entry, key)
    cross = dedup.check_cross(entry, key, cat, early=False)
    findings = intra + cross

    if not findings:
        log(f"[publish] OK — {title!r} vs {len(cat.books)} catalog books")
    else:
        log(f"[publish] {title!r} vs {len(cat.books)} catalog books:")
        fails, warns = _report_findings(findings)
        if fails:
            log(f"[publish] BLOCKED — {fails} failure(s), {warns} warning(s)")
            log("[publish] fix the content and run publish again")
            return 1
        log(f"[publish] PASSED with {warns} warning(s)")

    cat.add_book(key, entry)
    cat.save(args.catalog)
    log(f"[publish] added {key!r} to catalog ({len(cat.books)} books, "
        f"{len(cat.recurring_phrases)} recurring phrases)")
    return 0


def cmd_baseline(args) -> int:
    cat = dedup.Catalog.load(args.catalog)
    if not cat.books:
        log("[baseline] catalog is empty — publish at least one book first")
        return 1

    paragraphs: list[str] = []
    log("[baseline] paste intro paragraphs, one per line. "
        "Empty line to finish:")
    import sys
    for line in sys.stdin:
        line = line.rstrip("\n\r")
        if not line:
            break
        paragraphs.append(line)

    if not paragraphs:
        log("[baseline] no text entered")
        return 1

    log(f"\n[baseline] scoring {len(paragraphs)} paragraph(s) against "
        f"{len(cat.books)} catalog books:\n")

    results = dedup.score_text(paragraphs, cat)
    for r in results:
        log(f"  vs {r['book']}:")
        for p in r["pairs"]:
            flag = ""
            if p["lcr"] >= dedup.INTRO_LCR_FAIL:
                flag = " ** WOULD FAIL (LCR)"
            elif p["containment"] > dedup.INTRO_CONTAINMENT_FAIL:
                flag = " ** WOULD FAIL (containment)"
            log(f"    ref p{p['ref_para']} \u2194 cat p{p['catalog_para']}: "
                f"LCR={p['lcr']} containment={p['containment']:.4f} "
                f"jaccard={p['jaccard']:.4f}{flag}")
            if p["lcr_text"]:
                log(f"      run: \"{p['lcr_text']}\"")
        log(f"    max LCR={r['max_lcr']}  "
            f"max containment={r['max_containment']:.4f}")
        log("")

    if args.headings:
        headings = [h.strip() for h in args.headings.split("|") if h.strip()]
        log(f"[baseline] scoring {len(headings)} headings:\n")
        hresults = dedup.score_headings(headings, cat)
        for r in hresults:
            log(f"  vs {r['book']}: {r['shared_count']}/{r['denom']} = "
                f"{r['ratio']:.1%} shared")
            if r["shared"]:
                for s in r["shared"]:
                    log(f"    \"{s}\"")
            log("")

    log("[baseline] thresholds (provisional):")
    log(f"  intro LCR fail:        >= {dedup.INTRO_LCR_FAIL}")
    log(f"  intro containment fail: > {dedup.INTRO_CONTAINMENT_FAIL}")
    log(f"  heading warn / fail:    > {dedup.HEADING_EXACT_WARN_RATIO:.0%}"
        f" / >= {dedup.HEADING_EXACT_FAIL_RATIO:.0%}")
    return 0


def cmd_mock(args) -> int:
    from . import mock
    niche, title, author, age = split_spec(args.spec)
    ws = Workspace(args.dir / _sanitize_title(title))
    meta = ws.init(niche, title, author, age, args.pages, args.year,
                   trim=args.trim)
    band = meta["age_band"]

    plan = mock.make_plan(niche, band, args.pages, seed=args.seed,
                          trim=meta["trim"], blocks=ws.selection())
    ws.plan_path.write_text(json.dumps(plan, indent=2), encoding="utf-8")
    ws.intro_path.write_text(
        json.dumps(mock.write_intro(niche, title), indent=2), encoding="utf-8")

    pages = mock.write_pages(plan, niche, seed=args.seed + 4)
    ws.write_batch_briefs()
    by_number = {p["page"]: p for p in pages}
    for n, batch in enumerate(ws.batches(plan), 1):
        ws.batch_content(n).parent.mkdir(parents=True, exist_ok=True)
        ws.batch_content(n).write_text(
            json.dumps({"pages": [by_number[e["page"]] for e in batch]}, indent=2),
            encoding="utf-8")

    log(f"[mock]    filled {len(pages)} pages in {ws.root}")
    return build(ws, no_pdf=args.no_pdf)


def cmd_api(args) -> int:
    from .llm import Client
    from . import content as content_stage
    from . import planner

    niche, title, author, age = split_spec(args.spec)
    ws = Workspace(args.dir / _sanitize_title(title))
    meta = ws.init(niche, title, author, age, args.pages, args.year,
                   trim=args.trim)
    from . import select as select_stage
    client = Client()

    selection = select_stage.choose(client, niche, title, age,
                                    meta["age_band"], args.pages,
                                    trim=meta["trim"])
    ws.blocks_path.write_text(json.dumps(selection, indent=2), encoding="utf-8")
    log("[blocks]  " + select_stage.summary(selection, meta["age_band"],
                                            meta["trim"]))

    plan = planner.make_plan(client, niche, title, author, age,
                             meta["age_band"], args.pages,
                             trim=meta["trim"],
                             blocks=selection["blocks"])
    ws.plan_path.write_text(json.dumps(plan, indent=2), encoding="utf-8")
    ws.write_batch_briefs()

    pages = content_stage.write_pages(
        client, plan, niche, title, age,
        progress=lambda d, t: log(f"[content] {d}/{t} pages"),
        trim=meta["trim"])
    by_number = {p["page"]: p for p in pages}
    for n, batch in enumerate(ws.batches(plan), 1):
        ws.batch_content(n).parent.mkdir(parents=True, exist_ok=True)
        ws.batch_content(n).write_text(
            json.dumps({"pages": [by_number[e["page"]] for e in batch]}, indent=2),
            encoding="utf-8")

    intro = content_stage.write_intro(client, niche, title, age)
    ws.intro_path.write_text(json.dumps(intro, indent=2), encoding="utf-8")
    log(f"[usage]   {client.usage.line()}")
    return build(ws, no_pdf=args.no_pdf)


# --------------------------------------------------------------------- args
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="kidsbook", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", type=Path, default=Path("book"),
                    help="workspace directory (default: book)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def spec_args(p, pages_default=80):
        p.add_argument("spec", help='"niche | title | author | age"')
        p.add_argument("--pages", type=int, default=pages_default,
                       help="content pages, excluding the 4 front-matter pages")
        p.add_argument("--year", type=int, default=date.today().year)
        p.add_argument("--trim", default=C.DEFAULT_TRIM,
                       choices=sorted(C.TRIMS),
                       help=f"KDP trim size (default: {C.DEFAULT_TRIM})")

    p = sub.add_parser("init", help="create the workspace and stage-1 brief")
    spec_args(p)
    p.add_argument("--catalog", type=Path, default=_CATALOG_DEFAULT)
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("blocks",
                        help="validate the stage-0 block choice for this book")
    p.set_defaults(fn=cmd_blocks)

    p = sub.add_parser("answers", help="write out/answers.md from the content")
    p.set_defaults(fn=cmd_answers)

    p = sub.add_parser("plan", help="validate plan.json, emit the batch briefs")
    p.add_argument("--catalog", type=Path, default=_CATALOG_DEFAULT)
    p.set_defaults(fn=cmd_plan)

    p = sub.add_parser("content", help="validate every content batch")
    p.set_defaults(fn=cmd_content)

    p = sub.add_parser("build", help="render, fit, export, preflight")
    p.add_argument("--no-pdf", action="store_true")
    p.set_defaults(fn=cmd_build)

    p = sub.add_parser("setup", help="install everything the pipeline needs")
    p.set_defaults(fn=cmd_setup)

    p = sub.add_parser("doctor", help="check the environment is ready")
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser("status", help="what is done and what is next")
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("check", help="early dedup gate (plan + intro vs catalog)")
    p.add_argument("--catalog", type=Path, default=_CATALOG_DEFAULT)
    p.set_defaults(fn=cmd_check)

    p = sub.add_parser("publish", help="full dedup gate, then add to catalog")
    p.add_argument("--catalog", type=Path, default=_CATALOG_DEFAULT)
    p.set_defaults(fn=cmd_publish)

    p = sub.add_parser("baseline",
                        help="score pasted intro text against catalog")
    p.add_argument("--catalog", type=Path, default=_CATALOG_DEFAULT)
    p.add_argument("--headings", type=str, default=None,
                   help="pipe-separated heading list to score")
    p.set_defaults(fn=cmd_baseline)

    p = sub.add_parser("mock", help="fill stages 1+2 offline, then build")
    spec_args(p, 20)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--no-pdf", action="store_true")
    p.set_defaults(fn=cmd_mock)

    p = sub.add_parser("api", help="run stages 1+2 through the Messages API")
    spec_args(p)
    p.add_argument("--no-pdf", action="store_true")
    p.set_defaults(fn=cmd_api)

    args = ap.parse_args(argv)
    t0 = time.time()
    code = args.fn(args)
    log(f"[done]    {time.time() - t0:.1f}s")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
