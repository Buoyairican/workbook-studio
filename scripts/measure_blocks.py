#!/usr/bin/env python3
"""Measure the natural height of every block, per trim.

`kidsbook/budget.py` decides how many blocks fit on a page from a table of
measured heights. This is where that table comes from: one block per page,
rendered in the same headless Chromium the fitter uses, measured at its
natural height with the grow flag off.

    python3 scripts/measure_blocks.py            # both trims
    python3 scripts/measure_blocks.py --trim 6x9

Re-run it after any change to css.py, profiles.py or a block renderer, and
copy the 6x9 column into BLOCK_MIN_IN with ~10% headroom — the sample content
here is shorter than a real book's.
"""
from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kidsbook import budget, config as C, mock          # noqa: E402
from kidsbook.fit import browser                        # noqa: E402
from kidsbook.profiles import ALL_BLOCKS, get_profile   # noqa: E402
from kidsbook.render import Book                        # noqa: E402

MEASURE = """
() => Array.from(document.querySelectorAll('.page[data-page]')).map(p => {
  const inner = p.querySelector('.page-inner');
  const block = inner.firstElementChild;
  block.style.flex = '0 0 auto';
  return {block: block.dataset.block,
          h: block.getBoundingClientRect().height / 96};
})
"""


def measure(trim_label: str, band: str = "7-9", seed: int = 3) -> list[tuple[str, float]]:
    trim = C.get_trim(trim_label)
    rng = random.Random(seed)
    whitelist = get_profile(band).blocks
    names = [b for b in ALL_BLOCKS if b in whitelist]

    plan = {"book_type": "teaching", "age_band": band, "toc_title": "X",
            "sections": [{"title": "a", "first_page": 5},
                         {"title": "b", "first_page": 6},
                         {"title": "c", "first_page": 7}],
            "pages": []}
    pages = []
    for i, name in enumerate(names):
        plan["pages"].append({"page": 5 + i, "blocks": [name], "skill": "s",
                              "difficulty": 1, "icons": ["star"], "brief": "b"})
        pages.append({"page": 5 + i,
                      "blocks": [mock._block(name, i, rng, "counting")]})

    book = Book(title="Measure", author="-", niche="counting", plan=plan,
                pages=pages, intro=mock.write_intro("counting", "T"), trim=trim)
    with browser() as page:
        page.set_content(book.to_html(), wait_until="load")
        rows = page.evaluate(MEASURE)
    return sorted(((r["block"], r["h"]) for r in rows), key=lambda r: -r[1])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trim", default=None, choices=sorted(C.TRIMS))
    ap.add_argument("--band", default="7-9")
    args = ap.parse_args()

    for label in ([args.trim] if args.trim else sorted(C.TRIMS)):
        trim = C.get_trim(label)
        floor, ceiling = budget.limits(trim)
        print(f"\n{label}  content {trim.content_w:.2f}x{trim.content_h:.2f}in"
              f"  page budget {floor:.1f}-{ceiling:.1f}in"
              f"  blocks {trim.blocks_min}-{trim.blocks_max}")
        print(f"  {'block':<16} {'measured':>9} {'in table':>9}  share")
        for name, height in measure(label, args.band):
            print(f"  {name:<16} {height:>8.2f}in "
                  f"{budget.block_min_in(name, trim):>8.1f}in "
                  f"{height / trim.content_h:>6.0%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
