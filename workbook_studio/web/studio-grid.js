// The dot grid panel in Block Lab: move a block's parts by changing numbers,
// see them on the dots, then save a new version through the ordinary preview
// and print test.  Classic blocks (Venn Sort) move named parts; AI blocks
// edit their whole dot_grid piece.

const gridEdit = {key: null, id: null, text: '', result: null, loading: false, error: ''};

function firstDotGrid(layout) {
  const stack = [layout];
  while (stack.length) {
    const node = stack.pop();
    if (!node || typeof node !== 'object') continue;
    if (node.type === 'dot_grid') return node;
    stack.push(...(Array.isArray(node.children) ? node.children : []));
  }
  return null;
}

function gridBlockFor(draft) {
  const layout = draft?.spec?.layout;
  if (!layout) return null;
  const classic = state.library?.grid_blocks?.[draft.id];
  if (layout.type === 'classic_block' && classic) return {...classic, current: layout.grid || classic.default};
  const piece = firstDotGrid(layout);
  return piece ? {default: piece, current: piece, parts: null} : null;
}

function gridPanel(draft) {
  const info = gridBlockFor(draft);
  if (!info) return '';
  const key = `${draft.id}@${draft.spec.version}`;
  if (gridEdit.key !== key) {
    Object.assign(gridEdit, {key, id: draft.id, result: null, error: '',
      text: gridText(info.current)});
    setTimeout(showGrid, 0);
  }
  const result = gridEdit.result;
  const problems = result ? [...(result.problems || []), ...(result.examples || []).flatMap((example) =>
    example.problems.map((problem) => `${example.name === 'maximum' ? 'Longest' : 'Usual'} words: ${problem}`))] : [];
  const pictures = (result?.examples || []).map((example) => `<figure class="grid-example"><div class="grid-svg">${example.svg}</div><figcaption>${example.name === 'maximum' ? 'Longest words' : 'Usual words'}</figcaption></figure>`).join('');
  const ready = result?.package && !problems.length;
  const help = info.parts
    ? `Parts: ${Object.keys(info.parts).map((name) => `<code>${safe(name)}</code>`).join(', ')}. <code>width</code> = dots a label may use; <code>size</code> = small, medium or large; <code>radius</code> = circle size; <code>"lines": [{"from": [1, 3], "to": [12, 3]}]</code> adds lines.`
    : `Each item has a <code>kind</code>: text, words, picture, icon, circle, box or line. <code>width</code>/<code>height</code>/<code>radius</code>/<code>size</code> are in dots. Lines use <code>from</code> and <code>to</code>.`;
  return `<section class="grid-panel" id="grid-panel"><span class="eyebrow">DOT GRID</span>
    <p>Move a part by changing its <code>"at": [column, row]</code>. Dots count from 1 at the top left; they never print.</p>
    <textarea id="grid-json" class="code-area" rows="10" spellcheck="false" aria-label="Dot grid JSON">${safe(gridEdit.text)}</textarea>
    <details class="grid-help"><summary>What can I change?</summary><p>${help}</p></details>
    <div class="button-row"><button class="button button-small button-primary" id="grid-show" type="button">${gridEdit.loading ? 'Drawing…' : 'Show on the dots'}</button><button class="button button-small" id="grid-copy" type="button">Copy for AI</button><button class="button button-small" id="grid-reset" type="button">Reset</button></div>
    <div class="notice notice-error ${gridEdit.error || problems.length ? '' : 'hidden'}" id="grid-problems" role="alert">${safe(gridEdit.error || problems.join('\n'))}</div>
    <div class="grid-examples">${pictures}</div>
    ${result?.package ? `<div class="button-row"><button class="button button-primary" id="grid-test" type="button" ${ready ? '' : 'disabled'}>Save as v${result.version}</button></div>` : ''}
  </section>`;
}

// One part per line: easier to read and to change than one number per line.
const GRID_KEY_ORDER = ['type', 'kind', 'columns', 'rows', 'at', 'from', 'to', 'source', 'literal', 'index', 'picture', 'icon', 'width', 'height', 'radius', 'size', 'dashed', 'parts', 'items', 'lines'];
function gridOrdered(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return value;
  const rank = (key) => { const at = GRID_KEY_ORDER.indexOf(key); return at < 0 ? 99 : at; };
  return Object.fromEntries(Object.keys(value).sort((a, b) => rank(a) - rank(b)).map((key) => [key, value[key]]));
}
function gridText(value) {
  const one = (item) => JSON.stringify(gridOrdered(item)).replace(/,"/g, ', "').replace(/":/g, '": ').replace(/,(?=[-\d])/g, ', ');
  const field = ([key, item]) => {
    if (Array.isArray(item) && item.some((entry) => entry && typeof entry === 'object'))
      return `  "${key}": [\n${item.map((entry) => `    ${one(entry)}`).join(',\n')}\n  ]`;
    if (item && typeof item === 'object' && !Array.isArray(item))
      return `  "${key}": {\n${Object.entries(item).map(([name, part]) => `    "${name}": ${one(part)}`).join(',\n')}\n  }`;
    return `  "${key}": ${one(item)}`;
  };
  return `{\n${Object.entries(gridOrdered(value)).map(field).join(',\n')}\n}`;
}

function gridJson(text) {
  let body = String(text || '').trim().replace(/^```(?:json)?\s*/i, '').replace(/```\s*$/, '');
  const start = body.indexOf('{'), end = body.lastIndexOf('}');
  if (start < 0 || end < start) throw new Error('The grid must be JSON, from the first { to the last }.');
  try { return JSON.parse(body.slice(start, end + 1)); }
  catch { throw new Error('The grid is not complete JSON. Check the commas and brackets.'); }
}

async function showGrid() {
  const key = gridEdit.key;
  if (!key) return;
  let grid;
  try { grid = gridJson(gridEdit.text); }
  catch (error) { gridEdit.error = error.message; gridEdit.result = null; renderGridPanel(); return; }
  gridEdit.loading = true; gridEdit.error = ''; renderGridPanel();
  try {
    const result = await api('/api/library/blocks/grid', {method: 'POST', body: JSON.stringify({id: gridEdit.id, grid})});
    if (gridEdit.key === key) gridEdit.result = result;
  } catch (error) { gridEdit.error = error.message; gridEdit.result = null; }
  finally { gridEdit.loading = false; }
  renderGridPanel();
}

function renderGridPanel() {
  const panel = $('#grid-panel');
  if (!panel) return;
  const holder = document.createElement('div');
  holder.innerHTML = gridPanel(state.libraryDrafts.blocks);
  panel.replaceWith(holder.firstElementChild);
  bindGridPanel();
}

function gridRequest() {
  const draft = state.libraryDrafts.blocks;
  const info = gridBlockFor(draft);
  const rules = info?.parts
    ? [`Parts: ${Object.keys(info.parts).join(', ')}. Labels have "width" (dots) and "size" (small, medium or large); circles have "radius"; the word bank has "width"; "lines" is a list like {"from": [1, 3], "to": [12, 3]}. The two circles must overlap.`]
    : ['Each item has a "kind": text {at, source|literal, index?, width?, size?}, words {at, source, width?}, picture/icon {at, size, picture|icon|source}, circle {at, radius}, box {at, width, height, dashed?}, line {from, to, dashed?}. Sizes are in dots. Keep every source, index and literal as it is unless I ask.'];
  return [`I am changing the layout of the "${draft?.label || draft?.id}" block in Workbook Studio.`,
    'It sits on an invisible grid of dots, numbered from 1 at the top left. Each part sits with its middle on "at": [column, row]; steps of 0.25 are allowed.',
    ...rules,
    'Parts must not touch each other, a line, or a circle\'s line, and must stay inside the dots.',
    'The current grid:', '```json', gridEdit.text.trim(), '```',
    'Reply with only the new grid JSON in one code block.', '', 'What I want to change: '].join('\n');
}

function bindGridPanel() {
  if (!$('#grid-panel')) return;
  $('#grid-json')?.addEventListener('input', (event) => { gridEdit.text = event.target.value; });
  $('#grid-show')?.addEventListener('click', showGrid);
  $('#grid-reset')?.addEventListener('click', () => {
    const info = gridBlockFor(state.libraryDrafts.blocks);
    if (!info) return;
    gridEdit.text = gridText(info.default);
    showGrid();
  });
  $('#grid-copy')?.addEventListener('click', () => copyText(gridRequest(),
    'Copied. Paste it to Claude or ChatGPT, say what to move, then paste its answer above.',
    'Copying failed. Select the grid text and copy it yourself.'));
  $('#grid-test')?.addEventListener('click', saveGridVersion);
}

// One click: print-test the moved grid and, when it prints well, save it.
// Only a failing test stops to show the full preview with its problems.
async function saveGridVersion() {
  const payload = gridEdit.result?.package, button = $('#grid-test');
  if (!payload || !button) return;
  button.disabled = true; button.textContent = 'Print-testing and saving…';
  gridEdit.error = ''; state.libraryError = '';
  try {
    const preview = await api('/api/library/blocks/preview', {method:'POST', body:JSON.stringify({package:payload})});
    if (!preview.can_save) {
      state.blockLabPackage = payload; state.blockLabPreview = {...preview, payload};
      renderLibrary(); $('#block-lab-preview')?.scrollIntoView({block:'start'});
      return;
    }
    const record = await api('/api/library/blocks/import-package', {method:'POST',
      body:JSON.stringify({package:payload, approved_fingerprint:preview.fingerprint})});
    state.blockLabPackage = ''; state.blockLabPrompt = ''; state.blockLabPreview = null;
    state.libraryDrafts.blocks = null; gridEdit.key = null;
    librarySuccess(`${record.label} v${record.version} is saved. To use it in a book, open Book Formats and click Create new version on your format; it picks the newest blocks for you.`);
    await loadLibrary();
    window.scrollTo({top:0});
  } catch (error) {
    gridEdit.error = error.message; renderGridPanel();
  }
}
