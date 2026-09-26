"""Book Formats whose blocks grow to fill their space (``page_model.block_fit: "fill"``).

Revision-2 tokens give a block the same icon, picture and box sizes on every
page, so a block drawn for a 6x9 slot leaves its larger 8.5x11 slot (or any
roomy slot) mostly empty.  In a "fill" format Studio measures every block on
its real page in the print browser and enlarges it, as far as it still fits:

- blocks made from package primitives scale their icons, pictures, answer
  cells and spacing by one factor per slot; text grows more gently, and
  writing lines, handwriting rows and answer areas keep their age-band size;
- classic blocks keep their heading and instruction, and everything below
  them is enlarged evenly (CSS zoom), as one would resize it in a drawing app.

A factor is accepted only if nothing in the block overflows, no text wraps
onto an extra line, no row of items wraps, and writing or drawing space keeps
at least the height it had before.  Copies of a block on one page share the
smallest accepted factor, so they print at the same size.  The chosen factors
are written into the book HTML as attributes, so the printed PDF is exactly
the measured page.

This lives apart from ``format_v2_runtime`` and ``format_v2_book_title`` on
purpose: a book is pinned to the source file of its runtime class, so books
made with earlier formats keep printing exactly as before.
"""
from __future__ import annotations

import re

from kidsbook.fit import browser

from .format_v2_book_title import BookTitleFormatV2Runtime
from .format_v2_design import DesignTokens, tokens as design_tokens
from .format_v2_runtime import FormatV2Runtime

BLOCK_FIT = "fill"
SCALE_STEP = 0.05
MAX_SCALE = 2.5
SCALES = tuple(round(1 + SCALE_STEP * index, 2)
               for index in range(round((MAX_SCALE - 1) / SCALE_STEP) + 1))
# Text grows by half as much as the artwork, and never past this factor.
TEXT_SHARE = 0.5
MAX_TEXT_SCALE = 1.5
# Letter boxes and answer cells are written in, so they grow less than art.
MAX_CELL_SCALE = 1.5

_SLOT = re.compile(r'<div class="format-slot [^"<>]*"')


def text_scale(scale: float) -> float:
    return min(1 + (scale - 1) * TEXT_SHARE, MAX_TEXT_SCALE)


def cell_scale(scale: float) -> float:
    return min(scale, MAX_CELL_SCALE)


def _scaled_variables(sizes: DesignTokens, scale: float) -> str:
    text, cell = text_scale(scale), cell_scale(scale)
    values = {f"--fv2-font-{name}": size * text for name, size in sizes.fonts.items()}
    values["--fv2-cell"] = sizes.cell * cell
    values.update({f"--fv2-icon-{name}": size * scale for name, size in sizes.icons.items()})
    values.update({f"--fv2-picture-{name}": size * scale
                   for name, size in sizes.pictures.items()})
    values.update({f"--fv2-space-{name}": size * scale for name, size in sizes.space.items()})
    return ";".join(f"{name}:{size:.2f}pt" for name, size in values.items())


def fit_css(sizes: DesignTokens) -> str:
    """One rule per scale step for package blocks and one for classic blocks."""
    rules = []
    for index, scale in enumerate(SCALES[1:], 1):
        root = f'.format-slot[data-fv2-fit="{index}"] .wbp-slot-body > *'
        rules.append(f"{root}{{{_scaled_variables(sizes, scale)}}}")
        # Text without its own size class takes the scaled body size.
        rules.append(f":where({root}){{font-size:var(--fv2-font-body)}}")
        rules.append(f'.format-slot[data-fv2-zoom="{index}"] .wbp-classic '
                     f":has(> .block-head) > :not(.block-head, .instruction)"
                     f"{{zoom:{scale:g}}}")
    return "\n".join(rules)


# Measures every slot at once, binary-searching the scale steps in parallel.
_FIT_JS = r"""async ({scales}) => {
  await Promise.all([...document.images].map(image => image.decode().catch(() => null)));
  const lines = rects => {
    let count = 0, bottom = -Infinity;
    for (const rect of rects) {
      if (rect.width < 0.5 && rect.height < 0.5) continue;
      if (rect.top >= bottom - 1) { count += 1; bottom = rect.bottom; }
      else bottom = Math.max(bottom, rect.bottom);
    }
    return count;
  };
  const range = document.createRange();
  const entries = [];
  for (const slot of document.querySelectorAll('.format-slot')) {
    const body = slot.querySelector('.wbp-slot-body');
    const entry = {slot, body, level: 0, attr: 'fv2Fit'};
    entries.push(entry);
    if (!body) continue;
    const page = slot.closest('.page');
    const number = page ? [...page.parentNode.children].indexOf(page) : -1;
    entry.key = `${number}|${slot.dataset.blockRef || ''}`;
    if (body.querySelector('.wbp-classic')) entry.attr = 'fv2Zoom';
    entry.elements = [body, ...body.querySelectorAll('*')].filter(node => node instanceof HTMLElement);
    const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
    entry.texts = [];
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (node.data.trim()) entry.texts.push(node);
    }
    entry.rows = entry.elements.filter(node => {
      const style = getComputedStyle(node);
      return style.display.includes('flex') && style.flexWrap !== 'nowrap'
        && style.flexDirection.startsWith('row');
    }).map(node => [...node.children].filter(child => {
      const style = getComputedStyle(child);
      return style.display !== 'none' && style.position !== 'absolute' && style.position !== 'fixed';
    }));
    if (entry.attr === 'fv2Fit') {
      // Writing and drawing space keeps at least its current height.
      entry.growing = [...body.querySelectorAll('.wbp-grow')]
        .filter(node => !node.querySelector('.wbp-grow'));
    } else {
      entry.growing = [];
    }
  }
  const live = entries.filter(entry => entry.body);
  const overflow = entry => entry.elements.map(node => [
    Math.max(0, node.scrollWidth - node.clientWidth),
    Math.max(0, node.scrollHeight - node.clientHeight)]);
  // How far the block's content reaches past the slot body's padding edge
  // (scroll sizes miss content that only spills into the padding).
  const spill = entry => {
    const style = getComputedStyle(entry.body);
    const rect = entry.body.getBoundingClientRect();
    const inset = side => parseFloat(style[`padding${side}`]) + parseFloat(style[`border${side}Width`]);
    const left = rect.left + inset('Left'), right = rect.right - inset('Right');
    const top = rect.top + inset('Top'), bottom = rect.bottom - inset('Bottom');
    let most = 0;
    for (const child of entry.body.children) {
      if (!(child instanceof HTMLElement)) continue;
      const box = child.getBoundingClientRect();
      most = Math.max(most, left - box.left, box.right - right, top - box.top, box.bottom - bottom);
    }
    return most;
  };
  // Line counts of every text and every wrapping row, and which texts touch
  // (side by side with less than a small gap between them).
  const gap = 3;
  const shape = entry => {
    const rects = entry.texts.map(node => {
      range.selectNodeContents(node);
      return [...range.getClientRects()].filter(rect => rect.width >= 0.5 || rect.height >= 0.5);
    });
    const counts = rects.map(lines)
      .concat(entry.rows.map(children => lines(children.map(child => child.getBoundingClientRect()))));
    const touching = new Set();
    for (let first = 0; first < rects.length; first += 1) {
      for (let second = first + 1; second < rects.length; second += 1) {
        if (rects[first].some(a => rects[second].some(b =>
            Math.min(a.right, b.right) - Math.max(a.left, b.left) > -gap
            && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 2))) {
          touching.add(`${first}|${second}`);
        }
      }
    }
    return {counts, touching};
  };
  const apply = (entry, level, pinned) => {
    if (level) entry.slot.dataset[entry.attr] = String(level);
    else delete entry.slot.dataset[entry.attr];
    entry.growing.forEach((node, index) => {
      node.style.minHeight = pinned && level ? `${entry.heights[index]}px` : '';
    });
  };
  // Nothing may overflow more than before.  In a classic block, which is
  // enlarged as a whole, what already overflowed by design (a clipped tray)
  // may grow with the block.  No text may wrap onto another line or come to
  // touch text it did not touch before.
  const fits = (entry, level) => {
    const scale = entry.attr === 'fv2Zoom' ? scales[level] : 1;
    // A block too wide for its slot widens the page's slot column instead
    // of overflowing, so its box must keep its exact size.
    const box = entry.slot.getBoundingClientRect();
    if (Math.abs(box.width - entry.box.width) > 0.5 || Math.abs(box.height - entry.box.height) > 0.5) {
      return false;
    }
    if (spill(entry) > Math.max(entry.spill, 0) + 0.5) return false;
    const now = overflow(entry);
    if (now[0][0] > 1 || now[0][1] > 1) return false;
    for (let index = 1; index < now.length; index += 1) {
      const [x, y] = entry.overflow[index];
      if (now[index][0] > x * scale + 1 || now[index][1] > y * scale + 1) return false;
    }
    const measured = shape(entry);
    return measured.counts.every((count, index) => count <= entry.shape.counts[index])
      && [...measured.touching].every(pair => entry.shape.touching.has(pair));
  };
  for (const entry of live) {
    entry.box = entry.slot.getBoundingClientRect();
    entry.overflow = overflow(entry);
    entry.shape = shape(entry);
    entry.heights = entry.growing.map(node => node.getBoundingClientRect().height);
    entry.spill = spill(entry);
    const [x, y] = entry.overflow[0];
    entry.eligible = x <= 1 && y <= 1 && entry.spill <= 1;
    entry.low = 0;
    entry.high = entry.eligible ? scales.length - 1 : 0;
  }
  while (live.some(entry => entry.low < entry.high)) {
    const trying = live.filter(entry => entry.low < entry.high);
    trying.forEach(entry => { entry.mid = Math.ceil((entry.low + entry.high) / 2); apply(entry, entry.mid, true); });
    for (const entry of trying) {
      if (fits(entry, entry.mid)) entry.low = entry.mid; else entry.high = entry.mid - 1;
    }
    trying.forEach(entry => apply(entry, 0, false));
  }
  // Copies of a block on one page print at one size.
  const smallest = new Map();
  for (const entry of live) {
    smallest.set(entry.key, Math.min(entry.low, smallest.has(entry.key) ? smallest.get(entry.key) : entry.low));
  }
  for (const entry of live) { entry.level = smallest.get(entry.key); apply(entry, entry.level, true); }
  for (const entry of live) {
    if (entry.level && !fits(entry, entry.level)) entry.level = 0;
  }
  live.forEach(entry => apply(entry, entry.level, false));
  return entries.map(entry => [entry.attr === 'fv2Zoom' ? 'zoom' : 'fit', entry.level]);
}"""


def fit_levels(document: str) -> list[tuple[str, int]]:
    """Measure ``document`` in the print browser; one (kind, step) per slot."""
    with browser() as page:
        page.set_content(document, wait_until="load")
        page.evaluate("() => document.fonts.ready")
        measured = page.evaluate(_FIT_JS, {"scales": list(SCALES)})
    return [(str(kind), int(level)) for kind, level in measured]


def apply_levels(document: str, levels: list[tuple[str, int]]) -> str:
    """Write each slot's chosen step into the book HTML."""
    found = _SLOT.findall(document)
    if len(found) != len(levels):
        raise ValueError("the measured page does not match the book's block slots")
    chosen = iter(levels)

    def mark(match: re.Match) -> str:
        kind, level = next(chosen)
        if kind not in ("fit", "zoom") or not 0 <= level < len(SCALES):
            raise ValueError("a measured block size is out of range")
        return f'{match[0]} data-fv2-{kind}="{level}"' if level else match[0]

    return _SLOT.sub(mark, document)


class _FillBlocks:
    """Enlarges every block to fill its slot; mixed into a V2 runtime."""

    block_fit = BLOCK_FIT

    def _html_revision_2(self, meta: dict, plan: dict, intro: dict, pages: list[dict],
                         extra_css: str = "") -> str:
        css = fit_css(design_tokens(self.age_band, meta["trim"]))
        document = super()._html_revision_2(meta, plan, intro, pages,
                                            f"{extra_css}\n{css}" if extra_css else css)
        return apply_levels(document, fit_levels(document))


class FillFormatV2Runtime(_FillBlocks, FormatV2Runtime):
    """A Book Format runtime whose blocks fill their slots."""


class FillBookTitleFormatV2Runtime(_FillBlocks, BookTitleFormatV2Runtime):
    """Blocks fill their slots, and each book uploads its own title page."""
