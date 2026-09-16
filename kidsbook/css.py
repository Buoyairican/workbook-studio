"""The stylesheet.

The renderer owns every declaration in the book. No model can emit a `px`,
a colour, or a font-size, because no model emits CSS at all.

Unit policy: `in` anchors physical geometry (page box, margins, icon boxes,
answer-line spacing) and one root font size per age band. Everything
typographic below the root is `em`. No `px`, no `rem`, no inline font-size.

The sheet is a `string.Template`, not an f-string: CSS is mostly braces, and
doubling every one of them is how a stylesheet acquires a silent typo.
"""
from __future__ import annotations

import base64
from functools import lru_cache
from string import Template

from . import config as C
from .profiles import AgeProfile

_SHEET = Template(r"""
@page { size: ${trim_w}in ${trim_h}in; margin: 0; }

.page {
  width: ${trim_w}in;
  height: ${trim_h}in;
  overflow: hidden;
  page-break-after: always;
  break-after: page;
  box-sizing: border-box;
  background: ${paper};
  position: relative;
}
.page:last-of-type { page-break-after: auto; break-after: auto; }
.page--recto { padding: ${m_top}in ${m_out}in ${m_bot}in ${m_in}in; }
.page--verso { padding: ${m_top}in ${m_verso_r}in ${m_bot}in ${m_verso_l}in; }

.page-inner {
  width: ${content_w}in;
  height: ${content_h}in;
  display: flex;
  flex-direction: column;
  gap: calc(var(--block-gap) * var(--dens) * var(--fill));
  overflow: visible;
}

:root {
  --root-size: ${root_size}in;
  --lh: ${line_height};
  --icon: ${icon}in;
  --icon-small: ${icon_small}in;
  --icon-large: ${icon_large}in;
  --icon-stroke: ${icon_stroke};
  --block-gap: ${block_gap}in;
  --frame-radius: ${frame_radius}em;
  --frame-stroke: ${frame_stroke}em;
  --answer-gap-base: ${answer_gap}in;
  --answer-gap: calc(var(--answer-gap-base) * var(--fill));
  --measure: ${measure};
  --tray-rows: ${tray_rows};
  --ink: ${ink};
  --ink-soft: ${ink_soft};
  --rule: ${rule};
  --rule-soft: ${rule_soft};
  --guide: ${guide};
  --fill-label: ${fill_label};
  --fill-badge: ${fill_badge};
  --dens: 1;
  --lh-dens: 1;
  --fill: 1;
  --icon-boost: 1;
  --mult-damp: 1;
}

/* ------------------------------------------------------------ fill ladder
   The inverse of the density ladder. Overflow is not the only way a page can
   be wrong: a page that ends 40% short is just as broken, and on 8.5x11 it
   is the common case because the payload was sized for 6x9. Each rung buys
   the page back some height in space a child can actually use — taller
   writing rows, bigger counting objects — never as blank padding. */
.page[data-fill="1"] { --fill: 1.12; --icon-boost: 1.25; }
.page[data-fill="2"] { --fill: 1.26; --icon: var(--icon-large); --icon-boost: 1.5; }
.page[data-fill="3"] { --fill: 1.42; --icon: var(--icon-large); --icon-boost: 1.8; }
/* Rung 3 is the admission that the page has nothing growable left on it: the
   stack is centred so it reads as a composed lesson page rather than a
   worksheet that ran out. The build log names every page that gets here —
   the real fix for those is a third block, not more air. */
.page[data-fill="3"] .page-inner { justify-content: center; }

/* density ladder rungs 1 and 2 */
.page[data-spacing="tight"]      { --dens: .84; --lh-dens: .94; }
.page[data-spacing="very-tight"] { --dens: .70; --lh-dens: .88; }
/* density ladder rung 4. `--mult-damp` cancels the per-block object scale
   as well as the base size: a block that asked for 1.7x objects has to give
   that back too, or stepping the icon down changes almost nothing. */
.page[data-icon-step="1"] { --icon: var(--icon-small); --mult-damp: .78; }

/* Front matter only. The copyright page is fixed legal text that cannot be
   shortened, so it gets a uniform em step-down instead of the ladder. Icons
   are unaffected because they are sized in absolute inches. */
.page[data-shrink="1"] .page-inner { font-size: .92em; }
.page[data-shrink="2"] .page-inner { font-size: .84em; }
.page[data-shrink="3"] .page-inner { font-size: .76em; }
.page[data-shrink="4"] .page-inner { font-size: .68em; }
.page[data-shrink="5"] .page-inner { font-size: .60em; }

html { font-size: var(--root-size); }
body {
  margin: 0;
  font-family: ${font_stack};
  color: var(--ink);
  background: ${paper};
  line-height: calc(var(--lh) * var(--lh-dens));
  -webkit-print-color-adjust: exact;
  print-color-adjust: exact;
}
p, h1, h2, h3, ul, ol { margin: 0; }
ul, ol { padding-left: 1.2em; }

/* ---------------------------------------------------------- typography */
.t-body    { font-size: ${em_body}em; }
.t-label   { font-size: ${em_label}em; }
.t-heading { font-size: ${em_heading}em; }

/* -------------------------------------------------------------- blocks */
.block {
  flex: 0 0 auto;            /* never shrink: overflow must stay measurable */
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.block--grow { flex: 1 0 auto; }

.frame {
  border: var(--frame-stroke) solid var(--rule);
  border-radius: var(--frame-radius);
  padding: calc(.55em * var(--dens)) .7em;
  background: ${paper};
  display: flex;
  flex-direction: column;
  flex: 1 0 auto;
  min-height: 0;
}
.frame--dashed { border-style: dashed; border-color: var(--rule-soft); }

.block-head {
  display: flex;
  align-items: center;
  gap: .45em;
  margin-bottom: calc(.4em * var(--dens));
}
.block-head h2 {
  font-size: ${em_heading}em;
  font-weight: 700;
  letter-spacing: .01em;
  line-height: 1.15;
}
.label-pill {
  font-size: ${em_label}em;
  font-weight: 700;
  background: var(--fill-label);
  border-radius: 1em;
  padding: .05em .6em;
  white-space: nowrap;
}
.instruction {
  font-size: ${em_body}em;
  font-style: italic;
  color: var(--ink-soft);
  margin-bottom: calc(.45em * var(--dens));
}

/* -------------------------------------------------------- answer space */
.answer-lines { display: flex; flex-direction: column; justify-content: flex-end; }
.answer-lines > i {
  display: block;
  border-bottom: .07em solid var(--rule);
  height: var(--answer-gap);
  flex: 0 0 auto;
}
/* Inside a block that has been told to grow, writing rows share the extra
   height instead of leaving it under the last rule. */
.block--grow .answer-lines { flex: 1 1 auto; }
.block--grow .answer-lines > i {
  flex: 1 1 auto;
  height: auto;
  min-height: var(--answer-gap);
  max-height: calc(var(--answer-gap) * 1.9);
}
.answer-slot {
  display: inline-block;
  border-bottom: .08em solid var(--ink);
  min-width: 1.6em;
  margin: 0 .15em;
}

/* -------------------------------------------------------------- measure
   Prose is capped at a readable line length independent of page width. The
   content box at 8.5x11 is 7.3in; a full-width line there is ~95 characters.
   Everything that is read as sentences honours --measure; everything that is
   worked on (grids, trays, answer lines, writing rules) still uses the full
   width, which is the whole point of buying the bigger page. */
.explain-body, .passage, .instruction, .recap,
.intro p, .legal p, .tip p { max-width: var(--measure); }

/* ------------------------------------------------------------- explain */
.explain-body { font-size: ${em_body}em; }
.highlight {
  margin-top: calc(.5em * var(--dens));
  border-left: .25em solid var(--rule);
  padding-left: .55em;
  font-weight: 700;
}

/* ------------------------------------------------------------- example */
.steps { display: flex; flex-direction: column; gap: calc(.25em * var(--dens)); }
.step { display: flex; gap: .5em; align-items: baseline; }
.step-n {
  font-weight: 700;
  border: .08em solid var(--rule);
  border-radius: 50%;
  width: 1.35em; height: 1.35em;
  display: flex; align-items: center; justify-content: center;
  flex: 0 0 auto; line-height: 1;
}
.result {
  margin-top: calc(.4em * var(--dens));
  font-weight: 700;
  border-top: .08em solid var(--rule-soft);
  padding-top: .35em;
}

/* ------------------------------------------------------- count-objects */
.count-groups {
  display: flex; flex-direction: column;
  gap: calc(.45em * var(--dens)); flex: 1 1 auto;
  justify-content: space-evenly;
}
/* Rows share the frame height, so a two-group block on a tall page becomes
   two tall rows rather than two short rows adrift in a big dashed box. */
.count-row { display: flex; align-items: center; gap: .5em; flex: 1 1 0;
             min-height: 0; overflow: hidden; }
.icon-tray {
  display: flex; flex-wrap: wrap; align-content: center;
  justify-content: flex-start;
  gap: calc(${icon_tray_gap}in * var(--dens) * var(--fill));
  flex: 1 1 auto;
  max-height: calc(var(--icon) * var(--icon-boost, 1) * var(--tray-rows));
  overflow: hidden;
}
/* Per-block object scale. blocks.py computes it from `count` — few objects
   are drawn larger so the tray is filled by ink, not by air. Still a
   renderer decision: the JSON supplies the integer, never the size. */
.icon-tray .icon {
  width: calc(var(--icon) * var(--icon-mult, 1) * var(--icon-boost, 1)
              * var(--mult-damp, 1));
  height: calc(var(--icon) * var(--icon-mult, 1) * var(--icon-boost, 1)
               * var(--mult-damp, 1));
}
.count-answer { display: flex; align-items: flex-end; flex: 0 0 auto; }
.count-answer .answer-slot { min-width: 2.1em; }

/* -------------------------------------------------------- problem-grid */
.problem-grid {
  display: grid; gap: calc(${grid_gap}in * var(--dens));
  flex: 1 1 auto; grid-auto-rows: 1fr;   /* rows share the block height */
}
.problem-cell {
  border: .08em solid var(--rule-soft);
  border-radius: var(--frame-radius);
  padding: .3em .45em;
  display: flex; flex-direction: column; justify-content: space-between;
}
.problem-text { font-size: ${em_body}em; font-weight: 700; }

/* ------------------------------------------------------- match-columns */
.match { display: flex; gap: .5em; flex: 1 1 auto; }
.match-col {
  flex: 1 1 0; display: flex; flex-direction: column;
  justify-content: space-between; gap: calc(.2em * var(--dens));
}
.match-item {
  border: .08em solid var(--rule-soft);
  border-radius: var(--frame-radius);
  padding: .22em .5em;
  display: flex; align-items: center; gap: .4em;
  flex: 1 1 0; max-height: calc(var(--icon) * 2.2);
}
.match-col--right .match-item { justify-content: flex-end; }
.match-dot {
  width: .5em; height: .5em; border-radius: 50%;
  border: .08em solid var(--ink); flex: 0 0 auto;
}
.match-gap { flex: 0 0 12%; }

/* ------------------------------------------------------- sequence-fill */
.sequences {
  display: flex; flex-direction: column;
  gap: calc(.4em * var(--dens)); flex: 1 1 auto; justify-content: space-evenly;
}
.sequence { display: flex; flex-wrap: wrap; align-items: center; gap: .3em; }
.seq-cell {
  min-width: 1.7em; text-align: center;
  border: .08em solid var(--rule-soft);
  border-radius: calc(var(--frame-radius) * .6);
  padding: .12em .3em; font-weight: 700;
}
.seq-cell--blank { border-style: dashed; border-color: var(--rule); background: ${paper}; }

/* --------------------------------------------------------------- trace */
.trace-lines {
  display: flex; flex-direction: column;
  gap: calc(${trace_gap}in * var(--dens)); flex: 1 1 auto;
  justify-content: space-between;
}
.trace-line {
  position: relative;
  overflow: hidden;
  flex: 1 1 0;
  min-height: calc(var(--icon) * 1.35);
  max-height: calc(var(--icon) * 2.0);
  border-bottom: .08em solid var(--rule);
  border-top: .08em solid var(--guide);
}
.trace-line::after {
  content: ""; position: absolute; left: 0; right: 0; top: 50%;
  border-top: .07em dashed var(--guide);
}
.trace-ghost {
  position: absolute; left: .1em; top: 0; bottom: 0;
  white-space: nowrap;
  display: flex; align-items: center; gap: .5em;
  color: var(--guide); font-weight: 700; font-size: ${em_heading}em;
  letter-spacing: .25em;
}

/* ---------------------------------------------------------- sort-boxes */
.sort-items {
  display: flex; flex-wrap: wrap; gap: .3em;
  margin-bottom: calc(.4em * var(--dens));
}
.sort-chip {
  border: .08em solid var(--rule); border-radius: 1em;
  padding: .1em .55em; font-size: ${em_body}em;
}
.sort-boxes { display: flex; gap: .35em; flex: 1 1 auto; }
.sort-box {
  flex: 1 1 0; border: .1em dashed var(--rule-soft);
  border-radius: var(--frame-radius); padding: .3em;
  display: flex; flex-direction: column;
}
.sort-box-label {
  font-size: ${em_label}em; font-weight: 700; text-align: center;
  border-bottom: .08em solid var(--rule-soft);
  padding-bottom: .2em; margin-bottom: .2em;
}

/* -------------------------------------------------------- read-passage */
.passage {
  font-size: ${em_body}em;
  border-left: .2em solid var(--rule-soft);
  padding-left: .6em;
  margin-bottom: calc(.5em * var(--dens));
}
.questions {
  display: flex; flex-direction: column;
  gap: calc(.3em * var(--dens)); flex: 1 1 auto;
}
.question { display: flex; flex-direction: column; gap: .15em; flex: 1 1 auto; }
.question-text { font-size: ${em_body}em; }

/* ---------------------------------------------------------- draw-frame */
.draw-box {
  flex: 1 1 auto; min-height: ${draw_box_min_h}in;
  border: .12em dashed var(--rule); border-radius: var(--frame-radius);
  position: relative; display: flex; align-items: flex-end; justify-content: center;
}
.draw-label {
  font-size: ${em_label}em; color: var(--ink-soft);
  padding: 0 .4em .25em;
}
.corner-doodle { position: absolute; opacity: .55; }
.corner-doodle--tl { top: .18em; left: .18em; }
.corner-doodle--br { bottom: .18em; right: .18em; }

/* --------------------------------------------------------- mini-review */
.badge {
  display: inline-flex; align-items: center; gap: .3em;
  background: var(--fill-badge); border-radius: 1em;
  padding: .1em .6em; font-weight: 700; font-size: ${em_label}em;
  align-self: flex-start;
}
.recap { font-size: ${em_body}em; margin: calc(.4em * var(--dens)) 0; }

/* --------------------------------------------------------- tip-callout */
.tip {
  display: flex; gap: .55em; align-items: flex-start;
  border: var(--frame-stroke) dashed var(--rule);
  border-radius: var(--frame-radius);
  padding: .5em .6em;
}

/* ----------------------------------------------------------- maze-path */
.maze-wrap {
  flex: 1 1 auto; display: flex; align-items: center; justify-content: center;
  min-height: 0; max-height: ${maze_max_in}in; overflow: hidden;
}
.maze-grid {
  width: auto; height: auto; max-width: 100%;
  max-height: min(100%, ${maze_max_in}in);
  aspect-ratio: 1 / 1;
}
.maze-border, .maze-grid line {
  stroke: var(--ink); stroke-width: 2; stroke-linecap: round; fill: none;
}
.maze-mark { fill: var(--ink); stroke: none; }
.maze-goal {
  font-size: ${em_label}em; color: var(--ink-soft);
  text-align: center; margin-top: calc(.3em * var(--dens));
}

/* --------------------------------------------------- spot-the-difference */
.spot-panels { display: flex; gap: .5em; flex: 1 1 auto; }
.spot-panel {
  flex: 1 1 0; border: .08em solid var(--rule-soft);
  border-radius: var(--frame-radius); padding: .3em;
  display: flex; align-items: center; justify-content: center;
}
.spot-grid {
  display: flex; flex-wrap: wrap; align-content: center;
  justify-content: center; gap: calc(.25em * var(--dens));
}
.spot-cell .icon { width: var(--icon-small); height: var(--icon-small); }
.spot-cell--diff .icon { stroke-width: calc(var(--icon-stroke) * 1.15); }

/* ------------------------------------------------------------- code-breaker */
.code-key-row {
  display: flex; flex-wrap: wrap; gap: calc(.3em * var(--dens));
  margin-bottom: calc(.4em * var(--dens));
  border-bottom: .06em dashed var(--rule-soft);
  padding-bottom: calc(.35em * var(--dens));
}
.code-key-item {
  display: flex; flex-direction: column; align-items: center;
  min-width: 1.8em; gap: .1em;
}
.code-symbol { font-size: ${em_heading}em; line-height: 1; }
.code-value {
  font-size: ${em_label}em; font-weight: 700; color: var(--ink-soft);
}
.code-puzzle-row {
  display: flex; flex-wrap: wrap; gap: calc(.35em * var(--dens));
  flex: 1 1 auto; align-content: center; justify-content: center;
}
.code-puzzle-cell {
  display: flex; flex-direction: column; align-items: center; gap: .2em;
  min-width: 1.6em;
}
.code-symbol--lg { font-size: ${em_heading}em; }
.code-answer-slot {
  width: 1.4em; border-bottom: .08em solid var(--ink); height: .9em;
}
.code-puzzle-gap { width: .6em; }
.code-reveal-label {
  font-size: ${em_label}em; color: var(--ink-soft); font-style: italic;
  margin-top: calc(.3em * var(--dens));
}

/* ------------------------------------------------------------- build-a-story */
.story-body {
  font-size: ${em_body}em; max-width: var(--measure);
  line-height: var(--lh);
}
.story-blank {
  display: inline-flex; flex-direction: column; align-items: center;
  vertical-align: bottom; margin: 0 .15em;
}
.story-blank-line {
  display: inline-block; min-width: 4.5em;
  border-bottom: .08em solid var(--ink);
}
.story-blank-hint {
  font-size: .7em; color: var(--ink-soft); font-style: italic;
}

/* -------------------------------------------------------------- spinner-choice */
.spinner-wrap {
  flex: 1 1 auto; display: flex; align-items: center; justify-content: center;
  min-height: 0;
}
.spinner-wheel {
  width: auto; height: auto; max-width: 100%;
  max-height: min(60%, ${spinner_max_in}in);
  aspect-ratio: 1 / 1;
}
.spinner-wedge { stroke: var(--ink); stroke-width: .8; }
.spinner-wedge--0 { fill: ${paper}; }
.spinner-wedge--1 { fill: var(--rule-soft); }
.spinner-icon { stroke: var(--ink); fill: none; stroke-width: 2.5; }
.spinner-hub { fill: var(--ink); }
.spinner-pointer { fill: var(--ink); }
.spinner-prompt {
  font-size: ${em_body}em; text-align: center;
  margin-top: calc(.35em * var(--dens));
}

/* ==================================================== coding: shared grid */
.grid-with-row {
  display: flex; flex-direction: column; gap: calc(.3em * var(--dens));
  flex: 1 1 auto; min-height: 0; align-items: center;
}
.grid-wrap {
  flex: 1 1 auto; display: flex; align-items: center; justify-content: center;
  min-height: 0; max-height: ${grid_max_in}in; width: 100%;
}
/* On a solo page there is no partner block to protect, so the square
   graphic may grow into the space the cap above reserves. Without this a
   1-block page renders at ~70% fill and the fill ladder cannot recover it:
   the grid simply refuses to get any bigger. */
.page[data-blocks="1"] .grid-wrap:not(.grid-wrap--small) { max-height: ${grid_solo_in}in; }
.page[data-blocks="1"] .maze-wrap { max-height: ${maze_solo_in}in; }
.page[data-blocks="1"] .spinner-wheel { max-height: ${spinner_solo_in}in; }
.grid-wrap--small { max-height: calc(${grid_max_in}in * 0.55); }
.grid-with-row--compact .grid-wrap--small {
  max-height: calc(${grid_max_in}in * 0.42);
}
.grid-with-row--compact { flex: 0 1 auto; }
/* path-choice stacks two arrow sequences under an already-compact grid, and
   the two rows cost as much height as the grid does (2.0in vs 2.3in at 4-6).
   At full tile size the block measured 5.66in, which left it a single legal
   partner under the 7.5in ceiling -- and that one pairing then overflowed on
   real content. The arrows here are read as a sequence, not studied one by
   one, so they shrink. */
.grid-with-row--compact .dual-row .arrow-step { padding: .1em .18em; }
[data-block="same-or-different-path"] .grid-wrap--small {
  max-height: calc(${grid_max_in}in * 0.30);
}
.grid-with-row--compact .dual-row .arrow-step .icon {
  width: calc(var(--icon-small) * 0.72);
  height: calc(var(--icon-small) * 0.72);
}
.grid-with-row--compact .dual-row { gap: calc(.18em * var(--dens)); }
.grid-svg { width: auto; height: auto; max-width: 100%;
  max-height: 100%; aspect-ratio: 1 / 1; }
.grid-border { stroke: var(--ink); stroke-width: 2.2; }
.grid-line { stroke: var(--rule-soft); stroke-width: 1; }
.grid-path { fill: var(--rule-soft); }
.grid-path--a { fill: var(--rule-soft); opacity: 0.5; }
.grid-path--b { fill: var(--ink); opacity: 0.08; }
.grid-icon { stroke: var(--ink); fill: none; stroke-width: 2.4; }

.arrow-row, .cmd-row {
  display: flex; flex-wrap: wrap; gap: calc(.28em * var(--dens));
  justify-content: center;
}
.arrow-step {
  border: .07em solid var(--rule-soft); border-radius: var(--frame-radius);
  padding: .18em .3em; display: inline-flex;
}
.arrow-step .icon { width: var(--icon-small); height: var(--icon-small); }
.arrow-step--bad { border-color: var(--ink); border-style: dashed; }
.cmd-step {
  border: .07em solid var(--rule-soft); border-radius: var(--frame-radius);
  padding: .2em .4em; display: flex; flex-direction: column;
  align-items: center; gap: .1em; min-width: 3.4em;
}
.cmd-step .icon { width: var(--icon-small); height: var(--icon-small); }
.cmd-label { font-size: .68em; color: var(--ink-soft); text-align: center; }
.cmd-step--bad { border-color: var(--ink); border-style: dashed; }

.dual-row {
  display: flex; flex-direction: column; gap: calc(.3em * var(--dens));
  font-size: ${em_label}em; width: 100%;
}
.rule-text {
  font-size: ${em_body}em; font-weight: 600;
  margin: calc(.2em * var(--dens)) 0;
}

/* --------------------------------------------------------- sequence-cards */
.seq-cards {
  display: flex; flex-wrap: wrap; gap: calc(.3em * var(--dens));
  justify-content: center; flex: 1 1 auto; align-content: center;
}
.seq-card {
  border: .08em solid var(--rule-soft); border-radius: var(--frame-radius);
  padding: .3em .4em; display: flex; flex-direction: column;
  align-items: center; gap: .15em; min-width: 2.6em;
}
.seq-card .icon { width: var(--icon-small); height: var(--icon-small); }
.seq-card-num {
  font-size: .7em; font-weight: 700; color: var(--ink-soft);
}
.seq-goal {
  font-size: ${em_body}em; display: flex; align-items: center; gap: .35em;
}
.seq-goal .icon { width: var(--icon-small); height: var(--icon-small); }

/* ----------------------------------------------------------- pattern-repeat */
.repeat-row {
  display: flex; flex-wrap: wrap; gap: calc(.35em * var(--dens));
  align-items: center; justify-content: center; flex: 1 1 auto;
}
.repeat-group {
  display: inline-flex; gap: .12em; border: .06em dashed var(--rule-soft);
  border-radius: var(--frame-radius); padding: .15em .25em;
}
.repeat-group .icon, .pattern-gap { width: var(--icon-small); height: var(--icon-small); }
.pattern-gap {
  display: inline-flex; align-items: center; justify-content: center;
  border: .08em dashed var(--ink); border-radius: var(--frame-radius);
  font-weight: 700; font-size: ${em_body}em;
}

/* --------------------------------------------------------------- sort-tray */
.sort-tray {
  display: flex; flex-wrap: wrap; gap: calc(.25em * var(--dens));
  justify-content: center; margin-bottom: calc(.3em * var(--dens));
}
.sort-tray .icon { width: var(--icon-small); height: var(--icon-small); }
.sort-bins { display: flex; gap: .4em; flex: 1 1 auto; }
.sort-bin {
  flex: 1 1 0; border: .08em dashed var(--rule-soft);
  border-radius: var(--frame-radius); min-height: 1.6em;
  display: flex; align-items: flex-start; justify-content: center;
  padding-top: .2em;
}
.sort-bin-label { font-size: ${em_label}em; color: var(--ink-soft); font-weight: 700; }

/* ------------------------------------------------------------- odd-one-out */
.odd-rows { display: flex; flex-direction: column; gap: calc(.3em * var(--dens));
  flex: 1 1 auto; justify-content: space-evenly; }
.odd-row {
  display: flex; gap: calc(.3em * var(--dens)); justify-content: center;
}
.odd-row .icon { width: var(--icon-small); height: var(--icon-small); }

/* ----------------------------------------------------------- build-the-order */
.order-cards { display: flex; flex-direction: column; gap: calc(.25em * var(--dens));
  flex: 1 1 auto; justify-content: space-evenly; }
.order-card {
  display: flex; align-items: center; gap: .4em;
  border: .07em solid var(--rule-soft); border-radius: var(--frame-radius);
  padding: .2em .4em;
}
.order-card .icon { width: var(--icon-small); height: var(--icon-small); }
.order-text { flex: 1 1 auto; font-size: ${em_label}em; }
.order-blank {
  width: 1.4em; height: 1.4em; border: .08em solid var(--ink);
  border-radius: .2em; flex: 0 0 auto;
}

/* ---------------------------------------------------------------- loop-count */
.loop-badge {
  display: flex; align-items: center; justify-content: center; gap: .3em;
  flex: 1 1 auto; min-height: 0;
}
.loop-badge .icon { width: var(--icon-large); height: var(--icon-large); }
.loop-times { font-size: ${em_heading}em; font-weight: 700; }

/* ------------------------------------------------------------- celebrate-done */
.celebrate {
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: .4em; flex: 1 1 auto; text-align: center;
}
.celebrate .icon { width: var(--icon-large); height: var(--icon-large); }
.celebrate-msg { font-size: ${em_heading}em; font-weight: 700; }

/* ------------------------------------------------------------- match-action */
.maction-columns { display: flex; gap: .5em; flex: 1 1 auto; }
.maction-col {
  flex: 1 1 0; display: flex; flex-direction: column;
  justify-content: space-between; gap: calc(.2em * var(--dens));
}
.maction-item {
  border: .08em solid var(--rule-soft); border-radius: var(--frame-radius);
  padding: .22em .5em; display: flex; align-items: center; gap: .4em;
  flex: 1 1 0; max-height: calc(var(--icon) * 2.2);
}
.maction-item--right { justify-content: flex-end; }
.maction-dot {
  width: .5em; height: .5em; border-radius: 50%;
  border: .08em solid var(--ink); flex: 0 0 auto;
}
.maction-label { font-size: ${em_label}em; }

/* ------------------------------------------------------------ loop-block etc */
.loop-frame {
  border: .09em dashed var(--rule); border-radius: var(--frame-radius);
  padding: .35em .4em; flex: 1 1 auto; min-height: 0;
  display: flex; flex-direction: column; gap: calc(.25em * var(--dens));
}
.loop-frame-label {
  font-size: ${em_label}em; font-weight: 700; color: var(--ink-soft);
}
.loop-frame--nested { border-style: dotted; margin-left: .5em; }
.loop-frame--bad { border-color: var(--ink); }

/* ---------------------------------------------------------------- flowchart */
.flow-row {
  display: flex; flex-wrap: wrap; gap: calc(.2em * var(--dens));
  align-items: center; justify-content: center; flex: 1 1 auto;
}
.flow-node {
  border: .08em solid var(--rule); border-radius: var(--frame-radius);
  padding: .25em .45em; font-size: ${em_label}em; text-align: center;
}
.flow-node--blank {
  border-style: dashed; font-weight: 700; min-width: 1.6em;
}
.flow-arrow { width: var(--icon-small); height: var(--icon-small); }
.flow-branch {
  display: flex; flex-direction: column; align-items: center; gap: .2em;
  margin-top: calc(.3em * var(--dens));
}
.flow-diamond {
  border: .08em solid var(--rule); border-radius: var(--frame-radius);
  padding: .25em .5em; font-size: ${em_label}em; transform: rotate(0deg);
}
.flow-branch-paths {
  display: flex; gap: .8em; font-size: ${em_label}em; color: var(--ink-soft);
}

/* -------------------------------------------------------------- variable-box */
.var-rows { display: flex; flex-direction: column; gap: calc(.25em * var(--dens));
  flex: 1 1 auto; justify-content: space-evenly; }
.var-row {
  display: flex; justify-content: space-between; align-items: center;
  border-bottom: .05em dotted var(--rule-soft); padding-bottom: .15em;
}
.var-step-text { font-size: ${em_label}em; }
.var-box { font-size: ${em_label}em; font-weight: 700; white-space: nowrap; }
.var-blank { display: inline-block; min-width: 1.4em;
  border-bottom: .08em solid var(--ink); }

/* --------------------------------------------------------------- write-code */
.wordbank {
  display: flex; flex-wrap: wrap; gap: calc(.25em * var(--dens));
  justify-content: center;
}
.wordbank-item {
  display: inline-flex; align-items: center; gap: .2em;
  border: .06em dashed var(--rule-soft); border-radius: var(--frame-radius);
  padding: .1em .3em; font-size: ${em_label}em;
}
.wordbank-item .icon { width: var(--icon-small); height: var(--icon-small); }
.write-blanks { display: flex; flex-direction: column; gap: calc(.2em * var(--dens));
  width: 100%; }
.write-blank { border-bottom: .07em solid var(--ink); height: 1em; }

/* ============================================ answer marks, shared
   Every block that asks something now draws somewhere to answer it. The
   coding blocks used to draw the question and stop. */
/* The step number sits in the corner of the tile rather than above it.
   Stacking it grew `follow-the-arrows` from 6.1in to 7.4in at the 4-6 band,
   against a 7.5in page -- which is not a visual bug, it is the block
   becoming unplaceable. */
.arrow-step, .cmd-step { position: relative; }
.arrow-n, .cmd-n {
  position: absolute; top: .05em; left: .18em;
  font-size: .52em; font-weight: 700; color: var(--ink-soft); line-height: 1;
}
.grid-facing { stroke: var(--ink); fill: none; stroke-width: 3; }
.seq-card-box, .tray-box, .tally-box, .cc-box {
  border: .08em solid var(--ink); border-radius: .18em;
  display: inline-block; flex: 0 0 auto;
}
.seq-card-box { width: 1.1em; height: 1.1em; }
.dual-line { display: flex; align-items: center; gap: .4em; }
.dual-tag { font-weight: 700; font-size: ${em_label}em; }

.tally-row {
  display: flex; gap: calc(.4em * var(--dens)); justify-content: center;
  flex-wrap: wrap; margin-top: calc(.35em * var(--dens));
}
.tally {
  display: flex; flex-direction: column; align-items: center; gap: .18em;
}
.tally .icon { width: var(--icon-small); height: var(--icon-small); }
.tally-box { width: 1.5em; height: 1.5em; }
.tally-label { font-size: .72em; font-weight: 700; color: var(--ink-soft); }
.tally--total .tally-box { border-width: .12em; }

.tray-item {
  display: flex; flex-direction: column; align-items: center; gap: .12em;
}
.tray-n { font-size: .6em; font-weight: 700; color: var(--ink-soft); }
.tray-box { width: 1.1em; height: 1.1em; }
.sort-tray--tick .tray-box { border-radius: 50%; }

.repeat-group--open { border-style: solid; }
.pattern-gap { min-width: var(--icon-small); }

.odd-item {
  border: .07em solid var(--rule-soft); border-radius: var(--frame-radius);
  padding: .18em .25em; display: inline-flex;
}
.odd-tag {
  font-weight: 700; font-size: ${em_label}em; margin-right: .3em;
  align-self: center;
}

.yesno {
  display: flex; gap: .6em; justify-content: center;
  margin-top: calc(.3em * var(--dens));
}
.yesno-box {
  border: .08em solid var(--ink); border-radius: var(--frame-radius);
  padding: .15em .8em; font-size: ${em_label}em; font-weight: 700;
}

/* ==================================================== reasoning + puzzles */
.puz-blank, .eq-blank, .fm-out-blank, .an-gap {
  display: inline-block; min-width: 1.6em; height: 1.2em;
  border-bottom: .1em solid var(--ink); vertical-align: bottom;
}

/* ---------------------------------------------------- matrix-reasoning */
.mx-grid {
  display: flex; flex-direction: column; gap: calc(.2em * var(--dens));
  align-items: center; flex: 1 1 auto; justify-content: center;
}
.mx-row { display: flex; gap: calc(.2em * var(--dens)); }
.mx-cell {
  width: calc(var(--icon) * 1.5); height: calc(var(--icon) * 1.5);
  border: .07em solid var(--rule-soft); border-radius: var(--frame-radius);
  display: flex; align-items: center; justify-content: center;
}
.mx-cell--blank {
  border-style: dashed; border-color: var(--ink);
  font-size: ${em_heading}em; font-weight: 700;
}
.opt-row {
  display: flex; gap: calc(.35em * var(--dens)); justify-content: center;
  margin-top: calc(.4em * var(--dens)); flex-wrap: wrap;
}
.opt-card {
  border: .08em solid var(--rule); border-radius: var(--frame-radius);
  padding: .2em .3em; display: flex; flex-direction: column;
  align-items: center; gap: .1em; min-width: 2.2em;
}
.opt-letter { font-size: .68em; font-weight: 700; color: var(--ink-soft); }

/* --------------------------------------------------------- analogy-pairs */
.an-rows { display: flex; flex-direction: column;
  gap: calc(.4em * var(--dens)); flex: 1 1 auto; justify-content: space-evenly; }
.an-row { display: flex; flex-direction: column; gap: .2em; }
.an-q { font-size: ${em_body}em; }
.an-opts { display: flex; gap: .4em; flex-wrap: wrap; }
.an-opt {
  border: .07em solid var(--rule-soft); border-radius: var(--frame-radius);
  padding: .1em .45em; font-size: ${em_label}em;
}

/* --------------------------------------------------------- true-or-false */
.tf-rows { display: flex; flex-direction: column;
  gap: calc(.25em * var(--dens)); flex: 1 1 auto; justify-content: space-evenly; }
.tf-row {
  display: flex; align-items: center; gap: .5em;
  border-bottom: .05em dotted var(--rule-soft); padding-bottom: .2em;
}
.tf-text { flex: 1 1 auto; font-size: ${em_body}em; }
.tf-marks { display: flex; gap: .3em; flex: 0 0 auto; }
.tf-mark {
  width: 1.5em; height: 1.5em; border: .08em solid var(--ink);
  border-radius: 50%; display: flex; align-items: center;
  justify-content: center; font-size: .8em; font-weight: 700;
}

/* -------------------------------------------------------------- venn-sort */
.venn-wrap { display: flex; justify-content: center; flex: 1 1 auto;
  min-height: 0; align-items: center; }
.venn-svg { width: 100%; max-height: ${venn_max_in}in; }
.venn-ring { fill: none; stroke: var(--ink); stroke-width: 2.2; }
.venn-label { font-size: 15px; font-weight: 700; fill: var(--ink);
  font-family: ${font_stack}; }
.venn-tray {
  display: flex; flex-wrap: wrap; gap: .35em; justify-content: center;
  margin-top: calc(.3em * var(--dens));
}
.venn-item {
  border: .07em dashed var(--rule-soft); border-radius: var(--frame-radius);
  padding: .1em .4em; font-size: ${em_label}em;
}

/* -------------------------------------------------------------- logic-grid */
.lg-clues { margin: 0 0 calc(.35em * var(--dens)) 1.1em;
  font-size: ${em_body}em; }
.lg-clues li { margin-bottom: .12em; }
.lg-grid { display: flex; flex-direction: column; flex: 1 1 auto;
  justify-content: center; }
.lg-row { display: flex; }
.lg-head, .lg-cell {
  flex: 1 1 0; border: .05em solid var(--rule-soft);
  min-height: 1.7em; display: flex; align-items: center;
  justify-content: center; font-size: .8em; text-align: center;
}
.lg-head { font-weight: 700; }
.lg-head--corner { background: var(--fill-label); }
.lg-head--row { justify-content: flex-start; padding-left: .3em; }

/* ------------------------------------------------------------- logic-story */
.ls-questions { margin: calc(.35em * var(--dens)) 0 0 1.1em;
  flex: 1 1 auto; display: flex; flex-direction: column;
  justify-content: space-evenly; }
.ls-q { font-size: ${em_body}em; margin-bottom: .2em; }

/* ---------------------------------------------------------- number-pyramid */
.pyr { display: flex; flex-direction: column; align-items: center;
  gap: calc(.18em * var(--dens)); flex: 1 1 auto; justify-content: center; }
.pyr-row { display: flex; gap: calc(.18em * var(--dens)); }
.pyr-cell {
  width: 2.1em; height: 1.7em; border: .08em solid var(--rule);
  border-radius: var(--frame-radius); display: flex;
  align-items: center; justify-content: center;
  font-size: ${em_label}em; font-weight: 700;
}
.pyr-cell--blank { border-style: dashed; }

/* ------------------------------------------------------ magic-square etc */
.ngrid { display: flex; flex-direction: column; align-items: center;
  flex: 1 1 auto; justify-content: center; }
.ngrid-row { display: flex; }
.ngrid-cell {
  width: 2.2em; height: 2.2em; border: .06em solid var(--rule);
  display: flex; align-items: center; justify-content: center;
  font-size: ${em_label}em; font-weight: 700;
}
.ngrid-cell--blank { border-style: dashed; border-color: var(--ink); }

/* ------------------------------------------------------------- mini-sudoku */
.sud-grid { display: flex; flex-direction: column; align-items: center;
  flex: 1 1 auto; justify-content: center; }
.sud-row { display: flex; }
.sud-cell {
  width: 2.3em; height: 2.3em; border: .05em solid var(--rule-soft);
  display: flex; align-items: center; justify-content: center;
  font-size: ${em_heading}em; font-weight: 700;
}
.sud-cell .icon { width: var(--icon-small); height: var(--icon-small); }
.sud-cell--right { border-right-width: .14em; border-right-color: var(--ink); }
.sud-cell--bottom { border-bottom-width: .14em; border-bottom-color: var(--ink); }
.sud-legend { display: flex; gap: .4em; justify-content: center;
  margin-top: calc(.3em * var(--dens)); }
.sud-legend .icon { width: var(--icon-small); height: var(--icon-small); }

/* --------------------------------------------------------- symbol-equation */
.eq-lines { display: flex; flex-direction: column;
  gap: calc(.35em * var(--dens)); align-items: center; }
.eq-line { display: flex; align-items: center; gap: .3em; }
.eq-line .icon { width: var(--icon); height: var(--icon); }
.eq-plus, .eq-eq { font-size: ${em_heading}em; font-weight: 700; }
.eq-num { font-size: ${em_heading}em; font-weight: 700; }

/* ----------------------------------------------------------- balance-scale */
.scale { display: flex; flex-direction: column; align-items: center;
  margin: calc(.3em * var(--dens)) 0; }
.scale-arm {
  display: flex; align-items: center; gap: .5em;
  border-bottom: .12em solid var(--ink); padding-bottom: .3em;
}
.pan {
  display: flex; gap: .15em; padding: .2em .4em;
  border: .08em solid var(--rule-soft); border-radius: var(--frame-radius);
}
.pan .icon { width: var(--icon-small); height: var(--icon-small); }
.scale-eq { font-size: ${em_heading}em; font-weight: 700; }
.scale-post { width: .8em; height: .7em; background: var(--ink);
  clip-path: polygon(50% 0, 100% 100%, 0 100%); }
.scale-qs { display: flex; flex-direction: column; gap: calc(.3em * var(--dens));
  flex: 1 1 auto; justify-content: space-evenly; }
.scale-q { display: flex; align-items: center; gap: .25em; }
.scale-q .icon { width: var(--icon-small); height: var(--icon-small); }

/* -------------------------------------------------------- function-machine */
.fm-machine {
  display: flex; align-items: center; justify-content: center; gap: .4em;
  border: .1em dashed var(--rule); border-radius: var(--frame-radius);
  padding: .25em .5em; margin-bottom: calc(.35em * var(--dens));
}
.fm-label { font-size: .72em; font-weight: 700; color: var(--ink-soft);
  text-transform: uppercase; letter-spacing: .06em; }
.fm-rule { font-size: ${em_label}em; font-weight: 700; }
.fm-rule-hidden { font-size: ${em_heading}em; font-weight: 700; }
.fm-rows { display: flex; flex-direction: column; gap: calc(.28em * var(--dens));
  flex: 1 1 auto; justify-content: space-evenly; align-items: center; }
.fm-row { display: flex; align-items: center; gap: .5em;
  font-size: ${em_label}em; font-weight: 700; }
.fm-in, .fm-out { min-width: 1.6em; text-align: center; }
.fm-arrow { font-size: ${em_heading}em; }

/* ------------------------------------------------------ count-and-compare */
.cc-rows { display: flex; flex-direction: column; gap: calc(.35em * var(--dens));
  flex: 1 1 auto; justify-content: space-evenly; }
.cc-row { display: flex; align-items: center; gap: .5em; }
.cc-tray { display: flex; flex-wrap: wrap; gap: .18em; flex: 1 1 auto; }
.cc-box { width: 1.6em; height: 1.6em; }

/* --------------------------------------------------------------- word-search */
.ws-grid { display: flex; flex-direction: column; align-items: center;
  flex: 1 1 auto; justify-content: center; }
.wsr { display: flex; }
.wsc {
  width: 1.55em; height: 1.55em; display: flex; align-items: center;
  justify-content: center; font-size: ${em_label}em; font-weight: 700;
  border: .04em solid var(--rule-soft);
}
.ws-words { display: flex; flex-wrap: wrap; gap: .4em; justify-content: center;
  margin-top: calc(.35em * var(--dens)); }
.ws-word { font-size: ${em_label}em; letter-spacing: .05em; }

/* --------------------------------------------------------------- mirror-draw */
.mirror-fill { fill: var(--ink); opacity: .82; }
.mirror-line { stroke: var(--ink); stroke-width: 2.4; stroke-dasharray: 4 3; }

/* --------------------------------------------------------------- icons */
.icon {
  width: var(--icon); height: var(--icon);
  flex: 0 0 auto;
  fill: none; stroke: var(--ink);
  stroke-width: var(--icon-stroke);
  stroke-linecap: round; stroke-linejoin: round;
  overflow: visible;
}
.icon--sm { width: calc(var(--icon) * .62); height: calc(var(--icon) * .62); }
.icon--xs { width: calc(var(--icon) * .45); height: calc(var(--icon) * .45); }
#sprite { display: none; }

/* --------------------------------------------------------- front matter */
.cover {
  display: flex; flex-direction: column; align-items: center;
  justify-content: center; text-align: center; height: 100%; gap: .8em;
}
.cover-title { font-size: 2.4em; font-weight: 700; line-height: 1.1; }
.cover-by { font-size: ${em_label}em; letter-spacing: .08em; text-transform: uppercase; }
.cover-rule { width: 45%; border-top: .1em solid var(--rule); margin: .6em auto; }
.cover-icons { display: flex; gap: .5em; justify-content: center; flex-wrap: wrap; }
.cover-icons .icon { width: calc(var(--icon) * 1.25); height: calc(var(--icon) * 1.25); }
.cover-band {
  border: .12em solid var(--rule); border-radius: var(--frame-radius);
  padding: .8em 1em;
}

.legal {
  font-size: .78em; line-height: 1.45; height: 100%;
  display: flex; flex-direction: column; gap: .7em;
}
.legal .attrib {
  margin-top: auto; padding-top: .8em;
  border-top: .07em solid var(--rule-soft);
}

.toc-title { font-size: 1.8em; font-weight: 700; text-align: center; margin-bottom: .5em; }
.toc-list { display: flex; flex-direction: column; gap: .28em; }
.toc-row { display: flex; align-items: center; gap: .45em; font-size: ${em_body}em; }
.toc-row .dots { flex: 1 1 auto; }

.intro { display: flex; flex-direction: column; height: 100%; }
.intro-title { font-size: 1.8em; font-weight: 700; margin-bottom: .5em; }
.intro p { font-size: ${em_body}em; margin-bottom: .55em; }
.intro .review-note {
  margin-top: auto; border-top: .07em solid var(--rule-soft); padding-top: .5em;
}
""")


@lru_cache(maxsize=1)
def font_face_css() -> str:
    """Embed the interior font as base64 so the HTML is self-contained and
    Chromium has no way to silently substitute an unembeddable face."""
    faces = []
    for weight, name in ((400, "ComicNeue-Regular.ttf"), (700, "ComicNeue-Bold.ttf")):
        path = C.FONT_DIR / name
        if not path.exists():
            continue
        b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        faces.append(
            "@font-face{font-family:'Comic Neue';font-style:normal;"
            f"font-weight:{weight};font-display:block;"
            f"src:url(data:font/ttf;base64,{b64}) format('truetype');}}"
        )
    return "".join(faces)


def stylesheet(profile: AgeProfile, trim: C.TrimSpec | None = None) -> str:
    t = trim or C.get_trim(C.DEFAULT_TRIM)
    p = profile.scaled_for(t)
    return font_face_css() + _SHEET.substitute(
        trim_w=t.trim_w, trim_h=t.trim_h,
        m_top=t.margin_top, m_bot=t.margin_bottom,
        m_in=t.margin_inside, m_out=t.margin_outside,
        m_verso_l=t.margin_outside if t.mirror else t.margin_inside,
        m_verso_r=t.margin_inside if t.mirror else t.margin_outside,
        content_w=t.content_w, content_h=t.content_h,
        root_size=p.root_in, line_height=p.line_height,
        icon=p.icon_in, icon_small=p.icon_in_small,
        icon_stroke=C.ICON_STROKE,
        block_gap=p.block_gap_in,
        frame_radius=p.frame_radius_em, frame_stroke=p.frame_stroke_em,
        answer_gap=p.answer_line_gap_in,
        measure=(f"{t.measure_in}in" if t.measure_in else "none"),
        tray_rows=t.tray_rows,
        icon_large=p.icon_in_large,
        draw_box_min_h=round(1.4 * t.height_ratio, 2),
        maze_max_in=round(4.6 * t.height_ratio, 2),
        spinner_max_in=round(4.4 * t.height_ratio, 2),
        grid_max_in=round(4.2 * t.height_ratio, 2),
        venn_max_in=round(2.3 * t.height_ratio, 2),
        # Solo caps are NOT scaled by height_ratio. They are "how tall may the
        # graphic be when it has the page to itself", and the rest of the block
        # grows with the trim too: at 8.5x11 the heading, instruction, command
        # row and answer lines cost ~2.2in on top of the graphic, so a cap of
        # 6.9in produced a 8.99in block against a 9.11in ceiling. Budget for
        # the furniture, not just the picture.
        grid_solo_in=6.4 if t.label == "6x9" else 6.2,
        maze_solo_in=6.6 if t.label == "6x9" else 6.6,
        spinner_solo_in=6.0 if t.label == "6x9" else 6.5,
        icon_tray_gap=round(0.09 * t.height_ratio, 3),
        grid_gap=round(0.16 * t.height_ratio, 3),
        trace_gap=round(0.14 * t.height_ratio, 3),
        ink=C.INK, ink_soft=C.INK_SOFT, rule=C.RULE, rule_soft=C.RULE_SOFT,
        guide=C.GUIDE, fill_label=C.FILL_LABEL, fill_badge=C.FILL_BADGE,
        paper=C.PAPER, font_stack=C.FONT_STACK,
        em_body=C.EM_BODY, em_label=C.EM_LABEL, em_heading=C.EM_HEADING,
    )
