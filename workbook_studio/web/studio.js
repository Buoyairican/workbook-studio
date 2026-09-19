const state = {
  token: '', projects: [], current: null, openStage: null, batch: 1, job: null,
  generationJob: null, generationPolling: false, generationProgress: null,
  generationNotice: '', keyConfigured: null, keyStatusError: '', definitions: null,
  repair: null, repairError: '', repairBatch: null, repairDraft: '',
  repairNotice: '', repairFormError: '', buildNotice: '',
  libraryOpen: false, library: null, libraryTab: 'icons', libraryError: '',
  libraryNotice: '', libraryDrafts: {icons:null, blocks:null, categories:null}
};
const draftKey = (name, batch=state.batch) => `studio-draft-${state.current?.id}-${name}-${name === 'content' ? batch : 0}`;
const repairDraftKey = (projectId, batch, sha256) => `studio-repair-draft-${projectId}-${batch}-${sha256}`;
const $ = (selector) => document.querySelector(selector);
const safe = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const titleFor = {details:'Book details', blocks:'Choose content blocks', plan:'Plan the pages', intro:'Write the introduction', content:'Fill the content pages', build:'Make the print PDF'};
const helpFor = {
  blocks:'Optional. You can choose a tailored set in ChatGPT, or skip this step and use the built-in keyword selection when you make the plan.',
  plan:'Copy the plan prompt into ChatGPT, then paste its JSON answer below. The plan controls the page sequence and block types.',
  intro:'Copy the introduction prompt into ChatGPT and paste its JSON answer below.',
  content:'Work through the batches one at a time. Each batch covers up to eight pages; you can leave and come back later.',
  build:'All writing is ready. We will check every page, create a PDF, and verify the print details before offering it for download.'
};

async function api(path, options={}) {
  const headers = {...(options.headers || {})};
  if (options.method && options.method !== 'GET') headers['X-Studio-Token'] = state.token;
  if (options.body) headers['Content-Type'] = 'application/json';
  let response;
  try { response = await fetch(path, {...options, headers, cache:'no-store'}); }
  catch { throw new Error('Cannot reach Workbook Studio. Check that the local app is still running.'); }
  let data;
  try { data = await response.json(); } catch { data = {}; }
  if (!response.ok) {
    const error = data.error || {};
    const detail = Array.isArray(error.details) ? error.details.filter(Boolean).join('\n') : '';
    const failure = new Error((error.message || data.detail || 'Something went wrong.') + (detail ? '\n' + detail : ''));
    failure.status = response.status; failure.code = error.code;
    throw failure;
  }
  return data;
}

function toast(message) {
  const element = $('#toast'); element.textContent = message; element.classList.remove('hidden');
  clearTimeout(toast.timer); toast.timer = setTimeout(() => element.classList.add('hidden'), 3500);
}

function renderSidebar() {
  $('#book-count').textContent = state.projects.length;
  $('#project-list').innerHTML = state.projects.map((project) => `
    <button class="project-link ${state.current?.id === project.id ? 'active' : ''}" data-project="${safe(project.id)}" type="button">
      <strong>${safe(project.title)}</strong><span>${project.managed ? (project.latest_pdf ? 'PDF ready' : 'In progress') : 'Existing book · read-only'}</span>
    </button>`).join('');
  document.querySelectorAll('[data-project]').forEach((button) => button.addEventListener('click', () => openProject(button.dataset.project)));
  $('#open-library').classList.toggle('active', state.libraryOpen);
}

function welcome() {
  $('#main').innerHTML = `<div class="welcome card"><div class="welcome-art">▤</div><span class="eyebrow">YOUR WORKSPACE</span>
    <h1>Make the next book, one clear step at a time.</h1>
    <p class="lead">Set up the book, use ChatGPT to write each stage if you wish, and let Studio handle validation, layout, and the final print PDF. You can close the window and resume later.</p>
    <button class="button button-primary" id="welcome-new" type="button">Create a workbook →</button></div>`;
  $('#welcome-new').addEventListener('click', showForm);
}

function stateLabel(stage) {
  if (stage.state === 'complete') return 'Done';
  if (stage.state === 'skipped') return 'Skipped';
  if (stage.state === 'ready') return stage.stage === 'content' ? `${stage.completed} / ${stage.total} batches` : 'Ready';
  if (stage.state === 'error') return 'Needs attention';
  return 'Waiting';
}

function automaticPanel(project) {
  if (!project.managed || project.generation_mode !== 'api') return '';
  const running = !!state.generationJob && state.generationJob.projectId === project.id;
  const keyMessage = state.keyStatusError || (state.keyConfigured === null ? 'Checking API key…' :
    state.keyConfigured ? 'API key saved on this PC' : 'Add an API key to start automatic generation');
  const progress = state.generationProgress;
  const complete = progress && Number.isFinite(progress.completed) ? progress.completed : null;
  const total = progress && Number.isFinite(progress.total) ? progress.total : null;
  const fraction = complete !== null && total > 0 ? Math.max(3, Math.min(100, Math.round(100 * complete / total))) : 8;
  const count = complete !== null && total > 0 ? `${complete} of ${total} steps` : '';
  const usage = progress?.usage;
  const inputTokens = Number.isFinite(usage?.input_tokens) ? usage.input_tokens : null;
  const outputTokens = Number.isFinite(usage?.output_tokens) ? usage.output_tokens : null;
  const usageText = inputTokens !== null || outputTokens !== null ?
    `API usage: ${inputTokens ?? 0} input tokens · ${outputTokens ?? 0} output tokens` : '';
  return `<section class="automatic-card card" aria-label="Automatic generation">
    <div class="automatic-heading"><div><span class="eyebrow">AUTOMATIC GENERATION</span><h2>Generate this book with the API</h2><p>Studio saves each checked answer as it goes. If you stop, you can resume from the next unfinished step—or use the manual prompts below.</p></div><span class="key-badge ${state.keyConfigured ? 'ready' : ''}">${safe(keyMessage)}</span></div>
    <div class="button-row"><button class="button button-primary" id="start-automatic" type="button" ${running || state.job || !state.keyConfigured ? 'disabled' : ''}>${project.latest_pdf ? 'Resume any unfinished steps' : 'Start or resume whole book'}</button><button class="button" id="configure-api-key" type="button">${state.keyConfigured ? 'Change API key' : 'Set up API key'}</button>${running ? '<button class="button" id="cancel-automatic" type="button">Stop after current request</button>' : ''}</div>
    <p class="credential-note">Your key stays in Windows Credential Manager, not in book files. API requests may incur provider charges.</p>
    <div id="api-progress" class="${running ? '' : 'hidden'}" role="status"><div class="progress-track"><div class="progress-fill" id="api-progress-fill" style="width:${fraction}%"></div></div><p id="api-progress-message">${safe(progress?.message || 'Preparing automatic generation…')}</p><small id="api-progress-count">${safe(count)}</small>${usageText ? `<small id="api-usage">${safe(usageText)}</small>` : ''}</div>
    <div id="api-notice" class="notice notice-error ${state.generationNotice ? '' : 'hidden'}" role="alert">${safe(state.generationNotice)}</div>
  </section>`;
}

function renderProject() {
  // Background book jobs may finish while someone is editing a definition.
  // Never replace that unsaved form with a project refresh.
  if (state.libraryOpen) return;
  const project = state.current;
  if (!project) { welcome(); return; }
  const stages = project.stages;
  const content = stages.find((stage) => stage.stage === 'content');
  const completed = stages.filter((stage) => stage.state === 'complete').length;
  const pdf = project.latest_pdf ? `<div class="download-card card"><span class="eyebrow">PRINT FILE READY</span><h3>Your PDF is ready</h3><p>A verified, versioned copy is saved on this PC. A new build never replaces an older one.</p><div class="button-row"><a class="button button-primary button-link" href="/api/projects/${encodeURIComponent(project.id)}/pdf">Download PDF ↓</a><a class="button button-link" href="/api/projects/${encodeURIComponent(project.id)}/preview-inline" target="_blank" rel="noopener noreferrer">Preview pages ↗</a><button class="button" id="open-output-folder" type="button">Open output folder</button></div></div>` : '';
  $('#main').innerHTML = `<div class="hero"><div class="hero-copy"><span class="eyebrow">${project.managed ? 'WORKBOOK PROJECT' : 'EXISTING WORKBOOK · READ ONLY'}</span><h1>${safe(project.title)}</h1><p class="lead">${project.managed ? 'Your work is saved after every accepted answer. Pick up from the next ready step whenever you like.' : 'This older book is protected. Studio can show its progress, but will not change its files.'}</p></div><div class="hero-actions">${project.managed ? '<button class="button" id="fork-book" type="button">Fork with another category</button>' : ''}<button class="button" id="refresh-project" type="button">↻ Refresh</button></div></div>
    <div class="summary-grid"><div class="summary-item"><span>Author</span><strong>${safe(project.author || '—')}</strong></div><div class="summary-item"><span>Generation</span><strong>${project.generation_mode === 'api' ? 'Automatic API' : project.managed ? 'ChatGPT copy & paste' : 'Existing book'}</strong></div><div class="summary-item"><span>Stages done</span><strong>${completed} of ${stages.length}</strong></div><div class="summary-item"><span>Content batches</span><strong>${content?.completed || 0} of ${content?.total || 0}</strong></div></div>
    ${pdf}${automaticPanel(project)}<div class="section-heading"><h2>Production steps</h2><span class="muted">Your progress is saved</span></div>
    <div class="timeline">${stages.map((stage, index) => stageCard(stage, index, project.managed)).join('')}</div>`;
  $('#refresh-project').addEventListener('click', () => openProject(project.id));
  $('#fork-book')?.addEventListener('click', showForkForm);
  $('#open-output-folder')?.addEventListener('click', async () => {
    try { await api(`/api/projects/${encodeURIComponent(project.id)}/open-folder`, {method:'POST'}); toast('Output folder opened.'); }
    catch (error) { toast(error.message); }
  });
  $('#start-automatic')?.addEventListener('click', () => startGeneration('all'));
  $('#configure-api-key')?.addEventListener('click', showKeyForm);
  $('#cancel-automatic')?.addEventListener('click', cancelGeneration);
  document.querySelectorAll('.stage-head[data-stage]').forEach((button) => button.addEventListener('click', () => toggleStage(button.dataset.stage)));
  if (state.openStage) hydrateStage(state.openStage);
  renderSidebar();
}

function stageCard(stage, index, managed) {
  const expandable = managed && !['details'].includes(stage.stage) && !['locked','skipped'].includes(stage.state);
  const open = state.openStage === stage.stage && expandable;
  return `<section class="stage-card ${stage.state} ${open ? 'open' : ''}" id="stage-${stage.stage}">
    <button class="stage-head" type="button" ${expandable ? `data-stage="${stage.stage}"` : 'disabled'}>
      <span class="step-number">${stage.state === 'complete' ? '✓' : index + 1}</span><span class="stage-text"><strong>${titleFor[stage.stage]}</strong><small>${safe(stage.message || (stage.state === 'locked' ? 'Finish the earlier steps first.' : helpFor[stage.stage] || 'Saved with this book.'))}</small></span><span class="pill">${stateLabel(stage)}</span>${expandable ? '<span class="stage-chevron">›</span>' : ''}</button>
    ${expandable ? `<div class="stage-body" id="body-${stage.stage}">${stage.state === 'error' && stage.stage !== 'build' ? `<div class="notice notice-error">${safe(stage.message)}\nThis saved file cannot be overwritten automatically.</div>` : ''}${stage.stage === 'build' ? buildBody(stage) : answerBody(stage)}</div>` : ''}
    </section>`;
}

function answerBody(stage) {
  const selectedDone = stage.stage === 'content' && (state.current.completed_batches || []).includes(state.batch);
  const canAnswer = stage.state !== 'complete' && stage.state !== 'error' && !selectedDone;
  const apiMode = state.current.generation_mode === 'api';
  const generationRunning = !!state.generationJob && state.generationJob.projectId === state.current.id;
  const canGenerate = apiMode && stage.state === 'ready' && !generationRunning;
  const generateLabel = stage.stage === 'content' ? 'Generate remaining batches' : `Generate ${stage.stage} with API`;
  const batchTabs = stage.stage === 'content' ? `<div class="batch-tabs" id="batch-tabs">${Array.from({length:stage.total},(_,i) => {
    const done = (state.current.completed_batches || []).includes(i+1);
    return `<button class="batch-tab ${state.batch === i+1 ? 'active' : ''} ${done ? 'complete' : ''}" data-batch="${i+1}" type="button">${done ? '✓ ' : ''}Batch ${i+1}</button>`;
  }).join('')}</div>` : '';
  return `${apiMode ? `<div class="api-stage-action"><div><strong>Automatic option</strong><p>Use your API key for this step, or continue with ChatGPT and paste the answer yourself.</p></div><button class="button button-primary button-small" data-generate="${stage.stage}" type="button" ${canGenerate && state.keyConfigured ? '' : 'disabled'}>${generateLabel}</button></div>` : ''}
    <div class="instruction"><strong>Manual copy-and-paste option</strong>1. Copy the prompt and give it to ChatGPT in your browser.<br>2. Ask for JSON only. Copy the full JSON answer back here.<br>3. Studio checks it and saves it. If anything needs fixing, you will see exactly what to change.</div>
    ${batchTabs}<label class="editor-label" for="prompt-${stage.stage}">Prompt to give ChatGPT</label><textarea class="prompt-box" id="prompt-${stage.stage}" readonly placeholder="Loading your prompt…"></textarea>
    <div class="button-row"><button class="button button-small" data-copy="${stage.stage}" type="button">Copy prompt</button><button class="button button-small" data-save-prompt="${stage.stage}" type="button">Save prompt</button><a class="button button-small button-link" href="https://chatgpt.com/" target="_blank" rel="noopener noreferrer">Open ChatGPT ↗</a></div>
    ${canAnswer ? `<label class="editor-label" for="answer-${stage.stage}">Paste ChatGPT’s JSON answer</label><textarea class="answer-box" id="answer-${stage.stage}" spellcheck="false" placeholder="Paste the JSON answer here (a single JSON code block is fine)…"></textarea><div class="button-row"><button class="button button-primary button-small" data-save="${stage.stage}" type="button" ${generationRunning ? 'disabled' : ''}>Check & save answer</button><label class="button button-small" for="file-${stage.stage}">Load a JSON file</label><input id="file-${stage.stage}" data-file="${stage.stage}" type="file" accept=".json,.txt,application/json" class="hidden"></div>${generationRunning ? '<p class="muted">Saving manual answers is paused while automatic generation is running.</p>' : ''}` : `<p class="muted">${selectedDone ? `Batch ${state.batch} is saved and protected from accidental changes.` : 'This answer has been accepted and is protected from accidental changes.'}</p>`}
    <div class="notice notice-error hidden" id="error-${stage.stage}" role="alert"></div>`;
}

function buildBody(stage) {
  const running = !!state.job || (!!state.generationJob && state.generationJob.projectId === state.current.id);
  return `<div class="instruction"><strong>Final quality check</strong>Studio rechecks all JSON, fits the layout, exports a PDF, and checks the page count, trim, fonts, and print margins. It keeps previous PDFs safe.</div>
    ${repairBody(running)}
    <button class="button button-primary" id="${state.repair ? 'retry-pdf' : 'start-build'}" type="button" ${running || stage.state === 'locked' ? 'disabled' : ''}>${running ? 'Building…' : state.repair ? 'Try PDF again' : projectPdfLabel()}</button>
    <div id="build-progress" class="${state.job ? '' : 'hidden'}"><div class="progress-track"><div class="progress-fill" id="progress-fill" style="width:8%"></div></div><p id="progress-message">Preparing the build…</p></div>
    <div class="notice notice-error ${state.buildNotice ? '' : 'hidden'}" id="error-build" role="alert">${safe(state.buildNotice)}</div>`;
}
function projectPdfLabel(){ return state.current?.latest_pdf ? 'Make a new PDF version' : 'Make print-ready PDF'; }
function buildButton(){ return $('#retry-pdf') || $('#start-build'); }

async function fetchRepair(projectId) {
  if (state.current?.id !== projectId || !state.current.managed) return;
  try {
    const data = await api(`/api/projects/${encodeURIComponent(projectId)}/repair`);
    if (state.current?.id !== projectId) return;
    state.repair = data.repair || null;
    state.repairError = '';
    if (!state.repair || !state.repair.batches?.some((item) => item.number === state.repairBatch?.batch_number)) {
      state.repairBatch = null;
      state.repairDraft = '';
      state.repairFormError = '';
    }
  } catch (error) {
    if (state.current?.id !== projectId) return;
    state.repair = null;
    state.repairBatch = null;
    state.repairDraft = '';
    state.repairError = `Could not check whether any pages need revision. Refresh this project to try again. ${error.message}`;
  }
}

function showRepairError(message) {
  state.repairFormError = message;
  const element = $('#repair-error');
  if (element) { element.textContent = message; element.classList.remove('hidden'); }
  else toast(message);
}

async function loadRepairBatch(number, {afterSave=false}={}) {
  const project = state.current;
  if (!project?.managed || !state.repair?.batches?.some((item) => item.number === number)) return;
  if (!afterSave && state.repairBatch?.batch_number === number) { $('#repair-json')?.focus(); return; }
  if (!afterSave && state.repairBatch && state.repairDraft !== state.repairBatch.text &&
      !confirm('Switch batches with unsaved changes? Your draft will remain in this browser session, but is not saved to the book.')) return;
  state.repairFormError = '';
  try {
    const data = await api(`/api/projects/${encodeURIComponent(project.id)}/repair/batches/${number}`);
    if (state.current?.id !== project.id) return;
    let draft = data.text;
    try { draft = sessionStorage.getItem(repairDraftKey(project.id, number, data.sha256)) ?? data.text; } catch {}
    state.repairBatch = data;
    state.repairDraft = draft;
    state.openStage = 'build';
    renderProject();
    $('#repair-json')?.focus();
  } catch (error) {
    if (state.current?.id !== project.id) return;
    if (afterSave) { state.repairBatch = null; state.repairDraft = ''; }
    state.repairFormError = error.message;
    renderProject();
  }
}

async function copyRepairPrompt() {
  const batch = state.repairBatch;
  if (!batch) return;
  const affected = (state.repair?.pages || []).filter((page) => (batch.pages || []).includes(page));
  const pages = affected.length ? affected : (batch.pages || []);
  const locations = repairLocations(batch);
  const correction = `This saved workbook batch passed JSON checks, but workbook/content page${pages.length === 1 ? '' : 's'} ${pageList(pages)} overflow the printable area.${locations.length ? ` In the JSON, ${locations.join('; ')}.` : ''} Shorten the content on those pages so it fits. Preserve the structure, page numbers, block types, and every other page unchanged. Return the COMPLETE corrected JSON for this batch only, with no markdown or prose.\n\nSaved batch JSON:\n${$('#repair-json')?.value || state.repairDraft}`;
  try { await navigator.clipboard.writeText(correction); toast('Correction prompt copied. Paste it into ChatGPT.'); }
  catch { showRepairError('Clipboard access failed. Select and copy the JSON, then ask ChatGPT to shorten the overflowing pages.'); }
}

async function saveRepairBatch() {
  const project = state.current;
  const batch = state.repairBatch;
  const textarea = $('#repair-json');
  const button = $('#save-repair');
  if (!project || !batch || !textarea || !button) return;
  const text = textarea.value;
  if (!text.trim()) { showRepairError('Paste the complete revised batch JSON first.'); return; }
  button.disabled = true;
  button.textContent = 'Checking…';
  state.repairFormError = '';
  try {
    const result = await api(`/api/projects/${encodeURIComponent(project.id)}/repair/batches/${batch.batch_number}`, {
      method:'POST', body:JSON.stringify({text, expected_sha256:batch.sha256})
    });
    if (state.current?.id !== project.id) return;
    try { sessionStorage.removeItem(repairDraftKey(project.id, batch.batch_number, batch.sha256)); } catch {}
    state.repair = result.repair || null;
    state.repairNotice = `Revised batch ${batch.batch_number} saved. Click Try PDF again to check the new layout.`;
    state.buildNotice = '';
    await refreshProjects(project.id);
    if (state.repair?.batches?.some((item) => item.number === batch.batch_number)) {
      await loadRepairBatch(batch.batch_number, {afterSave:true});
    } else {
      state.repairBatch = null;
      state.repairDraft = '';
      renderProject();
    }
  } catch (error) {
    showRepairError(error.message);
    button.disabled = false;
    button.textContent = 'Check & save revised JSON';
  }
}

function pageList(pages) {
  return Array.isArray(pages) && pages.length ? pages.join(', ') : '—';
}

function repairLocations(batch) {
  try {
    const pages = JSON.parse(batch.text).pages;
    if (!Array.isArray(pages)) return [];
    return (batch.pages || []).map((page) => {
      const index = pages.findIndex((item) => item.page === page);
      return index < 0 ? null : `workbook/content page ${page} is pages[${index}]`;
    }).filter(Boolean);
  } catch { return []; }
}

function repairBody(running) {
  const report = state.repair;
  if (!report) return state.repairError ? `<div class="notice notice-error" role="alert">${safe(state.repairError)}</div>` : '';
  const batches = Array.isArray(report.batches) ? report.batches : [];
  const affected = Array.isArray(report.pages) ? report.pages : [];
  const front = Array.isArray(report.front_pages) ? report.front_pages : [];
  const locations = state.repairBatch ? repairLocations(state.repairBatch) : [];
  const editor = state.repairBatch && batches.some((item) => item.number === state.repairBatch.batch_number)
    ? `<div class="repair-editor"><h4>Revise batch ${state.repairBatch.batch_number}</h4><p>This is the complete saved JSON for <code>${safe(state.repairBatch.path)}</code>. Shorten the overflowing workbook/content pages, keep other pages unchanged, then save the complete JSON.</p>
       ${locations.length ? `<p class="repair-locations">Exact JSON location: <code>${safe(locations.join('; '))}</code>. Search for that page number or position in the editor below.</p>` : ''}
       <label class="editor-label" for="repair-json">Saved batch JSON</label><textarea class="answer-box repair-json" id="repair-json" spellcheck="false"></textarea>
       <div class="button-row"><button class="button button-small" id="copy-repair-prompt" type="button">Copy correction prompt for ChatGPT</button><a class="button button-small button-link" href="https://chatgpt.com/" target="_blank" rel="noopener noreferrer">Open ChatGPT ↗</a><button class="button button-primary button-small" id="save-repair" type="button" ${running ? 'disabled' : ''}>Check &amp; save revised JSON</button></div>
       <div class="notice notice-error ${state.repairFormError ? '' : 'hidden'}" id="repair-error" role="alert">${safe(state.repairFormError)}</div></div>` : '';
  return `<section class="repair-panel" id="repair-panel" aria-label="Fix overflowing pages"><span class="eyebrow">LAYOUT NEEDS A REVISION</span><h3>Shorten the pages that overflow</h3>
    <p>These are <strong>workbook/content page numbers</strong> in the saved JSON, not physical PDF page numbers: <strong>${safe(pageList(affected))}</strong>. Choose a batch below to edit its complete saved JSON. Studio keeps the previous version recoverable.</p>
    ${batches.length ? `<div class="repair-batches">${batches.map((item) => `<div class="repair-batch"><div><strong>Batch ${safe(item.number)}</strong><span>Workbook/content page${item.pages?.length === 1 ? '' : 's'} ${safe(pageList(item.pages))}${item.revised ? ' · Revised' : ''}</span><code>${safe(item.path)}</code></div><button class="button button-small" data-repair-batch="${safe(item.number)}" type="button" ${running ? 'disabled' : ''}>${state.repairBatch?.batch_number === item.number ? 'Continue editing' : 'Edit this batch'}</button></div>`).join('')}</div>` : ''}
    ${front.length ? `<div class="notice notice-info">Front-matter page ID${front.length === 1 ? '' : 's'} ${safe(pageList(front))} also overflow. Those pages are not in a content batch; changing a batch will not fix them. Keep your project and ask for help with the front-matter layout.</div>` : ''}
    ${state.repairFormError && !editor ? `<div class="notice notice-error" role="alert">${safe(state.repairFormError)}</div>` : ''}
    ${state.repairNotice ? `<div class="notice notice-success" role="status">${safe(state.repairNotice)}</div>` : ''}
    ${editor}<p class="repair-retry-help">After saving a revision, click <strong>Try PDF again</strong> below. If more pages still overflow, Studio will show their batches again.</p></section>`;
}

function toggleStage(name) {
  state.openStage = state.openStage === name ? null : name;
  renderProject();
}

async function hydrateStage(name) {
  const project = state.current;
  const selectedBatch = state.batch;
  const promptElement = $('#prompt-' + name);
  const stage = project.stages.find((item) => item.stage === name);
  if (!stage || !$('#body-' + name)) return;
  if (name === 'build') {
    ($('#retry-pdf') || $('#start-build'))?.addEventListener('click', () => {
      if (project.generation_mode === 'api') startGeneration('build'); else startBuild();
    });
    document.querySelectorAll('[data-repair-batch]').forEach((button) => button.addEventListener('click', () => loadRepairBatch(Number(button.dataset.repairBatch))));
    const editor = $('#repair-json');
    if (editor && state.repairBatch) {
      editor.value = state.repairDraft;
      editor.addEventListener('input', () => {
        state.repairDraft = editor.value;
        try { sessionStorage.setItem(repairDraftKey(project.id, state.repairBatch.batch_number, state.repairBatch.sha256), state.repairDraft); } catch {}
      });
      $('#copy-repair-prompt')?.addEventListener('click', copyRepairPrompt);
      $('#save-repair')?.addEventListener('click', saveRepairBatch);
    }
    if (state.job) pollJob(state.job);
    return;
  }
  if (name === 'content') {
    document.querySelectorAll('[data-batch]').forEach((button) => button.addEventListener('click', () => {
      state.batch = Number(button.dataset.batch); renderProject();
    }));
  }
  const answer = $('#answer-' + name);
  if (answer) {
    try { answer.value = sessionStorage.getItem(draftKey(name)) || ''; } catch {}
    answer.addEventListener('input', () => {
      try { sessionStorage.setItem(draftKey(name), answer.value); } catch {}
    });
  }
  document.querySelector(`[data-copy="${name}"]`)?.addEventListener('click', () => copyPrompt(name));
  document.querySelector(`[data-generate="${name}"]`)?.addEventListener('click', () => startGeneration(name));
  document.querySelector(`[data-save-prompt="${name}"]`)?.addEventListener('click', () => savePrompt(name));
  document.querySelector(`[data-save="${name}"]`)?.addEventListener('click', () => saveAnswer(name));
  document.querySelector(`[data-file="${name}"]`)?.addEventListener('change', async (event) => {
    const file = event.target.files?.[0]; if (!file) return;
    if (file.size > 8_000_000) { showError(name, 'That file is too large. Choose a JSON answer smaller than 8 MB.'); return; }
    $('#answer-' + name).value = await file.text();
    $('#answer-' + name).dispatchEvent(new Event('input'));
    toast('JSON file loaded. Check and save it when ready.');
  });
  try {
    const query = name === 'content' ? `?batch_number=${selectedBatch}` : '';
    const data = await api(`/api/projects/${encodeURIComponent(project.id)}/prompts/${name}${query}`);
    if (state.current?.id === project.id && state.openStage === name &&
        (name !== 'content' || state.batch === selectedBatch) &&
        $('#prompt-' + name) === promptElement) promptElement.value = data.prompt;
  } catch (error) {
    if (state.current?.id === project.id && state.openStage === name &&
        (name !== 'content' || state.batch === selectedBatch)) showError(name, error.message);
  }
}

async function copyPrompt(name) {
  try { await navigator.clipboard.writeText($('#prompt-' + name).value); toast('Prompt copied. Paste it into ChatGPT.'); }
  catch { $('#prompt-' + name).select(); toast('Select and copy the highlighted prompt.'); }
}
function savePrompt(name) {
  const text = $('#prompt-' + name).value;
  const blob = new Blob([text], {type:'text/markdown;charset=utf-8'});
  const url = URL.createObjectURL(blob); const link = document.createElement('a');
  link.href = url; link.download = `${state.current.id}-${name}${name === 'content' ? `-${state.batch}` : ''}-prompt.md`;
  link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000); toast('Prompt saved.');
}
function showError(name, message) {
  if (name === 'build') state.buildNotice = message;
  const element = $('#error-' + name); if (!element) return;
  element.textContent = message; element.classList.remove('hidden');
  if (name === 'build' || !$('#answer-' + name)?.value.trim()) return;
  const button = document.createElement('button'); button.type = 'button';
  button.className = 'button button-small'; button.style.marginTop = '10px';
  button.textContent = 'Copy a correction request';
  button.addEventListener('click', async () => {
    const correction = `Please correct your previous JSON answer. These checks failed:\n${message}\n\nReturn the COMPLETE corrected JSON only, with no prose.\n\nOriginal instructions:\n${$('#prompt-' + name).value}\n\nYour previous answer:\n${$('#answer-' + name).value}`;
    try { await navigator.clipboard.writeText(correction); toast('Correction request copied. Paste it into ChatGPT.'); }
    catch { toast('Clipboard access failed. Copy the error message and ask ChatGPT to correct its JSON.'); }
  });
  element.append(document.createElement('br'), button);
}

async function saveAnswer(name) {
  if (state.generationJob?.projectId === state.current?.id) return;
  const project = state.current;
  const selectedBatch = state.batch;
  const textarea = $('#answer-' + name);
  if (!textarea.value.trim()) { showError(name, 'Paste a JSON answer first.'); return; }
  const button = document.querySelector(`[data-save="${name}"]`); button.disabled = true; button.textContent = 'Checking…';
  try {
    const query = name === 'content' ? `?batch_number=${selectedBatch}` : '';
    await api(`/api/projects/${encodeURIComponent(project.id)}/answers/${name}${query}`, {method:'POST', body:JSON.stringify({text:textarea.value})});
    try { sessionStorage.removeItem(draftKey(name, selectedBatch)); } catch {}
    toast('Answer checked and saved.'); await refreshProjects(project.id);
    if (name === 'content') {
      const done = state.current.completed_batches || [];
      const next = Array.from({length:state.current.stages.find(s => s.stage === 'content').total},(_,i)=>i+1).find(n => !done.includes(n));
      if (next && state.batch === selectedBatch) state.batch = next;
    }
    renderProject();
  } catch (error) {
    showError(name, error.message);
    if (error.code === 'saved_followup_failed') { await refreshProjects(project.id); renderProject(); }
    else { button.disabled = false; button.textContent = 'Check & save answer'; }
  }
}

async function loadKeyStatus() {
  try {
    const result = await api('/api/settings/anthropic-key');
    state.keyConfigured = !!result.configured;
    state.keyStatusError = '';
  } catch (error) {
    state.keyConfigured = false;
    state.keyStatusError = 'Could not check the API key. Reload Studio and try again.';
  }
  if (state.current?.generation_mode === 'api') renderProject();
}

function showKeyForm() {
  $('#key-error').classList.add('hidden');
  $('#key-form').reset();
  $('#key-dialog').showModal();
  $('#anthropic-key').focus();
}

function closeKeyForm() {
  $('#key-form').reset();
  $('#key-error').classList.add('hidden');
  $('#key-dialog').close();
}

function generationErrorText(job) {
  const details = Array.isArray(job.error?.details) ? job.error.details : [];
  return [job.error?.message || job.message || 'Automatic generation stopped.', ...details].filter(Boolean).join('\n');
}

function renderGenerationProgress(job) {
  const area = $('#api-progress'); if (!area) return;
  area.classList.remove('hidden');
  const message = $('#api-progress-message'); if (message) message.textContent = job.message || 'Working on your book…';
  const count = $('#api-progress-count');
  const completed = Number.isFinite(job.completed) ? job.completed : 0;
  const total = Number.isFinite(job.total) ? job.total : 0;
  if (count) count.textContent = total > 0 ? `${completed} of ${total} steps` : '';
  const bar = $('#api-progress-fill');
  if (bar) bar.style.width = `${total > 0 ? Math.max(3, Math.min(100, Math.round(100 * completed / total))) : 8}%`;
  const usage = $('#api-usage');
  const inputTokens = Number.isFinite(job.usage?.input_tokens) ? job.usage.input_tokens : null;
  const outputTokens = Number.isFinite(job.usage?.output_tokens) ? job.usage.output_tokens : null;
  if (inputTokens !== null || outputTokens !== null) {
    const label = `API usage: ${inputTokens ?? 0} input tokens · ${outputTokens ?? 0} output tokens`;
    if (usage) usage.textContent = label;
    else { const item = document.createElement('small'); item.id = 'api-usage'; item.textContent = label; area.append(item); }
  }
}

async function startGeneration(stage) {
  const project = state.current;
  if (!project || !project.managed || project.generation_mode !== 'api' || state.generationJob) return;
  if (stage !== 'build' && !state.keyConfigured) { showKeyForm(); return; }
  const button = stage === 'all' ? $('#start-automatic') :
    stage === 'build' ? buildButton() : document.querySelector(`[data-generate="${stage}"]`);
  if (button) button.disabled = true;
  state.generationNotice = '';
  try {
    const result = await api(`/api/projects/${encodeURIComponent(project.id)}/generate`, {
      method:'POST', body:JSON.stringify({stage})
    });
    state.generationJob = {id: result.job_id, projectId: project.id};
    state.generationProgress = {message:'Waiting to start…', completed:0, total:0};
    sessionStorage.setItem('studio-generation-job-' + project.id, result.job_id);
    renderProject();
    pollGenerationJob(result.job_id);
  } catch (error) {
    state.generationNotice = error.message;
    renderProject();
  }
}

async function cancelGeneration() {
  const active = state.generationJob;
  if (!active) return;
  const button = $('#cancel-automatic');
  if (button) { button.disabled = true; button.textContent = 'Stop requested…'; }
  try {
    await api(`/api/jobs/${encodeURIComponent(active.id)}/cancel`, {method:'POST'});
    const message = $('#api-progress-message');
    if (message) message.textContent = 'Stopping after the current API request. Saved steps will remain available.';
  } catch (error) {
    if (button) { button.disabled = false; button.textContent = 'Stop after current request'; }
    state.generationNotice = error.message;
    const notice = $('#api-notice');
    if (notice) { notice.textContent = error.message; notice.classList.remove('hidden'); }
  }
}

async function pollGenerationJob(jobId) {
  if (!state.generationJob || state.generationJob.id !== jobId ||
      state.current?.id !== state.generationJob.projectId || state.generationPolling) return;
  state.generationPolling = true;
  let keepPolling = false;
  try {
    const job = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
    if (job.project_id !== state.current?.id || state.generationJob?.id !== jobId) return;
    state.generationProgress = job;
    renderGenerationProgress(job);
    if (['complete', 'error', 'cancelled', 'canceled'].includes(job.state)) {
      const projectId = job.project_id;
      state.generationJob = null;
      sessionStorage.removeItem('studio-generation-job-' + projectId);
      if (job.state === 'complete') { state.generationNotice = ''; toast('Automatic run finished. Your saved work is ready.'); }
      else if (job.state === 'error') state.generationNotice = generationErrorText(job);
      else state.generationNotice = 'Automatic generation stopped. Your accepted steps are saved; you can resume when ready.';
      await refreshProjects(projectId);
      await fetchRepair(projectId);
      if (state.current?.id === projectId) {
        if (state.repair) state.openStage = 'build';
        renderProject();
      }
    } else keepPolling = true;
  } catch (error) {
    if (error.status === 404) {
      const projectId = state.generationJob?.projectId;
      state.generationJob = null;
      if (projectId) sessionStorage.removeItem('studio-generation-job-' + projectId);
      state.generationNotice = 'The previous automatic run was interrupted when Studio closed. Accepted steps are safe; start again to resume.';
      if (state.current?.id === projectId) renderProject();
    } else {
      state.generationNotice = error.message;
      const notice = $('#api-notice');
      if (notice) { notice.textContent = error.message; notice.classList.remove('hidden'); }
      keepPolling = true;
    }
  } finally {
    state.generationPolling = false;
    if (keepPolling && state.generationJob?.id === jobId) setTimeout(() => pollGenerationJob(jobId), 1000);
  }
}

async function startBuild() {
  const project = state.current; const button = buildButton(); if (!button) return;
  button.disabled = true;
  state.buildNotice = '';
  const previousError = $('#error-build'); if (previousError) previousError.classList.add('hidden');
  try {
    const data = await api(`/api/projects/${encodeURIComponent(project.id)}/build`, {method:'POST'});
    state.job = data.job_id; sessionStorage.setItem('studio-job-' + project.id, state.job);
    $('#build-progress').classList.remove('hidden'); pollJob(state.job);
  } catch (error) {
    await fetchRepair(project.id);
    if (state.current?.id === project.id) {
      state.openStage = 'build'; renderProject(); showError('build', error.message);
    }
  }
}

async function pollJob(jobId) {
  if (!jobId || state.job !== jobId) return;
  try {
    const job = await api(`/api/jobs/${jobId}`);
    if (job.project_id !== state.current?.id) return;
    const progress = $('#build-progress'); if (progress) progress.classList.remove('hidden');
    const message = $('#progress-message'); if (message) message.textContent = job.message;
    const widths = {queued:8,validation:14,render:42,pdf:66,preflight:86,complete:100};
    const bar = $('#progress-fill'); if (bar) bar.style.width = (widths[job.step] || 14) + '%';
    if (job.state === 'complete' || job.state === 'error') {
      state.job = null; sessionStorage.removeItem('studio-job-' + job.project_id);
      if (job.state === 'error') {
        state.buildNotice = [job.error?.message, ...(job.error?.details || [])].filter(Boolean).join('\n');
        await fetchRepair(job.project_id);
        if (state.current?.id === job.project_id) { state.openStage = 'build'; renderProject(); }
      }
      else {
        state.buildNotice = ''; state.repairNotice = '';
        await refreshProjects(job.project_id);
        await fetchRepair(job.project_id);
        if (state.current?.id === job.project_id) { toast('Your print-ready PDF is ready.'); renderProject(); }
      }
    } else setTimeout(() => pollJob(jobId), 900);
  } catch (error) {
    if (error.status === 404) {
      state.job = null; sessionStorage.removeItem('studio-job-' + state.current.id);
      renderProject();
      showError('build', 'The previous build was interrupted when Studio closed. Your accepted work is safe; start a new build.');
    } else { showError('build', error.message); setTimeout(() => pollJob(jobId), 2000); }
  }
}

async function refreshProjects(selectId) {
  const data = await api('/api/projects'); state.projects = data.projects;
  if (selectId) state.current = state.projects.find((project) => project.id === selectId) || null;
  else if (state.current) state.current = state.projects.find((project) => project.id === state.current.id) || null;
  renderSidebar();
}
async function openProject(id) {
  try {
    state.libraryOpen = false;
    state.current = await api(`/api/projects/${encodeURIComponent(id)}`);
    state.openStage = null;
    state.generationNotice = '';
    state.generationProgress = null;
    state.repair = null;
    state.repairError = '';
    state.repairBatch = null;
    state.repairDraft = '';
    state.repairNotice = '';
    state.repairFormError = '';
    state.buildNotice = '';
    const content = state.current.stages.find((stage) => stage.stage === 'content');
    state.batch = Array.from({length:content?.total || 0},(_,i)=>i+1).find(
      (number) => !(state.current.completed_batches || []).includes(number)
    ) || 1;
    const saved = sessionStorage.getItem('studio-job-' + id); state.job = saved || null;
    const generationSaved = sessionStorage.getItem('studio-generation-job-' + id);
    state.generationJob = generationSaved ? {id:generationSaved, projectId:id} : null;
    await fetchRepair(id);
    if (state.repair) state.openStage = 'build';
    renderProject();
    if (state.current.generation_mode === 'api') await loadKeyStatus();
    if (state.generationJob?.projectId === id) pollGenerationJob(state.generationJob.id);
  } catch (error) { toast(error.message); }
}
function definitionKey(item) { return `${item.id}@${item.version}`; }
function selectedCategory() {
  return state.definitions?.categories?.find(
    (item) => definitionKey(item) === $('#category-select').value
  );
}
function renderCategoryFields() {
  const category = selectedCategory();
  if (!category) return;
  const oldStyle = $('#style-select').value;
  const styles = category.styles.map((ref) =>
    state.definitions.styles.find((item) => item.id === ref.id && item.version === ref.version)
  ).filter(Boolean);
  $('#style-select').innerHTML = styles.map((style) =>
    `<option value="${safe(definitionKey(style))}">${safe(style.label)}</option>`
  ).join('');
  if (styles.some((style) => definitionKey(style) === oldStyle)) $('#style-select').value = oldStyle;
  $('#category-description').textContent = category.description || 'Choose the format for this book.';
  $('#category-extra-fields').innerHTML = (category.fields || []).map((field) => {
    const required = field.required ? '<span class="required">Required</span>' : '';
    const input = field.kind === 'select' ?
      `<select data-detail-field="${safe(field.name)}" ${field.required ? 'required' : ''}>${(field.options || []).map((option) => `<option value="${safe(option.value)}">${safe(option.label)}</option>`).join('')}</select>` :
      `<input data-detail-field="${safe(field.name)}" type="${field.kind === 'number' ? 'number' : 'text'}" ${field.required ? 'required' : ''} placeholder="${safe(field.placeholder || '')}">`;
    return `<label class="field field-wide">${safe(field.label)} ${required}${input}</label>`;
  }).join('');
}
async function loadDefinitions() {
  try {
    state.definitions = await api('/api/definitions');
    const oldCategory = $('#category-select').value;
    $('#category-select').innerHTML = state.definitions.categories.map((item) =>
      `<option value="${safe(definitionKey(item))}">${safe(item.label)}</option>`
    ).join('');
    if (state.definitions.categories.some((item) => definitionKey(item) === oldCategory)) {
      $('#category-select').value = oldCategory;
    }
    renderCategoryFields();
  } catch { /* The built-in category remains available if catalog loading fails. */ }
}
function showForm() { $('#form-error').classList.add('hidden'); $('#new-dialog').showModal(); }

function latestEnabled(records) {
  const latest = new Map();
  for (const item of records || []) {
    if (item.active && (!latest.has(item.id) || latest.get(item.id).version < item.version)) latest.set(item.id, item);
  }
  return [...latest.values()].sort((a,b) => a.label.localeCompare(b.label));
}
function libraryDefault(kind) {
  if (kind === 'icons') return {id:'', label:'', spec:{id:'', label:'', keywords:[], license:'', attribution:'', source:'', svg:''}};
  if (kind === 'blocks') return {id:'', label:'', spec:{id:'', order:Math.min(10000, Math.max(0, ...latestEnabled(state.library?.blocks).map((item) => Number(item.spec?.order) || 0)) + 1), template:'writing-lines',
    settings:{lines:4, line_style:'solid', spacing:'compact', max_prompt_chars:100}}};
  return {id:'', label:'', spec:{description:'',
    blocks:latestEnabled(state.library?.blocks).map(({id,version}) => ({id,version})),
    icons:latestEnabled(state.library?.icons).map(({id,version}) => ({id,version})),
    theme:{heading_color:'#111111', rule_color:'#333333'}}};
}
function libraryDraft() {
  return state.libraryDrafts[state.libraryTab] || libraryDefault(state.libraryTab);
}
function libraryRecordDescription(kind, item) {
  if (kind === 'icons') return `${(item.spec?.keywords || []).join(', ') || 'No keywords'} · ${item.spec?.license || 'License missing'}`;
  if (kind === 'blocks') return `${item.spec?.template || 'Block'} · order ${item.spec?.order ?? '—'}`;
  return `${item.spec?.description || 'Book format'} · ${(item.spec?.blocks || []).length} blocks · ${(item.spec?.icons || []).length} icons`;
}
function librarySettings(template, settings={}) {
  const number = (name, label, min, max, fallback) => `<label class="field">${label}<input data-setting="${name}" type="number" min="${min}" max="${max}" step="1" value="${safe(settings[name] ?? fallback)}" required></label>`;
  const select = (name, label, choices, fallback) => `<label class="field">${label}<select data-setting="${name}">${choices.map((choice) => `<option value="${safe(choice)}" ${settings[name] === choice || (!settings[name] && fallback === choice) ? 'selected' : ''}>${safe(choice.replace('-', ' '))}</option>`).join('')}</select></label>`;
  if (template === 'writing-lines') return number('lines','Writing lines',2,12,4) + select('line_style','Line style',['solid','dashed'],'solid') + select('spacing','Spacing',['compact','comfortable'],'compact') + number('max_prompt_chars','Maximum prompt characters',20,240,100);
  if (template === 'multiple-choice') return number('options','Answer choices',2,5,3) + select('layout','Layout',['stacked','two-column'],'stacked') + number('max_question_chars','Maximum question characters',20,220,100) + number('max_option_chars','Maximum choice characters',10,120,40);
  const icons = latestEnabled(state.library?.icons);
  return `<label class="field">Icon<select data-setting="icon" required><option value="">Choose an icon</option>${icons.map((icon) => `<option value="${safe(icon.id)}" ${settings.icon === icon.id ? 'selected' : ''}>${safe(icon.label)} · v${icon.version}</option>`).join('')}</select></label>` + number('max_icons','Maximum icons on a page',2,12,8) + select('layout','Arrangement',['row','grid'],'grid') + number('max_question_chars','Maximum question characters',20,180,100);
}
function libraryEditor() {
  const kind = state.libraryTab, draft = libraryDraft(), spec = draft.spec || {};
  const common = `<div class="form-grid"><label class="field">ID <small>Lowercase letters, numbers and hyphens. Use the same ID to create a new version.</small><input name="id" value="${safe(draft.id)}" pattern="[a-z][a-z0-9-]*" maxlength="64" required></label><label class="field">Name shown in Studio<input name="label" value="${safe(draft.label)}" maxlength="100" required></label></div>`;
  let fields = '';
  if (kind === 'icons') {
    const licenses = ['LicenseRef-UserOwned','CC0-1.0','CC-BY-4.0','CC-BY-SA-4.0','CC-BY-3.0','CC-BY-SA-3.0','MIT','ISC','Apache-2.0','BSD-2-Clause','BSD-3-Clause','OFL-1.1','Unlicense'];
    fields = `<div class="form-grid library-form-fields"><label class="field field-wide">SVG file<input id="library-svg-file" type="file" accept=".svg,image/svg+xml"><small id="library-svg-name">${spec.svg ? `SVG loaded (${new Blob([spec.svg]).size} bytes). Upload a replacement if needed.` : 'Choose a simple, static SVG with a viewBox. Maximum 64 KiB.'}</small></label><label class="field field-wide">Keywords, separated by commas<input name="keywords" value="${safe((spec.keywords || []).join(', '))}" placeholder="star, reward, counting" required><small>Add 1–16 distinct words to help find this icon.</small></label><label class="field">License identifier<select name="license" required><option value="">Choose a license</option>${licenses.map((license) => `<option value="${safe(license)}" ${spec.license === license ? 'selected' : ''}>${safe(license)}</option>`).join('')}</select><small>Choose a supported identifier. CC-BY and CC-BY-SA licenses need attribution.</small></label><label class="field">Attribution, if required<input name="attribution" value="${safe(spec.attribution || '')}"></label><label class="field field-wide">Source or creator, if known<input name="source" value="${safe(spec.source || '')}"></label></div>`;
  }
  if (kind === 'blocks') fields = `<div class="form-grid library-form-fields"><label class="field">Block template<select id="library-template" name="template"><option value="writing-lines" ${spec.template === 'writing-lines' ? 'selected' : ''}>Writing lines</option><option value="multiple-choice" ${spec.template === 'multiple-choice' ? 'selected' : ''}>Multiple choice</option><option value="icon-count" ${spec.template === 'icon-count' ? 'selected' : ''}>Icon counting</option></select></label><label class="field">Order in prompts<input name="order" type="number" min="0" max="10000" step="1" value="${safe(spec.order ?? 1)}" required></label><div id="library-settings" class="form-grid field-wide">${librarySettings(spec.template || 'writing-lines', spec.settings)}</div></div><p class="muted library-hint">Layouts and answer rules come from reviewed templates. This editor cannot run uploaded HTML, CSS, JavaScript, or Python.</p>`;
  if (kind === 'categories') {
    const refKey = (ref) => `${ref.id}@${ref.version}`;
    const selectedBlocks = new Set((spec.blocks || []).map(refKey));
    const selectedIcons = new Set((spec.icons || []).map(refKey));
    const checks = (items, selected, name) => items.length ? items.map((item) => `<label class="library-check"><input type="checkbox" data-library-ref="${name}" data-ref-id="${safe(item.id)}" value="${safe(refKey(item))}" ${selected.has(refKey(item)) ? 'checked' : ''}><span><strong>${safe(item.label)}</strong><small>${safe(item.id)} · v${item.version}</small></span></label>`).join('') : '<p class="muted">Create and enable one in its Library tab first.</p>';
    const enabledBlocks = (state.library?.blocks || []).filter((item) => item.active);
    const enabledIcons = (state.library?.icons || []).filter((item) => item.active);
    fields = `<div class="library-form-fields"><label class="field field-wide">What is this book format for?<input name="description" value="${safe(spec.description || '')}" maxlength="300" required></label><div class="library-picks"><div><strong>Blocks in this category</strong><div class="library-checks">${checks(enabledBlocks,selectedBlocks,'blocks')}</div></div><div><strong>Icons included</strong><div class="library-checks">${checks(enabledIcons,selectedIcons,'icons')}</div></div></div><div class="form-grid"><label class="field">Heading color<input name="heading_color" type="color" value="${safe(spec.theme?.heading_color || '#111111')}"></label><label class="field">Rule color<input name="rule_color" type="color" value="${safe(spec.theme?.rule_color || '#333333')}"></label></div><p class="muted library-hint">Choose at most one version per ID. Studio checks these blocks, icons and both page sizes in a private scratch PDF before the category can be used.</p></div>`;
  }
  return `<section class="card library-editor"><span class="eyebrow">GUIDED ${safe(kind.slice(0,-1).toUpperCase())} DESIGNER</span><h2>${draft.id ? 'New version of ' + safe(draft.id) : 'Create a ' + safe(kind.slice(0,-1))}</h2><p>Saving creates an immutable version. Existing books stay pinned to their definitions.</p><form id="library-form">${common}${fields}<div class="button-row"><button class="button button-primary" type="submit">Validate, test & activate</button><button class="button" id="library-clear" type="button">Start new</button></div></form></section>`;
}
function renderLibrary() {
  if (!state.libraryOpen) return;
  const labels = {icons:'Icons', blocks:'Blocks', categories:'Categories'};
  const kind = state.libraryTab, items = state.library?.[kind] || [];
  $('#main').innerHTML = `<div class="hero"><div class="hero-copy"><span class="eyebrow">YOUR VERSIONED DESIGN LIBRARY</span><h1>Guided Library</h1><p class="lead">Build from safe layouts, printable icons, and whole-book formats. New versions never alter your existing books.</p></div><div class="hero-actions"><button class="button" id="library-refresh" type="button">↻ Refresh</button></div></div><div class="library-tabs" role="tablist" aria-label="Library items">${Object.entries(labels).map(([key,label]) => `<button type="button" class="button ${key === kind ? 'active' : ''}" data-library-tab="${key}" role="tab" aria-selected="${key === kind}">${label}</button>`).join('')}</div><div id="library-error" class="notice notice-error ${state.libraryError ? '' : 'hidden'}" role="alert">${safe(state.libraryError)}</div><div id="library-notice" class="notice notice-success ${state.libraryNotice ? '' : 'hidden'}" role="status">${safe(state.libraryNotice)}</div><div class="library-grid"><section class="card library-list"><h2>${labels[kind]}</h2><p>${kind === 'categories' ? 'Only active categories appear when creating a new book.' : 'Disabling hides a version from new designs; it does not damage books already using it.'}</p>${items.length ? items.map((item) => `<article class="library-item"><div><strong>${safe(item.label)} <span class="library-version">v${item.version}</span></strong><small>${safe(item.id)} · ${item.active ? 'Active' : item.enabled ? 'Needs retest' : 'Disabled'}</small><p>${safe(libraryRecordDescription(kind,item))}</p></div><div class="button-row"><button class="button button-small" type="button" data-library-clone="${safe(item.id)}@${item.version}">Clone as new version</button><button class="button button-small" type="button" data-library-enable="${safe(item.id)}@${item.version}">${item.active ? 'Disable' : item.enabled ? 'Retest & activate' : 'Test & enable'}</button><button class="button button-small button-danger" type="button" data-library-remove="${safe(item.id)}@${item.version}">Remove</button></div></article>`).join('') : '<p class="muted">Nothing here yet. Use the designer to add your first item.</p>'}</section>${libraryEditor()}</div>`;
  renderSidebar();
  document.querySelectorAll('[data-library-tab]').forEach((button) => button.addEventListener('click', () => {
    state.libraryTab = button.dataset.libraryTab; state.libraryError = ''; state.libraryNotice = ''; renderLibrary();
  }));
  $('#library-refresh').addEventListener('click', loadLibrary);
  $('#library-clear').addEventListener('click', () => { state.libraryDrafts[kind] = null; state.libraryError = ''; renderLibrary(); });
  $('#library-form').addEventListener('submit', saveLibraryItem);
  $('#library-template')?.addEventListener('change', (event) => {
    $('#library-settings').innerHTML = librarySettings(event.target.value);
  });
  document.querySelectorAll('[data-library-ref]').forEach((input) => input.addEventListener('change', () => {
    if (!input.checked) return;
    document.querySelectorAll(`[data-library-ref="${input.dataset.libraryRef}"]`).forEach((peer) => {
      if (peer !== input && peer.dataset.refId === input.dataset.refId) peer.checked = false;
    });
  }));
  $('#library-svg-file')?.addEventListener('change', async (event) => {
    const file = event.target.files?.[0]; if (!file) return;
    if (file.size > 65536) { libraryFailure('SVG is too large. Choose a file under 64 KiB.'); return; }
    try {
      const draft = libraryDraft(); draft.spec.svg = await file.text();
      state.libraryDrafts.icons = draft;
      $('#library-svg-name').textContent = `${file.name} loaded (${file.size} bytes). It will be checked when you save.`;
      state.libraryError = ''; $('#library-error').classList.add('hidden');
    } catch { libraryFailure('Could not read that SVG file. Choose another file.'); }
  });
  document.querySelectorAll('[data-library-clone]').forEach((button) => button.addEventListener('click', () => {
    const item = items.find((entry) => definitionKey(entry) === button.dataset.libraryClone);
    if (!item) return;
    state.libraryDrafts[kind] = {id:item.id, label:item.label, spec:JSON.parse(JSON.stringify(item.spec))};
    state.libraryError = ''; state.libraryNotice = `Editing a new version of ${item.label}. The old version is protected.`;
    renderLibrary(); $('#library-form input[name="label"]')?.focus();
  }));
  document.querySelectorAll('[data-library-enable]').forEach((button) => button.addEventListener('click', async () => {
    const item = items.find((entry) => definitionKey(entry) === button.dataset.libraryEnable);
    if (!item) return;
    button.disabled = true; state.libraryError = '';
    try {
      const activate = !item.active;
      await api(`/api/library/${kind}/${encodeURIComponent(item.id)}/${item.version}/enabled`, {method:'POST', body:JSON.stringify({enabled:activate})});
      state.libraryNotice = `${item.label} v${item.version} ${activate ? 'tested and activated' : 'disabled'}. Existing books are unchanged.`;
      await loadLibrary(); await loadDefinitions();
    } catch (error) { libraryFailure(error.message); button.disabled = false; }
  }));
  document.querySelectorAll('[data-library-remove]').forEach((button) => button.addEventListener('click', async () => {
    const item = items.find((entry) => definitionKey(entry) === button.dataset.libraryRemove);
    if (!item || !confirm(`Remove ${item.label} v${item.version}? Studio will refuse if a book or category still needs it.`)) return;
    button.disabled = true; state.libraryError = '';
    try {
      await api(`/api/library/${kind}/${encodeURIComponent(item.id)}/${item.version}`, {method:'DELETE'});
      state.libraryNotice = `${item.label} v${item.version} removed from the Library.`;
      await loadLibrary(); await loadDefinitions();
    } catch (error) { libraryFailure(error.message); button.disabled = false; }
  }));
}
function libraryFailure(message) {
  state.libraryError = message;
  const box = $('#library-error'); if (box) { box.textContent = message; box.classList.remove('hidden'); }
}
async function loadLibrary() {
  try {
    state.library = await api('/api/library');
    const diagnostics = Object.entries(state.library?.diagnostics || {})
      .map(([name, message]) => `${name}: ${message}`);
    state.libraryError = diagnostics.join(' ');
    renderLibrary();
  }
  catch (error) { libraryFailure(error.message); }
}
async function openLibrary() {
  state.libraryOpen = true; state.libraryNotice = ''; state.libraryError = '';
  renderSidebar();
  if (state.library) renderLibrary();
  else $('#main').innerHTML = '<div class="card library-loading">Opening the Guided Library…</div>';
  await loadLibrary();
}
function libraryChecked(name) {
  return [...document.querySelectorAll(`[data-library-ref="${name}"]:checked`)].map((input) => {
    const [id, version] = input.value.split('@'); return {id, version:Number(version)};
  });
}
async function saveLibraryItem(event) {
  event.preventDefault();
  const form = event.currentTarget; if (!form.reportValidity()) return;
  const kind = state.libraryTab, id = form.elements.namedItem('id').value.trim();
  const label = form.elements.namedItem('label').value.trim();
  let spec;
  if (kind === 'icons') {
    const svg = libraryDraft().spec.svg;
    if (!svg) { libraryFailure('Upload an SVG file first.'); return; }
    spec = {id, label, keywords:form.elements.namedItem('keywords').value.split(',').map((value) => value.trim()).filter(Boolean),
      license:form.elements.namedItem('license').value.trim(), attribution:form.elements.namedItem('attribution').value.trim(),
      source:form.elements.namedItem('source').value.trim(), svg};
  } else if (kind === 'blocks') {
    const settings = {};
    form.querySelectorAll('[data-setting]').forEach((field) => { settings[field.dataset.setting] = field.type === 'number' ? Number(field.value) : field.value; });
    spec = {id, order:Number(form.elements.namedItem('order').value), template:form.elements.namedItem('template').value, settings};
  } else {
    spec = {description:form.elements.namedItem('description').value.trim(), blocks:libraryChecked('blocks'),
      icons:libraryChecked('icons'), theme:{heading_color:form.elements.namedItem('heading_color').value,
        rule_color:form.elements.namedItem('rule_color').value}};
    if (!spec.blocks.length) { libraryFailure('Choose at least one enabled block for this category.'); return; }
  }
  const button = form.querySelector('[type="submit"]'); button.disabled = true;
  button.textContent = kind === 'categories' ? 'Testing both page sizes and the scratch PDF…' : 'Checking definition…';
  state.libraryError = ''; state.libraryNotice = '';
  try {
    await api(`/api/library/${kind}`, {method:'POST', body:JSON.stringify({id,label,spec})});
    state.libraryDrafts[kind] = null;
    state.libraryNotice = `${label} passed validation and is active. Existing books are unchanged.`;
    await loadLibrary(); await loadDefinitions();
  } catch (error) { libraryFailure(error.message); button.disabled = false; button.textContent = 'Validate, test & activate'; }
}
function showForkForm() {
  const categories = (state.definitions?.categories || []).filter((item) => item.id !== 'legacy-workbook');
  $('#fork-category').innerHTML = categories.map((item) => `<option value="${safe(definitionKey(item))}">${safe(item.label)} · v${item.version}</option>`).join('');
  const error = $('#fork-error'); error.classList.add('hidden');
  if (!categories.length) { error.textContent = 'Create and enable a Guided Library category first.'; error.classList.remove('hidden'); }
  $('#fork-form [type="submit"]').disabled = !categories.length;
  $('#fork-dialog').showModal();
}

$('#new-book').addEventListener('click', showForm);
$('#open-library').addEventListener('click', openLibrary);
$('#close-fork-dialog').addEventListener('click', () => $('#fork-dialog').close());
$('#cancel-fork-dialog').addEventListener('click', () => $('#fork-dialog').close());
$('#fork-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!state.current?.id) return;
  const [category_id, version] = $('#fork-category').value.split('@');
  const button = $('#fork-form [type="submit"]'); button.disabled = true;
  try {
    const project = await api(`/api/projects/${encodeURIComponent(state.current.id)}/fork`,
      {method:'POST', body:JSON.stringify({category_id, category_version:Number(version)})});
    $('#fork-dialog').close(); await refreshProjects(project.id); await openProject(project.id);
    toast('Protected copy created. Plan and fill its pages for the new category.');
  } catch (error) { const box = $('#fork-error'); box.textContent = error.message; box.classList.remove('hidden'); }
  finally { button.disabled = false; }
});
$('#quit-studio').addEventListener('click', async () => {
  if (state.generationJob && !confirm('An automatic run is still active. Quit Studio now? Accepted steps are saved, but the current request may be interrupted.')) return;
  try { await api('/api/quit', {method:'POST'}); } catch {}
  $('#main').innerHTML = '<div class="welcome card"><h1>Studio is closed.</h1><p class="lead">Your accepted answers and PDFs are saved on this PC. Use the launcher whenever you want to continue.</p></div>';
  toast('Workbook Studio closed.');
});
$('#close-dialog').addEventListener('click', () => $('#new-dialog').close());
$('#cancel-dialog').addEventListener('click', () => $('#new-dialog').close());
$('#close-key-dialog').addEventListener('click', closeKeyForm);
$('#cancel-key-dialog').addEventListener('click', closeKeyForm);
$('#key-dialog').addEventListener('close', () => $('#key-form').reset());
$('#key-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  if (!form.reportValidity()) return;
  const key = form.elements.namedItem('key').value.trim();
  const button = form.querySelector('[type="submit"]'); button.disabled = true;
  try {
    await api('/api/settings/anthropic-key', {method:'POST', body:JSON.stringify({key})});
    state.keyConfigured = true; state.keyStatusError = '';
    closeKeyForm();
    toast('API key saved securely on this PC.');
    if (state.current?.generation_mode === 'api') renderProject();
  } catch (error) {
    const box = $('#key-error'); box.textContent = error.message; box.classList.remove('hidden');
  } finally { button.disabled = false; }
});
$('#generation-mode').addEventListener('change', (event) => {
  $('#generation-help').textContent = event.target.value === 'api' ?
    'Uses your own Anthropic API key. You can still copy and paste answers manually. API use may incur charges.' :
    'No API key is needed for copy & paste.';
});
$('#category-select').addEventListener('change', renderCategoryFields);
$('#book-form').elements.namedItem('year').value = new Date().getFullYear();
$('#book-form').addEventListener('submit', async (event) => {
  event.preventDefault(); const form = event.currentTarget;
  if (!form.reportValidity()) return;
  const values = Object.fromEntries(new FormData(form));
  values.pages = Number(values.pages); values.year = Number(values.year);
  [values.category_id, values.category_version] = values.category_id.split('@');
  [values.style_id, values.style_version] = values.style_id.split('@');
  values.category_version = Number(values.category_version);
  values.style_version = Number(values.style_version);
  values.details = {};
  form.querySelectorAll('[data-detail-field]').forEach((field) => {
    if (field.value !== '') values.details[field.dataset.detailField] =
      field.type === 'number' ? Number(field.value) : field.value;
  });
  const submit = form.querySelector('[type="submit"]'); submit.disabled = true;
  try {
    const project = await api('/api/projects', {method:'POST', body:JSON.stringify(values)});
    $('#new-dialog').close(); form.reset(); form.elements.namedItem('year').value = new Date().getFullYear();
    renderCategoryFields();
    $('#generation-help').textContent = 'No API key is needed for copy & paste.';
    await refreshProjects(project.id); await openProject(project.id);
    toast(project.generation_mode === 'api' ? 'Workbook created. Set up your API key to start, or use the manual prompts.' : 'Workbook created. Start with a prompt when you are ready.');
  } catch (error) { const box = $('#form-error'); box.textContent = error.message; box.classList.remove('hidden'); }
  finally { submit.disabled = false; }
});

(async () => {
  try {
    const session = await api('/api/session'); state.token = session.token;
    await loadDefinitions();
    await refreshProjects();
    const requested = new URLSearchParams(location.search).get('project');
    if (requested) await openProject(requested); else welcome();
  } catch (error) { $('#main').innerHTML = `<div class="notice notice-error">${safe(error.message)}</div>`; }
})();
