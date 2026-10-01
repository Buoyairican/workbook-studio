// The dot grid: move the parts of a classic block (labels, circles, word bank)
// by changing numbers, see them on the dots, then save a new block version
// through the ordinary Block Lab preview and print test.

const gridEdit = {key: null, text: '', result: null, loading: false, error: ''};

function gridBlockFor(draft) {
  const spec = draft?.spec || {};
  const info = state.library?.grid_blocks?.[draft?.id];
  return spec.layout?.type === 'classic_block' && info ? info : null;
}

function gridPanel(draft) {
  const info = gridBlockFor(draft);
  if (!info) return '';
  const key = `${draft.id}@${draft.spec.version}`;
  if (gridEdit.key !== key) {
    Object.assign(gridEdit, {key, id: draft.id, result: null, error: '',
      text: JSON.stringify(draft.spec.layout.grid || info.default, null, 2)});
    setTimeout(showGrid, 0);
  }
  const result = gridEdit.result;
  const problems = result ? [...(result.problems || []), ...(result.examples || []).flatMap((example) =>
    example.problems.map((problem) => `With the ${example.name === 'maximum' ? 'longest' : 'usual'} example words: ${problem}`))] : [];
  const parts = Object.entries(info.parts).map(([name, label]) => `<li><code>${safe(name)}</code> ${safe(label)}</li>`).join('');
  const pictures = (result?.examples || []).map((example) => `<figure class="grid-example"><div class="grid-svg">${example.svg}</div><figcaption>${example.name === 'maximum' ? 'Longest example words' : 'Usual example words'}</figcaption></figure>`).join('');
  const ready = result?.package && !problems.length;
  return `<section class="grid-panel" id="grid-panel"><span class="eyebrow">DOT GRID</span><h3>Move the parts of this block</h3>
    <p>The block has invisible dots, numbered from 1 at the top left. Each part sits with its middle on a dot: <code>"at": [column, row]</code>. Steps of 0.25 are allowed, like 3.5. Change the numbers, press <strong>Show on the dots</strong>, then <strong>Test and preview</strong> to save it as a new version. Parts you leave out keep their place. The dots never print.</p>
    <details class="grid-help"><summary>What can I change?</summary><ul>${parts}</ul><p><code>width</code> is how many dots a label or the word bank may use; long labels shrink, then go onto two lines. <code>size</code> is small, medium or large. <code>radius</code> is a circle's size in dots. <code>"lines": [{"from": [1, 3], "to": [12, 3]}]</code> adds dividing lines. <code>columns</code> and <code>rows</code> set how many dots there are.</p></details>
    <textarea id="grid-json" class="code-area" rows="14" spellcheck="false">${safe(gridEdit.text)}</textarea>
    <div class="button-row"><button class="button button-small button-primary" id="grid-show" type="button">${gridEdit.loading ? 'Drawing…' : 'Show on the dots'}</button><button class="button button-small" id="grid-copy" type="button">Copy request for Claude or ChatGPT</button><button class="button button-small" id="grid-reset" type="button">Start from the default</button></div>
    <div class="notice notice-error ${gridEdit.error || problems.length ? '' : 'hidden'}" id="grid-problems" role="alert">${safe(gridEdit.error || problems.join('\n'))}</div>
    <div class="grid-examples">${pictures}</div>
    ${result?.package ? `<div class="button-row"><button class="button button-primary" id="grid-test" type="button" ${ready ? '' : 'disabled'}>Test and preview as v${result.version}</button></div>${ready ? '' : '<p class="muted">Fix the problems above first.</p>'}` : ''}
  </section>`;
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
  const draft = state.libraryDrafts.blocks;
  const holder = document.createElement('div');
  holder.innerHTML = gridPanel(draft);
  panel.replaceWith(holder.firstElementChild);
  bindGridPanel();
}

function gridRequest() {
  const draft = state.libraryDrafts.blocks;
  const info = gridBlockFor(draft);
  return [`I am fixing the layout of the "${draft?.label || draft?.id}" activity block in Workbook Studio.`,
    'The block area has an invisible grid of dots, numbered from 1 at the top left. Each part is placed by the dot its middle sits on: "at": [column, row]. Steps of 0.25 are allowed, like 3.5.',
    `Parts: ${Object.entries(info?.parts || {}).map(([name, label]) => `${name} (${label})`).join(', ')}.`,
    'Labels have "width" (dots they may use) and "size" (small, medium or large). Circles have "radius" in dots. The word bank has "width". "lines" is a list of dividing lines like {"from": [1, 3], "to": [12, 3]}. "columns" and "rows" set the number of dots (4 to 24).',
    'Rules: parts must not touch each other or a circle\'s line, and must stay inside the dots. The two circles must overlap.',
    'The current grid:', '```json', gridEdit.text.trim(), '```',
    'Reply with only the new grid JSON in one code block.', '', 'What I want to change: '].join('\n');
}

function bindGridPanel() {
  const panel = $('#grid-panel');
  if (!panel) return;
  $('#grid-json')?.addEventListener('input', (event) => { gridEdit.text = event.target.value; });
  $('#grid-show')?.addEventListener('click', showGrid);
  $('#grid-reset')?.addEventListener('click', () => {
    const info = gridBlockFor(state.libraryDrafts.blocks);
    if (!info) return;
    gridEdit.text = JSON.stringify(info.default, null, 2);
    showGrid();
  });
  $('#grid-copy')?.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(gridRequest()); toast('Copied. Paste it to Claude or ChatGPT, say what to move, then paste the grid it returns here.'); }
    catch { toast('Copying failed. Select the grid text and copy it yourself.'); }
  });
  $('#grid-test')?.addEventListener('click', () => {
    const textarea = $('#block-lab-package');
    if (!textarea || !gridEdit.result?.package) return;
    textarea.value = gridEdit.result.package;
    state.blockLabPackage = gridEdit.result.package;
    importBlockLabPackage();
  });
}
