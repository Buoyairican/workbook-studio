const state = {
  versionGroups: {}, versionPick: {},
  token: '', projects: [], current: null, openStage: null, batch: 1, job: null,
  generationJob: null, generationPolling: false, generationProgress: null,
  generationNotice: '', keyConfigured: null, keyStatusError: '', definitions: null,
  repair: null, repairError: '', repairBatch: null, repairDraft: '',
  repairNotice: '', repairFormError: '', buildNotice: '',
  libraryOpen: false, library: null, libraryTab: 'icons', libraryError: '',
  libraryNotice: '', libraryDrafts: {icons:null, blocks:null, categories:null},
  libraryImageTab: 'icons', libraryBulkIcons: [], libraryBulkPictures: [],
  blockLabPrompt: '', blockLabPackage: '',
  formatV2Wizard: {step:1, draft:null},
  activity: [], activityTimer: null, librarySearch: {},
  iconMaker: {name:'', subject:'', prompt:'', svg:''}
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
  if (options.body && !options.raw) headers['Content-Type'] = 'application/json';
  const requestOptions = {...options, headers, cache:'no-store'};
  delete requestOptions.raw; delete requestOptions.retried;
  if (options.method === 'POST' && path.startsWith('/api/library/') && !options.retried) watchActivity();
  let response;
  try { response = await fetch(path, requestOptions); }
  catch { throw new Error('Cannot reach Workbook Studio. Check that the local app is still running.'); }
  let data;
  try { data = await response.json(); } catch { data = {}; }
  if (response.status === 403 && headers['X-Studio-Token'] !== undefined && !options.retried) {
    // Studio was restarted while this window stayed open: pick up the new
    // session and try once more instead of failing every button.
    try {
      const session = await (await fetch('/api/session', {cache:'no-store'})).json();
      if (session.token && session.token !== state.token) {
        state.token = session.token;
        return api(path, {...options, retried:true});
      }
    } catch { /* fall through to the normal error */ }
  }
  if (!response.ok) {
    if (response.status === 405 || (response.status === 404 && data.detail === 'Not Found')) {
      // The page was updated but Studio's program still runs the old version.
      const outdated = new Error('Studio needs a restart to finish its update. Click Quit Studio at the bottom left, then open Studio again.');
      outdated.status = response.status; throw outdated;
    }
    const error = data.error || {};
    if (error.code === 'library_task_running') setTimeout(refreshActivity, 0);
    const headline = error.message || data.detail || '';
    // The server often repeats the reason in the details; show each line once.
    const detail = Array.isArray(error.details) ? [...new Set(error.details.filter(Boolean))].filter((line) => !headline.includes(line)).join('\n') : '';
    const failure = new Error((headline || 'Something went wrong.') + (detail ? '\n' + detail : ''));
    failure.status = response.status; failure.code = error.code;
    throw failure;
  }
  return data;
}

function toast(message, ms = 3500) {
  const element = $('#toast'); element.textContent = message; element.classList.remove('hidden');
  clearTimeout(toast.timer); toast.timer = setTimeout(() => element.classList.add('hidden'), ms);
}

function bookState(project) {
  if (!project.managed) return ['readonly', 'Read-only'];
  return project.latest_pdf ? ['ready', 'PDF ready'] : ['progress', 'In progress'];
}
function bookDate(value) {
  const date = value ? new Date(value) : null;
  return date && !isNaN(date) ? date.toLocaleDateString(undefined, {day:'numeric', month:'short', year:'numeric'}) : '';
}
function renderSidebar() {
  $('#book-count').textContent = state.projects.length;
  $('#project-search-box').classList.toggle('hidden', state.projects.length < 2);
  const query = (state.projectSearch || '').trim().toLowerCase();
  const shown = state.projects.filter((project) => !query || `${project.title} ${project.author || ''}`.toLowerCase().includes(query));
  $('#project-list').innerHTML = shown.map((project) => {
    const [kind, label] = bookState(project), date = bookDate(project.created);
    return `<button class="project-link ${state.current?.id === project.id ? 'active' : ''}" data-project="${safe(project.id)}" type="button" title="${safe(project.title)}">
      <strong>${safe(project.title)}</strong><span class="project-meta"><em class="book-state book-state-${kind}">${label}</em>${date ? `<time>${safe(date)}</time>` : ''}</span>
    </button>`;
  }).join('') || (query ? `<p class="muted project-empty">No book matches “${safe(state.projectSearch.trim())}”.</p>` : '');
  document.querySelectorAll('[data-project]').forEach((button) => {
    button.addEventListener('click', () => openProject(button.dataset.project));
    button.addEventListener('contextmenu', (event) => { event.preventDefault(); showBookMenu(button.dataset.project, event.clientX, event.clientY); });
  });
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

function apiUsageText(usage) {
  const inputTokens = Number.isFinite(usage?.input_tokens) ? usage.input_tokens : null;
  const outputTokens = Number.isFinite(usage?.output_tokens) ? usage.output_tokens : null;
  return inputTokens !== null || outputTokens !== null ?
    `API usage: ${inputTokens ?? 0} input tokens · ${outputTokens ?? 0} output tokens` : '';
}

function automaticPanel(project) {
  if (!project.managed || project.generation_mode !== 'api') return '';
  const running = !!state.generationJob && state.generationJob.projectId === project.id;
  const keyMessage = state.keyStatusError || (state.keyConfigured === null ? 'Checking API key…' :
    state.keyConfigured ? `Using ${aiPreset(state.ai?.provider)?.label || 'your API key'}${state.ai?.provider && state.ai.provider !== 'anthropic' ? ` · ${state.ai.model}` : ''}` : 'Add an API key to start automatic generation');
  const progress = state.generationProgress;
  const complete = progress && Number.isFinite(progress.completed) ? progress.completed : null;
  const total = progress && Number.isFinite(progress.total) ? progress.total : null;
  const fraction = complete !== null && total > 0 ? Math.max(3, Math.min(100, Math.round(100 * complete / total))) : 8;
  const count = complete !== null && total > 0 ? `${complete} of ${total} steps` : '';
  const usageText = apiUsageText(progress?.usage);
  return `<section class="automatic-card card" aria-label="Automatic generation">
    <div class="automatic-heading"><div><span class="eyebrow">AUTOMATIC GENERATION</span><h2>Generate this book with the API</h2><p>Studio saves each checked answer as it goes. If you stop, you can resume from the next unfinished step—or use the manual prompts below.</p></div><span class="key-badge ${state.keyConfigured ? 'ready' : ''}">${safe(keyMessage)}</span></div>
    <div class="button-row"><button class="button button-primary" id="start-automatic" type="button" ${running || state.job || !state.keyConfigured ? 'disabled' : ''}>${project.latest_pdf ? 'Resume any unfinished steps' : 'Start or resume whole book'}</button><button class="button" id="configure-api-key" type="button">${state.keyConfigured ? 'Change AI or key' : 'Set up API key'}</button>${running ? '<button class="button" id="cancel-automatic" type="button">Stop after current request</button>' : ''}</div>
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
  const pdf = project.latest_pdf ? `<div class="download-card card"><span class="eyebrow">PRINT FILE READY</span><h3>Your PDF is ready</h3><p>A verified copy is saved on this PC. When you make a new PDF, it replaces this one once it passes every print check.</p><div class="button-row"><a class="button button-primary button-link" href="/api/projects/${encodeURIComponent(project.id)}/pdf">Download PDF ↓</a><a class="button button-link" href="/api/projects/${encodeURIComponent(project.id)}/preview-inline" target="_blank" rel="noopener noreferrer">Preview pages ↗</a><button class="button" id="open-output-folder" type="button">Open output folder</button></div></div>` : '';
  const meta = [project.author ? `by ${project.author}` : '', project.generation_mode === 'api' ? 'Automatic API' : project.managed ? 'ChatGPT copy & paste' : 'Existing book · read only',
    content?.total ? `${content.completed || 0} of ${content.total} batches written` : ''].filter(Boolean);
  const titleNeeded = project.managed && state.titlePdf?.required && !state.titlePdf.uploaded
    ? '<div class="notice notice-info title-needed">The print PDF needs this book\'s title page. <button class="link-button" id="jump-title" type="button">Upload it ↓</button></div>' : '';
  const settings = project.managed && (titlePanel(project) || promisesPanel(project))
    ? `<div class="section-heading settings-heading"><h2>Book settings</h2><span class="muted">Title page and promises</span></div>${titlePanel(project)}${promisesPanel(project)}` : '';
  $('#main').innerHTML = `<div class="book-head"><div class="book-head-copy"><span class="eyebrow">${project.managed ? 'WORKBOOK' : 'EXISTING WORKBOOK · READ ONLY'}</span><h1>${safe(project.title)}</h1><p class="book-meta">${meta.map(safe).join(' · ')}</p></div><div class="hero-actions">${project.managed ? '<button class="button button-small" id="fork-book" type="button">Fork this book</button>' : ''}<button class="button button-small" id="refresh-project" type="button">↻ Refresh</button></div></div>
    ${stepper(project)}${titleNeeded}
    ${activityCheckPanel(project)}${carriedPanel(project)}${pdf}${automaticPanel(project)}
    <div class="timeline">${stages.map((stage, index) => stageCard(stage, index, project.managed)).join('')}</div>
    ${editPanel(project)}${settings}`;
  $('#jump-title')?.addEventListener('click', () => $('.title-pdf-card')?.scrollIntoView({behavior:'smooth', block:'center'}));
  document.querySelectorAll('[data-jump]').forEach((button) => button.addEventListener('click', () => toggleStage(button.dataset.jump)));
  $('#refresh-project').addEventListener('click', () => openProject(project.id));
  $('#title-pdf-file')?.addEventListener('change', (event) => uploadTitlePdf(event.target.files?.[0]));
  $('#fork-book')?.addEventListener('click', showForkForm);
  $('#promises-save')?.addEventListener('click', savePromises);
  $('#copy-activity-check')?.addEventListener('click', (event) => copyText(event.currentTarget.dataset.message,
    'Copied. Paste it into Claude.', 'Could not copy. Select the list and copy it by hand.'));
  bindEditPanel();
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

function carriedPanel(project) {
  const report = state.carried;
  if (!project.managed || !report) return '';
  const done = project.completed_batches || [];
  const again = (report.write_again || []).filter((item) => !done.includes(item.batch));
  if (!again.length && report.plan) return '';
  const lines = !report.plan ? `<li class="promise-short">The page plan could not be kept: ${safe(report.plan_reason || '')}</li>` :
    again.map((item) => `<li class="promise-short"><strong>Batch ${item.batch}</strong>: ${safe(item.reason)}</li>`).join('');
  return `<section class="activity-check-card card carried-card"><span class="eyebrow">PAGES KEPT FROM “${safe(report.from)}”</span><h3>${again.length ? `${again.length} ${again.length === 1 ? 'batch needs' : 'batches need'} writing again` : 'Write the page plan again'}</h3><p>${(report.kept || []).length} ${(report.kept || []).length === 1 ? 'batch was' : 'batches were'} kept and checked with the new version. The new version refused these, so write them again in <strong>Fill the content pages</strong>:</p><ul class="promise-list">${lines}</ul></section>`;
}
function activityCheckPanel(project) {
  const problems = state.activityCheck || [];
  if (!project.managed || !problems.length) return '';
  const message = `These activities in my Workbook Studio Book Format fail Studio's activity check. Please fix each block so its examples pass, and give me the updated block codes:\n${problems.map((item) => `- ${item.label} (${item.block}): ${item.problem}`).join('\n')}`;
  return `<section class="activity-check-card card" role="alert"><span class="eyebrow">ACTIVITY CHECK</span><h3>⚠ ${problems.length === 1 ? '1 activity' : `${problems.length} activities`} in this format will be refused</h3><p>Studio tried each activity's own example the way it will check your pages, and these fail. Fix them before writing this book, or every batch that uses them will be refused.</p><ul class="promise-list">${problems.map((item) => `<li class="promise-short"><strong>${safe(item.label)}</strong>: ${safe(item.problem)}</li>`).join('')}</ul><p>To fix: copy this message to Claude, update the blocks in Library → Blocks, then make a new version of the Book Format and fork this book onto it.</p><div class="button-row"><button class="button" id="copy-activity-check" type="button" data-message="${safe(message)}">Copy message for Claude</button></div></section>`;
}
function promisesPanel(project) {
  const status = state.promises;
  if (!project.managed || !status?.supported) return '';
  const rows = (status.report || []).map((item) => {
    const label = `${item.count} × ${safe(item.text.split(':')[0].replace(/^\s*\d+\s*[x×*]?\s*/i, ''))}`;
    if (item.reserved === null) return `<li>${label} · pages are reserved once the page plan is saved</li>`;
    if (item.reserved >= item.count) return `<li class="promise-ok">✓ ${label} · ${item.reserved} slots reserved (pages ${safe(item.pages.join(', '))})</li>`;
    return `<li class="promise-short">⚠ ${label} · only ${item.reserved} of ${item.count}: the page plan has only ${item.reserved} ${item.reserved === 1 ? 'slot' : 'slots'} for this activity${item.phase ? ` in ${safe(item.phase)}` : ''}. Lower the number, or add this activity to more of the Book Format.</li>`;
  }).join('');
  const example = `10 x ${status.activities?.[0] || 'Choice Question'}: what each one must be`;
  return `<section class="promises-card card"><span class="eyebrow">BOOK PROMISES</span><h3>What does this book promise?</h3><p>List what the book's listing promises, one per line: <code>${safe(example)}</code>. Add a phase in brackets to keep it there: <code>8 x ${safe(status.activities?.[1] || 'Classic: Read Passage')} [${safe(status.phases?.[status.phases.length - 1] || 'Review')}]: what each one must be</code>. Studio reserves those pages and tells ChatGPT exactly which items must deliver each promise.</p><label class="field field-wide">Promises<textarea id="promises-text" rows="4" placeholder="${safe(example)}">${safe(status.text || '')}</textarea><small>Activities in this format: ${safe((status.activities || []).join(', '))}. Phases: ${safe((status.phases || []).join(', '))}.</small></label><div class="button-row"><button class="button" id="promises-save" type="button">Save promises</button></div>${rows ? `<ul class="promise-list">${rows}</ul>` : ''}</section>`;
}
async function savePromises() {
  const project = state.current; if (!project) return;
  try {
    state.promises = await api(`/api/projects/${encodeURIComponent(project.id)}/promises`, {method:'POST', body:JSON.stringify({text:$('#promises-text').value})});
    renderProject(); toast('Promises saved. The next content prompts include them.');
  } catch (error) {
    state.lastAction = '#promises-save';
    state.inlineError = {selector:'#promises-save', message:error.message, kind:'error'};
    placeInlineMessage();
  }
}

const TRIM_LABELS = {'6x9':'6 × 9 inches', '8.5x11':'8.5 × 11 inches'};
function titlePanel(project) {
  const status = state.titlePdf;
  if (!project.managed || !status?.required) return '';
  const size = TRIM_LABELS[status.trim] || status.trim;
  const rules = `One page, exactly ${safe(size)} (this book's page size), with all fonts embedded. Studio puts a blank page after it and a blank page at the end of the book.`;
  const picker = `<div class="button-row"><input id="title-pdf-file" type="file" accept=".pdf,application/pdf" class="hidden"><label class="button ${status.uploaded ? '' : 'button-primary'}" for="title-pdf-file" id="title-pdf-choose">${status.uploaded ? 'Replace title page' : 'Upload title page PDF'}</label>${status.uploaded ? `<a class="button button-link" href="/api/projects/${encodeURIComponent(project.id)}/title-pdf/file" target="_blank" rel="noopener noreferrer">View title page ↗</a>` : ''}</div>`;
  return status.uploaded
    ? `<section class="title-pdf-card card title-pdf-ready"><span class="eyebrow">TITLE PAGE</span><h3>✓ Title page uploaded</h3><p>${rules}</p>${picker}</section>`
    : `<section class="title-pdf-card card title-pdf-missing"><span class="eyebrow">TITLE PAGE · REQUIRED</span><h3>Upload this book's title page</h3><p>The first page of the book is your own PDF. ${rules}</p>${picker}</section>`;
}
async function uploadTitlePdf(file) {
  const project = state.current; if (!project || !file) return;
  const label = $('#title-pdf-choose'); if (label) label.textContent = 'Checking the title page…';
  try {
    if (file.size > 20 * 1024 * 1024) throw new Error(`This PDF is ${(file.size / 1048576).toFixed(1)} MB; a title page can be at most 20 MB. Export it again with smaller pictures.`);
    state.titlePdf = await api(`/api/projects/${encodeURIComponent(project.id)}/title-pdf`, {method:'POST', body:file, raw:true});
    state.current = await api(`/api/projects/${encodeURIComponent(project.id)}`);
    renderProject();
    toast('Title page saved. It will be the first page of the PDF.');
  } catch (error) {
    renderProject();
    state.lastAction = '#title-pdf-choose';
    state.inlineError = {selector:'#title-pdf-choose', message:error.message, kind:'error'};
    placeInlineMessage();
  }
}
function stageCard(stage, index, managed) {
  const expandable = stageOpens(stage, managed);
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
  const forBatch = stage.stage === 'content' ? ` for batch ${state.batch}` : '';
  const saved = `<p class="muted">${selectedDone ? `Batch ${state.batch} is saved.${pageEdit.overview?.supported ? ' To change its pages, use Edit pages below.' : ''}` : 'This answer has been accepted and is protected from accidental changes.'}</p>`;
  return `${apiMode ? `<div class="api-stage-action"><div><strong>Automatic option</strong><p>Use your API key for this step, or continue with ChatGPT and paste the answer yourself.</p></div><button class="button button-primary button-small" data-generate="${stage.stage}" type="button" ${canGenerate && state.keyConfigured ? '' : 'disabled'}>${generateLabel}</button></div>` : ''}
    ${batchTabs}<div class="work-grid">
      <div class="work-step"><div class="work-step-head"><span class="work-num">1</span><strong>Copy the prompt${safe(forBatch)}</strong></div><p>Paste it into ChatGPT and ask for JSON only.</p>
        <div class="button-row"><button class="button button-primary button-small" data-copy="${stage.stage}" type="button">Copy prompt</button><a class="button button-small button-link" href="https://chatgpt.com/" target="_blank" rel="noopener noreferrer">Open ChatGPT ↗</a><button class="button button-small button-quiet" data-save-prompt="${stage.stage}" type="button">Save prompt</button></div>
        <label class="editor-label" for="prompt-${stage.stage}">The prompt</label><textarea class="prompt-box" id="prompt-${stage.stage}" readonly placeholder="Loading your prompt…"></textarea></div>
      <div class="work-step"><div class="work-step-head"><span class="work-num">2</span><strong>Paste ChatGPT’s answer</strong></div>
        ${canAnswer ? `<p>Studio checks it and saves it. If anything needs fixing, you see exactly what to change.</p><label class="editor-label visually-hidden" for="answer-${stage.stage}">Paste ChatGPT’s JSON answer</label><textarea class="answer-box" id="answer-${stage.stage}" spellcheck="false" placeholder="Paste the JSON answer here (a single JSON code block is fine)…"></textarea><div class="button-row"><button class="button button-primary button-small" data-save="${stage.stage}" type="button" ${generationRunning ? 'disabled' : ''}>Check & save answer</button><label class="button button-small button-quiet" for="file-${stage.stage}">Load a JSON file</label><input id="file-${stage.stage}" data-file="${stage.stage}" type="file" accept=".json,.txt,application/json" class="hidden"></div>${generationRunning ? '<p class="muted">Saving manual answers is paused while automatic generation is running.</p>' : ''}` : saved}
        <div class="notice notice-error hidden" id="error-${stage.stage}" role="alert"></div></div>
    </div>`;
}

function buildBody(stage) {
  const running = !!state.job || (!!state.generationJob && state.generationJob.projectId === state.current.id);
  return `<div class="instruction"><strong>Final quality check</strong>Studio rechecks all JSON, fits the layout, exports a PDF, and checks the page count, trim, fonts, and print margins. Your current PDF stays until the new one passes every check, then the new one replaces it.</div>
    ${repairBody(running)}
    ${state.titlePdf?.required && !state.titlePdf.uploaded ? '<div class="notice notice-info">Upload the title page PDF first: use the Title page card under Book settings below.</div>' : ''}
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
    // Books made with a Book Format have no saved-batch repair: nothing to show.
    state.repairError = error.code === 'unsupported_repair' ? '' :
      `Could not check whether any pages need revision. Refresh this project to try again. ${error.message}`;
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

const STEP_NAMES = {details:'Details', blocks:'Blocks', plan:'Plan', intro:'Intro', content:'Pages', build:'PDF'};
function stageOpens(stage, managed) {
  return managed && stage.stage !== 'details' && !['locked', 'skipped'].includes(stage.state);
}
// The step to work on now: the first one ready or needing attention.
function currentStage(project) {
  const next = project.stages.find((stage) => ['ready', 'error'].includes(stage.state) && stageOpens(stage, project.managed));
  return next ? next.stage : null;
}
function stepper(project) {
  const chips = project.stages.map((stage, index) => {
    const opens = stageOpens(stage, project.managed);
    const count = stage.stage === 'content' && stage.total ? ` <small>${stage.completed || 0}/${stage.total}</small>` : '';
    return `<button class="step-chip ${stage.state} ${state.openStage === stage.stage ? 'current' : ''}" type="button" ${opens ? `data-jump="${stage.stage}"` : 'disabled'} title="${safe(titleFor[stage.stage])}"><span class="step-dot">${stage.state === 'complete' ? '✓' : index + 1}</span>${safe(STEP_NAMES[stage.stage] || titleFor[stage.stage])}${count}</button>`;
  });
  return `<nav class="stepper" aria-label="Book steps">${chips.join('<i class="step-line" aria-hidden="true"></i>')}</nav>`;
}
function toggleStage(name) {
  state.openStage = name;
  renderProject();
  $('#stage-' + name)?.scrollIntoView({behavior:'smooth', block:'start'});
}

async function hydrateStage(name) {
  const project = state.current;
  const selectedBatch = state.batch;
  const promptElement = $('#prompt-' + name);
  const stage = project.stages.find((item) => item.stage === name);
  if (!stage || !$('#body-' + name)) return;
  if (name === 'build') {
    buildButton()?.addEventListener('click', () => {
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
  element.scrollIntoView({block:'nearest', behavior:'smooth'});
  if (name === 'build' || !$('#answer-' + name)?.value.trim()) return;
  const button = document.createElement('button'); button.type = 'button';
  button.className = 'button button-small'; button.style.marginTop = '10px';
  button.textContent = 'Copy a correction request';
  button.addEventListener('click', () => {
    const correction = `Please correct your previous JSON answer. These checks failed:\n${message}\n\nReturn the COMPLETE corrected JSON only, with no prose.\n\nOriginal instructions:\n${$('#prompt-' + name).value}\n\nYour previous answer:\n${$('#answer-' + name).value}`;
    copyText(correction, 'Correction request copied. Paste it into ChatGPT.', 'Clipboard access failed. Copy the error message and ask ChatGPT to correct its JSON.');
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
    let next = null;
    if (name === 'content') {
      const done = state.current.completed_batches || [];
      next = Array.from({length:state.current.stages.find(s => s.stage === 'content').total},(_,i)=>i+1).find(n => !done.includes(n));
      if (next && state.batch === selectedBatch) state.batch = next;
    }
    if (!next && state.openStage === name) state.openStage = currentStage(state.current) || name;
    renderProject();
    $('#stage-' + state.openStage)?.scrollIntoView({behavior:'smooth', block:'start'});
  } catch (error) {
    showError(name, error.message);
    if (error.code === 'saved_followup_failed') { await refreshProjects(project.id); renderProject(); }
    else { button.disabled = false; button.textContent = 'Check & save answer'; }
  }
}

async function loadKeyStatus() {
  try {
    const result = await api('/api/settings/ai');
    state.ai = result;
    state.keyConfigured = !!result.configured;
    state.keyStatusError = '';
  } catch (error) {
    state.keyConfigured = false;
    state.keyStatusError = 'Could not check the API key. Reload Studio and try again.';
  }
  if (state.current?.generation_mode === 'api') renderProject();
}

// The AI settings dialog: provider, model, address and key.
function aiPreset(id) { return (state.ai?.providers || []).find((item) => item.id === id); }
function renderAiFields(keepValues=false) {
  const id = $('#ai-provider').value;
  const preset = aiPreset(id) || {};
  const saved = state.ai?.provider === id;
  const configured = !!state.ai?.configured_by_provider?.[id];
  $('#ai-provider-note').textContent = preset.note || '';
  $('#ai-model-field').classList.toggle('hidden', id === 'anthropic');
  $('#ai-base-url-field').classList.toggle('hidden', !['custom', 'ollama'].includes(id));
  $('#ai-key-field').classList.toggle('hidden', !preset.needs_key);
  if (!keepValues) {
    $('#ai-model').value = saved ? state.ai.model : (preset.model || '');
    $('#ai-base-url').value = saved ? state.ai.base_url : (preset.base_url || '');
    $('#anthropic-key').value = '';
  }
  $('#ai-key-label').textContent = `${preset.label || 'API'} key`;
  $('#anthropic-key').placeholder = configured ? 'A key is saved. Paste a new one only to replace it.' : 'Paste your API key';
  $('#ai-key-help').innerHTML = preset.key_url ? `Don't have one? <a href="${safe(preset.key_url)}" target="_blank" rel="noopener noreferrer">Get a ${safe(preset.label)} key ↗</a>` : '';
}
async function showKeyForm() {
  $('#key-error').classList.add('hidden');
  $('#key-form').reset();
  if (!state.ai?.providers) { try { state.ai = await api('/api/settings/ai'); } catch (error) { toast(error.message); return; } }
  $('#ai-provider').innerHTML = state.ai.providers.map((item) => `<option value="${safe(item.id)}">${safe(item.label)}${state.ai.configured_by_provider?.[item.id] && item.needs_key ? ' · key saved' : ''}</option>`).join('');
  $('#ai-provider').value = state.ai.provider;
  renderAiFields();
  if (!$('#key-dialog').open) $('#key-dialog').showModal();
  ($('#ai-key-field').classList.contains('hidden') ? $('#ai-model') : $('#anthropic-key')).focus();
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
  const usage = $('#api-usage'), label = apiUsageText(job.usage);
  if (label) {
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
  const data = await api('/api/projects');
  // Newest book first; books with no date keep their order at the end.
  state.projects = data.projects.map((project, index) => ({project, index}))
    .sort((a, b) => String(b.project.created || '').localeCompare(String(a.project.created || '')) || a.index - b.index)
    .map(({project}) => project);
  if (selectId) state.current = state.projects.find((project) => project.id === selectId) || null;
  else if (state.current) state.current = state.projects.find((project) => project.id === state.current.id) || null;
  renderSidebar();
}
async function openProject(id) {
  try {
    state.libraryOpen = false;
    state.current = await api(`/api/projects/${encodeURIComponent(id)}`);
    resetPageEdit();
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
    remember({view:'project', id});
    const content = state.current.stages.find((stage) => stage.stage === 'content');
    state.batch = Array.from({length:content?.total || 0},(_,i)=>i+1).find(
      (number) => !(state.current.completed_batches || []).includes(number)
    ) || 1;
    const saved = sessionStorage.getItem('studio-job-' + id); state.job = saved || null;
    const generationSaved = sessionStorage.getItem('studio-generation-job-' + id);
    state.generationJob = generationSaved ? {id:generationSaved, projectId:id} : null;
    await fetchRepair(id);
    try { state.titlePdf = await api(`/api/projects/${encodeURIComponent(id)}/title-pdf`); }
    catch { state.titlePdf = null; }
    try { state.promises = await api(`/api/projects/${encodeURIComponent(id)}/promises`); }
    catch { state.promises = null; }
    try { state.carried = (await api(`/api/projects/${encodeURIComponent(id)}/carried`)).report; } catch { state.carried = null; }
    try { state.activityCheck = (await api(`/api/projects/${encodeURIComponent(id)}/activity-check`)).problems || []; }
    catch { state.activityCheck = []; }
    state.openStage = state.repair ? 'build' : currentStage(state.current);
    renderProject();
    // Start where the work is: the open step just under the step bar.
    if (state.openStage) $('#stage-' + state.openStage)?.scrollIntoView({block:'start'});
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
function categoryVersions(id) {
  return (state.definitions?.categories || []).filter((item) => item.id === id).sort((a, b) => b.version - a.version);
}
function newestCategories() {
  const seen = new Set();
  return (state.definitions?.categories || []).filter((item) => !seen.has(item.id) && seen.add(item.id))
    .map((item) => categoryVersions(item.id)[0]);
}
function categoryOption(item) {
  const label = categoryVersions(item.id).length > 1 ? `${item.label} · v${item.version}` : item.label;
  return `<option value="${safe(definitionKey(item))}">${safe(label)}</option>`;
}
function chooseCategoryVersion(key, render=true) {
  const select = $('#category-select');
  if (![...select.options].some((option) => option.value === key)) {
    const item = state.definitions.categories.find((entry) => definitionKey(entry) === key);
    if (!item) return;
    // Show the chosen older version in place of its format's newest one.
    [...select.options].find((option) => option.value.split('@')[0] === item.id)?.remove();
    select.insertAdjacentHTML('beforeend', categoryOption(item));
  }
  select.value = key;
  if (render) renderCategoryFields();
}
function showCategoryVersions(x, y) {
  closeCategoryVersions();
  const current = selectedCategory();
  const versions = current ? categoryVersions(current.id) : [];
  if (versions.length < 2) return false;
  const menu = document.createElement('div');
  menu.id = 'category-version-menu'; menu.className = 'version-menu'; menu.setAttribute('role', 'menu');
  menu.innerHTML = `<strong>${safe(current.label)}</strong>${versions.map((item, index) =>
    `<button type="button" role="menuitem" data-category-version="${safe(definitionKey(item))}" class="${item.version === current.version ? 'active' : ''}">v${item.version}${index === 0 ? ' · newest' : ''}</button>`).join('')}`;
  const dialog = $('#new-dialog'), box = dialog.getBoundingClientRect();
  menu.style.left = `${Math.max(8, x - box.left)}px`; menu.style.top = `${y - box.top + dialog.scrollTop}px`;
  dialog.append(menu);
  menu.querySelectorAll('[data-category-version]').forEach((button) => button.addEventListener('click', () => {
    chooseCategoryVersion(button.dataset.categoryVersion); closeCategoryVersions();
  }));
  return true;
}
function closeCategoryVersions() { $('#category-version-menu')?.remove(); }
function renderCategoryFields() {
  const category = selectedCategory();
  if (!category) return;
  const versions = categoryVersions(category.id), newest = versions[0];
  $('#category-version-note').innerHTML = versions.length > 1
    ? `${category.version === newest.version ? 'Newest version.' : `Older version (newest is v${newest.version}).`} <button type="button" class="link-button" id="category-versions">Other versions</button> or right-click the picker.`
    : '';
  $('#category-versions')?.addEventListener('click', (event) => {
    const rect = event.currentTarget.getBoundingClientRect(); showCategoryVersions(rect.left, rect.bottom + 4);
  });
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
    // One entry per format, on its newest version; older versions are chosen
    // with a right-click (or the Versions button) on the picker.
    $('#category-select').innerHTML = newestCategories().map(categoryOption).join('');
    if (state.definitions.categories.some((item) => definitionKey(item) === oldCategory)) {
      chooseCategoryVersion(oldCategory, false);
    }
    renderCategoryFields();
  } catch { /* The built-in category remains available if catalog loading fails. */ }
}
function showForm() {
  $('#form-error').classList.add('hidden');
  claudeFill.messages.book = null;
  $('#book-fill').innerHTML = claudeFillBox('book'); bindClaudeFill($('#book-fill'));
  $('#new-dialog').showModal();
}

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
  if (kind === 'pictures') {
    const spec = item.spec || {};
    const width = spec.width_px || spec.intrinsic?.width_px || 1024;
    const height = spec.height_px || spec.intrinsic?.height_px || 1024;
    const license = typeof spec.license === 'string' ? spec.license : spec.license?.id || 'License recorded';
    return `${width} × ${height} PNG · ${license} · protected version`;
  }
  if (kind === 'blocks') return item.spec?.schema_version === 2 ? `Safe block package · ${(item.spec?.size || '').replaceAll('_',' ')} · ${item.spec?.size === 'one_fifth' ? 3 : item.spec?.size === 'one_third' ? 5 : 15} of 15 page units` : `${item.spec?.template || 'Block'} · order ${item.spec?.order ?? '—'}`;
  return `${item.spec?.description || 'Book format'} · ${(item.spec?.blocks || []).length} blocks · ${(item.spec?.icons || []).length} icons`;
}
function assetNameFromFile(filename) {
  return filename.replace(/\.(svg|png)$/i, '').trim().split(/[-_\s]+/).filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1).toLowerCase()).join(' ');
}
const iconNameFromFile = assetNameFromFile;
const ICON_RULES = `Rules (Studio refuses the icon otherwise):
- Start exactly with: <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
- Use only these elements: g, path, circle, ellipse, rect, line, polyline, polygon.
- Never use: text, style, script, image, use, defs, title, desc, gradients, filters, masks, clip paths, transform, id or class.
- Colours: only none, currentColor, black, white or a #hex colour. Prefer currentColor for every line.
- Keep every coordinate between 0 and 24, and use at most 40 shapes.
- Simple, bold outlines a child recognises at 1 cm, in the style of Lucide icons. No background, frame or shadow.`;
function iconMakerPrompt(name, subject) {
  return `Draw a simple black line icon for a children's printed workbook.\nIcon: ${name}\nIt should show: ${subject}\n\nReturn ONLY the SVG code in one code block, with no other text.\n\n${ICON_RULES}`;
}
function iconMakerCorrection(problem) {
  return `Studio could not use your SVG icon. Fix this and return ONLY the corrected SVG code in one code block, with no other text.\n\nProblem found by Studio:\n${problem}\n\n${ICON_RULES}\n\nYour previous SVG:\n${state.iconMaker.svg}`;
}
function iconMakerEditor() {
  const maker = state.iconMaker;
  const open = state.iconMakerOpen || maker.name || maker.subject || maker.prompt || maker.svg;
  return `<details class="library-bulk icon-maker library-fold" id="icon-maker-fold" ${open ? 'open' : ''}><summary><h3>No SVG file? Make an icon with ChatGPT</h3></summary>
    <p>Describe it, copy the instructions to ChatGPT, then paste the SVG code it returns.</p>
    <div class="form-grid"><label class="field">Icon name<input id="icon-maker-name" value="${safe(maker.name)}" placeholder="Pencil Sharpener" maxlength="60"><small>Use a name that is not already a built-in icon (search the list first).</small></label><label class="field">What should it show?<input id="icon-maker-subject" value="${safe(maker.subject)}" placeholder="a small pencil sharpener seen from the side"></label></div>
    <div class="button-row"><button class="button" id="icon-maker-prompt" type="button">Create instructions for ChatGPT</button></div>
    <div class="${maker.prompt ? '' : 'hidden'}" id="icon-maker-prompt-panel"><label class="field field-wide">Instructions for ChatGPT<textarea id="icon-maker-prompt-text" class="code-area" rows="8" readonly>${safe(maker.prompt)}</textarea></label><div class="button-row"><button class="button button-small" id="icon-maker-copy" type="button">Copy instructions</button><a class="button button-small button-link" href="https://chatgpt.com/" target="_blank" rel="noopener noreferrer">Open ChatGPT ↗</a></div></div>
    <label class="field field-wide">Paste the SVG code ChatGPT returns<textarea id="icon-maker-svg" class="code-area" rows="6" placeholder="&lt;svg xmlns=&quot;http://www.w3.org/2000/svg&quot; viewBox=&quot;0 0 24 24&quot; …&gt;…&lt;/svg&gt;">${safe(maker.svg)}</textarea></label>
    <div class="button-row"><button class="button button-primary" id="icon-maker-add" type="button">Check and add icon</button></div>
  </details>`;
}
function iconIdFromName(name) {
  return name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 60);
}
function bindIconMaker() {
  const maker = state.iconMaker;
  $('#icon-maker-fold')?.addEventListener('toggle', (event) => { state.iconMakerOpen = event.target.open; });
  $('#icon-maker-name')?.addEventListener('input', (event) => { maker.name = event.target.value; });
  $('#icon-maker-subject')?.addEventListener('input', (event) => { maker.subject = event.target.value; });
  $('#icon-maker-svg')?.addEventListener('input', (event) => { maker.svg = event.target.value; });
  $('#icon-maker-prompt')?.addEventListener('click', () => {
    if (!maker.name.trim() || !maker.subject.trim()) { libraryFailure('Enter the icon name and what it should show.'); return; }
    maker.prompt = iconMakerPrompt(maker.name.trim(), maker.subject.trim());
    $('#icon-maker-prompt-text').value = maker.prompt; $('#icon-maker-prompt-panel').classList.remove('hidden');
    copyText(maker.prompt, 'Instructions copied. Paste them into ChatGPT.');
  });
  $('#icon-maker-copy')?.addEventListener('click', () => copyText(maker.prompt, 'Instructions copied. Paste them into ChatGPT.'));
  $('#icon-maker-add')?.addEventListener('click', addIconFromMaker);
}
async function addIconFromMaker() {
  const maker = state.iconMaker, id = iconIdFromName(maker.name);
  // Accept the answer with or without ChatGPT's surrounding code fence.
  const svg = maker.svg.trim().replace(/^```[a-z]*\s*/i, '').replace(/\s*```$/, '').trim();
  if (!/^[a-z]/.test(id)) { libraryFailure('Give the icon a name that starts with a letter, for example "Pencil Sharpener".'); return; }
  if (!svg.startsWith('<svg')) { libraryFailure('Paste the SVG code from ChatGPT. It starts with <svg and ends with </svg>.'); return; }
  const button = $('#icon-maker-add'); button.disabled = true; button.textContent = 'Checking the icon…';
  try {
    const result = await api('/api/library/icons/bulk', {method:'POST', body:JSON.stringify({
      files:[{filename:`${id}.svg`, svg}], license:'LicenseRef-UserOwned', attribution:'', source:'Made with ChatGPT'
    })});
    const failed = result.failed || [];
    if (failed.length) {
      button.disabled = false; button.textContent = 'Check and add icon';
      libraryFailure(failureLines(failed, 'This icon was not added:'));
      return;
    }
    const added = (result.imported || [])[0];
    state.iconMaker = {name:'', subject:'', prompt:'', svg:''};
    librarySuccess(`${added?.label || maker.name} was added${added?.new_version ? ' as a new version' : ''}. Blocks can use it now.`);
    await loadLibrary(); await loadDefinitions();
  } catch (error) {
    button.disabled = false; button.textContent = 'Check and add icon';
    libraryFailure(error.message);
  }
}
function bulkIconEditor() {
  const selected = state.libraryBulkIcons || [];
  return `<section class="library-bulk"><h3>Upload icons</h3>
    <p>Up to 50 SVG files. The file name becomes the icon name: <code>apple-something.svg</code> → <strong>Apple Something</strong>.</p>
    <label class="field field-wide">SVG icon files<input id="library-bulk-files" type="file" accept=".svg,image/svg+xml" multiple><small>Each SVG can be up to 64 KiB. Safe files are imported even if another selected file has an error.</small></label>
    <div id="library-bulk-selection" class="bulk-file-list">${selected.length ? selected.map((file) => `<span><strong>${safe(iconNameFromFile(file.name))}</strong><small>${safe(file.name)}</small></span>`).join('') : '<span class="muted">No files selected yet.</span>'}</div>
    <div class="form-grid"><label class="field">License<select id="library-bulk-license"><option value="LicenseRef-UserOwned">I created/own these icons</option><option value="CC0-1.0">CC0-1.0</option><option value="CC-BY-4.0">CC-BY-4.0</option><option value="CC-BY-SA-4.0">CC-BY-SA-4.0</option><option value="MIT">MIT</option><option value="ISC">ISC</option><option value="Apache-2.0">Apache-2.0</option></select></label><label class="field">Attribution, if required<input id="library-bulk-attribution" placeholder="Creator and license credit"></label><label class="field field-wide">Source or creator, if known<input id="library-bulk-source"></label></div>
    <button class="button button-primary" id="library-bulk-import" type="button" ${selected.length ? '' : 'disabled'}>Validate and import ${selected.length || ''} icon${selected.length === 1 ? '' : 's'}</button>
  </section>`;
}
function bulkPictureEditor() {
  const selected = state.libraryBulkPictures || [];
  return `<section class="library-bulk picture-bulk"><span class="eyebrow">WORKBOOK PICTURES</span><h3>Upload transparent PNG pictures</h3>
    <p>Select up to 50 pictures such as cats, hats, books, or apples. Studio names each picture from its filename, removes hidden data, and safely reduces large square artwork to a print-ready 1024 × 1024 PNG. Pictures are kept separate from small instruction icons.</p>
    <label class="field field-wide">Transparent PNG files<input id="library-picture-files" type="file" accept=".png,image/png" multiple><small>Use one clear object on a transparent background. Studio validates visibility, transparency, dimensions, and print safety.</small></label>
    <div id="library-picture-selection" class="bulk-file-list picture-file-list">${selected.length ? selected.map((file) => `<span><strong>${safe(assetNameFromFile(file.name))}</strong><small>${safe(file.name)}</small></span>`).join('') : '<span class="muted">No PNG pictures selected yet.</span>'}</div>
    <div class="form-grid"><label class="field">License<select id="library-picture-license"><option value="LicenseRef-UserOwned">I created/own these pictures</option><option value="CC0-1.0">CC0-1.0</option><option value="CC-BY-4.0">CC-BY-4.0</option><option value="CC-BY-SA-4.0">CC-BY-SA-4.0</option><option value="MIT">MIT</option><option value="ISC">ISC</option><option value="Apache-2.0">Apache-2.0</option></select></label><label class="field">Attribution, if required<input id="library-picture-attribution" placeholder="Creator and license credit"></label><label class="field field-wide">Source or creator, if known<input id="library-picture-source"></label></div>
    <button class="button button-primary" id="library-picture-import" type="button" ${selected.length ? '' : 'disabled'}>Validate and import ${selected.length || ''} picture${selected.length === 1 ? '' : 's'}</button>
  </section><div class="picture-guidance"><strong>Best results</strong><span>Transparent background · one centered object · moderate outlines · open white areas · no words, frames, shadows, or scenery.</span></div>`;
}
function blockLabEditor(spec={}, identity='') {
  const size = spec.schema_version === 2 ? spec.size : 'one_third';
  const goal = spec.schema_version === 2 ? spec.content_prompt : '';
  const empty = !(state.library?.blocks || []).length;
  const step = (number, title) => `<div class="work-step-head"><span class="work-num">${number}</span><strong>${title}</strong></div>`;
  return `<details class="starter-pack library-fold" id="starter-fold" ${empty || state.starterOpen ? 'open' : ''}><summary><h3>Ready-made blocks</h3><small>Starter and classic activities, already print-tested</small></summary><p>Starter blocks: sound boxes, tracing, counting, ten frames, clocks, number lines, tables, sorting, matching, fill-the-blank, reading, writing and drawing. Classic blocks: the original engine's mazes, sudoku, logic grids, code puzzles and more. Blocks you already have are not changed.</p><div class="button-row"><button class="button" id="block-starter-pack" type="button" data-task-key="starter-pack">Add starter blocks</button><button class="button" id="block-classic-pack" type="button" data-task-key="classic-pack">Add classic blocks</button></div></details><section class="block-lab"><span class="eyebrow">MAKE YOUR OWN</span><h3>Build a new activity with AI</h3><p class="block-lab-when">Use this when no ready-made block does what you need. No API is needed.</p>
    <div class="lab-step">${step(1, 'Describe the block')}${identity}
    <div class="form-grid"><label class="field">Block size<select id="block-lab-size"><option value="one_fifth" ${size === 'one_fifth' ? 'selected' : ''}>Small · 1/5 page</option><option value="one_third" ${size === 'one_third' ? 'selected' : ''}>Medium · 1/3 page</option><option value="full" ${size === 'full' ? 'selected' : ''}>Full page</option></select></label><label class="field">How parts are placed<select id="block-lab-placement"><option value="grid" ${state.blockLabPlacement !== 'auto' ? 'selected' : ''}>On the dot grid (exact places)</option><option value="auto" ${state.blockLabPlacement === 'auto' ? 'selected' : ''}>Automatic rows</option></select><small>Dot grid: every part sits on a dot you can move later.</small></label><label class="field field-wide">What should the child do?<textarea id="block-lab-goal" rows="3" placeholder="Example: Show a face and ask the child to choose which feeling it expresses.">${safe(goal)}</textarea></label></div>
    <div class="button-row"><button class="button button-primary" id="block-lab-generate" type="button">Create instructions for ChatGPT</button></div></div>
    <div class="lab-step block-lab-output ${state.blockLabPrompt ? '' : 'hidden'}" id="block-lab-prompt-panel">${step(2, 'Copy the instructions to ChatGPT or Claude')}<label class="field field-wide"><span class="visually-hidden">Instructions</span><textarea id="block-lab-prompt" class="code-area" rows="5" readonly>${safe(state.blockLabPrompt)}</textarea></label><button class="button" id="block-lab-copy" type="button">Copy instructions</button></div>
    <div class="lab-step block-lab-import">${step(state.blockLabPrompt ? 3 : 2, 'Paste the block package the AI returns')}<p>Studio prints it at every reader age on both page sizes and shows you the result before anything is saved.</p><textarea id="block-lab-package" class="code-area" rows="7" placeholder="Paste the returned JSON package here…">${safe(state.blockLabPackage)}</textarea><div class="button-row"><button class="button button-primary" id="block-lab-import" type="button" data-task-key="block-preview">Test and preview</button></div><div id="block-lab-preview">${blockLabPreviewMarkup()}</div></div>
  </section>`;
}
function formatV2Catalog() {
  return state.library?.format_v2 || null;
}
function formatPictures() {
  const catalog = formatV2Catalog();
  return catalog?.pictures || catalog?.available_pictures || state.library?.pictures || [];
}
function recordRef(record) {
  const source = record?.ref || record;
  return source && source.id && Number(source.version) > 0 ? {id:String(source.id), version:Number(source.version)} : null;
}
function refKeyValue(value) {
  const ref = typeof value === 'string' ? null : recordRef(value);
  return typeof value === 'string' ? value : ref ? `${ref.id}@${ref.version}` : '';
}
function recordLabel(record) {
  const ref = recordRef(record);
  return record?.label || record?.name || record?.spec?.label || ref?.id || 'Unnamed item';
}
function picturePreviewUrl(record) {
  const ref = recordRef(record);
  return ref ? `/api/library/pictures/${encodeURIComponent(ref.id)}/${ref.version}/preview` : '';
}
function findV2Record(kind, key) {
  return (formatV2Catalog()?.[kind] || []).find((item) => refKeyValue(item) === key);
}
function blockUnits(record) {
  const spec = record?.spec || record?.package || record || {};
  if ([3,5,15].includes(Number(spec.units))) return Number(spec.units);
  const sizes = formatV2Catalog()?.capabilities?.block_sizes || {one_fifth:3, one_third:5, full:15};
  return Number(sizes[spec.size]) || 0;
}
function blockDependencyKeys(record, kind) {
  const spec = record?.spec || record?.package || record || {};
  return (spec.assets?.[kind] || []).map(refKeyValue).filter(Boolean);
}
function blankFormatV2Draft() {
  return {
    id:'', label:'', description:'', trims:['6x9','8.5x11'], icons:[], pictures:[],
    fonts:{body:'',heading:''}, blocks:[],
    progression:{mode:'flat',phases:[]},
    theme:{heading_color:'#18392b',rule_color:'#374a41',accent_color:'#2b7155',block_style:'card'},
    page:{slot_padding_pt:6,age_band:'7-9'}
  };
}
const FORMAT_AGE_BANDS = {'4-6':'Ages 4-6 (preschool to kindergarten)','7-9':'Ages 7-9 (grades 1-3)','10-11':'Ages 10-11 (grades 4-5)','12-14':'Ages 12-14 (grades 6-8)'};
const FORMAT_BLOCK_STYLES = {card:'Card: frame with a tinted heading bar',outline:'Outline: frame without tint',plain:'Plain: no frame'};
const PICTURE_WARNINGS = {
  low_resolution:'the drawing is small (under 512 pixels), so it is enlarged to fill its box and may print a little soft. Upload a bigger PNG if you can.',
  high_ink_coverage:'the picture is mostly dark ink. It prints, but outlines usually look better in a workbook.',
  small_visible_subject:'very little of the picture is visible (thin or faint lines). Check it in the preview.',
  mostly_translucent:'most of the picture is see-through, so it may print faint.',
  subject_near_edge:'the drawing touches the edge of its box.',
};
function blockFitsAge(record, band) {
  return !Array.isArray(record?.age_bands) || record.age_bands.includes(band);
}
function formatV2Draft() {
  if (!state.formatV2Wizard.draft) state.formatV2Wizard.draft = blankFormatV2Draft();
  return state.formatV2Wizard.draft;
}
function formatV2Options(records, selected, placeholder) {
  const current = refKeyValue(selected);
  return `<option value="">${safe(placeholder)}</option>` + (records || []).map((item) => {
    const key = refKeyValue(item), ref = recordRef(item);
    return `<option value="${safe(key)}" ${key === current ? 'selected' : ''}>${safe(recordLabel(item))} · v${ref?.version || '?'}</option>`;
  }).join('');
}
function blockNeeds(item) {
  const icons = blockDependencyKeys(item,'icons').length, pictures = blockDependencyKeys(item,'pictures').length;
  const parts = [icons ? `${icons} icon${icons === 1 ? '' : 's'}` : '', pictures ? `${pictures} picture${pictures === 1 ? '' : 's'}` : ''].filter(Boolean);
  return parts.length ? ` · uses ${parts.join(' and ')} (added for you)` : '';
}
function formatV2CheckList(records, selected, type, emptyText) {
  const chosen = new Set((selected || []).map(refKeyValue));
  if (!(records || []).length) return `<p class="muted">${safe(emptyText)}</p>`;
  return records.map((item) => {
    const ref = recordRef(item), key = refKeyValue(item);
    return `<label class="format-choice"><input type="checkbox" data-format-${type} data-ref-id="${safe(ref?.id)}" value="${safe(key)}" ${chosen.has(key) ? 'checked' : ''}><span><strong>${safe(recordLabel(item))}</strong><small>${safe(ref?.id)} · v${ref?.version}${type === 'block' ? ` · ${blockUnits(item)} of 15 page units${Array.isArray(item.age_bands) ? ` · fits ages ${item.age_bands.join(', ')}` : ''}${safe(blockNeeds(item))}` : ''}</small></span></label>`;
  }).join('');
}
function compatibleFormatBlocks(draft) {
  const icons = new Set(draft.icons), pictures = new Set(draft.pictures || []);
  const fonts = new Set([draft.fonts.body,draft.fonts.heading].filter(Boolean));
  return blocksForAge(draft).filter((item) => blockDependencyKeys(item,'icons').every((key) => icons.has(key)) &&
    blockDependencyKeys(item,'pictures').every((key) => pictures.has(key)) &&
    blockDependencyKeys(item,'fonts').every((key) => fonts.has(key)));
}
function missingBlockResources(record, draft) {
  const selected = {
    icons:new Set(draft.icons),
    pictures:new Set(draft.pictures || []),
    fonts:new Set([draft.fonts.body,draft.fonts.heading].filter(Boolean))
  };
  const names = {icons:'icon',pictures:'picture',fonts:'font'};
  const missing = [];
  for (const kind of Object.keys(selected)) {
    for (const key of blockDependencyKeys(record,kind)) {
      if (selected[kind].has(key)) continue;
      const item = findV2Record(kind,key), [id,version] = key.split('@');
      missing.push(`${names[kind]} ${recordLabel(item || {id})} (${id}@${version})`);
    }
  }
  if (record.compatible === false && !missing.length) missing.push('a resource that needs to be tested again');
  return missing;
}
function unavailableFormatBlocks(records, draft) {
  if (!records.length) return '';
  return `<section class="format-unavailable"><strong>Blocks that do not fit this reader age</strong><p>Choose another reader age in Basics, or make a new version of the block with less content.</p><div>${records.map((item) => {
    const ref = recordRef(item), missing = [];
    if (!blockFitsAge(item, draft.page.age_band || '7-9')) missing.push(`a reader age it fits (${(item.age_bands || []).join(', ') || 'none'}); this format is for ages ${draft.page.age_band || '7-9'}`);
    if (item.compatible === false) missing.push('a new print test');
    return `<article><strong>${safe(recordLabel(item))}</strong><small>${safe(ref?.id)} · Needs ${safe(missing.join(', '))}</small></article>`;
  }).join('')}</div></section>`;
}
function formatProgressionPhases(draft) {
  if (draft.progression.mode === 'flat') return [{id:'practice',label:'Practice',weight:100,difficulty:2,block_ids:draft.blocks.map((key) => key.split('@')[0])}];
  if (draft.progression.mode === 'easy-to-hard') return [
    {id:'start',label:'Start',weight:30,difficulty:1,block_ids:draft.blocks.map((key) => key.split('@')[0])},
    {id:'practice',label:'Practice',weight:40,difficulty:3,block_ids:draft.blocks.map((key) => key.split('@')[0])},
    {id:'challenge',label:'Challenge',weight:30,difficulty:5,block_ids:draft.blocks.map((key) => key.split('@')[0])}
  ];
  return draft.progression.phases;
}
// Screen order: Basics, Blocks, Progression, Review.  There is no resources
// step (the chosen blocks decide the icons and pictures; fonts sit with the
// colours on Review) and no title-page step (every book uploads its own
// title-page PDF when it is made).  The step bodies keep their original
// numbers (3 = blocks, 5 = progression, 6 = review).
const FORMAT_STEP_BODY = [0, 1, 3, 5, 6];
const FORMAT_STEP_NAMES = ['Basics','Blocks','Progression','Review'];
function resourcesAvailable(item) {
  // Every exact icon, picture and font version the block pins is installed
  // and switched on; otherwise the block cannot be offered.
  return !missingFromLibrary(item).length;
}
function missingFromLibrary(item) {
  const available = {
    icons:new Set((formatV2Catalog()?.icons || []).map(refKeyValue)),
    pictures:new Set(formatPictures().map(refKeyValue)),
    fonts:new Set((formatV2Catalog()?.fonts || []).map(refKeyValue)),
  };
  const names = {icons:'icon', pictures:'picture', fonts:'font'};
  return Object.keys(available).flatMap((kind) => blockDependencyKeys(item, kind)
    .filter((key) => !available[kind].has(key)).map((key) => `${names[kind]} ${key.replace('@', ' v')}`));
}
function fontPanel(catalog, draft) {
  return `<fieldset class="format-fieldset format-font-panel"><legend>Fonts embedded in the PDF</legend><label class="field">Body font<select id="format-body-font">${formatV2Options(catalog.fonts,draft.fonts.body,'Choose the body font')}</select></label><label class="field">Heading font<select id="format-heading-font">${formatV2Options(catalog.fonts,draft.fonts.heading,'Choose the heading font')}</select></label><details class="format-upload"><summary>Upload another font</summary><div class="form-grid"><label class="field">Font ID<input id="format-font-id" pattern="[a-z][a-z0-9-]*" placeholder="my-readable-font"></label><label class="field">Font name<input id="format-font-label" placeholder="My Readable Font"></label><label class="field field-wide">TTF or OTF file<input id="format-font-file" type="file" accept=".ttf,.otf,font/ttf,font/otf"></label></div><button class="button" id="format-upload-font" type="button">Validate and add font</button></details></fieldset>`;
}
function resourceProblem(draft) {
  if (!draft.fonts.body || !draft.fonts.heading) return 'Choose both a body font and a heading font.';
  const compatible = new Set(compatibleFormatBlocks(draft).map(refKeyValue));
  const problems = draft.blocks.filter((key) => !compatible.has(key)).map((key) => {
    const record = findV2Record('blocks', key);
    return `${recordLabel(record || {id:key.split('@')[0]})} needs ${missingBlockResources(record || {}, draft).join(', ') || 'a new print test'}`;
  });
  return problems.length ? `These blocks cannot be used right now. Check them in Library → Blocks:\n${problems.join('\n')}` : '';
}
function blocksForAge(draft) {
  return (formatV2Catalog()?.blocks || []).filter((item) => {
    const spec = item?.spec || item?.package || item || {};
    // The public catalog intentionally returns a compact block record with
    // size, units, and assets at the top level. Browser tests and older
    // catalogs may expose the same immutable manifest below `spec`.
    if ((spec.schema_version !== undefined && spec.schema_version !== 2) || item.compatible === false) return false;
    return blockFitsAge(item, draft.page.age_band || '7-9');
  });
}
function neededResources(draft) {
  // kind -> key -> labels of the selected blocks that need it
  const needed = {icons:new Map(), pictures:new Map(), fonts:new Map()};
  for (const key of draft.blocks) {
    const record = findV2Record('blocks', key); if (!record) continue;
    for (const kind of Object.keys(needed)) {
      for (const dependency of blockDependencyKeys(record, kind)) {
        if (!needed[kind].has(dependency)) needed[kind].set(dependency, []);
        needed[kind].get(dependency).push(recordLabel(record));
      }
    }
  }
  return needed;
}
function autoSelectResources(draft) {
  // Tick every exact icon, picture and font version the chosen blocks need.
  const needed = neededResources(draft);
  draft.icons = [...needed.icons.keys()];
  draft.pictures = [...needed.pictures.keys()];
  const fonts = formatV2Catalog()?.fonts || [];
  const comic = fonts.find((item) => recordRef(item)?.id === 'comic-neue') || fonts[0];
  const fallback = comic ? refKeyValue(comic) : '';
  const blockFonts = [...needed.fonts.keys()];
  if (blockFonts[0] && ![draft.fonts.body, draft.fonts.heading].includes(blockFonts[0])) draft.fonts.body = blockFonts[0];
  if (blockFonts[1] && ![draft.fonts.body, draft.fonts.heading].includes(blockFonts[1])) draft.fonts.heading = blockFonts[1];
  if (!draft.fonts.body) draft.fonts.body = fallback;
  if (!draft.fonts.heading) draft.fonts.heading = fallback;
  return needed;
}
function choiceSummary() {
  return '<p class="choice-summary" data-choice-summary></p>';
}
function updateChoiceSummaries() {
  document.querySelectorAll('[data-choice-summary]').forEach((element) => {
    const names = [...element.closest('fieldset').querySelectorAll('.format-choice input:checked')]
      .map((input) => input.closest('.format-choice').querySelector('strong')?.textContent || input.value);
    element.textContent = names.length ? `Selected (${names.length}): ${names.join(', ')}` : 'Nothing selected yet.';
  });
}
function formatV2StepBody(step, draft) {
  step = FORMAT_STEP_BODY[step] || step;
  const catalog = formatV2Catalog(), capabilities = catalog?.capabilities || {};
  if (step === 1) return `<div class="form-grid"><label class="field">Format ID<small>Lowercase letters, numbers and hyphens. Reuse this ID to create a protected new version.</small><input id="format-id" value="${safe(draft.id)}" pattern="[a-z][a-z0-9-]*" maxlength="64" required></label><label class="field">Name shown in Studio<input id="format-label" value="${safe(draft.label)}" maxlength="100" required></label><label class="field field-wide">What kind of workbook is this?<textarea id="format-description" rows="3" maxlength="1000" required>${safe(draft.description)}</textarea></label><label class="field field-wide">Reader age<small>Sets text size, writing-line spacing, and answer-box size for every page.</small><select id="format-age-band">${Object.entries(FORMAT_AGE_BANDS).map(([band,label]) => `<option value="${safe(band)}" ${(draft.page.age_band || '7-9') === band ? 'selected' : ''}>${safe(label)}</option>`).join('')}</select></label></div><fieldset class="format-fieldset"><legend>Print sizes this format supports</legend>${(capabilities.supported_trims || ['6x9','8.5x11']).map((trim) => `<label class="format-choice"><input type="checkbox" data-format-trim value="${safe(trim)}" ${draft.trims.includes(trim) ? 'checked' : ''}><span><strong>${trim === '6x9' ? '6 × 9 inches' : '8.5 × 11 inches'}</strong><small>Studio will privately test this exact trim.</small></span></label>`).join('')}</fieldset>`;
  if (step === 3) {
    const forAge = blocksForAge(draft), compatible = forAge.filter(resourcesAvailable);
    const hidden = forAge.filter((item) => !resourcesAvailable(item));
    const allV2 = (catalog.blocks || []).filter((item) => {
      const spec = item?.spec || item?.package || item || {};
      return spec.schema_version === undefined || spec.schema_version === 2;
    });
    const compatibleKeys = new Set(compatible.map(refKeyValue));
    const hiddenKeys = new Set(hidden.map(refKeyValue));
    const unavailable = allV2.filter((item) => !compatibleKeys.has(refKeyValue(item)) && !hiddenKeys.has(refKeyValue(item)));
    return `<div class="format-gate-note"><strong>Choose the activities for this book.</strong><span>Studio adds every icon and picture these blocks need for you.${unavailable.length ? ` ${unavailable.length} saved block${unavailable.length === 1 ? ' does' : 's do'} not fit ages ${safe(draft.page.age_band || '7-9')} and ${unavailable.length === 1 ? 'is' : 'are'} listed at the bottom.` : ''}</span></div><fieldset class="format-fieldset"><legend>Activities allowed in this format</legend>${searchBox('format-block-search','Search blocks…').replace('<input ','<input data-choice-search ')}${choiceSummary()}<div class="format-choice-list">${formatV2CheckList(compatible,draft.blocks,'block','No saved block fits this reader age yet. Add starter or classic blocks, or make one in Block Lab.')}</div></fieldset>${hidden.length ? `<details class="format-unavailable"><summary>${hidden.length} block${hidden.length === 1 ? ' is' : 's are'} hidden because an icon, picture or font ${hidden.length === 1 ? 'it needs is' : 'they need is'} missing or switched off</summary><p>Open Library → Blocks (orange items) or Images to fix them.</p><div>${hidden.map((item) => `<article><strong>${safe(recordLabel(item))}</strong><small>${safe(recordRef(item)?.id)} · missing ${safe(missingFromLibrary(item).join(', ') || 'a resource')}</small></article>`).join('')}</div></details>` : ''}${unavailableFormatBlocks(unavailable,draft)}<p class="muted">A page always uses exactly 15 units: five 1/5-page blocks, three 1/3-page blocks, or one full-page block.</p>`;
  }
  if (step === 5) {
    const modes = [{id:'flat',name:'Same level throughout',help:'Every page stays at one difficulty.'},{id:'easy-to-hard',name:'Easy to hard',help:'Studio creates a gentle Start, Practice, and Challenge path.'},{id:'custom',name:'Custom phases',help:'You control phase names, percentages, difficulty, and blocks.'}];
    const custom = draft.progression.mode === 'custom' ? `<div id="format-custom-phases">${draft.progression.phases.map((phase,index) => formatPhaseEditor(phase,index,draft)).join('')}<button class="button" id="format-add-phase" type="button">+ Add phase</button></div>` : '<p class="format-auto-summary">Studio will build the phases automatically from all selected blocks.</p>';
    return `<fieldset class="format-fieldset"><legend>How should difficulty change?</legend>${modes.map((mode) => `<label class="format-mode"><input type="radio" name="format-progression-mode" value="${mode.id}" ${draft.progression.mode === mode.id ? 'checked' : ''}><span><strong>${mode.name}</strong><small>${mode.help}</small></span></label>`).join('')}</fieldset>${custom}`;
  }
  const payload = buildFormatV2Payload(draft);
  return `<div class="format-review"><div class="format-protection"><strong>Existing books remain unchanged.</strong><span>Activation creates an immutable version. Books already created stay pinned to the exact format, blocks, icons, pictures, fonts, and title assets they used.</span><span>New versions use the current page design: every activity page prints its section title and page number, and the book opens with the full copyright page, a complete table of contents, and the introduction.</span></div>${fontPanel(catalog, draft)}<div class="form-grid"><label class="field">Heading color<input id="format-heading-color" type="color" value="${safe(draft.theme.heading_color)}"></label><label class="field">Rule color<input id="format-rule-color" type="color" value="${safe(draft.theme.rule_color)}"></label><label class="field">Accent color<input id="format-accent-color" type="color" value="${safe(draft.theme.accent_color)}"></label><label class="field">Space between blocks (points)<input id="format-slot-padding" type="number" min="0" max="18" step="1" value="${safe(draft.page.slot_padding_pt)}"></label><label class="field">Block frame<select id="format-block-style">${Object.entries(FORMAT_BLOCK_STYLES).map(([style,label]) => `<option value="${safe(style)}" ${(draft.theme.block_style || 'card') === style ? 'selected' : ''}>${safe(label)}</option>`).join('')}</select></label></div><dl class="format-summary"><div><dt>Print sizes</dt><dd>${safe(draft.trims.join(', '))}</dd></div><div><dt>Reader age</dt><dd>${safe(FORMAT_AGE_BANDS[draft.page.age_band || '7-9'])}</dd></div><div><dt>Resources (added from your blocks)</dt><dd>${draft.icons.length} icons · ${(draft.pictures || []).length} pictures · 2 fonts</dd></div><div><dt>Activities</dt><dd>${draft.blocks.length} block${draft.blocks.length === 1 ? '' : 's'}</dd></div><div><dt>Title page</dt><dd>Each book uploads its own PDF · blank page after it · blank last page</dd></div><div><dt>Block size</dt><dd>Each block grows to fill its space on the page, at 6×9 and 8.5×11; part-filled rows are centred</dd></div><div><dt>Progression</dt><dd>${safe(draft.progression.mode.replaceAll('-',' '))}</dd></div></dl><details><summary>Technical manifest preview</summary><pre>${safe(JSON.stringify(payload.spec,null,2))}</pre></details><button class="button button-primary format-activate" id="format-v2-activate" type="button" data-task-key="format-publish:${safe(draft.id)}">Run private print test & activate</button></div>`;
}
function formatPhaseEditor(phase, index, draft) {
  const selected = new Set(phase.block_ids || []);
  return `<section class="format-phase" data-format-phase="${index}"><div class="format-phase-head"><strong>Phase ${index + 1}</strong><button class="button button-small button-danger" data-format-remove-phase="${index}" type="button">Remove</button></div><div class="form-grid"><label class="field">Phase ID<input data-phase-field="id" value="${safe(phase.id || '')}" pattern="[a-z][a-z0-9-]*"></label><label class="field">Name<input data-phase-field="label" value="${safe(phase.label || '')}"></label><label class="field">Percent of book<input data-phase-field="weight" type="number" min="1" max="100" value="${safe(phase.weight || 1)}"></label><label class="field">Difficulty (1–5)<input data-phase-field="difficulty" type="number" min="1" max="5" value="${safe(phase.difficulty || 1)}"></label></div><div class="format-mini-blocks">${draft.blocks.map((key) => `<label><input type="checkbox" data-phase-block value="${safe(key.split('@')[0])}" ${selected.has(key.split('@')[0]) ? 'checked' : ''}> ${safe(recordLabel(findV2Record('blocks',key) || {id:key.split('@')[0]}))}</label>`).join('')}</div></section>`;
}
function formatV2WizardEditor() {
  const draft = formatV2Draft(), step = state.formatV2Wizard.step;
  const names = FORMAT_STEP_NAMES;
  const back = editingLibrary() ? '<button class="button button-small editor-back" id="format-v2-exit" type="button">← Back to formats</button>' : '';
  return `<section class="card library-editor format-wizard">${back}<span class="eyebrow">BOOK FORMAT BUILDER</span><h2>${draft.id && !draft.fromClaude ? `New protected version of ${safe(draft.label || draft.id)}` : 'Create a Book Format'}</h2><p>Four short steps. Studio checks every page before the format can be used. Existing books stay pinned to their version.</p>${claudeFillBox('format')}<ol class="format-steps">${names.map((name,index) => `<li class="${index + 1 === step ? 'current' : index + 1 < step ? 'done' : ''}"><span>${index + 1 < step ? '✓' : index + 1}</span>${safe(name)}</li>`).join('')}</ol><form id="format-v2-form" data-step="${step}">${formatV2StepBody(step,draft)}<div class="format-wizard-actions">${step > 1 ? '<button class="button" id="format-v2-back" type="button">← Back</button>' : '<span></span>'}${step < names.length ? '<button class="button button-primary" id="format-v2-next" type="button">Continue →</button>' : ''}</div></form></section>`;
}
function itemAttention(kind, item) {
  // Orange: needs a new print test before new designs can use it.
  // Red: switched off for new designs.
  if (kind === 'pictures') return item.active === false || item.enabled === false ? ['is-disabled','Disabled'] : ['', ''];
  if (kind === 'blocks' && item.spec?.schema_version === 2) return item.available_for_formats === false ? ['needs-attention','Needs retest'] : ['', ''];
  if (item.active) return ['', ''];
  return item.enabled ? ['needs-attention','Needs retest'] : ['is-disabled','Disabled'];
}
function attentionBadge(label) {
  return label ? ` <span class="status-badge">${label === 'Disabled' ? '⛔' : '⚠'} ${safe(label)}</span>` : '';
}
function libraryItemActions(kind, item) {
  const clone = `<button class="button button-small" type="button" data-library-clone="${safe(item.id)}@${item.version}">${kind === 'blocks' && item.spec?.schema_version === 2 ? 'Create new version' : 'Clone as new version'}</button>`;
  const remove = `<button class="button button-small button-danger" type="button" data-library-remove="${safe(item.id)}@${item.version}">Remove</button>`;
  if (kind === 'blocks' && item.spec?.schema_version === 2) {
    const retest = item.available_for_formats === false ? `<button class="button button-small" type="button" data-block-retest="${safe(item.id)}@${item.version}" data-task-key="block-retest:${safe(item.id)}@${item.version}">Retest for Book Formats</button>` : '';
    return clone + retest + remove;
  }
  return `<button class="button button-small" type="button" data-library-enable="${safe(item.id)}@${item.version}" data-task-key="enable:${({icons:'icon',blocks:'block',categories:'category'})[kind] || kind}:${safe(item.id)}@${item.version}">${item.active ? 'Disable' : item.enabled ? 'Retest & activate' : 'Test & enable'}</button>` + remove;
}
function pictureItemActions(item) {
  const key = `${item.id}@${item.version}`;
  return `<div class="button-row"><button class="button button-small" type="button" data-picture-enable="${safe(key)}">${item.active === false || item.enabled === false ? 'Enable for new designs' : 'Disable for new designs'}</button><button class="button button-small button-danger" type="button" data-picture-remove="${safe(key)}">Remove</button></div>`;
}
function libraryEditor() {
  const kind = state.libraryTab, draft = libraryDraft(), spec = draft.spec || {};
  const common = `<div class="form-grid"><label class="field">ID <small>Lowercase letters, numbers and hyphens. Use the same ID to create a new version.</small><input name="id" value="${safe(draft.id)}" pattern="[a-z][a-z0-9-]*" maxlength="64" required></label><label class="field">Name shown in Studio<input name="label" value="${safe(draft.label)}" maxlength="100" required></label></div>`;
  if (kind === 'icons') {
    return `<section class="card library-editor"><span class="eyebrow">ICON LIBRARY</span><h2>Add icons</h2><p>Upload SVG files, or make one with ChatGPT. Studio checks every icon.</p>${bulkIconEditor()}${iconMakerEditor()}</section>`;
  }
  if (kind === 'blocks') {
    const back = editingLibrary() ? '<button class="button button-small editor-back" id="library-clear" type="button">← Back to blocks</button>' : '';
    return `<section class="card library-editor">${back}<span class="eyebrow">BLOCK LAB</span><h2>${draft.id && !draft.fromClaude ? 'Create a new protected version' : 'Create a block'}</h2><p>Saving makes a new protected version; books you already made keep theirs.</p>${claudeFillBox('block')}${gridPanel(draft)}<form id="library-form">${blockLabEditor(spec, common)}</form></section>`;
  }
  if (formatV2Catalog()) return formatV2WizardEditor();
  return `<section class="card library-editor"><span class="eyebrow">BOOK FORMAT BUILDER</span><h2>Book formats are unavailable</h2><p>Refresh the Library to load the current Book Format builder.</p></section>`;
}
// The Library shows one card per item: its newest version, or the version
// picked from the card's version menu (right-click or the "versions" badge).
const REMOVE_ATTR = {formats:'data-format-v2-remove', pictures:'data-picture-remove', icons:'data-library-remove', blocks:'data-library-remove'};
function versionRef(item) { const ref = recordRef(item); return ref ? ref : {id:item.id, version:Number(item.version)}; }
function newestPerItem(kind, records) {
  const groups = new Map();
  for (const item of records || []) {
    const ref = versionRef(item);
    if (!groups.has(ref.id)) groups.set(ref.id, []);
    groups.get(ref.id).push(item);
  }
  state.versionGroups[kind] = groups;
  return [...groups.entries()].map(([id, versions]) => {
    versions.sort((a, b) => versionRef(b).version - versionRef(a).version);
    const picked = state.versionPick[`${kind}:${id}`];
    return versions.find((item) => versionRef(item).version === picked) || versions[0];
  });
}
function versionBadge(kind, item) {
  const ref = versionRef(item), versions = state.versionGroups[kind]?.get(ref.id) || [];
  if (versions.length < 2) return '';
  const newest = versionRef(versions[0]).version;
  const older = ref.version !== newest ? ` <span class="older-version">older · newest is v${newest}</span>` : '';
  return ` <button type="button" class="versions-badge" data-version-menu="${safe(kind)}|${safe(ref.id)}" title="Right-click the card to see every version">${versions.length} versions ▾</button>${older}`;
}
function versionMenuAttr(kind, item) {
  return (state.versionGroups[kind]?.get(versionRef(item).id) || []).length > 1 ? ` data-version-card="${safe(kind)}|${safe(versionRef(item).id)}"` : '';
}
function closeVersionMenu() { $('#library-version-menu')?.remove(); }
function showVersionMenu(kind, id, x, y) {
  closeVersionMenu();
  const versions = state.versionGroups[kind]?.get(id) || [];
  if (versions.length < 2) return false;
  const shown = state.versionPick[`${kind}:${id}`] ?? versionRef(versions[0]).version;
  const menu = document.createElement('div');
  menu.id = 'library-version-menu'; menu.className = 'version-menu version-menu-fixed'; menu.setAttribute('role', 'menu');
  menu.innerHTML = `<strong>${safe(recordLabel(versions[0]))}</strong>${versions.map((item, index) => {
    const version = versionRef(item).version;
    return `<div class="version-row ${version === shown ? 'active' : ''}"><button type="button" role="menuitem" data-pick-version="${version}">v${version}${index === 0 ? ' · newest' : ''}</button><button type="button" class="version-delete" data-delete-version="${version}" title="Delete v${version}" aria-label="Delete v${version}">Delete</button></div>`;
  }).join('')}`;
  document.body.append(menu);
  menu.style.left = `${Math.min(x, innerWidth - menu.offsetWidth - 8)}px`;
  menu.style.top = `${Math.min(y, innerHeight - menu.offsetHeight - 8)}px`;
  menu.querySelectorAll('[data-pick-version]').forEach((button) => button.addEventListener('click', () => {
    state.versionPick[`${kind}:${id}`] = Number(button.dataset.pickVersion); closeVersionMenu(); renderLibrary();
  }));
  menu.querySelectorAll('[data-delete-version]').forEach((button) => button.addEventListener('click', () => {
    // Show that version's card, then use its own Remove button (same checks and confirmation).
    state.versionPick[`${kind}:${id}`] = Number(button.dataset.deleteVersion); closeVersionMenu(); renderLibrary();
    document.querySelector(`[${REMOVE_ATTR[kind]}="${CSS.escape(id)}@${button.dataset.deleteVersion}"]`)?.click();
  }));
  return true;
}
document.addEventListener('click', (event) => { if (!event.target.closest('#library-version-menu, [data-version-menu]')) closeVersionMenu(); });
document.addEventListener('keydown', (event) => { if (event.key === 'Escape') closeVersionMenu(); });
window.addEventListener('scroll', closeVersionMenu);
function renderLibrary() {
  if (!state.libraryOpen) return;
  const labels = {icons:'Images', blocks:'Blocks', categories:'Book Formats'};
  const kind = state.libraryTab;
  const itemKind = kind === 'icons' && state.libraryImageTab === 'pictures' ? 'pictures' : kind;
  const storedItems = state.library?.[itemKind] || [];
  const items = kind === 'blocks' ? storedItems.filter((item) => item.spec?.schema_version === 2) : kind === 'categories' ? [] : storedItems;
  const v2Formats = kind === 'categories' ? (formatV2Catalog()?.formats || []) : [];
  const shownFormats = newestPerItem('formats', v2Formats), shownItems = newestPerItem(itemKind, items);
  const v2List = v2Formats.length ? `<div class="format-list-section"><span class="eyebrow">BOOK FORMATS</span>${shownFormats.map((item) => {
    const ref = recordRef(item);
    const status = item.active ? 'Tested and active' : item.enabled ? 'Needs retest' : 'Disabled';
    const toggle = item.active ? 'Disable' : item.enabled ? 'Retest & activate' : 'Test & enable';
    const [attention, badge] = itemAttention('formats', item);
    return `<article class="library-item ${attention}"${versionMenuAttr('formats', item)} data-search="${safe(searchText(recordLabel(item), ref?.id, item.spec?.description || item.description))}"><div><strong>${safe(recordLabel(item))} <span class="library-version">v${ref?.version || '?'}</span>${versionBadge('formats', item)}${attentionBadge(badge)}</strong><small>${safe(ref?.id)} · ${status}</small><p>${safe(item.spec?.description || item.description || 'Versioned Book Format')}</p></div><div class="button-row"><button class="button button-small" type="button" data-format-v2-clone="${safe(refKeyValue(item))}">Create new version</button><button class="button button-small" type="button" data-format-v2-enable="${safe(refKeyValue(item))}" data-task-key="format-enable:${safe(refKeyValue(item))}">${toggle}</button><button class="button button-small button-danger" type="button" data-format-v2-remove="${safe(refKeyValue(item))}">Remove</button></div></article>`;
  }).join('')}</div>` : '';
  const showingPictures = itemKind === 'pictures';
  const imageTabs = kind === 'icons' ? `<div class="image-kind-tabs" role="tablist" aria-label="Image types"><button type="button" class="button ${showingPictures ? '' : 'active'}" data-image-tab="icons" role="tab" aria-selected="${!showingPictures}">Icons</button><button type="button" class="button ${showingPictures ? 'active' : ''}" data-image-tab="pictures" role="tab" aria-selected="${showingPictures}">Pictures</button></div>` : '';
  const builtIn = kind === 'icons' && !showingPictures ? `<details class="built-in-icons"><summary>Built-in Lucide icons (${(state.library?.built_in_icons || []).length})</summary><p>These are already installed and read-only.</p><div>${(state.library?.built_in_icons || []).map((icon) => `<span data-search="${safe(searchText(icon.label, icon.id, icon.keywords || []))}" title="${safe((icon.keywords || []).join(', '))}">${safe(icon.label)}<small>${safe(icon.id)}</small></span>`).join('')}</div></details>` : '';
  const emptyMessage = showingPictures ? 'No uploaded pictures yet. Add transparent PNG artwork for objects such as cats, hats, or books.' : kind === 'icons' ? 'No uploaded icons yet. The built-in Lucide icons are still available.' : 'Nothing here yet. Use the designer to add your first item.';
  const sectionLabel = showingPictures ? 'Pictures' : kind === 'icons' ? 'Icons' : labels[kind];
  const editor = showingPictures ? `<section class="card library-editor"><span class="eyebrow">PICTURE LIBRARY</span><h2>Add workbook pictures</h2><p>Pictures are normalized, versioned, and checked before blocks can use them.</p>${bulkPictureEditor()}</section>` : libraryEditor();
  $('#main').innerHTML = `<div class="book-head library-head"><div class="book-head-copy"><span class="eyebrow">STUDIO LIBRARY</span><h1>Studio Library</h1><p class="book-meta">Icons, pictures, blocks and Book Formats. New versions never change books you already made.</p></div><div class="hero-actions"><button class="button button-small" id="library-refresh" type="button">↻ Refresh</button><button class="button button-small" id="claude-export" type="button" title="Save your blocks, pictures and formats for a Claude Project that plans a niche's Book Format">✦ Export for Claude Project</button></div></div><div id="claude-export-result" class="notice notice-success claude-export-result ${state.claudeExport ? '' : 'hidden'}" role="status">${state.claudeExport ? claudeExportMessage(state.claudeExport) : ''}</div><div class="library-tabs" role="tablist" aria-label="Library items">${Object.entries(labels).map(([key,label]) => `<button type="button" class="button ${key === kind ? 'active' : ''}" data-library-tab="${key}" role="tab" aria-selected="${key === kind}">${label}</button>`).join('')}</div>${imageTabs}<div id="library-activity" class="activity-panel hidden" role="status"></div><div id="library-error" class="notice notice-error ${state.libraryError || state.libraryDiagnostics ? '' : 'hidden'}" role="alert">${safe([state.libraryError, state.libraryDiagnostics].filter(Boolean).join('\n'))}</div><div id="library-notice" class="notice notice-success ${state.libraryNotice ? '' : 'hidden'}" role="status">${safe(state.libraryNotice)}</div><div class="library-grid"><section class="card library-list"><h2>${sectionLabel}</h2>${searchBox('library-search', `Search ${showingPictures ? 'pictures' : kind === 'icons' ? 'icons (yours and built-in)' : kind === 'blocks' ? 'blocks' : 'formats'} by name or keyword…`, state.librarySearch[itemKind] || '')}<p>${showingPictures ? 'Disabling hides a picture from new blocks and formats. Existing books keep their exact pinned picture.' : kind === 'categories' ? 'Only tested formats appear when creating a new book. Existing books keep their pinned versions.' : 'Disabling hides a version from new designs; it does not damage books already using it.'}</p>${retestAllButton(kind, showingPictures, items, v2Formats)}${items.length && BULK_NAMES[itemKind] ? bulkBar(itemKind) : ''}<div class="library-scroll">${v2List}${items.length ? shownItems.map((item) => `<article class="library-item ${showingPictures ? 'picture-library-item' : ''} ${itemAttention(itemKind,item)[0]}"${versionMenuAttr(itemKind, item)} data-search="${safe(searchText(item.label, item.id, item.spec?.keywords || [], item.spec?.content_prompt || '', item.spec?.size ? item.spec.size.replaceAll('_',' ') : ''))}">${showingPictures ? selectBox('pictures', item) : ''}${showingPictures ? `<img class="picture-thumb" src="${safe(picturePreviewUrl(item))}" alt="Preview of ${safe(item.label)}" loading="lazy" decoding="async">` : ''}<div>${!showingPictures && BULK_NAMES[kind] ? selectBox(kind, item) : ''}<strong>${safe(item.label)} <span class="library-version">v${item.version}</span>${versionBadge(itemKind, item)}${attentionBadge(itemAttention(itemKind,item)[1])}</strong><small>${safe(item.id)} · ${showingPictures ? (item.active === false || item.enabled === false ? 'Disabled for new designs' : 'Available for new designs') : item.spec?.schema_version === 2 ? (item.available_for_formats === false ? 'Needs a new print test after Studio was updated' : `Ready for Book Formats${Array.isArray(item.age_bands) ? ` · fits ages ${item.age_bands.join(', ')}` : ''}`) : item.active ? 'Active' : item.enabled ? 'Needs retest' : 'Disabled'}</small><p>${safe(libraryRecordDescription(itemKind,item))}</p>${showingPictures ? pictureItemActions(item) : ''}</div>${showingPictures ? '' : `<div class="button-row">${libraryItemActions(kind,item)}</div>`}</article>`).join('') : v2Formats.length ? '' : `<p class="muted">${emptyMessage}</p>`}${builtIn}</div></section>${editor}</div>`;
  renderSidebar();
  remember(libraryView());
  if (placeInlineMessage() && state.inlineError?.kind === 'success') $('#library-notice')?.classList.add('hidden');
  renderActivity();
  bindChoiceSearches();
  $('#library-search')?.addEventListener('input', (event) => { state.librarySearch[itemKind] = event.target.value; applyLibrarySearch(); });
  applyLibrarySearch();
  closeVersionMenu();
  document.querySelectorAll('[data-version-card]').forEach((card) => card.addEventListener('contextmenu', (event) => {
    if (event.target.closest('input, textarea')) return;
    const [kind, id] = card.dataset.versionCard.split('|');
    if (showVersionMenu(kind, id, event.clientX, event.clientY)) event.preventDefault();
  }));
  document.querySelectorAll('[data-version-menu]').forEach((button) => button.addEventListener('click', (event) => {
    const [kind, id] = button.dataset.versionMenu.split('|'), rect = button.getBoundingClientRect();
    if ($('#library-version-menu')) closeVersionMenu(); else showVersionMenu(kind, id, rect.left, rect.bottom + 4);
  }));
  $('#format-v2-exit')?.addEventListener('click', () => {
    if (state.formatV2Wizard.step > 1 && !confirm('Leave this Book Format? The choices you made here are not saved. Your saved formats are not changed.')) return;
    leaveLibraryEditor(); renderLibrary();
  });
  document.querySelectorAll('[data-library-tab]').forEach((button) => button.addEventListener('click', () => {
    state.libraryTab = button.dataset.libraryTab; state.libraryError = ''; state.libraryNotice = ''; renderLibrary();
  }));
  document.querySelectorAll('[data-image-tab]').forEach((button) => button.addEventListener('click', () => {
    state.libraryImageTab = button.dataset.imageTab; state.libraryError = ''; state.libraryNotice = ''; renderLibrary();
  }));
  $('#library-refresh').addEventListener('click', loadLibrary);
  $('#claude-export').addEventListener('click', exportForClaude);
  $('#library-retest-all')?.addEventListener('click', (event) => retestAll(event.currentTarget));
  $('#library-clear')?.addEventListener('click', () => {
    state.libraryDrafts[kind] = null; state.libraryError = '';
    if (kind === 'blocks') { state.blockLabPrompt = ''; state.blockLabPackage = ''; state.blockLabPreview = null; claudeFill.messages.block = null; }
    state.libraryNotice = ''; renderLibrary();
  });
  // Block Lab uses the form only for native required-field validation. It has
  // no legacy submit action; its two explicit buttons drive prompt/import.
  $('#library-form')?.addEventListener('submit', (event) => event.preventDefault());
  $('#library-bulk-files')?.addEventListener('change', (event) => {
    state.libraryBulkIcons = [...(event.target.files || [])];
    const list = $('#library-bulk-selection');
    list.innerHTML = state.libraryBulkIcons.length ? state.libraryBulkIcons.map((file) => `<span><strong>${safe(iconNameFromFile(file.name))}</strong><small>${safe(file.name)}</small></span>`).join('') : '<span class="muted">No files selected yet.</span>';
    const button = $('#library-bulk-import');
    button.disabled = !state.libraryBulkIcons.length;
    button.textContent = `Validate and import ${state.libraryBulkIcons.length} icon${state.libraryBulkIcons.length === 1 ? '' : 's'}`;
  });
  $('#library-bulk-import')?.addEventListener('click', importBulkIcons);
  $('#library-picture-files')?.addEventListener('change', (event) => {
    state.libraryBulkPictures = [...(event.target.files || [])];
    const list = $('#library-picture-selection');
    list.innerHTML = state.libraryBulkPictures.length ? state.libraryBulkPictures.map((file) => `<span><strong>${safe(assetNameFromFile(file.name))}</strong><small>${safe(file.name)} · ${Math.max(1,Math.round(file.size / 1024))} KiB</small></span>`).join('') : '<span class="muted">No PNG pictures selected yet.</span>';
    const button = $('#library-picture-import');
    button.disabled = !state.libraryBulkPictures.length;
    button.textContent = `Validate and import ${state.libraryBulkPictures.length} picture${state.libraryBulkPictures.length === 1 ? '' : 's'}`;
  });
  $('#library-picture-import')?.addEventListener('click', importBulkPictures);
  $('#block-lab-generate')?.addEventListener('click', generateBlockLabPrompt);
  $('#block-lab-copy')?.addEventListener('click', copyBlockLabPrompt);
  $('#block-lab-import')?.addEventListener('click', importBlockLabPackage);
  $('#block-lab-approve')?.addEventListener('click', approveBlockLabPackage);
  $('#block-lab-copy-correction')?.addEventListener('click', () => copyText(
    blockLabCorrection(`The block does not print well at any reader age. Keep the block's purpose; shorten or enlarge its content so the longest content fits and typical content fills the block.\n${blockLabPreviewProblems(state.blockLabPreview)}`),
    'Correction request copied. Paste it into ChatGPT.'));
  $('#block-lab-package')?.addEventListener('input', (event) => {
    state.blockLabPackage = event.target.value;
    // An edited package must be tested again before it can be approved.
    if (state.blockLabPreview) { state.blockLabPreview = null; $('#block-lab-preview').innerHTML = ''; }
  });
  bindFormatV2Wizard();
  bindGridPanel();
  bindIconMaker();
  bindClaudeFill($('#main'));
  document.querySelectorAll('[data-library-clone]').forEach((button) => button.addEventListener('click', () => {
    const item = items.find((entry) => definitionKey(entry) === button.dataset.libraryClone);
    if (!item) return;
    state.libraryDrafts[kind] = {id:item.id, label:item.label, spec:JSON.parse(JSON.stringify(item.spec))};
    if (kind === 'blocks' && item.spec?.schema_version === 2) {
      state.blockLabPrompt = ''; state.blockLabPackage = '';
    }
    state.libraryError = ''; state.libraryNotice = `Editing a new version of ${item.label}. The old version is protected.`;
    renderLibrary(); $('#library-form input[name="label"]')?.focus();
  }));
  document.querySelectorAll('[data-format-v2-clone]').forEach((button) => button.addEventListener('click', () => {
    const item = v2Formats.find((entry) => refKeyValue(entry) === button.dataset.formatV2Clone);
    if (!item) return;
    const draft = formatDraftFromRecord(item), upgraded = useNewestBlocks(draft);
    state.formatV2Wizard = {step:1, draft};
    state.libraryNotice = `Editing a new protected version of ${recordLabel(item)}. Existing books and version ${recordRef(item)?.version} stay unchanged.` +
      (upgraded.length ? ` Switched to the newest blocks: ${upgraded.join(', ')}.` : '');
    renderLibrary(); $('#format-label')?.focus();
  }));
  document.querySelectorAll('[data-format-v2-enable]').forEach((button) => button.addEventListener('click', async () => {
    const item = v2Formats.find((entry) => refKeyValue(entry) === button.dataset.formatV2Enable);
    const ref = recordRef(item); if (!item || !ref) return;
    button.disabled = true; state.libraryError = '';
    try {
      const activate = !item.active;
      await api(`/api/library/v2/formats/${encodeURIComponent(ref.id)}/${ref.version}/enabled`, {method:'POST', body:JSON.stringify({enabled:activate})});
      librarySuccess(`${recordLabel(item)} v${ref.version} ${activate ? 'tested and activated' : 'disabled'}. Existing books are unchanged.`);
      await loadLibrary(); await loadDefinitions();
    } catch (error) { libraryFailure(error.message); button.disabled = false; }
  }));
  document.querySelectorAll('[data-format-v2-remove]').forEach((button) => button.addEventListener('click', async () => {
    const item = v2Formats.find((entry) => refKeyValue(entry) === button.dataset.formatV2Remove);
    const ref = recordRef(item); if (!item || !ref) return;
    if (!confirm(`Remove ${recordLabel(item)} v${ref.version}? Studio will refuse if an existing book uses it. This version number will never be reused.`)) return;
    button.disabled = true; state.libraryError = '';
    try {
      await api(`/api/library/v2/formats/${encodeURIComponent(ref.id)}/${ref.version}`, {method:'DELETE'});
      librarySuccess(`${recordLabel(item)} v${ref.version} was removed. Its version number remains protected.`);
      await loadLibrary(); await loadDefinitions();
    } catch (error) { libraryFailure(error.message); button.disabled = false; }
  }));
  document.querySelectorAll('[data-picture-enable]').forEach((button) => button.addEventListener('click', async () => {
    const item = items.find((entry) => `${entry.id}@${entry.version}` === button.dataset.pictureEnable);
    if (!item) return;
    const enabled = item.active === false || item.enabled === false;
    button.disabled = true; state.libraryError = '';
    try {
      await api(`/api/library/pictures/${encodeURIComponent(item.id)}/${item.version}/enabled`, {method:'POST',body:JSON.stringify({enabled})});
      librarySuccess(`${item.label} v${item.version} ${enabled ? 'is available to new blocks and formats again' : 'was hidden from new blocks and formats'}. Existing books are unchanged.`);
      await loadLibrary(); await loadDefinitions();
    } catch (error) { libraryFailure(error.message); button.disabled = false; }
  }));
  bindBulkSelection(itemKind, items);
  document.querySelectorAll('[data-picture-remove]').forEach((button) => button.addEventListener('click', async () => {
    const item = items.find((entry) => `${entry.id}@${entry.version}` === button.dataset.pictureRemove);
    if (!item || !confirm(`Remove ${item.label} v${item.version}? Studio will refuse if a block, Book Format, or existing book still needs it. The version number will never be reused.`)) return;
    button.disabled = true; state.libraryError = '';
    try {
      await api(`/api/library/pictures/${encodeURIComponent(item.id)}/${item.version}`, {method:'DELETE'});
      librarySuccess(`${item.label} v${item.version} was removed. Its version number remains protected.`);
      await loadLibrary(); await loadDefinitions();
    } catch (error) { libraryFailure(error.message); button.disabled = false; }
  }));
  $('#starter-fold')?.addEventListener('toggle', (event) => { state.starterOpen = event.target.open; });
  $('#block-classic-pack')?.addEventListener('click', async (event) => {
    const button = event.currentTarget;
    button.disabled = true; button.textContent = 'Testing classic blocks…'; state.libraryError = '';
    try {
      const result = await api('/api/library/blocks/classic-pack', {method:'POST'});
      librarySuccess(result.installed.length ? `Added ${result.installed.length} classic block${result.installed.length === 1 ? '' : 's'}.${result.skipped.length ? ` ${result.skipped.length} already in your library were left unchanged.` : ''}` : 'All classic blocks are already in your library.');
      await loadLibrary();
    } catch (error) { libraryFailure(error.message); button.disabled = false; button.textContent = 'Add classic blocks'; }
  });
  $('#block-starter-pack')?.addEventListener('click', async (event) => {
    const button = event.currentTarget;
    button.disabled = true; button.textContent = 'Testing starter blocks…'; state.libraryError = '';
    try {
      const result = await api('/api/library/blocks/starter-pack', {method:'POST'});
      librarySuccess(result.installed.length ? `Added ${result.installed.length} starter block${result.installed.length === 1 ? '' : 's'}.${result.skipped.length ? ` ${result.skipped.length} already in your library were left unchanged.` : ''}` : 'All starter blocks are already in your library.');
      await loadLibrary();
    } catch (error) { libraryFailure(error.message); button.disabled = false; button.textContent = 'Add starter blocks'; }
  });
  document.querySelectorAll('[data-block-retest]').forEach((button) => button.addEventListener('click', async () => {
    const item = items.find((entry) => definitionKey(entry) === button.dataset.blockRetest);
    if (!item) return;
    button.disabled = true; button.textContent = 'Running print test…'; state.libraryError = '';
    try {
      await api(`/api/library/blocks/${encodeURIComponent(item.id)}/${item.version}/retest`, {method:'POST'});
      librarySuccess(`${item.label} is ready for new Book Formats.`);
      await loadLibrary();
    } catch (error) { libraryFailure(error.message); button.disabled = false; button.textContent = 'Retest for Book Formats'; }
  }));
  document.querySelectorAll('[data-library-enable]').forEach((button) => button.addEventListener('click', async () => {
    const item = items.find((entry) => definitionKey(entry) === button.dataset.libraryEnable);
    if (!item) return;
    button.disabled = true; state.libraryError = '';
    try {
      const activate = !item.active;
      await api(`/api/library/${kind}/${encodeURIComponent(item.id)}/${item.version}/enabled`, {method:'POST', body:JSON.stringify({enabled:activate})});
      librarySuccess(`${item.label} v${item.version} ${activate ? 'tested and activated' : 'disabled'}. Existing books are unchanged.`);
      await loadLibrary(); await loadDefinitions();
    } catch (error) { libraryFailure(error.message); button.disabled = false; }
  }));
  document.querySelectorAll('[data-library-remove]').forEach((button) => button.addEventListener('click', async () => {
    const item = items.find((entry) => definitionKey(entry) === button.dataset.libraryRemove);
    if (!item || !confirm(`Remove ${item.label} v${item.version}? Studio will refuse if a book or category still needs it.`)) return;
    button.disabled = true; state.libraryError = '';
    try {
      await api(`/api/library/${kind}/${encodeURIComponent(item.id)}/${item.version}`, {method:'DELETE'});
      librarySuccess(`${item.label} v${item.version} removed from the Library.`);
      await loadLibrary(); await loadDefinitions();
    } catch (error) { libraryFailure(error.message); button.disabled = false; }
  }));
}
function captureFormatV2Step() {
  const form = $('#format-v2-form'); if (!form) return;
  const draft = formatV2Draft(), step = FORMAT_STEP_BODY[Number(form.dataset.step)];
  if (step === 1) {
    draft.id = $('#format-id').value.trim(); draft.label = $('#format-label').value.trim();
    draft.description = $('#format-description').value.trim();
    draft.page.age_band = $('#format-age-band').value;
    draft.trims = [...document.querySelectorAll('[data-format-trim]:checked')].map((input) => input.value);
  } else if (step === 3) {
    draft.blocks = [...document.querySelectorAll('[data-format-block]:checked')].map((input) => input.value);
    autoSelectResources(draft);
  } else if (step === 5) {
    draft.progression.mode = document.querySelector('[name="format-progression-mode"]:checked')?.value || 'flat';
    if (draft.progression.mode === 'custom') draft.progression.phases = [...document.querySelectorAll('[data-format-phase]')].map((element) => ({
      id:element.querySelector('[data-phase-field="id"]').value.trim(),
      label:element.querySelector('[data-phase-field="label"]').value.trim(),
      weight:Number(element.querySelector('[data-phase-field="weight"]').value),
      difficulty:Number(element.querySelector('[data-phase-field="difficulty"]').value),
      block_ids:[...element.querySelectorAll('[data-phase-block]:checked')].map((input) => input.value)
    }));
  } else if (step === 6) {
    if ($('#format-body-font')) draft.fonts = {body:$('#format-body-font').value, heading:$('#format-heading-font').value};
    draft.theme = {heading_color:$('#format-heading-color').value, rule_color:$('#format-rule-color').value, accent_color:$('#format-accent-color').value, block_style:$('#format-block-style').value};
    draft.page.slot_padding_pt = Number($('#format-slot-padding').value);
  }
}
function validateFormatV2Step(step, draft) {
  step = FORMAT_STEP_BODY[step] || step;
  if (step === 1) {
    if (!/^[a-z][a-z0-9-]{0,63}$/.test(draft.id)) return 'Use a lowercase format ID such as cvc-practice.';
    if (!draft.label || !draft.description) return 'Enter the format name and what the workbook is for.';
    if (!draft.trims.length) return 'Choose at least one print size.';
  }
  if (step === 3) {
    if (!draft.blocks.length) return 'Choose at least one block.';
    const fits = new Set(blocksForAge(draft).filter(resourcesAvailable).map(refKeyValue));
    const wrong = draft.blocks.filter((key) => !fits.has(key));
    if (wrong.length) return `These blocks do not fit ages ${draft.page.age_band || '7-9'}: ${wrong.map((key) => recordLabel(findV2Record('blocks', key) || {id:key.split('@')[0]})).join(', ')}. Untick them or choose another reader age in Basics.`;
  }
  if (step === 5) {
    // A phase with one activity can only print the same page again and again.
    const thin = formatProgressionPhases(draft).filter((phase) => new Set(phase.block_ids).size < 2);
    if (thin.length) return draft.progression.mode === 'custom' ?
      `Give every phase at least two different blocks, so its pages can vary. Too few in: ${thin.map((phase) => phase.label || phase.id).join(', ')}.` :
      'Choose at least two blocks in Blocks, so the pages can vary.';
  }
  if (step === 5 && draft.progression.mode === 'custom') {
    const phases = draft.progression.phases;
    if (!phases.length) return 'Add at least one custom phase.';
    if (phases.some((phase) => !/^[a-z][a-z0-9-]{0,63}$/.test(phase.id) || !phase.label)) return 'Every custom phase needs a lowercase ID and a name.';
    if (new Set(phases.map((phase) => phase.id)).size !== phases.length) return 'Each custom phase needs a different ID.';
    if (phases.some((phase) => !Number.isInteger(phase.weight) || phase.weight < 1 || phase.weight > 100 || !Number.isInteger(phase.difficulty) || phase.difficulty < 1 || phase.difficulty > 5 || !phase.block_ids.length)) return 'Every custom phase needs a percentage, difficulty from 1 to 5, and at least one block.';
    const total = phases.reduce((sum, phase) => sum + phase.weight, 0);
    if (total !== 100) return `Custom phase percentages must total 100. They currently total ${total}.`;
    const used = new Set(phases.flatMap((phase) => phase.block_ids));
    const missing = draft.blocks.map((key) => key.split('@')[0]).filter((id) => !used.has(id));
    if (missing.length) return `Use every selected block in at least one phase. Missing: ${missing.join(', ')}.`;
  }
  return '';
}
function bindFormatV2Wizard() {
  const form = $('#format-v2-form'); if (!form) return;
  $('#format-v2-next')?.addEventListener('click', () => {
    if (!form.reportValidity()) return;
    captureFormatV2Step();
    const message = validateFormatV2Step(state.formatV2Wizard.step,formatV2Draft());
    if (message) { libraryFailure(message); return; }
    if (FORMAT_STEP_BODY[state.formatV2Wizard.step] === 3) autoSelectResources(formatV2Draft());
    state.libraryError = ''; state.formatV2Wizard.step += 1; renderLibrary();
  });
  // Save every tick immediately, so searching, going back or a refresh of
  // the Library never loses a choice.
  form.addEventListener('change', (event) => {
    if (event.target.matches('[data-choice-search]')) return;
    try { captureFormatV2Step(); } catch { /* the step is captured again on Continue */ }
    updateChoiceSummaries();
  });
  updateChoiceSummaries();
  $('#format-v2-back')?.addEventListener('click', () => {
    captureFormatV2Step(); state.libraryError = '';
    state.formatV2Wizard.step = Math.max(1,state.formatV2Wizard.step - 1); renderLibrary();
  });
  document.querySelectorAll('[name="format-progression-mode"]').forEach((input) => input.addEventListener('change', () => {
    captureFormatV2Step(); state.libraryError = ''; renderLibrary();
  }));
  document.querySelectorAll('[data-format-block]').forEach((input) => input.addEventListener('change', () => {
    if (!input.checked) return;
    document.querySelectorAll(`[data-format-block][data-ref-id="${CSS.escape(input.dataset.refId)}"]`).forEach((peer) => {
      if (peer !== input) peer.checked = false;
    });
  }));
  $('#format-add-phase')?.addEventListener('click', () => {
    captureFormatV2Step(); const draft = formatV2Draft(), index = draft.progression.phases.length + 1;
    draft.progression.phases.push({id:`phase-${index}`,label:`Phase ${index}`,weight:index === 1 ? 100 : 1,difficulty:Math.min(index,5),block_ids:draft.blocks.map((key) => key.split('@')[0])});
    renderLibrary();
  });
  document.querySelectorAll('[data-format-remove-phase]').forEach((button) => button.addEventListener('click', () => {
    captureFormatV2Step(); formatV2Draft().progression.phases.splice(Number(button.dataset.formatRemovePhase),1); renderLibrary();
  }));
  $('#format-upload-font')?.addEventListener('click', uploadFormatFont);
  $('#format-v2-activate')?.addEventListener('click', activateFormatV2);
}
function uploadedRecord(result, kind) {
  return result?.record || result?.[kind] || result?.item || result;
}
function addFormatInventory(kind, record) {
  const catalog = formatV2Catalog(), key = refKeyValue(record);
  if (!catalog || !key) return false;
  catalog[kind] ||= [];
  catalog[kind] = catalog[kind].filter((item) => refKeyValue(item) !== key).concat(record);
  return true;
}
async function uploadFormatFont() {
  const id = $('#format-font-id').value.trim(), label = $('#format-font-label').value.trim();
  const file = $('#format-font-file').files?.[0];
  if (!/^[a-z][a-z0-9-]{0,63}$/.test(id) || !label || !file) { libraryFailure('Enter a lowercase font ID, a name, and choose a TTF or OTF file.'); return; }
  captureFormatV2Step();
  const button = $('#format-upload-font'); button.disabled = true; button.textContent = 'Checking embedding rights and print safety…';
  try {
    const result = await api(`/api/library/v2/fonts?id=${encodeURIComponent(id)}&label=${encodeURIComponent(label)}`, {method:'POST',body:file,raw:true});
    const record = uploadedRecord(result,'font');
    if (!addFormatInventory('fonts',record)) throw new Error('Studio validated the font but did not return its version.');
    const key = refKeyValue(record), draft = formatV2Draft();
    if (!draft.fonts.body) draft.fonts.body = key;
    if (!draft.fonts.heading) draft.fonts.heading = key;
    librarySuccess(`${recordLabel(record)} was validated and is ready to embed.`); state.libraryError = ''; renderLibrary();
  } catch (error) { libraryFailure(error.message); button.disabled = false; button.textContent = 'Validate and add font'; }
}
function buildFormatV2Payload(draft) {
  const ref = (key) => { const [id,version] = key.split('@'); return {id,version:Number(version)}; };
  // Every book made with a new format version uploads its own title page.
  const assets = [], title = {mode:'book-pdf'};
  const blocks = draft.blocks.map((key) => ({ref:ref(key),allowed_units:[blockUnits(findV2Record('blocks',key))]}));
  return {id:draft.id,label:draft.label,spec:{
    schema_version:2, description:draft.description, supported_trims:[...draft.trims], assets,
    icons:draft.icons.map(ref), pictures:(draft.pictures || []).map(ref),
    fonts:{body:ref(draft.fonts.body),heading:ref(draft.fonts.heading)},
    title_page:title, page_model:{kind:'vertical-units',units:15,slot_padding_pt:Number(draft.page.slot_padding_pt),max_slots:5,layout_revision:2,age_band:draft.page.age_band || '7-9',block_fit:'fill-4'},
    blocks, progression:{mode:draft.progression.mode,allocation:'largest-remainder',phases:formatProgressionPhases(draft)},
    theme:{...draft.theme}
  }};
}
async function activateFormatV2() {
  const form = $('#format-v2-form');
  if (form && !form.reportValidity()) return;
  captureFormatV2Step(); const draft = formatV2Draft();
  autoSelectResources(draft);
  for (let step=1; step<FORMAT_STEP_NAMES.length; step += 1) {
    const message = validateFormatV2Step(step,draft);
    if (message) { libraryFailure(message); return; }
  }
  const problem = resourceProblem(draft);
  if (problem) { libraryFailure(problem); return; }
  const payload = buildFormatV2Payload(draft), button = $('#format-v2-activate');
  button.disabled = true; button.textContent = 'Testing every block, trim and print rule…'; state.libraryError = '';
  try {
    const result = await api('/api/library/v2/formats',{method:'POST',body:JSON.stringify(payload)});
    const saved = uploadedRecord(result,'format');
    librarySuccess(`${recordLabel(saved) || draft.label} passed the private print test and is active. Existing books are unchanged.`);
    state.formatV2Wizard = {step:1,draft:null};
    await loadLibrary(); await loadDefinitions();
  } catch (error) { libraryFailure(error.message); button.disabled = false; button.textContent = 'Run private print test & activate'; }
}
// A new format version starts from the newest saved version of each block,
// so edited blocks reach the book without unticking and ticking by hand.
function useNewestBlocks(draft) {
  const newest = new Map();
  for (const item of blocksForAge(draft)) {
    const ref = recordRef(item);
    if (ref && (!newest.has(ref.id) || recordRef(newest.get(ref.id)).version < ref.version)) newest.set(ref.id, item);
  }
  const upgraded = [];
  draft.blocks = [...new Set(draft.blocks.map((key) => {
    const [id, version] = key.split('@'), item = newest.get(id);
    if (!item || recordRef(item).version <= Number(version)) return key;
    upgraded.push(`${recordLabel(item)} v${version} → v${recordRef(item).version}`);
    return refKeyValue(item);
  }))];
  if (upgraded.length) autoSelectResources(draft);
  return upgraded;
}
function formatDraftFromRecord(record) {
  const draft = blankFormatV2Draft(), spec = record.spec || {}, ref = recordRef(record);
  draft.id = ref?.id || record.id || ''; draft.label = recordLabel(record); draft.description = spec.description || '';
  draft.trims = [...(spec.supported_trims || draft.trims)]; draft.icons = (spec.icons || []).map(refKeyValue);
  draft.pictures = (spec.pictures || []).map(refKeyValue);
  draft.fonts = {body:refKeyValue(spec.fonts?.body),heading:refKeyValue(spec.fonts?.heading)};
  draft.blocks = (spec.blocks || []).map((item) => refKeyValue(item.ref)).filter(Boolean);
  draft.progression = {mode:spec.progression?.mode || 'flat',phases:JSON.parse(JSON.stringify(spec.progression?.phases || []))};
  draft.theme = {...draft.theme,...(spec.theme || {})}; draft.page.slot_padding_pt = Number(spec.page_model?.slot_padding_pt ?? 6); draft.page.age_band = spec.page_model?.age_band || '7-9'; draft.theme.block_style = spec.theme?.block_style || 'card';
  return draft;
}
async function generateBlockLabPrompt() {
  const form = $('#library-form');
  const id = form.elements.namedItem('id').value.trim();
  const label = form.elements.namedItem('label').value.trim();
  const goal = $('#block-lab-goal').value.trim();
  if (!id || !label || !goal) { libraryFailure('Enter the block ID, name, and what the child should do.'); return; }
  const trims = ['6x9','8.5x11'];
  const button = $('#block-lab-generate'); button.disabled = true;
  button.textContent = 'Building exact instructions…'; state.libraryError = '';
  try {
    const result = await api('/api/library/blocks/prompt', {method:'POST', body:JSON.stringify({
      id, label, size:$('#block-lab-size').value, goal, trims,
      placement:(state.blockLabPlacement = $('#block-lab-placement')?.value || 'grid')
    })});
    state.blockLabPrompt = result.prompt;
    $('#block-lab-prompt').value = result.prompt;
    $('#block-lab-prompt-panel').classList.remove('hidden');
    const pasteStep = $('.block-lab-import .work-num'); if (pasteStep) pasteStep.textContent = '3';
    button.textContent = 'Refresh instructions'; button.disabled = false;
    state.libraryNotice = `Instructions ready for block ${id} version ${result.version}. They include ${result.icon_count} icons, ${result.picture_count || 0} pictures, and exact print measurements.`;
    const notice = $('#library-notice'); notice.textContent = state.libraryNotice; notice.classList.remove('hidden');
  } catch (error) {
    libraryFailure(error.message); button.textContent = 'Create instructions for ChatGPT'; button.disabled = false;
  }
}
async function copyBlockLabPrompt() {
  const textarea = $('#block-lab-prompt');
  if (!textarea?.value) return;
  try { await navigator.clipboard.writeText(textarea.value); toast('Block instructions copied.'); }
  catch { textarea.focus(); textarea.select(); toast('Instructions selected. Press Ctrl+C to copy.'); }
}
function blockLabPreviewProblems(preview) {
  return Object.entries(preview.quality || {}).flatMap(([band, trims]) => Object.entries(trims).flatMap(([trim, quality]) =>
    (quality.failures || []).map((failure) => `Ages ${band} on ${trim}: ${failure}${quality.fill !== null && quality.fill !== undefined ? ` (${Math.floor(quality.fill * 100)}% filled)` : ''}`))).join('\n');
}
// What Studio guarantees for every page of this block, and what a person must still look at.
function blockLabRulesMarkup(rules) {
  if (!rules) return '';
  const group = (title, note, items, kind, empty) => (items.length || empty) ? `<div class="block-rules-group block-rules-${kind}"><strong>${safe(title)}</strong><small>${safe(items.length ? note : empty)}</small>${items.length ? `<ul>${items.map((item) => `<li>${safe(item)}</li>`).join('')}</ul>` : ''}</div>` : '';
  return `<section class="block-rules"><h5>Rules for every page</h5>
    ${group('✓ Checked by Studio', 'A page that breaks one of these is refused.', rules.checked || [], 'checked', 'None yet. Ask the AI to add checks for what can be counted or compared.')}
    ${group('⚙ Worked out by Studio', 'ChatGPT never has to get these right.', rules.calculated || [], 'calculated', '')}
    ${group('👁 Not checked by Studio', 'Look at these on the finished pages yourself.', rules.review || [], 'review', '')}</section>`;
}
function blockLabPreviewMarkup() {
  const preview = state.blockLabPreview;
  if (!preview) return '';
  const rows = Object.keys(preview.quality).map((band) => {
    const cells = ['6x9','8.5x11'].map((trim) => {
      const quality = preview.quality[band][trim];
      const image = (preview.previews || []).find((item) => item.band === band && item.trim === trim);
      const failures = quality.failures || [];
      return `<figure class="block-preview-cell ${failures.length ? 'fails' : 'passes'}">${image ? `<img src="data:image/png;base64,${image.png}" alt="Preview for ages ${safe(band)} on ${safe(trim)}">` : ''}<figcaption><strong>${safe(trim)}</strong> · ${failures.length ? 'Needs work' : 'Prints well'}${quality.fill !== null && quality.fill !== undefined ? ` · ${Math.floor(quality.fill * 100)}% filled` : ''}${failures.map((failure) => `<small>${safe(failure)}</small>`).join('')}</figcaption></figure>`;
    }).join('');
    return `<div class="block-preview-row"><h5>${safe(FORMAT_AGE_BANDS[band] || band)}</h5><div class="block-preview-cells">${cells}</div></div>`;
  }).join('');
  const summary = preview.can_save
    ? `Prints well for ages ${preview.age_bands.join(', ')}. Look at the pictures, then approve to save this version.`
    : 'This block does not print well at any reader age yet. Copy the problems below back to the AI and ask for a corrected package.';
  return `<div class="block-preview"><h4>Preview: ${safe(preview.label)} v${preview.version}</h4><p>${safe(summary)}</p>${blockLabRulesMarkup(preview.rules)}${rows}<div class="button-row"><button class="button button-primary" id="block-lab-approve" type="button" data-task-key="block-save" ${preview.can_save ? '' : 'disabled'}>Approve and save block</button>${preview.can_save ? '' : '<button class="button" id="block-lab-copy-correction" type="button">Copy a correction request for ChatGPT</button>'}</div></div>`;
}
async function importBlockLabPackage() {
  const textarea = $('#block-lab-package');
  const payload = textarea.value.trim();
  if (!payload) { libraryFailure('Paste the complete JSON package returned by the AI.'); return; }
  state.blockLabPackage = payload; state.blockLabPreview = null;
  const button = $('#block-lab-import'); button.disabled = true;
  button.textContent = 'Printing at every reader age…'; state.libraryError = '';
  try {
    const preview = await api('/api/library/blocks/preview', {
      method:'POST', body:JSON.stringify({package:payload})
    });
    state.blockLabPreview = {...preview, payload};
    renderLibrary();
    $('#block-lab-preview')?.scrollIntoView({block:'start'});
  } catch (error) {
    libraryFailure(error.message); button.textContent = 'Test and preview'; button.disabled = false;
  }
}
async function approveBlockLabPackage() {
  const preview = state.blockLabPreview;
  if (!preview?.can_save) return;
  const button = $('#block-lab-approve'); button.disabled = true; button.textContent = 'Saving…';
  state.libraryError = '';
  try {
    const record = await api('/api/library/blocks/import-package', {
      method:'POST', body:JSON.stringify({package:preview.payload, approved_fingerprint:preview.fingerprint})
    });
    state.blockLabPackage = ''; state.blockLabPrompt = ''; state.blockLabPreview = null;
    state.libraryDrafts.blocks = null; claudeFill.messages.block = null;
    librarySuccess(`${record.label} v${record.version} is saved. It prints well for ages ${(record.package?.proof?.age_bands || []).join(', ')} and is ready for the Book Format builder.`);
    await loadLibrary();
  } catch (error) {
    libraryFailure(error.message); button.textContent = 'Approve and save block'; button.disabled = false;
  }
}
async function importBulkIcons() {
  const button = $('#library-bulk-import');
  const files = state.libraryBulkIcons || [];
  if (!files.length) { libraryFailure('Select one or more SVG icons first.'); return; }
  if (files.length > 50) { libraryFailure('Choose no more than 50 icons at a time.'); return; }
  button.disabled = true; button.textContent = 'Reading and validating icons…';
  state.libraryError = ''; state.libraryNotice = '';
  try {
    const uploaded = [];
    for (const file of files) {
      if (file.size > 65536) throw new Error(`${file.name} is larger than 64 KiB.`);
      uploaded.push({filename:file.name, svg:await file.text()});
    }
    button.textContent = 'Running private icon proof…';
    const result = await api('/api/library/icons/bulk', {method:'POST', body:JSON.stringify({
      files:uploaded, license:$('#library-bulk-license').value,
      attribution:$('#library-bulk-attribution').value.trim(),
      source:$('#library-bulk-source').value.trim()
    })});
    state.libraryBulkIcons = [];
    const imported = result.imported || [], failed = result.failed || [];
    state.libraryNotice = imported.length ? `${imported.length} icon${imported.length === 1 ? '' : 's'} imported and activated.${imported.some((item) => item.new_version) ? ' Matching names became protected new versions.' : ''}` : '';
    await loadLibrary(); await loadDefinitions();
    if (failed.length) libraryFailure(failureLines(failed, imported.length ? `${imported.length} icon${imported.length === 1 ? ' was' : 's were'} added. These were not:` : 'These icons were not added:'));
  } catch (error) {
    libraryFailure(error.message); button.disabled = false;
    button.textContent = `Validate and import ${files.length} icon${files.length === 1 ? '' : 's'}`;
  }
}
function fileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ''));
    reader.onerror = () => reject(new Error(`Could not read ${file.name}.`));
    reader.readAsDataURL(file);
  });
}
async function importBulkPictures() {
  const button = $('#library-picture-import');
  const files = state.libraryBulkPictures || [];
  if (!files.length) { libraryFailure('Select one or more transparent PNG pictures first.'); return; }
  if (files.length > 50) { libraryFailure('Choose no more than 50 pictures at a time.'); return; }
  button.disabled = true; button.textContent = 'Reading and checking pictures…';
  state.libraryError = ''; state.libraryNotice = '';
  try {
    const uploaded = [];
    for (const file of files) {
      if (!/\.png$/i.test(file.name) || (file.type && file.type !== 'image/png')) throw new Error(`${file.name} is not a PNG file.`);
      uploaded.push({filename:file.name, png:await fileAsDataUrl(file)});
    }
    button.textContent = 'Normalizing pictures for print…';
    const result = await api('/api/library/pictures/bulk', {method:'POST', body:JSON.stringify({
      files:uploaded, license:$('#library-picture-license').value,
      attribution:$('#library-picture-attribution').value.trim(),
      source:$('#library-picture-source').value.trim()
    })});
    state.libraryBulkPictures = [];
    const imported = result.imported || [], failed = result.failed || [];
    const warningLines = imported.flatMap((item) => (item.warnings || []).map((warning) => `${item.label || item.filename}: ${typeof warning === 'string' ? (PICTURE_WARNINGS[warning] || warning) : warning.message || JSON.stringify(warning)}`));
    state.libraryNotice = imported.length ? `${imported.length} picture${imported.length === 1 ? '' : 's'} imported as safe, versioned PNG assets.${imported.some((item) => item.new_version) ? ' Matching names became protected new versions.' : ''}${warningLines.length ? `\nWarnings:\n${warningLines.join('\n')}` : ''}` : '';
    await loadLibrary(); await loadDefinitions();
    if (failed.length) libraryFailure(failureLines(failed, imported.length ? `${imported.length} picture${imported.length === 1 ? ' was' : 's were'} added. These were not:` : 'These pictures were not added:'));
  } catch (error) {
    libraryFailure(error.message); button.disabled = false;
    button.textContent = `Validate and import ${files.length} picture${files.length === 1 ? '' : 's'}`;
  }
}
function failureLines(failed, heading) {
  return [heading, ...failed.map((item) => {
    const extra = [...new Set(item.details || [])].filter((line) => line && !String(item.message).includes(line));
    return `• ${item.filename}: ${item.message}${extra.length ? ` ${extra.join(' ')}` : ''}`;
  })].join('\n');
}
function libraryFailure(message) {
  // Errors appear right under the button that caused them, with a Copy
  // button, instead of at the top of the page.
  state.inlineError = {selector:state.lastAction, message, kind:'error'};
  if (placeInlineMessage()) return;
  state.libraryError = message;
  const box = $('#library-error'); if (box) { box.textContent = message; box.classList.remove('hidden'); box.scrollIntoView({block:'nearest'}); }
}
async function loadLibrary() {
  try {
    state.library = await api('/api/library');
    const diagnostics = Object.entries(state.library?.diagnostics || {})
      .map(([name, message]) => `${name}: ${message}`);
    state.libraryDiagnostics = diagnostics.join('\n');
    renderLibrary();
  }
  catch (error) {
    if ($('#library-error')) { libraryFailure(error.message); return; }
    if (!state.libraryOpen) return;
    $('#main').innerHTML = `<div class="card library-loading"><div class="notice notice-error" role="alert">The Studio Library could not open: ${safe(error.message)}</div><button class="button button-primary" id="library-retry" type="button">Try again</button></div>`;
    $('#library-retry').addEventListener('click', openLibrary);
  }
}
async function openLibrary() {
  state.libraryOpen = true; state.libraryNotice = ''; state.libraryError = '';
  renderSidebar();
  if (state.library) renderLibrary();
  else $('#main').innerHTML = '<div class="card library-loading">Opening the Studio Library…</div>';
  await loadLibrary();
}
// From a book's page editor: open this block in the Library, ready to save a new version.
async function openBlockInLibrary(id, version) {
  if (state.libraryOpen && editingLibrary()) leaveLibraryEditor();
  state.libraryTab = 'blocks'; state.librarySearch.blocks = '';
  await openLibrary();
  const versions = (state.library?.blocks || []).filter((item) => item.id === id);
  if (!versions.length) {
    state.libraryError = `The block "${id}" is not in your Library, so it cannot get a new version here.`;
    renderLibrary(); return;
  }
  const newest = versions.reduce((best, item) => item.version > best.version ? item : best);
  state.libraryDrafts.blocks = {id:newest.id, label:newest.label, spec:JSON.parse(JSON.stringify(newest.spec))};
  state.blockLabPrompt = ''; state.blockLabPackage = '';
  const note = version && version !== newest.version ? ` Your book uses v${version}; this starts from the newest, v${newest.version}.` : '';
  state.libraryError = '';
  state.libraryNotice = `Editing a new version of ${newest.label}. The old version is protected.${note} After saving it, click Create new version on your Book Format (it picks up the newest blocks by itself), then open your book and use Fork this book → Keep this book's pages.`;
  renderLibrary();
  $('#library-form input[name="label"]')?.focus();
  document.querySelector('.library-editor')?.scrollIntoView({behavior:'smooth', block:'start'});
}
async function showForkForm() {
  const categories = (state.definitions?.categories || []).filter((item) => item.id !== 'legacy-workbook');
  $('#fork-category').innerHTML = categories.map((item) => `<option value="${safe(definitionKey(item))}">${safe(item.label)} · v${item.version}</option>`).join('');
  const error = $('#fork-error'); error.classList.add('hidden');
  if (!categories.length) { error.textContent = 'Create and enable a Guided Library category first.'; error.classList.remove('hidden'); }
  $('#fork-form [type="submit"]').disabled = !categories.length;
  let current = null;
  try { current = await api(`/api/projects/${encodeURIComponent(state.current.id)}/format`); } catch {}
  if (current?.id) {
    // Offer the newest other version of the same format first.
    const same = categories.filter((item) => item.id === current.id && item.version !== current.version)
      .sort((a, b) => b.version - a.version)[0];
    if (same) $('#fork-category').value = definitionKey(same);
  }
  $('#fork-dialog').showModal();
  loadForkCompare();
}
async function loadForkCompare() {
  const box = $('#fork-compare'); if (!box || !state.current) return;
  const [category_id, version] = $('#fork-category').value.split('@');
  if (!category_id) { box.innerHTML = ''; return; }
  box.innerHTML = '<p class="muted">Comparing the two versions…</p>';
  try {
    const query = `category_id=${encodeURIComponent(category_id)}&category_version=${encodeURIComponent(version)}`;
    const result = await api(`/api/projects/${encodeURIComponent(state.current.id)}/fork-preview?${query}`);
    if ($('#fork-category').value !== `${category_id}@${version}`) return;
    const list = (title, items, css='') => items.length ? `<div class="fork-compare-row ${css}"><strong>${safe(title)}</strong><span>${items.map((item) => safe(item)).join(', ')}</span></div>` : '';
    const keep = document.querySelector('input[name="fork_mode"][value="keep"]');
    if (!result.keep_supported) {
      box.innerHTML = `<div class="notice notice-info">${safe(result.reason)}</div>`;
    } else {
      box.innerHTML = `<div class="fork-compare-card"><span class="eyebrow">WHAT CHANGES</span>
        ${list('Same activities', result.same)}
        ${list('Updated activities', result.updated.map((item) => `${item.label} (v${item.from} → v${item.to})`), 'fork-updated')}
        ${list('Missing in the new version', result.removed, 'fork-removed')}
        ${list('New activities you could use', result.added)}
        ${list('Look and layout', result.look.length ? result.look : ['No changes'])}
        <p class="${result.keep_possible ? 'promise-ok' : 'promise-short'}">${result.keep_possible ? '✓ This book\'s pages can be kept.' : `⚠ Pages cannot be kept: ${safe(result.reason)}`}</p></div>`;
    }
    if (keep) {
      keep.disabled = !result.keep_possible;
      if (!result.keep_possible) document.querySelector('input[name="fork_mode"][value="fresh"]').checked = true;
    }
  } catch (error) { box.innerHTML = `<div class="notice notice-error">${safe(error.message)}</div>`; }
}


// --- Background work -------------------------------------------------------
// Print tests keep running on this PC when the window is closed or reloaded.
// The Library shows what is still running and what finished meanwhile.
const ACTIVITY_DISMISSED = 'studio-activity-dismissed';
function taskRunning(task) { return task.state === 'waiting' || task.state === 'running'; }
function dismissedActivity() {
  try { return new Set(JSON.parse(localStorage.getItem(ACTIVITY_DISMISSED) || '[]')); } catch { return new Set(); }
}
function dismissActivity() {
  const dismissed = dismissedActivity();
  state.activity.filter((task) => !taskRunning(task)).forEach((task) => dismissed.add(`${task.key}@${task.finished}`));
  try { localStorage.setItem(ACTIVITY_DISMISSED, JSON.stringify([...dismissed].slice(-200))); } catch { /* per-window convenience only */ }
  renderActivity();
}
function minutesText(seconds) {
  return seconds < 60 ? 'less than a minute' : `${Math.round(seconds / 60)} minute${Math.round(seconds / 60) === 1 ? '' : 's'}`;
}
function renderActivity() {
  const running = state.activity.filter(taskRunning);
  const dismissed = dismissedActivity();
  const finished = state.activity.filter((task) => !taskRunning(task) && !dismissed.has(`${task.key}@${task.finished}`));
  const box = $('#library-activity');
  if (box) {
    box.classList.toggle('hidden', !running.length && !finished.length);
    box.innerHTML = `${running.map((task) => `<div class="activity-row activity-running"><span class="activity-spinner" aria-hidden="true"></span><span><strong>${safe(task.label)}</strong> ${task.state === 'waiting' ? 'is waiting for the print test before it' : `has been running for ${minutesText(task.seconds)}`}. You can keep working or close this window; it keeps going and the result appears here.</span></div>`).join('')}${finished.map((task) => `<div class="activity-row ${task.state === 'error' ? 'activity-error' : 'activity-done'}"><span aria-hidden="true">${task.state === 'error' ? '✕' : '✓'}</span><span>${task.state === 'error' ? `<strong>${safe(task.label)} did not finish.</strong> ` : ''}${safe(task.message)}</span></div>`).join('')}${finished.length ? '<button class="button button-small" id="activity-dismiss" type="button">Dismiss finished</button>' : ''}`;
    $('#activity-dismiss')?.addEventListener('click', dismissActivity);
  }
  document.querySelectorAll('[data-task-key]').forEach((button) => {
    if (running.some((task) => task.key === button.dataset.taskKey)) {
      button.disabled = true; button.textContent = 'Running in the background…';
    }
  });
}
async function refreshActivity(announce=false) {
  let tasks;
  try { tasks = (await api('/api/library/activity')).tasks || []; } catch { return; }
  const before = new Map(state.activity.map((task) => [task.key, task.state]));
  state.activity = tasks;
  const justFinished = tasks.filter((task) => !taskRunning(task) && ['waiting','running'].includes(before.get(task.key)));
  renderActivity();
  if (announce && tasks.some(taskRunning) && !state.libraryOpen) toast('Studio is still finishing a print test. Open Studio Library to see it.');
  if (justFinished.length) {
    justFinished.forEach((task) => toast(task.state === 'error' ? `${task.label} did not finish.` : task.message));
    if (state.libraryOpen) await loadLibrary();
    await loadDefinitions();
  }
  clearTimeout(state.activityTimer);
  if (tasks.some(taskRunning)) state.activityTimer = setTimeout(refreshActivity, 3000);
}
function watchActivity() { setTimeout(refreshActivity, 400); }

// --- Going back --------------------------------------------------------------
// Every screen is a browser history entry, so the browser's Back button (and
// the ← Back buttons) return to the previous screen instead of leaving Studio.
let restoringHistory = false;
function remember(entry) {
  if (restoringHistory) return;
  if (JSON.stringify(history.state) === JSON.stringify(entry)) return;
  try { history.pushState(entry, ''); } catch { /* history is a convenience */ }
}
function editingLibrary() {
  if (state.libraryTab === 'blocks') return Boolean(state.libraryDrafts.blocks || state.blockLabPrompt || state.blockLabPackage || state.blockLabPreview);
  if (state.libraryTab === 'categories') return Boolean(state.formatV2Wizard.draft && (state.formatV2Wizard.step > 1 || state.formatV2Wizard.draft.id));
  return false;
}
function libraryView() {
  const entry = {view:'library', tab:state.libraryTab, image:state.libraryImageTab};
  if (editingLibrary()) { entry.edit = true; if (state.libraryTab === 'categories') entry.step = state.formatV2Wizard.step; }
  return entry;
}
function leaveLibraryEditor() {
  if (state.libraryTab === 'blocks') {
    state.libraryDrafts.blocks = null; state.blockLabPrompt = ''; state.blockLabPackage = ''; state.blockLabPreview = null;
  } else if (state.libraryTab === 'categories') {
    state.formatV2Wizard = {step:1, draft:null};
  }
  claudeFill.messages = {};
  state.libraryError = ''; state.libraryNotice = '';
}
window.addEventListener('popstate', async (event) => {
  const entry = event.state || {view:'home'};
  restoringHistory = true;
  try {
    if (entry.view === 'library') {
      if (state.libraryOpen && editingLibrary() && !entry.edit) leaveLibraryEditor();
      state.libraryTab = entry.tab || 'icons'; state.libraryImageTab = entry.image || 'icons';
      if (entry.edit && entry.step && state.libraryTab === 'categories' && state.formatV2Wizard.draft) {
        try { captureFormatV2Step(); } catch { /* keep the saved draft */ }
        state.formatV2Wizard.step = entry.step;
      }
      if (state.libraryOpen) renderLibrary(); else await openLibrary();
    } else if (entry.view === 'project' && entry.id) {
      await openProject(entry.id);
    } else {
      state.libraryOpen = false; state.current = null; renderSidebar(); welcome();
    }
  } finally { restoringHistory = false; }
});

// --- Never leave a blank or frozen screen ----------------------------------------
window.addEventListener('unhandledrejection', (event) => {
  event.preventDefault();
  toast(`Something went wrong: ${event.reason?.message || event.reason || 'unknown problem'}. Your saved work is safe.`);
});
window.addEventListener('error', (event) => {
  if (!event.message) return;
  toast(`Something went wrong: ${event.message}. Your saved work is safe; press Refresh if the page looks wrong.`);
});

// --- Messages next to the button that caused them ------------------------------
function actionSelector(button) {
  if (button.id) return `#${CSS.escape(button.id)}`;
  const attribute = [...button.attributes].find((item) => item.name.startsWith('data-') && item.name !== 'data-task-key');
  return attribute ? `[${attribute.name}="${CSS.escape(attribute.value)}"]` : null;
}
document.addEventListener('click', (event) => {
  const button = event.target.closest('button, label.button');
  if (!button || !$('#main')?.contains(button) || button.closest('.inline-message')) return;
  state.lastAction = actionSelector(button);
  // A new action replaces the previous message.
  if (state.inlineError?.kind === 'success') state.libraryNotice = '';
  state.inlineError = null;
  document.querySelectorAll('.inline-message').forEach((element) => element.remove());
}, true);
document.addEventListener('submit', (event) => {
  // Pressing Enter in a search box or field must never reload Studio.
  if (event.target.closest('#main')) event.preventDefault();
});
function blockLabCorrection(problems) {
  const lines = [
    'Studio could not accept your block package. Fix these problems and return the COMPLETE corrected JSON package only, with no other text.',
    '', 'Problems found by Studio:', problems, '',
  ];
  if (state.blockLabPrompt) lines.push('Original instructions:', state.blockLabPrompt, '');
  if (state.blockLabPackage) lines.push('Your previous package:', state.blockLabPackage);
  return lines.join('\n');
}
function correctionFor(selector, message) {
  if (/block-lab-(import|approve)/.test(selector || '')) return blockLabCorrection(message);
  if (/icon-maker/.test(selector || '')) return iconMakerCorrection(message);
  return '';
}
async function copyText(text, done, failed='Copying failed. Select the text and press Ctrl+C.') {
  try { await navigator.clipboard.writeText(text); toast(done); }
  catch { toast(failed); }
}
function placeInlineMessage() {
  const message = state.inlineError;
  document.querySelectorAll('.inline-message').forEach((element) => element.remove());
  if (!message?.selector) return false;
  let anchor;
  try { anchor = document.querySelector(message.selector); } catch { return false; }
  if (!anchor || !$('#main').contains(anchor)) return false;
  const box = document.createElement('div');
  box.className = `inline-message notice ${message.kind === 'error' ? 'notice-error' : 'notice-success'}`;
  box.setAttribute('role', message.kind === 'error' ? 'alert' : 'status');
  const text = document.createElement('div'); text.textContent = message.message; box.append(text);
  if (message.kind === 'error') {
    const actions = document.createElement('div'); actions.className = 'button-row';
    const copy = document.createElement('button'); copy.type = 'button'; copy.className = 'button button-small';
    copy.textContent = 'Copy error';
    copy.addEventListener('click', () => copyText(message.message, 'Error copied.'));
    actions.append(copy);
    const correction = correctionFor(message.selector, message.message);
    if (correction) {
      const ask = document.createElement('button'); ask.type = 'button'; ask.className = 'button button-small button-primary';
      ask.textContent = 'Copy a correction request for ChatGPT';
      ask.addEventListener('click', () => copyText(correction, 'Correction request copied. Paste it into ChatGPT.'));
      actions.prepend(ask);
    }
    box.append(actions);
  }
  (anchor.closest('.button-row') || anchor).after(box);
  box.scrollIntoView({block:'nearest', behavior:'smooth'});
  return true;
}
const BULK_NAMES = {pictures:['picture','pictures'], icons:['icon','icons'], blocks:['block','blocks']};
function selectionFor(kind) {
  if (!state.librarySelection) state.librarySelection = {};
  if (!(state.librarySelection[kind] instanceof Set)) state.librarySelection[kind] = new Set();
  return state.librarySelection[kind];
}
function selectBox(kind, item) {
  const key = `${item.id}@${item.version}`;
  return `<label class="item-select" title="Select for removal"><input type="checkbox" data-select-item="${safe(key)}" ${selectionFor(kind).has(key) ? 'checked' : ''}><span class="visually-hidden">Select ${safe(item.label)}</span></label>`;
}
function bulkBar(kind) {
  const count = selectionFor(kind).size;
  return `<div class="button-row picture-bulk-bar" data-bulk-kind="${kind}"><button class="button button-small" type="button" id="bulk-select-shown">Select all shown</button><button class="button button-small" type="button" id="bulk-select-clear" ${count ? '' : 'disabled'}>Clear</button><button class="button button-small button-danger" type="button" id="bulk-remove-selected" ${count ? '' : 'disabled'}>Remove selected (${count})</button></div>`;
}
function updateBulkBar(kind) {
  const count = selectionFor(kind).size;
  const remove = $('#bulk-remove-selected'); if (remove) { remove.disabled = !count; remove.textContent = `Remove selected (${count})`; }
  const clear = $('#bulk-select-clear'); if (clear) clear.disabled = !count;
}
function bindBulkSelection(kind, items) {
  if (!BULK_NAMES[kind]) return;
  const chosen = selectionFor(kind);
  // Forget selections of items that no longer exist.
  const present = new Set(items.map((item) => `${item.id}@${item.version}`));
  [...chosen].forEach((key) => { if (!present.has(key)) chosen.delete(key); });
  updateBulkBar(kind);
  document.querySelectorAll('[data-select-item]').forEach((box) => box.addEventListener('change', () => {
    if (box.checked) chosen.add(box.dataset.selectItem); else chosen.delete(box.dataset.selectItem);
    updateBulkBar(kind);
  }));
  $('#bulk-select-shown')?.addEventListener('click', () => {
    document.querySelectorAll('article:not(.hidden) [data-select-item]').forEach((box) => { box.checked = true; chosen.add(box.dataset.selectItem); });
    updateBulkBar(kind);
  });
  $('#bulk-select-clear')?.addEventListener('click', () => {
    chosen.clear();
    document.querySelectorAll('[data-select-item]').forEach((box) => { box.checked = false; });
    updateBulkBar(kind);
  });
  $('#bulk-remove-selected')?.addEventListener('click', async (event) => {
    const button = event.currentTarget;
    const [one, many] = BULK_NAMES[kind];
    const picked = items.filter((item) => chosen.has(`${item.id}@${item.version}`));
    if (!picked.length) return;
    if (!confirm(`Remove ${picked.length} ${picked.length === 1 ? one : many}? Studio keeps any that a block, Book Format, or book still uses. Removed version numbers are never reused.`)) return;
    button.disabled = true; button.textContent = 'Removing…'; state.libraryError = '';
    try {
      const result = await api(`/api/library/${kind}/bulk-delete`, {method:'POST', body:JSON.stringify({items:picked.map((item) => ({id:item.id, version:item.version}))})});
      result.removed.forEach((item) => chosen.delete(`${item.id}@${item.version}`));
      const removed = `${result.removed.length} ${result.removed.length === 1 ? one : many} removed.`;
      if (result.failed.length) libraryFailure(`${removed} ${result.failed.length} kept:\n${result.failed.map((item) => `• ${item.id} v${item.version}: ${item.message}`).join('\n')}`);
      else librarySuccess(removed);
      await loadLibrary(); await loadDefinitions();
    } catch (error) { libraryFailure(error.message); button.disabled = false; updateBulkBar(kind); }
  });
}
function needsRetest(kind, item) {
  if (kind === 'blocks') return item.spec?.schema_version === 2 && item.available_for_formats === false;
  return Boolean(item.enabled && !item.active);
}
function retestAllButton(kind, showingPictures, items, formats) {
  if (showingPictures) return '';
  const target = kind === 'categories' ? 'formats' : kind;
  let count = kind === 'categories' ? formats.filter((item) => needsRetest('formats', item)).length : items.filter((item) => needsRetest(kind, item)).length;
  if (target === 'formats') {
    count += (state.library?.blocks || []).filter((item) => needsRetest('blocks', item)).length;
    count += (state.library?.icons || []).filter((item) => needsRetest('icons', item)).length;
  }
  if (!count) return '';
  const what = {icons:'icon', blocks:'block', formats:'Book Format (and every icon and block they need)'}[target];
  return `<div class="button-row retest-all-row"><button class="button button-primary" type="button" id="library-retest-all" data-retest-all="${target}" data-task-key="retest-all:${target}">↻ Retest all (${count})</button><small class="muted">Retests every ${what} marked “Needs retest”, one after another. You can keep working or close the window.</small></div>`;
}
async function retestAll(button) {
  const kind = button.dataset.retestAll;
  button.disabled = true; button.textContent = 'Retesting… (see progress above)'; state.libraryError = '';
  watchActivity();
  try {
    const result = await api(`/api/library/retest-all/${kind}`, {method:'POST'});
    if (result.failed?.length) {
      libraryFailure(`${result.summary}\n\n${result.failed.map((item) => `• ${item.kind} ${item.id} v${item.version}: ${item.message}`).join('\n')}`);
    } else {
      librarySuccess(result.summary);
    }
    await loadLibrary(); await loadDefinitions();
  } catch (error) {
    libraryFailure(error.message); button.disabled = false; button.textContent = '↻ Retest all';
  }
}
function claudeExportMessage(result) {
  return `<strong>Claude Project files saved${result.opened ? ' — the folder is open' : ''}.</strong><span>${safe(result.folder)}</span><ol><li>In claude.ai, open your Project (Projects → New project the first time).</li><li>Paste everything from <b>paste-into-instructions.md</b> into the project's instructions.</li><li>Upload <b>studio-guide.txt</b> and <b>my-studio-library.txt</b> to the project's knowledge (replace the old ones).</li><li>Turn on web search, then send a niche and competitor data.</li></ol>`;
}
async function exportForClaude() {
  const button = $('#claude-export'); if (!button) return;
  button.disabled = true; button.textContent = 'Exporting…';
  try {
    state.claudeExport = await api('/api/claude-project/export', {method:'POST'});
    const box = $('#claude-export-result');
    box.innerHTML = claudeExportMessage(state.claudeExport); box.classList.remove('hidden');
    box.scrollIntoView({block:'nearest', behavior:'smooth'});
    toast('Claude Project files saved.');
  } catch (error) {
    libraryFailure(error.message);
  } finally {
    button.disabled = false; button.textContent = '✦ Export for Claude Project';
  }
}
function librarySuccess(message) {
  // Shown next to the button when it is still on the page, else at the top.
  state.libraryNotice = message;
  state.inlineError = {selector:state.lastAction, message, kind:'success'};
}

// --- Search ------------------------------------------------------------------
function searchText(...values) {
  return values.flat().filter((value) => value !== undefined && value !== null).join(' ').toLowerCase();
}
function matchesSearch(text, query) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  return words.every((word) => text.includes(word));
}
function searchBox(id, placeholder, value='') {
  return `<div class="search-box"><input id="${id}" type="search" placeholder="${safe(placeholder)}" value="${safe(value)}" autocomplete="off" aria-label="${safe(placeholder)}"><small class="search-count"></small></div>`;
}
function applyLibrarySearch() {
  const input = $('#library-search'); if (!input) return;
  const query = input.value.trim();
  const list = input.closest('.library-list');
  let shown = 0, total = 0;
  list.querySelectorAll('[data-search]').forEach((element) => {
    const match = !query || matchesSearch(element.dataset.search, query);
    element.classList.toggle('hidden', !match);
    if (element.matches('article')) { total += 1; if (match) shown += 1; }
  });
  const builtIn = list.querySelector('.built-in-icons');
  if (builtIn) {
    const matches = builtIn.querySelectorAll('[data-search]:not(.hidden)').length;
    builtIn.querySelector('summary').textContent = query ? `Built-in Lucide icons matching "${query}" (${matches})` : `Built-in Lucide icons (${builtIn.querySelectorAll('[data-search]').length})`;
    if (query) builtIn.open = matches > 0;
  }
  const count = input.parentElement.querySelector('.search-count');
  count.textContent = query ? `${shown} of ${total} shown` : '';
}
function bindChoiceSearches() {
  document.querySelectorAll('[data-choice-search]').forEach((input) => {
    const filter = () => {
      const query = input.value.trim();
      const list = input.closest('fieldset').querySelector('.format-choice-list');
      let shown = 0;
      list.querySelectorAll('.format-choice').forEach((choice) => {
        const match = !query || matchesSearch(choice.textContent.toLowerCase(), query);
        choice.classList.toggle('hidden', !match); if (match) shown += 1;
      });
      input.parentElement.querySelector('.search-count').textContent = query ? `${shown} shown` : '';
    };
    input.addEventListener('input', filter); filter();
  });
}

// --- Right-click a book: delete it -----------------------------------------------------
function closeBookMenu() { $('#book-menu')?.remove(); }
function showBookMenu(projectId, x, y) {
  closeBookMenu();
  const project = state.projects.find((item) => item.id === projectId); if (!project) return;
  const menu = document.createElement('div');
  menu.id = 'book-menu'; menu.className = 'book-menu'; menu.setAttribute('role', 'menu');
  menu.innerHTML = `<div class="book-menu-title">${safe(project.title)}</div><button type="button" role="menuitem" data-book-menu="open">Open</button><button type="button" role="menuitem" class="book-menu-danger" data-book-menu="delete">Delete book…</button>`;
  document.body.append(menu);
  const box = menu.getBoundingClientRect();
  menu.style.left = `${Math.min(x, window.innerWidth - box.width - 8)}px`;
  menu.style.top = `${Math.min(y, window.innerHeight - box.height - 8)}px`;
  menu.querySelector('[data-book-menu="open"]').addEventListener('click', () => { closeBookMenu(); openProject(projectId); });
  menu.querySelector('[data-book-menu="delete"]').addEventListener('click', () => { closeBookMenu(); deleteBook(project); });
  menu.querySelector('button').focus();
}
document.addEventListener('click', (event) => { if (!event.target.closest('#book-menu')) closeBookMenu(); });
document.addEventListener('keydown', (event) => { if (event.key === 'Escape') closeBookMenu(); });
window.addEventListener('blur', closeBookMenu);
window.addEventListener('resize', closeBookMenu);
async function deleteBook(project) {
  if (!confirm(`Delete "${project.title}"?\n\nIt leaves your book list. Nothing is erased: its folder, answers and PDFs are kept (in the hidden ".deleted" folder next to your books), so it can be restored.`)) return;
  try {
    await api(`/api/projects/${encodeURIComponent(project.id)}`, {method:'DELETE'});
    const wasOpen = state.current?.id === project.id;
    if (wasOpen) state.current = null;
    await refreshProjects();
    if (wasOpen && !state.libraryOpen) welcome();
    toast(`"${project.title}" was deleted. Nothing was erased; it can be restored.`);
  } catch (error) { alert(`"${project.title}" was not deleted.\n\n${error.message}`); }
}

// --- Sidebar width: drag its right edge; double-click to reset ----------------------
const SIDEBAR_WIDTH = 'studio-sidebar-width';
function setSidebarWidth(width, save=false) {
  const clamped = Math.round(Math.min(Math.max(width, 220), Math.min(640, window.innerWidth * 0.6)));
  document.documentElement.style.setProperty('--sidebar-width', `${clamped}px`);
  if (save) { try { localStorage.setItem(SIDEBAR_WIDTH, String(clamped)); } catch { /* width is a convenience */ } }
}
(() => {
  try { const saved = Number(localStorage.getItem(SIDEBAR_WIDTH)); if (saved) setSidebarWidth(saved); } catch { /* use the default width */ }
  const handle = $('#sidebar-resizer'); if (!handle) return;
  handle.addEventListener('pointerdown', (event) => {
    event.preventDefault(); handle.setPointerCapture(event.pointerId);
    document.body.classList.add('resizing-sidebar');
    const move = (moved) => setSidebarWidth(moved.clientX - $('.sidebar').getBoundingClientRect().left);
    const stop = () => {
      handle.removeEventListener('pointermove', move); handle.removeEventListener('pointerup', stop);
      document.body.classList.remove('resizing-sidebar');
      setSidebarWidth($('.sidebar').getBoundingClientRect().width, true);
    };
    handle.addEventListener('pointermove', move); handle.addEventListener('pointerup', stop);
  });
  handle.addEventListener('dblclick', () => {
    document.documentElement.style.removeProperty('--sidebar-width');
    try { localStorage.removeItem(SIDEBAR_WIDTH); } catch { /* nothing saved */ }
  });
  handle.addEventListener('keydown', (event) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    setSidebarWidth($('.sidebar').getBoundingClientRect().width + (event.key === 'ArrowRight' ? 20 : -20), true);
  });
})();

$('#new-book').addEventListener('click', showForm);
$('#open-library').addEventListener('click', openLibrary);
$('#close-fork-dialog').addEventListener('click', () => $('#fork-dialog').close());
$('#cancel-fork-dialog').addEventListener('click', () => $('#fork-dialog').close());
$('#fork-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!state.current?.id) return;
  const [category_id, version] = $('#fork-category').value.split('@');
  const keep = document.querySelector('input[name="fork_mode"]:checked')?.value === 'keep';
  const button = $('#fork-form [type="submit"]'); button.disabled = true;
  const label = button.textContent; if (keep) button.textContent = 'Copying and checking pages…';
  try {
    const project = await api(`/api/projects/${encodeURIComponent(state.current.id)}/fork`,
      {method:'POST', body:JSON.stringify({category_id, category_version:Number(version), keep_content:keep})});
    $('#fork-dialog').close(); await refreshProjects(project.id); await openProject(project.id);
    if (!keep) toast('Protected copy created. Plan and fill its pages for the new format.');
    else {
      const again = project.carried?.write_again || [];
      toast(again.length ? `Copy created. ${again.length} ${again.length === 1 ? 'batch needs' : 'batches need'} writing again; see the card at the top.` : 'Copy created with all pages. Make the PDF when you are ready.');
    }
  } catch (error) { const box = $('#fork-error'); box.textContent = error.message; box.classList.remove('hidden'); }
  finally { button.disabled = false; button.textContent = label; }
});
$('#fork-category').addEventListener('change', loadForkCompare);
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
  const provider = $('#ai-provider').value;
  const button = form.querySelector('[type="submit"]'); button.disabled = true;
  try {
    state.ai = await api('/api/settings/ai', {method:'POST', body:JSON.stringify({
      provider, key, model:$('#ai-model').value, base_url:$('#ai-base-url').value})});
    state.keyConfigured = !!state.ai.configured; state.keyStatusError = '';
    closeKeyForm();
    toast(`${aiPreset(provider)?.label || 'AI'} is set up on this PC.`);
    if (state.current?.generation_mode === 'api') renderProject();
  } catch (error) {
    const box = $('#key-error'); box.textContent = error.message; box.classList.remove('hidden');
  } finally { button.disabled = false; }
});
$('#ai-provider').addEventListener('change', () => renderAiFields());
$('#generation-mode').addEventListener('change', (event) => {
  $('#generation-help').textContent = event.target.value === 'api' ?
    'Uses your own AI API key (Claude, NVIDIA, Gemini and more). You can still copy and paste answers manually. Paid providers may charge for use.' :
    'No API key is needed for copy & paste.';
  if (event.target.value === 'api') showKeyForm();
});
$('#project-search').addEventListener('input', (event) => { state.projectSearch = event.target.value; renderSidebar(); });
$('#category-select').addEventListener('change', renderCategoryFields);
$('#category-select').addEventListener('contextmenu', (event) => {
  if (showCategoryVersions(event.clientX, event.clientY)) event.preventDefault();
});
$('#new-dialog').addEventListener('click', (event) => {
  if (!event.target.closest('#category-version-menu, #category-versions')) closeCategoryVersions();
});
$('#new-dialog').addEventListener('close', closeCategoryVersions);
$('#book-form').elements.namedItem('year').value = new Date().getFullYear();
$('#book-form').addEventListener('submit', async (event) => {
  event.preventDefault(); const form = event.currentTarget;
  if (!form.reportValidity()) return;
  const values = Object.fromEntries(new FormData(form));
  const promisesText = String(values.promises_text || '').trim(); delete values.promises_text;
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
    let promisesProblem = '';
    if (promisesText) {
      try { await api(`/api/projects/${encodeURIComponent(project.id)}/promises`, {method:'POST', body:JSON.stringify({text:promisesText})}); }
      catch (error) { promisesProblem = error.message; }
    }
    $('#new-dialog').close(); form.reset(); form.elements.namedItem('year').value = new Date().getFullYear(); $('#promises-fold').open = false;
    renderCategoryFields();
    $('#generation-help').textContent = 'No API key is needed for copy & paste.';
    await refreshProjects(project.id); await openProject(project.id);
    toast(promisesProblem ? `Workbook created, but its promises were not saved: ${promisesProblem.split('\n')[0]} Fix them on the book page.` : project.generation_mode === 'api' ? 'Workbook created. Set up your API key to start, or use the manual prompts.' : 'Workbook created. Start with a prompt when you are ready.');
  } catch (error) { const box = $('#form-error'); box.textContent = error.message; box.classList.remove('hidden'); }
  finally { submit.disabled = false; }
});

// After an update Studio may still be running its old program in the
// background; offer to restart it with the new one.
function showUpdateBanner(show) {
  let bar = $('#update-banner');
  if (!show) { bar?.remove(); return; }
  if (bar) return;
  bar = document.createElement('div'); bar.id = 'update-banner'; bar.className = 'update-banner'; bar.setAttribute('role', 'alert');
  bar.innerHTML = '<span><strong>Studio was updated.</strong> Restart it to use the new version. Your work is saved.</span><button class="button button-primary button-small" id="restart-studio" type="button">Restart Studio now</button>';
  document.body.prepend(bar);
  $('#restart-studio').addEventListener('click', restartStudio);
}
// What the desktop icon's automatic update did, told once per update.
function showSelfUpdate(update) {
  if (!update?.message) return;
  const key = `studio-update-${update.at}`;
  try { if (sessionStorage.getItem(key)) return; sessionStorage.setItem(key, '1'); } catch { /* private window */ }
  toast(update.message, update.state === 'blocked' ? 15000 : 8000);
}
async function checkForUpdate() {
  if (Date.now() - (checkForUpdate.last || 0) < 15000) return;
  checkForUpdate.last = Date.now();
  try { const session = await (await fetch('/api/session', {cache:'no-store'})).json(); showUpdateBanner(!!session.outdated); }
  catch { /* Studio is closing or restarting */ }
}
async function restartStudio() {
  const button = $('#restart-studio'); if (!button) return;
  button.disabled = true; button.textContent = 'Restarting…';
  try { await api('/api/restart', {method:'POST'}); }
  catch (error) { button.disabled = false; button.textContent = 'Restart Studio now'; toast(error.message); return; }
  for (let attempt = 0; attempt < 60; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, 1000));
    try {
      const session = await (await fetch('/api/session', {cache:'no-store'})).json();
      if (session.version && session.version !== state.version && !session.outdated) { location.reload(); return; }
    } catch { /* still restarting */ }
  }
  button.textContent = 'Please open Studio again from the desktop icon';
}
window.addEventListener('focus', checkForUpdate);

(async () => {
  try {
    const session = await api('/api/session'); state.token = session.token;
    state.version = session.version; showUpdateBanner(!!session.outdated); checkForUpdate.last = Date.now();
    showSelfUpdate(session.update);
    const requested = new URLSearchParams(location.search).get('project');
    history.replaceState({view:'home'}, '');
    // Show Studio at once; the books and formats arrive together.
    if (!requested) welcome();
    $('#project-list').innerHTML = '<p class="muted project-loading">Loading your books…</p>';
    await Promise.all([loadDefinitions(), refreshProjects()]);
    if (requested) await openProject(requested);
    refreshActivity(true);
  } catch (error) { $('#main').innerHTML = `<div class="notice notice-error">${safe(error.message)}</div>`; }
})();
