"""Stage 4a — page fitting. Zero tokens.

Render in headless Chromium, measure every `.page-inner` against its printable
box, and walk the density ladder on whatever overflowed. Deterministic,
bounded, always terminates.

Every page that reaches the bottom of the ladder is logged. One such page is a
long sentence; forty of them is a prompt problem, and the log is how that
becomes visible.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field

from . import config as C
from .density import Density
from .fill import Fill, FillReport
from .render import Book

# Leaf-level measurement. `fill` alone cannot see the real 8.5x11 failure:
# a block told to grow always reports 100% of the page used, while the ink
# inside it sits in a band at the top. `air` is the largest empty horizontal
# band inside any single block — the thing a reader actually sees as a hole.
MEASURE_JS = """
() => {
  // An element that draws a border is deliberate space, not a hole: a
  // drawing box, a writing rule, a sort bin and an empty answer line are all
  // "full" even though nothing is printed inside them. Count their whole box
  // as ink and stop descending. Everything else is measured by its leaves.
  const bordered = el => {
    const cs = getComputedStyle(el);
    return ['Top', 'Bottom', 'Left', 'Right'].some(side =>
      parseFloat(cs['border' + side + 'Width']) > 0.4 &&
      cs['border' + side + 'Style'] !== 'none');
  };
  const INK = root => {
    const out = [];
    const walk = (n, depth) => {
      const r = n.getBoundingClientRect();
      if (r.height <= 0) return;
      if (n.tagName === 'svg' || n.tagName === 'IMG') { out.push(r); return; }
      if (depth > 0 && bordered(n)) { out.push(r); return; }
      if (!n.children || n.children.length === 0) {
        if ((n.textContent || '').trim().length > 0 || r.height > 2) out.push(r);
        return;
      }
      Array.from(n.children).forEach(c => walk(c, depth + 1));
    };
    walk(root, 0);
    return out;
  };
  // Largest empty horizontal band inside one block. This is the measurement
  // `fill` cannot make: a block told to grow always reports a full page while
  // its ink sits in a strip at the top.
  const airOf = block => {
    const root = block.querySelector('.frame') || block;
    const box = root.getBoundingClientRect();
    const rects = INK(root).sort((a, b) => a.top - b.top);
    if (!rects.length) return box.height;
    let gap = 0, cursor = box.top;
    for (const r of rects) {
      if (r.top - cursor > gap) gap = r.top - cursor;
      if (r.bottom > cursor) cursor = r.bottom;
    }
    if (box.bottom - cursor > gap) gap = box.bottom - cursor;
    return gap;
  };
  return Array.from(document.querySelectorAll('.page:not([data-blank])')).map(p => {
    const inner = p.querySelector('.page-inner');
    const box = inner.getBoundingClientRect();
    const kids = Array.from(inner.children);
    const bottom = kids.length
      ? Math.max(...kids.map(k => k.getBoundingClientRect().bottom))
      : box.top;
    const top = kids.length
      ? Math.min(...kids.map(k => k.getBoundingClientRect().top))
      : box.top;
    const air = kids.length ? Math.max(...kids.map(airOf)) : box.height;
    // Content clipped inside a block never changes the block's height, so
    // the page measures as fitted while a row of counting objects is cut in
    // half. Clipping is overflow; the density ladder is what answers it.
    let clip = 0;
    inner.querySelectorAll('*').forEach(el => {
      const cs = getComputedStyle(el);
      if (cs.overflowY === 'hidden' || cs.overflow === 'hidden') {
        clip = Math.max(clip, el.scrollHeight - el.clientHeight);
      }
    });
    return {
      page: p.dataset.page ? parseInt(p.dataset.page) : null,
      front: p.dataset.front ? parseInt(p.dataset.front) : null,
      over: Math.max(bottom - box.bottom,
                     inner.scrollHeight - inner.clientHeight, clip),
      fill: box.height > 0 ? (bottom - top) / box.height : 1,
      air: box.height > 0 ? air / box.height : 0
    };
  });
}
"""


@dataclass
class FitReport:
    rounds: int = 0
    adjusted: dict[int, str] = field(default_factory=dict)   # page -> ladder label
    shrunk: dict[int, int] = field(default_factory=dict)     # front index -> step
    unfitted: list[int] = field(default_factory=list)        # bottom of the ladder
    overflow_px: dict[int, float] = field(default_factory=dict)

    def summary(self) -> str:
        bits = [f"{self.rounds} fitting round(s)"]
        if self.adjusted:
            bits.append(f"{len(self.adjusted)} page(s) tightened")
        if self.shrunk:
            bits.append(f"{len(self.shrunk)} front-matter page(s) stepped down")
        if self.unfitted:
            bits.append(f"WARNING {len(self.unfitted)} page(s) still overflow: "
                        f"{sorted(self.unfitted)}")
        return "; ".join(bits)


@contextmanager
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        br = pw.chromium.launch(args=["--font-render-hinting=none"])
        page = br.new_page()
        page.emulate_media(media="print")
        try:
            yield page
        finally:
            br.close()


def _measure(page, html: str) -> list[dict]:
    page.set_content(html, wait_until="load")
    page.evaluate("() => document.fonts.ready")
    return page.evaluate(MEASURE_JS)


def fit(book: Book, page, max_rounds: int = C.FIT_MAX_ROUNDS
        ) -> tuple[str, FitReport, FillReport]:
    """Shrink what overflows, then grow what is short.

    Order matters: overflow is a rejection risk and fill is a quality risk, so
    overflow is resolved first and never re-opened. The fill pass may only
    grow a page while that page still fits; the moment growing makes it
    overflow, the growth is rolled back and the page keeps the last rung that
    fitted.
    """
    report = FitReport()
    html = book.to_html()

    for _ in range(max_rounds + 1):
        rows = _measure(page, html)
        over = [r for r in rows if r["over"] > C.FIT_TOLERANCE_PX]
        if not over:
            break

        report.rounds += 1
        changed = False
        for row in over:
            report.overflow_px[row["page"] or -row["front"]] = round(row["over"], 1)
            if row["page"] is not None:
                current = book.density_for(row["page"])
                if current.exhausted:
                    continue
                nxt = current.next()
                book.density[row["page"]] = nxt
                report.adjusted[row["page"]] = nxt.label()
                changed = True
            else:
                step = book.shrink.get(row["front"], 0)
                if step >= 5:
                    continue
                book.shrink[row["front"]] = step + 1
                report.shrunk[row["front"]] = step + 1
                changed = True

        if not changed:
            break
        html = book.to_html()

    rows = _measure(page, html)
    report.unfitted = sorted(
        (r["page"] if r["page"] is not None else -r["front"])
        for r in rows if r["over"] > C.FIT_TOLERANCE_PX
    )

    html, fill_report = grow(book, page, html, rows)
    return html, report, fill_report


def grow(book: Book, page, html: str, rows: list[dict],
         max_rounds: int = C.FILL_MAX_ROUNDS) -> tuple[str, FillReport]:
    """Walk the fill ladder on every content page that ends short.

    Runs after the density ladder has settled. Front matter is left alone —
    the cover and the copyright page are meant to have air.
    """
    report = FillReport()
    target = book.trim.min_fill
    air_max = book.trim.max_air
    locked: set[int] = set()

    for row in rows:
        if row["page"] is not None:
            report.fill_before[row["page"]] = round(row["fill"], 3)

    for _ in range(max_rounds):
        short = [r for r in rows
                 if r["page"] is not None
                 and r["page"] not in locked
                 and r["over"] <= C.FIT_TOLERANCE_PX
                 and (r["fill"] < target or r["air"] > air_max)]
        if not short:
            break

        report.rounds += 1
        changed = False
        for row in short:
            n = row["page"]
            current = book.fill_for(n)
            if current.exhausted:
                locked.add(n)
                continue
            book.fill[n] = current.next()
            changed = True
        if not changed:
            break

        html = book.to_html()
        rows = _measure(page, html)

        # Growth must never buy fill at the price of overflow.
        for row in rows:
            n = row["page"]
            if n is None or row["over"] <= C.FIT_TOLERANCE_PX:
                continue
            back = book.fill_for(n)
            if back.rung:
                book.fill[n] = Fill(rung=back.rung - 1)
                locked.add(n)
                changed = True
        if any(n in locked for n in book.fill):
            html = book.to_html()
            rows = _measure(page, html)

    for row in rows:
        n = row["page"]
        if n is None:
            continue
        rung = book.fill_for(n)
        if rung.rung:
            report.grown[n] = rung.label()
        if row["fill"] < target or row["air"] > air_max:
            report.starved[n] = round(min(row["fill"], 1 - row["air"]), 3)
    return html, report
