"""Print-quality checks for one rendered block, beyond "does it fit".

The block proof renders a package in its exact slot for every reader age and
trim, then runs ``MEASURE_JS`` in the page.  ``assess`` turns those
measurements into failures (the block cannot print well at that age) and
notes (worth a look in the preview).  The benchmark uses the same measurement
for every slot of a finished book.

Checks:

- **overflow** - content wider or taller than the slot (maximum fixture);
- **too empty** - printed marks span less than ``MIN_FILL`` of the slot's
  height with typical content (normal fixture): the child sees a big blank;
- **text size** - any text smaller than the age band's caption size;
- **picture size** - a picture or icon squeezed below 70% of its token size;
- **overlap** - two printed marks (text, pictures, boxes, dots) on top of
  each other, which also catches content drawn out of reading order;
- **equal cells** - letter boxes and answer cells in one block that are not
  all the same size;
- **wrapped rows** - a row whose items do not fit side by side and break onto
  a second line (a label above its pictures, a picture below the others);
- **font** - a character the book font cannot print (an arrow, an emoji): the
  browser would substitute another font, which the print check refuses.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

MIN_FILL = 0.40          # printed marks must span at least this share of the slot
SQUEEZE_LIMIT = 0.7      # a picture/icon may shrink to 70% of its token size
OVERLAP_PX = 2.0         # overlaps smaller than this are anti-aliasing, not errors
CELL_TOLERANCE_PX = 1.5

# Runs in the proof page.  ``root`` is the element that is exactly the slot.
MEASURE_JS = """(rootSelector) => {
  const root = document.querySelector(rootSelector);
  const box = root.getBoundingClientRect();
  const body = root.querySelector('.wbp-slot-body') || root;
  const bodyBox = body.getBoundingClientRect();
  const marks = [];
  const add = (kind, r, node) => { if (r.width > 0.5 && r.height > 0.5)
    marks.push({kind, top:r.top, bottom:r.bottom, left:r.left, right:r.right, node}); };
  let smallest = Infinity;
  const characters = new Set();
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    if (!node.textContent.trim()) continue;
    for (const character of node.textContent) characters.add(character);
    const range = document.createRange(); range.selectNodeContents(node);
    for (const r of range.getClientRects()) add('text', r, node.parentElement);
    let size = parseFloat(getComputedStyle(node.parentElement).fontSize) * 0.75;
    // SVG text is sized in viewBox units: scale it to its printed size.
    const svg = node.parentElement.closest('svg');
    if (svg && svg.viewBox && svg.viewBox.baseVal && svg.viewBox.baseVal.width)
      size *= svg.getBoundingClientRect().width / svg.viewBox.baseVal.width;
    smallest = Math.min(smallest, size);
  }
  const selectors = ['.wbp-picture', '.wbp-icon', '.wbp-letter-box', '.wbp-answer-cell',
    '.wbp-count-item', '.wbp-count-answer', '.wbp-match-dot', '.wbp-choice-marker',
    '.wbp-writing-line', '.wbp-hand-row', '.wbp-answer-area', '.wbp-answer-box', '.wbp-draw-box',
    '.wbp-sort-area', '.wbp-table', '.wbp-number-line', '.wbp-blank', '.wbp-word-bank',
    '.wbp-clock-face', '.wbp-ten-grid'];
  for (const node of root.querySelectorAll(selectors.join(','))) {
    const kind = selectors.find(s => node.matches(s)).slice(5);
    add(kind, node.getBoundingClientRect(), node);
  }
  // Classic blocks draw with SVG and plain bordered boxes: count their
  // drawings and every bordered or shaded box that has no child elements.
  for (const node of root.querySelectorAll('.wbp-classic *')) {
    if (node.closest('.wbp-classic-sprite')) continue;
    const style = getComputedStyle(node);
    const drawn = node.tagName === 'svg' || node.tagName === 'img';
    const boxed = !node.children.length && (parseFloat(style.borderTopWidth) > 0
      || parseFloat(style.borderBottomWidth) > 0 || (style.backgroundColor !== 'rgba(0, 0, 0, 0)'
      && style.backgroundColor !== 'transparent'));
    if (drawn || boxed) add('classic', node.getBoundingClientRect(), node);
  }
  let top = Infinity, bottom = -Infinity;
  for (const m of marks) if (body.contains(m.node)) {
    top = Math.min(top, m.top); bottom = Math.max(bottom, m.bottom); }
  const fill = bottom > top ? (bottom - top) / bodyBox.height : 0;
  // Only marks that are printed "atoms" may not overlap one another.
  const atoms = marks.filter(m => ['text','picture','icon','letter-box','answer-cell',
    'count-item','count-answer','match-dot','choice-marker'].includes(m.kind));
  const overlaps = [];
  for (let i = 0; i < atoms.length && overlaps.length < 5; i++) {
    for (let j = i + 1; j < atoms.length; j++) {
      const a = atoms[i], b = atoms[j];
      if (a.node.contains(b.node) || b.node.contains(a.node)) continue;
      const x = Math.min(a.right, b.right) - Math.max(a.left, b.left);
      const y = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
      if (x > %(overlap)s && y > %(overlap)s) {
        overlaps.push(`${a.kind} "${(a.node.textContent||'').trim().slice(0,24)}" and ${b.kind} "${(b.node.textContent||'').trim().slice(0,24)}"`);
        break;
      }
    }
  }
  const squeezed = [];
  for (const node of root.querySelectorAll('.wbp-picture, .wbp-icon, .wbp-count-item')) {
    const r = node.getBoundingClientRect();
    // The size the token asks for, read from the design variable in force.
    const size = (node.className.match(/wbp-(picture|icon)-size-(\\w+)/) || []);
    const variable = node.classList.contains('wbp-count-item') ? '--fv2-icon-md'
      : size.length ? `--fv2-${size[1]}-${size[2]}` : null;
    const value = variable ? getComputedStyle(node).getPropertyValue(variable).trim() : '';
    const expected = value.endsWith('pt') ? parseFloat(value) * 4 / 3 : null;
    if (expected && Math.min(r.width, r.height) < expected * %(squeeze)s)
      squeezed.push(Math.round(Math.min(r.width, r.height) * 0.75));
  }
  const cells = [...root.querySelectorAll('.wbp-letter-box, .wbp-answer-cell, .wbp-count-answer')]
    .map(n => n.getBoundingClientRect()).map(r => [r.width, r.height]);
  const uneven = cells.length > 1 && cells.some(([w, h]) =>
    Math.abs(w - cells[0][0]) > %(cell)s || Math.abs(h - cells[0][1]) > %(cell)s);
  // A row's items should sit side by side: a child that starts below the
  // bottom of the line before it has wrapped onto a new line.
  const wrapped = [];
  for (const row of root.querySelectorAll('.wbp-row')) {
    let lines = 0, bottom = -Infinity;
    for (const child of row.children) {
      const style = getComputedStyle(child);
      if (style.position === 'absolute' || style.display === 'none') continue;
      const r = child.getBoundingClientRect();
      if (r.width < 0.5 && r.height < 0.5) continue;
      if (r.top >= bottom - 1) { lines += 1; bottom = r.bottom; }
      else bottom = Math.max(bottom, r.bottom);
    }
    if (lines > 1) wrapped.push((row.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 30));
  }
  return {clientWidth: root.clientWidth, clientHeight: root.clientHeight,
          scrollWidth: root.scrollWidth, scrollHeight: root.scrollHeight,
          fill, smallest_pt: smallest === Infinity ? null : smallest,
          overlaps, squeezed, uneven, wrapped, characters: [...characters].join('')};
}""" % {"overlap": OVERLAP_PX, "squeeze": SQUEEZE_LIMIT, "cell": CELL_TOLERANCE_PX}


@dataclass
class Assessment:
    failures: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    fill: float | None = None

    @property
    def ok(self) -> bool:
        return not self.failures


def overflowed(measured: dict) -> bool:
    return (measured["scrollWidth"] > measured["clientWidth"] + 2
            or measured["scrollHeight"] > measured["clientHeight"] + 2)


def unprintable(characters: str, font_characters: frozenset[int] | set[int]) -> str:
    """The characters, in order, that the book font has no glyph for."""
    return "".join(dict.fromkeys(
        character for character in characters
        if not character.isspace() and ord(character) not in font_characters))


def assess(maximum: dict, normal: dict | None, *, caption_pt: float,
           check_fill: bool = True, check_rows: bool = True,
           font_characters: frozenset[int] | set[int] | None = None) -> Assessment:
    """Judge one age/trim from the maximum (and normal) fixture measurements.

    ``font_characters`` is the set of code points the book font can print;
    when given, any other character in the block is a failure.  The row and
    font checks are skipped when retesting a block that is already in use,
    so a stricter check never takes reader ages away from existing formats.
    """
    result = Assessment()
    if overflowed(maximum):
        result.failures.append("the longest allowed content does not fit")
    for label, measured in (("longest", maximum), ("typical", normal)):
        if measured is None:
            continue
        if measured["smallest_pt"] is not None and measured["smallest_pt"] < caption_pt - 0.05:
            result.failures.append(
                f"{label} content prints text at {measured['smallest_pt']:.1f}pt, below "
                f"{caption_pt:g}pt")
        if measured["overlaps"]:
            result.failures.append(f"{label} content overlaps: {measured['overlaps'][0]}")
        if measured["squeezed"]:
            result.failures.append(f"{label} content squeezes a picture or icon to "
                                   f"{min(measured['squeezed'])}pt")
        if measured["uneven"]:
            result.failures.append(f"{label} content has answer boxes of different sizes")
        if check_rows and measured.get("wrapped"):
            result.failures.append(
                f"{label} content breaks a row onto a second line "
                f"(\"{measured['wrapped'][0]}\"): its items are too wide to sit side by side. "
                "Use smaller sizes or fewer items in the row; for a picture beside text, use "
                "a grid with 2 columns instead of a row")
        missing = (unprintable(measured.get("characters", ""), font_characters)
                   if font_characters is not None else "")
        if missing and not any("book font" in failure for failure in result.failures):
            result.failures.append(
                f"{label} content uses characters the book font cannot print: "
                f"{' '.join(missing)} (use plain words, or an icon instead)")
    if normal is not None:
        result.fill = round(normal["fill"], 3)
        if check_fill and normal["fill"] < MIN_FILL:
            result.failures.append(
                f"typical content fills only {math.floor(normal['fill'] * 100)}% of the "
                f"block's height "
                f"(at least {MIN_FILL:.0%} needed); add answer space or use a smaller size")
    return result
