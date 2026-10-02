// Fill codes from the Claude Project planner.
//
// The planner ends each plan with small JSON codes such as
//   {"studio":"block", "id":"cat-count", "name":"Cat Count", ...}
//   {"studio":"format", "id":"grade-2-math", ...}
//   {"studio":"book", "format":"grade-2-math", "title":"...", ...}
// The user pastes one code, or the whole answer, into a "Fill from Claude"
// box and Studio fills the form they are in.  The last pasted plan is kept on
// this PC, so a plan pasted once offers its blocks, formats and books in every
// section.  Nothing is saved or tested here: the user still checks the filled
// form and presses Studio's own buttons.

const CLAUDE_FILL_STORAGE = 'studio-claude-plan';
const CLAUDE_FILL_KINDS = {
  block:{names:['block','new-block'], what:'block', where:'Library → Blocks'},
  format:{names:['format','book-format'], what:'Book Format', where:'Library → Book Formats'},
  book:{names:['book','workbook','new-book','new-workbook'], what:'new workbook', where:'+ New workbook'},
};
const claudeFill = {text:null, messages:{}};

function claudeFillText() {
  if (claudeFill.text === null) {
    try { claudeFill.text = localStorage.getItem(CLAUDE_FILL_STORAGE) || ''; } catch { claudeFill.text = ''; }
  }
  return claudeFill.text;
}
function rememberClaudeFill(text) {
  claudeFill.text = text;
  try { if (text) localStorage.setItem(CLAUDE_FILL_STORAGE, text); else localStorage.removeItem(CLAUDE_FILL_STORAGE); }
  catch { /* keeping the plan is only a convenience */ }
}

// End index of the JSON object that starts at `start`, or -1.
function jsonObjectEnd(text, start) {
  let depth = 0, inString = false, escaped = false;
  for (let index = start; index < text.length; index += 1) {
    const char = text[index];
    if (inString) {
      if (escaped) escaped = false;
      else if (char === '\\') escaped = true;
      else if (char === '"') inString = false;
    } else if (char === '"') inString = true;
    else if (char === '{') depth += 1;
    else if (char === '}') { depth -= 1; if (depth === 0) return index; }
  }
  return -1;
}
function claudeFillKind(value) {
  const name = String(value || '').trim().toLowerCase().replace(/[\s_]+/g, '-');
  return Object.keys(CLAUDE_FILL_KINDS).find((kind) => CLAUDE_FILL_KINDS[kind].names.includes(name)) || '';
}
// Every fill code in a pasted text, in order.  Chat apps sometimes turn
// straight quotes into curly ones; those are put back first.
function parseClaudeFill(text) {
  const clean = String(text || '').replace(/[“”]/g, '"').replace(/ /g, ' ');
  const items = [];
  for (let start = clean.indexOf('{'); start !== -1; start = clean.indexOf('{', start + 1)) {
    const end = jsonObjectEnd(clean, start);
    if (end < 0) break;
    let value;
    try { value = JSON.parse(clean.slice(start, end + 1)); } catch { continue; }
    const kind = value && typeof value === 'object' && !Array.isArray(value) ? claudeFillKind(value.studio) : '';
    if (!kind) continue;
    items.push({...value, studio:kind});
    start = end;
  }
  return items;
}
function claudeFillName(item) {
  return String(item.name || item.label || item.title || item.id || 'Unnamed');
}

// --- small value helpers -----------------------------------------------------------
function fillSlug(value) {
  const slug = String(value || '').toLowerCase().normalize('NFKD').replace(/[̀-ͯ]/g, '')
    .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 64).replace(/-+$/, '');
  return /^[a-z]/.test(slug) ? slug : slug ? `x-${slug}`.slice(0, 64) : '';
}
function fillText(value) {
  return Array.isArray(value) ? value.map(String).join('\n') : value === undefined || value === null ? '' : String(value).trim();
}
function fillBlockSize(value) {
  const text = String(value || '').toLowerCase().trim();
  if (/full|whole|^15$/.test(text)) return 'full';
  if (/fifth|1\/5|small|^3$/.test(text)) return 'one_fifth';
  if (/third|1\/3|medium|^5$/.test(text)) return 'one_third';
  return '';
}
function fillAgeBand(value) {
  const text = String(value || '').toLowerCase();
  const exact = text.match(/\b(4-6|7-9|10-11|12-14)\b/);
  if (exact) return exact[1];
  if (/pre-?k|preschool|kinder|\bk\b/.test(text)) return '4-6';
  const grade = text.match(/grade\s*(\d+)|(\d+)(?:st|nd|rd|th)\s*grade/);
  if (grade) {
    const number = Number(grade[1] || grade[2]);
    return number <= 0 ? '4-6' : number <= 3 ? '7-9' : number <= 5 ? '10-11' : '12-14';
  }
  const age = text.match(/(\d+)/);
  if (!age) return '';
  const years = Number(age[1]);
  return years <= 6 ? '4-6' : years <= 9 ? '7-9' : years <= 11 ? '10-11' : '12-14';
}
function fillTrim(value) {
  const text = String(value || '').toLowerCase().replace(/\s+/g, '');
  if (/8\.5|11/.test(text)) return '8.5x11';
  if (/6[x×*]9/.test(text)) return '6x9';
  return '';
}
function fillTrims(value) {
  const values = Array.isArray(value) ? value : String(value || '').split(/,|\/|\band\b|&/);
  return [...new Set(values.map(fillTrim).filter(Boolean))];
}
function fillColour(value) {
  const text = String(value || '').trim();
  return /^#[0-9a-f]{6}$/i.test(text) ? text.toLowerCase() : '';
}
function fillProgression(value, hasPhases) {
  const text = String(value || '').toLowerCase();
  if (/custom|phase/.test(text)) return 'custom';
  if (/easy|hard/.test(text)) return 'easy-to-hard';
  if (/same|flat|level|throughout/.test(text)) return 'flat';
  return hasPhases ? 'custom' : '';
}
// Whole-number percentages that add up to exactly 100.
function fillPercentages(weights) {
  const raw = weights.map((weight) => Math.max(0, Number(weight) || 0));
  const total = raw.reduce((sum, weight) => sum + weight, 0);
  const scaled = total ? raw.map((weight) => weight * 100 / total) : raw.map(() => 100 / raw.length);
  const whole = scaled.map((value) => Math.max(1, Math.floor(value)));
  let left = 100 - whole.reduce((sum, value) => sum + value, 0);
  const order = scaled.map((value, index) => [value - Math.floor(value), index]).sort((a, b) => b[0] - a[0]);
  for (let turn = 0; left !== 0 && turn < 1000; turn += 1) {
    const index = order[turn % order.length][1];
    if (left > 0) { whole[index] += 1; left -= 1; } else if (whole[index] > 1) { whole[index] -= 1; left += 1; }
  }
  return whole;
}
function fillBlockIds(value) {
  const values = Array.isArray(value) ? value : String(value || '').split(',');
  return values.map((entry) => String(typeof entry === 'object' && entry ? entry.id || entry.block_id || '' : entry)
    .trim().split('@')[0]).filter(Boolean);
}

// --- the box shown in each section ------------------------------------------------
function claudeFillBox(kind) {
  const info = CLAUDE_FILL_KINDS[kind];
  const items = parseClaudeFill(claudeFillText()).filter((item) => item.studio === kind);
  const message = claudeFill.messages[kind];
  const choices = items.length ? `<div class="claude-fill-choices"><span>From your last Claude plan:</span>${items.map((item, index) => `<button class="button button-small" type="button" data-claude-fill="${kind}" data-claude-fill-index="${index}">${safe(claudeFillName(item))}</button>`).join('')}<button class="button button-small button-quiet" type="button" data-claude-fill-forget="${kind}">Forget plan</button></div>` : '';
  return `<details class="claude-fill" data-claude-fill-box="${kind}" ${items.length || message ? 'open' : ''}><summary>✦ Fill from Claude</summary><p>Paste the ${safe(info.what)} code Claude gave you, or its whole answer. Studio fills this form for you; nothing is saved until you press Studio's own buttons.</p><textarea class="code-area" rows="3" data-claude-fill-text="${kind}" placeholder='Paste here, e.g. {"studio":"${kind}", …}'></textarea>${choices}<div class="claude-fill-status ${message ? '' : 'hidden'} ${message?.error ? 'notice notice-error' : 'notice notice-success'}" role="status">${safe(message?.text || '')}</div></details>`;
}
function setClaudeFillMessage(kind, text, error=false) {
  claudeFill.messages[kind] = text ? {text, error} : null;
  const box = document.querySelector(`[data-claude-fill-box="${kind}"] .claude-fill-status`);
  if (!box) return;
  box.textContent = text || '';
  box.className = `claude-fill-status ${text ? '' : 'hidden'} notice ${error ? 'notice-error' : 'notice-success'}`;
}
function bindClaudeFill(root=document) {
  root.querySelectorAll('[data-claude-fill-text]').forEach((area) => area.addEventListener('input', () => {
    const kind = area.dataset.claudeFillText, text = area.value;
    if (!text.trim()) return;
    const items = parseClaudeFill(text);
    if (!items.length) { setClaudeFillMessage(kind, 'Studio found no fill code in this text. Copy the code block from Claude (it starts with {"studio": …).', true); return; }
    rememberClaudeFill(text);
    const matching = items.filter((item) => item.studio === kind);
    if (matching.length === 1) { applyClaudeFill(kind, matching[0]); return; }
    const others = [...new Set(items.filter((item) => item.studio !== kind).map((item) => CLAUDE_FILL_KINDS[item.studio].where))];
    setClaudeFillMessage(kind, matching.length ? `This plan has ${matching.length} ${CLAUDE_FILL_KINDS[kind].what}s. Choose one below.` :
      `This code is not for this form. Paste it in ${others.join(' or ')}.`, !matching.length);
    refreshClaudeFillBox(kind);
  }));
  root.querySelectorAll('[data-claude-fill]').forEach((button) => button.addEventListener('click', () => {
    const kind = button.dataset.claudeFill;
    const item = parseClaudeFill(claudeFillText()).filter((entry) => entry.studio === kind)[Number(button.dataset.claudeFillIndex)];
    if (item) applyClaudeFill(kind, item);
  }));
  root.querySelectorAll('[data-claude-fill-forget]').forEach((button) => button.addEventListener('click', () => {
    const kind = button.dataset.claudeFillForget;
    rememberClaudeFill(''); claudeFill.messages = {};
    refreshClaudeFillBox(kind);
  }));
}
function refreshClaudeFillBox(kind) {
  const box = document.querySelector(`[data-claude-fill-box="${kind}"]`);
  if (!box) return;
  const holder = document.createElement('div'); holder.innerHTML = claudeFillBox(kind);
  const fresh = holder.firstElementChild; fresh.open = true;
  box.replaceWith(fresh); bindClaudeFill(fresh.parentElement);
}
function applyClaudeFill(kind, item) {
  try {
    if (kind === 'block') fillBlockForm(item);
    else if (kind === 'format') fillFormatForm(item);
    else fillBookForm(item);
  } catch (error) { setClaudeFillMessage(kind, `Studio could not fill the form: ${error.message}`, true); }
}

// --- Block Lab -------------------------------------------------------------------------
function fillBlockForm(item) {
  const id = fillSlug(item.id || item.name), label = fillText(item.name || item.label);
  const size = fillBlockSize(item.size);
  // Claude's page rules become part of the goal, so the block-making AI turns them into
  // check, calculate and review rules Studio enforces.
  const listed = (value) => (Array.isArray(value) ? value : value ? [value] : []).map(fillText).filter(Boolean);
  const pageRules = [['Studio checks on every page', listed(item.checks)], ['Studio works out itself', listed(item.studio_works_out || item.calculated)],
    ['A person checks (review)', listed(item.review)]].filter(([, items]) => items.length)
    .map(([title, items]) => `${title}: ${items.join('; ')}.`);
  const written = fillText(item.goal || item.child_does || item.what_should_the_child_do || item.content_prompt);
  const goal = written && pageRules.length ? `${written}\nPage rules. ${pageRules.join(' ')}` : written;
  const missing = [!id && 'Block ID', !label && 'Name', !goal && 'What should the child do?'].filter(Boolean);
  state.libraryDrafts.blocks = {id, label, fromClaude:true, spec:{schema_version:2, size:size || 'one_third', content_prompt:goal}};
  state.blockLabPrompt = ''; state.blockLabPackage = ''; state.blockLabPreview = null;
  state.libraryError = ''; state.libraryNotice = '';
  const exists = (state.library?.blocks || []).some((record) => record.id === id);
  setClaudeFillMessage('block', missing.length ? `Filled ${label || id || 'the block'}, but the code has no ${missing.join(', ')}. Type ${missing.length === 1 ? 'it' : 'them'} in below.` :
    `Filled ${label}${size ? '' : ' (no size given, so Medium · 1/3 page)'}${exists ? `. Your library already has ${id}, so this makes a new version of it` : ''}. The instructions for ChatGPT are ready below: copy them, then paste ChatGPT's answer into the last box.`, Boolean(missing.length));
  renderLibrary();
  $('#library-form')?.scrollIntoView({block:'start', behavior:'smooth'});
  if (!missing.length) generateBlockLabPrompt();
}

// --- Book Format builder ------------------------------------------------------------
function fillFormatForm(item) {
  const draft = blankFormatV2Draft(), notes = [];
  draft.id = fillSlug(item.id || item.format_id || item.name);
  draft.label = fillText(item.name || item.label);
  draft.description = fillText(item.description || item.kind || item.what_kind);
  const age = fillAgeBand(item.age || item.reader_age || item.age_band);
  draft.page.age_band = age || '7-9';
  if (!age) notes.push('No reader age in the code, so ages 7-9 is chosen.');
  const trims = fillTrims(item.print_sizes || item.trims || item.print_size || item.trim);
  if (trims.length) draft.trims = trims;

  // Each block ID becomes the newest saved version that fits this reader age.
  const usable = new Set(blocksForAge(draft).filter(resourcesAvailable).map(refKeyValue));
  const allBlocks = formatV2Catalog()?.blocks || [];
  const missing = [], wrongAge = [], unready = [];
  for (const id of [...new Set(fillBlockIds(item.blocks))]) {
    const versions = allBlocks.filter((record) => recordRef(record)?.id === id)
      .sort((a, b) => recordRef(b).version - recordRef(a).version);
    const chosen = versions.find((record) => usable.has(refKeyValue(record)));
    if (chosen) draft.blocks.push(refKeyValue(chosen));
    else if (!versions.length) missing.push(id);
    else if (!versions.some((record) => blockFitsAge(record, draft.page.age_band))) wrongAge.push(recordLabel(versions[0]));
    else unready.push(recordLabel(versions[0]));
  }
  const chosenIds = draft.blocks.map((key) => key.split('@')[0]);

  const phases = Array.isArray(item.phases) ? item.phases.filter((phase) => phase && typeof phase === 'object') : [];
  draft.progression.mode = fillProgression(item.progression, phases.length) || 'flat';
  if (draft.progression.mode === 'custom') {
    const weights = fillPercentages(phases.map((phase) => phase.percent ?? phase.weight ?? phase.pages_percent));
    const used = new Set();
    draft.progression.phases = phases.map((phase, index) => {
      let id = fillSlug(phase.id || phase.name || phase.label) || `phase-${index + 1}`;
      while (used.has(id)) id = `${id}-${index + 1}`.slice(0, 64);
      used.add(id);
      const wanted = fillBlockIds(phase.blocks || phase.block_ids);
      const blocks = /^all$/i.test(String(phase.blocks)) || !wanted.length ? chosenIds : chosenIds.filter((blockId) => wanted.includes(blockId));
      return {id, label:fillText(phase.name || phase.label) || `Phase ${index + 1}`, weight:weights[index],
        difficulty:Math.min(5, Math.max(1, Math.round(Number(phase.difficulty) || 1))), block_ids:blocks.length ? blocks : [...chosenIds]};
    });
    const placed = new Set(draft.progression.phases.flatMap((phase) => phase.block_ids));
    const loose = chosenIds.filter((blockId) => !placed.has(blockId));
    if (loose.length) {
      draft.progression.phases.forEach((phase) => phase.block_ids.push(...loose));
      notes.push(`${loose.join(', ')} ${loose.length === 1 ? 'was' : 'were'} in no phase, so ${loose.length === 1 ? 'it is' : 'they are'} added to every phase.`);
    }
    if (!draft.progression.phases.length) { draft.progression.mode = 'easy-to-hard'; notes.push('The code had no phases, so Easy to hard is chosen.'); }
  }

  const colours = item.colors || item.colours || {};
  for (const [field, key] of [['heading_color','heading'], ['rule_color','rule'], ['accent_color','accent']]) {
    const colour = fillColour(colours[key] || colours[field] || item[field]);
    if (colour) draft.theme[field] = colour;
  }
  const frame = String(item.frame || item.block_frame || '').toLowerCase();
  if (FORMAT_BLOCK_STYLES[frame]) draft.theme.block_style = frame;
  const padding = item.space_between_blocks ?? item.slot_padding_pt;
  if (padding !== undefined && padding !== null && Number.isFinite(Number(padding))) draft.page.slot_padding_pt = Math.min(18, Math.max(0, Math.round(Number(padding))));

  autoSelectResources(draft);
  const fonts = formatV2Catalog()?.fonts || [];
  for (const role of ['body', 'heading']) {
    const wanted = fillSlug(item.fonts?.[role] || item[`${role}_font`]);
    if (!wanted) continue;
    const font = fonts.filter((record) => recordRef(record)?.id === wanted).sort((a, b) => recordRef(b).version - recordRef(a).version)[0];
    if (font) draft.fonts[role] = refKeyValue(font); else notes.push(`The font ${wanted} is not in your library, so Studio's font is used.`);
  }

  const problems = [];
  if (missing.length) problems.push(`Not in your library yet (make or add them in Library → Blocks first, then fill again): ${missing.join(', ')}.`);
  if (wrongAge.length) problems.push(`Do not fit ages ${draft.page.age_band}, so they are left out: ${wrongAge.join(', ')}.`);
  if (unready.length) problems.push(`Need a retest or a missing picture first (orange in Library → Blocks): ${unready.join(', ')}.`);
  const exists = (formatV2Catalog()?.formats || []).some((record) => recordRef(record)?.id === draft.id);
  if (!exists) draft.fromClaude = true;
  if (exists) notes.push(`Your library already has ${draft.id}, so this makes a new version of it. Books already made keep the old one.`);
  state.formatV2Wizard = {step:1, draft};
  state.libraryError = ''; state.libraryNotice = '';
  setClaudeFillMessage('format', [`Filled ${draft.label || draft.id} with ${draft.blocks.length} block${draft.blocks.length === 1 ? '' : 's'}. Check each step and press Continue; nothing is saved until you activate it.`, ...problems, ...notes].join('\n'), problems.length > 0);
  renderLibrary();
}

// --- New workbook ---------------------------------------------------------------------
function fillBookForm(item) {
  const form = $('#book-form'), notes = [];
  const formatId = fillSlug(item.format || item.format_id || item.book_format);
  if (formatId) {
    const category = (state.definitions?.categories || []).filter((entry) => entry.id === formatId)
      .sort((a, b) => b.version - a.version)[0];
    if (category) { $('#category-select').value = definitionKey(category); renderCategoryFields(); }
    else notes.push(`The Book Format ${formatId} is not active yet. Make it in Library → Book Formats, then choose it here.`);
  }
  const set = (name, value) => { if (value !== undefined && value !== null && String(value).trim() !== '') form.elements.namedItem(name).value = String(value).trim(); };
  set('niche', item.topic || item.niche);
  set('title', item.title);
  set('author', item.author);
  set('audience', item.age || item.audience || item.grade);
  const trim = fillTrim(item.print_size || item.trim);
  if (trim) form.elements.namedItem('trim').value = trim;
  const pages = Math.round(Number(item.pages));
  if (pages) set('pages', Math.min(822, Math.max(18, pages % 2 ? pages + 1 : pages)));
  const year = Math.round(Number(item.year));
  if (year >= 1900 && year <= 2100) set('year', year);
  if (item.promises) set('promises_text', Array.isArray(item.promises) ? item.promises.join('\n') : item.promises);
  if (form.elements.namedItem('promises_text').value.trim()) $('#promises-fold').open = true;
  for (const [name, value] of Object.entries(item.details || {})) {
    const field = form.querySelector(`[data-detail-field="${CSS.escape(name)}"]`);
    if (field) field.value = value;
  }
  const empty = ['niche', 'title', 'author', 'audience'].filter((name) => !form.elements.namedItem(name).value.trim())
    .map((name) => ({niche:'Topic', title:'Book title', author:'Author name', audience:'Age or grade'})[name]);
  if (empty.length) notes.push(`Still to type: ${empty.join(', ')}.`);
  setClaudeFillMessage('book', [`Filled ${item.title || 'the book'}. Check it, then press Create workbook.`, ...notes].join('\n'), notes.some((note) => note.includes('not active')));
}
