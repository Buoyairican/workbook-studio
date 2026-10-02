// Edit pages: change a finished book's saved pages and make a new PDF.
//
// The book page shows an "Edit pages" card once any batch is saved.  The
// person searches for words or a PDF page number, opens the batch that holds
// it, and edits the words in a form built from the saved JSON (a picture or
// any other fixed choice becomes a drop-down).  They can also describe the
// change and let ChatGPT rewrite the batch.  Saving sends the whole batch
// through the same checks as a pasted answer; the old version is kept and can
// be put back, and "Save and make new PDF" builds a PDF that replaces the old.

const pageEdit = {
  key: null, loading: false, overview: null, query: '', hits: null, searchTimer: null,
  view: null, draft: null, focus: null, error: '', notice: '', busy: false, request: '', aiOpen: false,
  openPages: new Set(), saved: null,
};

const editDraftKey = (view) => `studio-page-edit-${state.current?.id}-${view.batch_number}-${view.sha256}`;

function resetPageEdit() {
  Object.assign(pageEdit, {key:null, loading:false, overview:null, query:'', hits:null,
    view:null, draft:null, focus:null, error:'', notice:'', busy:false, request:'', aiOpen:false,
    openPages:new Set(), saved:null, claudeText:'', claudeStatus:null});
}

function pageEditKey(project) { return `${project.id}:${(project.completed_batches || []).join(',')}`; }

// --- the card -----------------------------------------------------------------------------

function editPanel(project) {
  return `<div id="edit-pages-slot">${editCard(project)}</div>`;
}

function editCard(project) {
  if (!project?.managed) return '';
  if (pageEdit.key !== pageEditKey(project) && !pageEdit.loading) setTimeout(() => loadPageOverview(), 0);
  const overview = pageEdit.overview;
  if (!overview?.supported || !overview.batches?.some((batch) => batch.saved)) return '';
  const chips = overview.batches.map((batch) => `<button class="batch-chip ${pageEdit.view?.batch_number === batch.number ? 'active' : ''}" data-edit-batch="${batch.number}" type="button" ${batch.saved ? '' : 'disabled title="Not written yet"'}>Batch ${batch.number} · pages ${batch.first}–${batch.last}${batch.changes ? ' · edited' : ''}</button>`).join('');
  return `<section class="edit-card card" id="edit-pages"><span class="eyebrow">EDIT PAGES</span><h3>Change something in this book</h3>
    <p>Search for the words or the PDF page you want to change, then edit it right here. Studio checks your change the same way it checks ChatGPT's answers and keeps the old version. <strong>Save and make new PDF</strong> builds a new PDF that replaces the old one.</p>
    <label class="edit-search"><span class="visually-hidden">Search this book</span><input type="search" id="page-search" placeholder="Search words or a PDF page number, e.g. dog or 18" value="${safe(pageEdit.query)}" autocomplete="off"></label>
    <div id="page-hits">${hitsHtml()}</div>
    <details class="claude-fill edit-claude" ${pageEdit.claudeStatus ? 'open' : ''}><summary>✦ Fill from Claude</summary><p>Paste the pages Claude fixed (a <code>{"studio":"pages", …}</code> code, or a whole batch). Studio opens the right batch and puts the changes in the form. Nothing is saved until you press Save.</p><textarea class="code-area" id="edit-claude-text" rows="3" spellcheck="false" placeholder='Paste here, e.g. {"studio":"pages", "pages":[…]}'>${safe(pageEdit.claudeText || '')}</textarea><div class="button-row"><button class="button button-small button-primary" id="edit-claude-use" type="button">Put Claude's pages in the form</button></div><div id="edit-claude-status" class="claude-fill-status notice ${pageEdit.claudeStatus?.error ? 'notice-error' : 'notice-success'} ${pageEdit.claudeStatus ? '' : 'hidden'}" role="status">${safe(pageEdit.claudeStatus?.message || '')}</div></details>
    <div class="edit-batches"><span>Or open a batch:</span>${chips}</div>
    ${editNotice() ? `<div class="notice notice-info" role="status">${safe(editNotice())}</div>` : ''}
    ${editorHtml()}</section>`;
}

function editNotice() {
  const saved = pageEdit.saved;
  if (!saved) return pageEdit.notice;
  const pages = `${saved.pages.length === 1 ? 'PDF page' : 'PDF pages'} ${saved.pages.join(', ')}`;
  const building = !!state.job || state.generationJob?.projectId === state.current?.id;
  const next = !saved.build ? 'Make a new PDF when your changes are done.'
    : building ? 'Making your new PDF now…'
    : state.current?.latest_pdf ? 'Your new PDF is ready above; it replaced the old one.'
    : 'Make the new PDF in the Make the print PDF step above.';
  return `Saved batch ${saved.batch}: ${pages} changed. ${next}`;
}

function hitsHtml() {
  const query = pageEdit.query.trim();
  if (!query || !pageEdit.hits) return '';
  const {hits, total_hits: total} = pageEdit.hits;
  if (!hits.length) return `<p class="muted page-hits-none">Nothing in the saved pages matches “${safe(query)}”.</p>`;
  const mark = (text) => {
    const at = text.toLowerCase().indexOf(query.toLowerCase());
    return at < 0 || /^\d+$/.test(query) ? safe(text) : `${safe(text.slice(0, at))}<mark>${safe(text.slice(at, at + query.length))}</mark>${safe(text.slice(at + query.length))}`;
  };
  return `<ul class="page-hits">${hits.map((hit) => `<li><button class="page-hit" type="button" data-edit-batch="${hit.batch}" data-edit-page="${hit.page}" data-edit-slot="${hit.slot ?? ''}"><strong>PDF page ${hit.printed}</strong><span>${safe(hit.label)}${hit.more ? ` · ${hit.more + 1} matches` : ''}</span><em>${mark(hit.text || hit.title || '')}</em></button></li>`).join('')}</ul>${total > hits.length ? `<p class="muted">Showing the first ${hits.length} of ${total} matches. Type more words to narrow it down.</p>` : ''}`;
}

function renderEditCard() {
  const slot = $('#edit-pages-slot');
  if (!slot || !state.current) return;
  const search = $('#page-search');
  const typing = document.activeElement === search;
  const caret = typing ? search.selectionStart : null;
  slot.innerHTML = editCard(state.current);
  bindEditPanel();
  if (typing) { const box = $('#page-search'); box?.focus(); try { box?.setSelectionRange(caret, caret); } catch {} }
}

async function loadPageOverview() {
  const project = state.current; if (!project?.managed) return;
  const key = pageEditKey(project);
  pageEdit.loading = true;
  try {
    const overview = await api(`/api/projects/${encodeURIComponent(project.id)}/pages`);
    if (state.current?.id !== project.id) return;
    pageEdit.overview = overview; pageEdit.key = key;
  } catch { pageEdit.overview = null; pageEdit.key = key; }
  finally { pageEdit.loading = false; }
  renderEditCard();
}

function searchPages(query) {
  pageEdit.query = query;
  clearTimeout(pageEdit.searchTimer);
  if (!query.trim()) { pageEdit.hits = null; $('#page-hits').innerHTML = ''; return; }
  pageEdit.searchTimer = setTimeout(async () => {
    const project = state.current; if (!project) return;
    try {
      const result = await api(`/api/projects/${encodeURIComponent(project.id)}/pages?q=${encodeURIComponent(query)}`);
      if (state.current?.id !== project.id || pageEdit.query !== query) return;
      pageEdit.hits = result; pageEdit.overview = {...pageEdit.overview, ...result, hits:undefined};
    } catch (error) { pageEdit.hits = {hits:[], total_hits:0}; toast(error.message); }
    const target = $('#page-hits'); if (target) { target.innerHTML = hitsHtml(); bindHits(); }
  }, 250);
}

// --- the editor ------------------------------------------------------------------------------

function humanKey(key) {
  const text = String(key).replace(/[_-]+/g, ' ').replace(/([a-z])([A-Z])/g, '$1 $2').trim();
  return text ? text[0].toUpperCase() + text.slice(1) : '';
}
function editQueryMatches(value) {
  const query = pageEdit.query.trim().toLowerCase();
  return query && !/^\d+$/.test(query) && typeof value === 'string' && value.toLowerCase().includes(query);
}
function valueAt(root, path) { return path.reduce((value, key) => value?.[key], root); }
function editPageMatches(entry) {
  const found = (value) => typeof value === 'string' ? editQueryMatches(value)
    : Array.isArray(value) ? value.some(found) : value && typeof value === 'object' ? Object.values(value).some(found) : false;
  return !!entry && (Array.isArray(entry.slots) ? entry.slots : [entry]).some((item) => found(item?.content));
}

const choiceLabel = (choice, index) => `${index + 1}. ${typeof choice === 'string' ? choice : JSON.stringify(choice)}`;
function choiceSelect(index, original, choices, path, choicesPath) {
  return `<label class="edit-field${index !== original ? ' edit-changed' : ''}"><span>Right answer</span><select data-edit-path="${safe(JSON.stringify(path))}" data-edit-type="int" data-choice-of="${safe(JSON.stringify(choicesPath))}">${choices.map((choice, position) => `<option value="${position}" ${position === index ? 'selected' : ''}>${safe(choiceLabel(choice, position))}</option>`).join('')}</select></label>`;
}

function editFields(value, original, schema, path, label, hidden=[], choice=null) {
  if (Array.isArray(value)) {
    const items = value.map((item, index) => editFields(item, original?.[index], schema?.items, [...path, index], `${index + 1}`, hidden)).join('');
    return `<div class="edit-list"><span class="edit-label">${safe(label)}</span><div class="edit-list-items">${items}</div></div>`;
  }
  if (value && typeof value === 'object') {
    // Studio's own fields are hidden; "problems.answer" hides answer in every item of problems.
    const inside = (key) => hidden.filter((name) => name.startsWith(`${key}.`)).map((name) => name.slice(key.length + 1));
    const inner = Object.keys(value).filter((key) => !hidden.includes(key))
      .map((key) => choice && key === choice.index && Array.isArray(value[choice.choices]) && Number.isInteger(value[key])
        ? choiceSelect(value[key], original?.[key], value[choice.choices], [...path, key], [...path, choice.choices])
        : editFields(value[key], original?.[key], schema?.properties?.[key], [...path, key], humanKey(key), inside(key))).join('');
    return label ? `<div class="edit-group"><span class="edit-label">${safe(label)}</span><div class="edit-group-fields">${inner}</div></div>` : inner;
  }
  if (value === null || value === undefined) return '';
  const pathText = safe(JSON.stringify(path));
  const classes = `edit-field${JSON.stringify(value) !== JSON.stringify(original) ? ' edit-changed' : ''}${editQueryMatches(value) ? ' edit-match' : ''}`;
  if (typeof value === 'boolean') return `<label class="${classes} edit-check"><input type="checkbox" data-edit-path="${pathText}" ${value ? 'checked' : ''}> <span>${safe(label)}</span></label>`;
  if (typeof value === 'number') {
    const limits = `${Number.isFinite(schema?.minimum) ? ` min="${schema.minimum}"` : ''}${Number.isFinite(schema?.maximum) ? ` max="${schema.maximum}"` : ''}`;
    return `<label class="${classes} edit-number"><span>${safe(label)}</span><input type="number" data-edit-path="${pathText}" data-edit-type="${Number.isInteger(value) ? 'int' : 'number'}" value="${value}"${limits}></label>`;
  }
  const text = String(value);
  if (Array.isArray(schema?.enum)) {
    const options = [...new Set([...schema.enum.map(String), text])];
    return `<label class="${classes}"><span>${safe(label)}</span><select data-edit-path="${pathText}">${options.map((option) => `<option value="${safe(option)}" ${option === text ? 'selected' : ''}>${safe(option)}</option>`).join('')}</select></label>`;
  }
  const limit = Number.isInteger(schema?.maxLength) ? ` maxlength="${schema.maxLength}"` : '';
  if (text.length > 48 || text.includes('\n')) return `<label class="${classes} edit-wide"><span>${safe(label)}</span><textarea data-edit-path="${pathText}" rows="${Math.min(8, Math.ceil(text.length / 64) + 1)}"${limit}>${safe(text)}</textarea></label>`;
  return `<label class="${classes}"><span>${safe(label)}</span><input type="text" data-edit-path="${pathText}" value="${safe(text)}"${limit}></label>`;
}

function editorHtml() {
  const view = pageEdit.view, draft = pageEdit.draft;
  if (!view || !draft) return '';
  const pages = view.pages.map((page, pageIndex) => {
    const entry = draft.pages?.[pageIndex] || {};
    const original = view.batch.pages?.[pageIndex] || {};
    const items = Array.isArray(entry.slots) ? entry.slots : [entry];
    const slots = page.slots.map((info, slotIndex) => {
      const item = items[slotIndex] || {};
      const path = Array.isArray(entry.slots) ? ['pages', pageIndex, 'slots', slotIndex, 'content'] : ['pages', pageIndex, 'content'];
      const before = Array.isArray(original.slots) ? original.slots[slotIndex] : original;
      const focused = pageEdit.focus && pageEdit.focus.page === page.page && (pageEdit.focus.slot === null || pageEdit.focus.slot === info.slot);
      return `<fieldset class="edit-slot ${focused ? 'edit-focus' : ''}" ${info.locked ? 'disabled' : ''}><legend><span>${safe(info.label)}</span><button class="edit-block-link" type="button" data-fix-block="${safe(info.block)}" data-fix-version="${safe(String(item.block?.version ?? ''))}" title="Open this block in Studio Library as a new version">Fix this block ↗</button></legend>${info.note ? `<p class="edit-note">${safe(info.note)}</p>` : ''}<div class="edit-fields">${editFields(item.content, before?.content, view.schemas?.[info.block], path, '', info.studio_fields || [], info.choice)}</div></fieldset>`;
    }).join('');
    const changed = JSON.stringify(entry) !== JSON.stringify(original);
    return `<details class="edit-page ${changed ? 'has-changes' : ''}" id="edit-page-${page.page}" data-page="${page.page}" ${pageEdit.openPages.has(page.page) ? 'open' : ''}><summary class="edit-page-head"><strong>PDF page ${page.printed}</strong>${page.title ? `<span>${safe(page.title)}</span>` : ''}<small>${safe(page.slots.map((slot) => slot.label).join(' · '))}</small><em class="edit-page-changed">changed</em></summary><div class="edit-page-body">${slots}</div></details>`;
  }).join('');
  const allOpen = view.pages.every((page) => pageEdit.openPages.has(page.page));
  const busy = pageEdit.busy || !!state.job || state.generationJob?.projectId === state.current?.id;
  return `<div class="page-editor" id="page-editor">
    <div class="page-editor-head"><h4>Batch ${view.batch_number} · PDF pages ${view.first}–${view.last}</h4><div class="button-row"><button class="button button-small" id="edit-toggle-all" type="button">${allOpen ? 'Fold all pages' : 'Open all pages'}</button><button class="button button-small" id="edit-close" type="button">Close</button></div></div>
    <p class="muted">Click a page to open it, change its words, then save.${view.mixed ? ' Answers are shown in the right order; Studio mixes them again for print.' : ''} Changed boxes turn yellow.</p>
    ${pages}
    <details class="edit-ai" ${pageEdit.aiOpen ? 'open' : ''}><summary>Or ask ChatGPT to make the change</summary>
      <label class="field field-wide">What should change?<textarea id="edit-request" rows="3" placeholder="For example: On PDF page ${view.first}, use farm animals instead of food. Make the story shorter.">${safe(pageEdit.request)}</textarea></label>
      <div class="button-row"><button class="button button-small" id="edit-copy-prompt" type="button">Copy prompt for ChatGPT</button><a class="button button-small button-link" href="https://chatgpt.com/" target="_blank" rel="noopener noreferrer">Open ChatGPT ↗</a></div>
      <label class="field field-wide">Paste ChatGPT's answer<textarea id="edit-answer" rows="4" spellcheck="false" placeholder="Paste the JSON answer here…"></textarea></label>
      <div class="button-row"><button class="button button-small" id="edit-use-answer" type="button">Put ChatGPT's answer in the pages above</button></div>
    </details>
    <div class="button-row edit-actions"><button class="button button-primary" id="edit-save-build" type="button" ${busy ? 'disabled' : ''}>${pageEdit.busy ? 'Checking…' : 'Save and make new PDF'}</button><button class="button" id="edit-save" type="button" ${busy ? 'disabled' : ''}>Save only</button>${view.changes ? `<button class="button" id="edit-undo" type="button" ${busy ? 'disabled' : ''}>Undo last saved change</button>` : ''}</div>
    ${busy && !pageEdit.busy ? '<p class="muted">Saving is paused while this book is building or writing.</p>' : ''}
    <div class="notice notice-error ${pageEdit.error ? '' : 'hidden'}" id="edit-error" role="alert">${safe(pageEdit.error)}</div>
  </div>`;
}

function editDirty() {
  return !!pageEdit.view && JSON.stringify(pageEdit.draft) !== JSON.stringify(pageEdit.view.batch);
}

async function openEditBatch(number, focus=null) {
  const project = state.current; if (!project) return;
  if (pageEdit.view && pageEdit.view.batch_number !== number && editDirty() &&
      !confirm('Open another batch? Your unsaved changes stay in this browser tab until you close it.')) return;
  try {
    const view = await api(`/api/projects/${encodeURIComponent(project.id)}/pages/batches/${number}`);
    if (state.current?.id !== project.id) return;
    let draft = view.batch;
    try { const kept = sessionStorage.getItem(editDraftKey(view)); if (kept) draft = JSON.parse(kept); } catch {}
    const sameBatch = pageEdit.view?.batch_number === view.batch_number;
    const opened = new Set(sameBatch ? pageEdit.openPages : []);
    view.pages.forEach((page, index) => {
      const entry = draft.pages?.[index];
      if ((focus ? focus.page === page.page : !sameBatch && index === 0) ||
          JSON.stringify(entry) !== JSON.stringify(view.batch.pages?.[index]) ||
          editPageMatches(entry)) opened.add(page.page);
    });
    pageEdit.openPages = opened;
    Object.assign(pageEdit, {view, draft: JSON.parse(JSON.stringify(draft)), focus, error:'', notice:'', saved:null,
      request: sameBatch ? pageEdit.request : '', aiOpen: sameBatch && pageEdit.aiOpen});
  } catch (error) { pageEdit.error = ''; toast(error.message); return; }
  renderEditCard();
  const target = focus ? $(`#edit-page-${focus.page}`) : $('#page-editor');
  target?.scrollIntoView({behavior:'smooth', block:'start'});
  (target?.querySelector('.edit-focus .edit-match input, .edit-focus .edit-match textarea') ||
   target?.querySelector('.edit-focus input, .edit-focus textarea'))?.focus({preventScroll:true});
}

function closeEditBatch() {
  if (editDirty() && !confirm('Close without saving your changes?')) return;
  if (pageEdit.view) { try { sessionStorage.removeItem(editDraftKey(pageEdit.view)); } catch {} }
  Object.assign(pageEdit, {view:null, draft:null, focus:null, error:''});
  renderEditCard();
}

function onEditInput(element) {
  const path = JSON.parse(element.dataset.editPath);
  const parent = valueAt(pageEdit.draft, path.slice(0, -1));
  const last = path[path.length - 1];
  if (!parent) return;
  if (element.type === 'checkbox') parent[last] = element.checked;
  else if (element.dataset.editType) {
    const number = Number(element.value);
    parent[last] = element.value.trim() === '' || Number.isNaN(number) ? element.value
      : element.dataset.editType === 'int' ? Math.trunc(number) : number;
  } else parent[last] = element.value;
  const changed = JSON.stringify(parent[last]) !== JSON.stringify(valueAt(pageEdit.view.batch, path));
  element.closest('.edit-field')?.classList.toggle('edit-changed', changed);
  const pageIndex = path[1];
  element.closest('.edit-page')?.classList.toggle('has-changes',
    JSON.stringify(pageEdit.draft.pages?.[pageIndex]) !== JSON.stringify(pageEdit.view.batch.pages?.[pageIndex]));
  document.querySelectorAll('#page-editor [data-choice-of]').forEach((select) => {
    (valueAt(pageEdit.draft, JSON.parse(select.dataset.choiceOf)) || []).forEach((choice, index) => {
      if (select.options[index]) select.options[index].textContent = choiceLabel(choice, index);
    });
  });
  try { sessionStorage.setItem(editDraftKey(pageEdit.view), JSON.stringify(pageEdit.draft)); } catch {}
}

function showEditError(message) {
  pageEdit.error = message;
  const box = $('#edit-error'); if (!box) return;
  box.textContent = message; box.classList.remove('hidden');
  box.scrollIntoView({behavior:'smooth', block:'nearest'});
}

function answerJson(text) {
  let body = String(text || '').trim().replace(/^```(?:json)?\s*/i, '').replace(/```\s*$/, '');
  const start = body.indexOf('{'), end = body.lastIndexOf('}');
  if (start < 0 || end < start) throw new Error('Paste the whole JSON answer from ChatGPT, from the first { to the last }.');
  try { return JSON.parse(body.slice(start, end + 1)); }
  catch { throw new Error('ChatGPT\'s answer is not complete JSON. Copy the whole answer again.'); }
}

const blockKey = (block) => block && typeof block === 'object' ? `${block.id}@${block.version}` : String(block);

// Put an AI's pages into the open batch's form (all pages, or only the ones it changed).
function mergeAnswerPages(data, who) {
  const view = pageEdit.view; if (!view) return 'Open a batch first.';
  if (!Array.isArray(data?.pages) || !data.pages.length) return `${who}'s answer has no pages. Copy the whole answer again.`;
  const items = (entry) => Array.isArray(entry?.slots) ? entry.slots : [entry];
  const draft = JSON.parse(JSON.stringify(pageEdit.draft));
  for (const page of data.pages) {
    const index = view.batch.pages.findIndex((before) => before.page === page?.page);
    if (index < 0) return `Page ${page?.page} is not in batch ${view.batch_number}. Paste one batch at a time.`;
    const before = view.batch.pages[index];
    const same = items(page).length === items(before).length && items(page).every((item, slot) =>
      blockKey(item?.block) === blockKey(items(before)[slot].block) && item?.content && typeof item.content === 'object');
    if (!same) return `${who}'s answer changed which activities are on page ${page.page}. Ask it to keep the same pages and activities and change only the words.`;
    const copy = JSON.parse(JSON.stringify(page));
    for (const slot of (copy.slots || [])) delete slot.key;
    draft.pages[index] = copy;
  }
  pageEdit.draft = draft; pageEdit.error = '';
  view.pages.forEach((page, index) => {
    if (JSON.stringify(draft.pages[index]) !== JSON.stringify(view.batch.pages[index])) pageEdit.openPages.add(page.page);
  });
  try { sessionStorage.setItem(editDraftKey(view), JSON.stringify(draft)); } catch {}
  renderEditCard();
  toast(`${who}'s pages are in the form. Check the yellow boxes, then save.`);
  $('#page-editor .edit-changed')?.scrollIntoView({behavior:'smooth', block:'center'});
  return null;
}

function useChatGptAnswer() {
  let data;
  try { data = answerJson($('#edit-answer')?.value); }
  catch (error) { showEditError(error.message); return; }
  const problem = mergeAnswerPages(data, 'ChatGPT');
  if (problem) showEditError(problem);
}

function showClaudeStatus(message, error=true) {
  pageEdit.claudeStatus = message ? {message, error} : null;
  const box = $('#edit-claude-status'); if (!box) return;
  box.textContent = message || '';
  box.className = `claude-fill-status notice ${error ? 'notice-error' : 'notice-success'} ${message ? '' : 'hidden'}`;
  if (message) box.closest('details').open = true;
}

async function fillPagesFromClaude() {
  const text = $('#edit-claude-text')?.value || '';
  if (!text.trim()) { showClaudeStatus('Paste the pages Claude gave you first.'); return; }
  let data;
  try { data = answerJson(text); }
  catch (error) { showClaudeStatus(error.message); return; }
  if (data.studio && data.studio !== 'pages') { showClaudeStatus(`This is a ${data.studio} code. Paste it where Claude said (Library or New workbook), not here.`); return; }
  const numbers = Array.isArray(data.pages) ? data.pages.map((page) => page?.page) : [];
  if (!numbers.length) { showClaudeStatus('Studio found no pages in this code. Copy Claude\'s whole code block again.'); return; }
  const batches = pageEdit.overview?.batches || [];
  const owner = (number) => batches.find((batch) => (batch.pages || []).includes(number));
  const missing = numbers.find((number) => !owner(number));
  if (missing !== undefined) { showClaudeStatus(`Page ${missing} is not in this book. Check that Claude kept the page numbers from Studio.`); return; }
  const found = [...new Set(numbers.map((number) => owner(number).number))];
  if (found.length > 1) { showClaudeStatus(`These pages are in batches ${found.join(' and ')}. Ask Claude for one code per batch and paste them one at a time.`); return; }
  const batch = owner(numbers[0]);
  if (!batch.saved) { showClaudeStatus(`Batch ${batch.number} is not written yet. Write it in Production steps first.`); return; }
  if (pageEdit.view?.batch_number !== batch.number) {
    await openEditBatch(batch.number);
    if (pageEdit.view?.batch_number !== batch.number) return;
  }
  pageEdit.claudeText = '';
  const problem = mergeAnswerPages(data, 'Claude');
  showClaudeStatus(problem || `Claude's changes to ${numbers.length === 1 ? 'page' : 'pages'} ${numbers.join(', ')} are in batch ${batch.number} below. Check them, then save.`, !!problem);
}

async function copyEditPrompt() {
  const project = state.current, view = pageEdit.view; if (!project || !view) return;
  const request = $('#edit-request')?.value || '';
  try {
    const {prompt} = await api(`/api/projects/${encodeURIComponent(project.id)}/pages/batches/${view.batch_number}/prompt`, {
      method:'POST', body:JSON.stringify({request, text:JSON.stringify(pageEdit.draft)})});
    try { await navigator.clipboard.writeText(prompt); toast('Prompt copied. Paste it into ChatGPT, then paste its answer below.'); }
    catch { showEditError('Studio could not copy to the clipboard. Allow clipboard access and try again.'); }
  } catch (error) { showEditError(error.message); }
}

async function saveEditedBatch(build) {
  const project = state.current, view = pageEdit.view; if (!project || !view || pageEdit.busy) return;
  if (!editDirty()) { toast('Nothing changed yet. Edit a box first.'); return; }
  pageEdit.busy = true; pageEdit.error = ''; renderEditCard();
  try {
    const result = await api(`/api/projects/${encodeURIComponent(project.id)}/pages/batches/${view.batch_number}`, {
      method:'POST', body:JSON.stringify({text:JSON.stringify(pageEdit.draft), expected_sha256:view.sha256})});
    try { sessionStorage.removeItem(editDraftKey(view)); } catch {}
    const pages = result.pages || [];
    Object.assign(pageEdit, {view:null, draft:null, focus:null, busy:false, key:null,
      saved: result.changed ? {batch:view.batch_number, pages, build} : null,
      notice: result.changed ? '' : 'Nothing changed in this batch.'});
    await refreshProjects(project.id);
    if (build && result.changed) {
      state.openStage = 'build'; state.buildNotice = '';
      renderProject();
      if (state.current.generation_mode === 'api') await startGeneration('build'); else await startBuild();
      renderEditCard();
      $('#stage-build')?.scrollIntoView({behavior:'smooth', block:'start'});
    } else renderProject();
  } catch (error) {
    pageEdit.busy = false; renderEditCard(); showEditError(error.message);
  }
}

async function undoEditedBatch() {
  const project = state.current, view = pageEdit.view; if (!project || !view) return;
  if (!confirm('Put back this batch as it was before your last saved change?')) return;
  try {
    await api(`/api/projects/${encodeURIComponent(project.id)}/pages/batches/${view.batch_number}/undo`, {
      method:'POST', body:JSON.stringify({expected_sha256:view.sha256})});
    try { sessionStorage.removeItem(editDraftKey(view)); } catch {}
    pageEdit.key = null;
    await refreshProjects(project.id);
    pageEdit.view = null;
    await openEditBatch(view.batch_number);
    pageEdit.saved = null;
    pageEdit.notice = `Batch ${view.batch_number} is back to its earlier version. Make a new PDF to include it.`;
    renderProject();
  } catch (error) { showEditError(error.message); }
}

// --- wiring -------------------------------------------------------------------------------

function bindHits() {
  document.querySelectorAll('#page-hits [data-edit-batch]').forEach((button) => button.addEventListener('click', () => {
    const slot = button.dataset.editSlot;
    openEditBatch(Number(button.dataset.editBatch), {page:Number(button.dataset.editPage), slot: slot === '' ? null : Number(slot)});
  }));
}

function bindEditPanel() {
  const search = $('#page-search');
  if (!search) return;
  search.addEventListener('input', () => searchPages(search.value));
  $('#edit-claude-text')?.addEventListener('input', (event) => { pageEdit.claudeText = event.target.value; });
  $('#edit-claude-use')?.addEventListener('click', fillPagesFromClaude);
  bindHits();
  document.querySelectorAll('.edit-batches [data-edit-batch]').forEach((button) => button.addEventListener('click', () => openEditBatch(Number(button.dataset.editBatch))));
  const editor = $('#page-editor');
  if (!editor) return;
  editor.querySelectorAll('[data-edit-path]').forEach((element) => {
    element.addEventListener(element.tagName === 'SELECT' || element.type === 'checkbox' ? 'change' : 'input', () => onEditInput(element));
  });
  $('#edit-close')?.addEventListener('click', closeEditBatch);
  editor.querySelectorAll('[data-fix-block]').forEach((button) => button.addEventListener('click', () =>
    openBlockInLibrary(button.dataset.fixBlock, Number(button.dataset.fixVersion) || null)));
  editor.querySelectorAll('details.edit-page').forEach((details) => details.addEventListener('toggle', () => {
    const number = Number(details.dataset.page);
    if (details.open) pageEdit.openPages.add(number); else pageEdit.openPages.delete(number);
    const all = pageEdit.view?.pages.every((page) => pageEdit.openPages.has(page.page));
    const button = $('#edit-toggle-all'); if (button) button.textContent = all ? 'Fold all pages' : 'Open all pages';
  }));
  $('#edit-toggle-all')?.addEventListener('click', () => {
    const pages = pageEdit.view?.pages || [];
    const all = pages.every((page) => pageEdit.openPages.has(page.page));
    pageEdit.openPages = new Set(all ? [] : pages.map((page) => page.page));
    renderEditCard();
  });
  editor.querySelector('.edit-ai')?.addEventListener('toggle', (event) => { pageEdit.aiOpen = event.target.open; });
  $('#edit-request')?.addEventListener('input', (event) => { pageEdit.request = event.target.value; });
  $('#edit-copy-prompt')?.addEventListener('click', copyEditPrompt);
  $('#edit-use-answer')?.addEventListener('click', useChatGptAnswer);
  $('#edit-save-build')?.addEventListener('click', () => saveEditedBatch(true));
  $('#edit-save')?.addEventListener('click', () => saveEditedBatch(false));
  $('#edit-undo')?.addEventListener('click', undoEditedBatch);
}
