const state = { token: '', projects: [], current: null, openStage: null, batch: 1, job: null };
const draftKey = (name, batch=state.batch) => `studio-draft-${state.current?.id}-${name}-${name === 'content' ? batch : 0}`;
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

function renderProject() {
  const project = state.current;
  if (!project) { welcome(); return; }
  const stages = project.stages;
  const content = stages.find((stage) => stage.stage === 'content');
  const completed = stages.filter((stage) => stage.state === 'complete').length;
  const pdf = project.latest_pdf ? `<div class="download-card card"><span class="eyebrow">PRINT FILE READY</span><h3>Your PDF is ready</h3><p>A verified, versioned copy is saved on this PC. A new build never replaces an older one.</p><div class="button-row"><a class="button button-primary button-link" href="/api/projects/${encodeURIComponent(project.id)}/pdf">Download PDF ↓</a><a class="button button-link" href="/api/projects/${encodeURIComponent(project.id)}/preview-inline" target="_blank" rel="noopener noreferrer">Preview pages ↗</a><button class="button" id="open-output-folder" type="button">Open output folder</button></div></div>` : '';
  $('#main').innerHTML = `<div class="hero"><div class="hero-copy"><span class="eyebrow">${project.managed ? 'WORKBOOK PROJECT' : 'EXISTING WORKBOOK · READ ONLY'}</span><h1>${safe(project.title)}</h1><p class="lead">${project.managed ? 'Your work is saved after every accepted answer. Pick up from the next ready step whenever you like.' : 'This older book is protected. Studio can show its progress, but will not change its files.'}</p></div><div class="hero-actions"><button class="button" id="refresh-project" type="button">↻ Refresh</button></div></div>
    <div class="summary-grid"><div class="summary-item"><span>Author</span><strong>${safe(project.author || '—')}</strong></div><div class="summary-item"><span>Generation</span><strong>${project.generation_mode === 'api' ? 'Automatic API' : project.managed ? 'ChatGPT copy & paste' : 'Existing book'}</strong></div><div class="summary-item"><span>Stages done</span><strong>${completed} of ${stages.length}</strong></div><div class="summary-item"><span>Content batches</span><strong>${content?.completed || 0} of ${content?.total || 0}</strong></div></div>
    ${pdf}<div class="section-heading"><h2>Production steps</h2><span class="muted">Your progress is saved</span></div>
    <div class="timeline">${stages.map((stage, index) => stageCard(stage, index, project.managed)).join('')}</div>`;
  $('#refresh-project').addEventListener('click', () => openProject(project.id));
  $('#open-output-folder')?.addEventListener('click', async () => {
    try { await api(`/api/projects/${encodeURIComponent(project.id)}/open-folder`, {method:'POST'}); toast('Output folder opened.'); }
    catch (error) { toast(error.message); }
  });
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
    ${expandable ? `<div class="stage-body" id="body-${stage.stage}">${stage.state === 'error' ? `<div class="notice notice-error">${safe(stage.message)}\nThis saved file cannot be overwritten automatically.</div>` : ''}${stage.stage === 'build' ? buildBody(stage) : answerBody(stage)}</div>` : ''}
    </section>`;
}

function answerBody(stage) {
  const selectedDone = stage.stage === 'content' && (state.current.completed_batches || []).includes(state.batch);
  const canAnswer = stage.state !== 'complete' && stage.state !== 'error' && !selectedDone;
  const batchTabs = stage.stage === 'content' ? `<div class="batch-tabs" id="batch-tabs">${Array.from({length:stage.total},(_,i) => {
    const done = (state.current.completed_batches || []).includes(i+1);
    return `<button class="batch-tab ${state.batch === i+1 ? 'active' : ''} ${done ? 'complete' : ''}" data-batch="${i+1}" type="button">${done ? '✓ ' : ''}Batch ${i+1}</button>`;
  }).join('')}</div>` : '';
  return `<div class="instruction"><strong>How this step works</strong>1. Copy the prompt and give it to ChatGPT in your browser.<br>2. Ask for JSON only. Copy the full JSON answer back here.<br>3. Studio checks it and saves it. If anything needs fixing, you will see exactly what to change.</div>
    ${batchTabs}<label class="editor-label" for="prompt-${stage.stage}">Prompt to give ChatGPT</label><textarea class="prompt-box" id="prompt-${stage.stage}" readonly placeholder="Loading your prompt…"></textarea>
    <div class="button-row"><button class="button button-small" data-copy="${stage.stage}" type="button">Copy prompt</button><button class="button button-small" data-save-prompt="${stage.stage}" type="button">Save prompt</button><a class="button button-small button-link" href="https://chatgpt.com/" target="_blank" rel="noopener noreferrer">Open ChatGPT ↗</a></div>
    ${canAnswer ? `<label class="editor-label" for="answer-${stage.stage}">Paste ChatGPT’s JSON answer</label><textarea class="answer-box" id="answer-${stage.stage}" spellcheck="false" placeholder="Paste the JSON answer here (a single JSON code block is fine)…"></textarea><div class="button-row"><button class="button button-primary button-small" data-save="${stage.stage}" type="button">Check & save answer</button><label class="button button-small" for="file-${stage.stage}">Load a JSON file</label><input id="file-${stage.stage}" data-file="${stage.stage}" type="file" accept=".json,.txt,application/json" class="hidden"></div>` : `<p class="muted">${selectedDone ? `Batch ${state.batch} is saved and protected from accidental changes.` : 'This answer has been accepted and is protected from accidental changes.'}</p>`}
    <div class="notice notice-error hidden" id="error-${stage.stage}" role="alert"></div>`;
}

function buildBody(stage) {
  const running = !!state.job;
  return `<div class="instruction"><strong>Final quality check</strong>Studio rechecks all JSON, fits the layout, exports a PDF, and checks the page count, trim, fonts, and print margins. It keeps previous PDFs safe.</div>
    <button class="button button-primary" id="start-build" type="button" ${running || stage.state === 'locked' ? 'disabled' : ''}>${running ? 'Building…' : projectPdfLabel()}</button>
    <div id="build-progress" class="${running ? '' : 'hidden'}"><div class="progress-track"><div class="progress-fill" id="progress-fill" style="width:8%"></div></div><p id="progress-message">Preparing the build…</p></div>
    <div class="notice notice-error hidden" id="error-build" role="alert"></div>`;
}
function projectPdfLabel(){ return state.current?.latest_pdf ? 'Make a new PDF version' : 'Make print-ready PDF'; }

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
  if (name === 'build') { $('#start-build')?.addEventListener('click', startBuild); if (state.job) pollJob(state.job); return; }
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

async function startBuild() {
  const project = state.current; const button = $('#start-build'); button.disabled = true;
  try {
    const data = await api(`/api/projects/${encodeURIComponent(project.id)}/build`, {method:'POST'});
    state.job = data.job_id; sessionStorage.setItem('studio-job-' + project.id, state.job);
    $('#build-progress').classList.remove('hidden'); pollJob(state.job);
  } catch (error) { showError('build', error.message); button.disabled = false; }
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
        showError('build', [job.error?.message, ...(job.error?.details || [])].filter(Boolean).join('\n'));
        const button = $('#start-build'); if (button) { button.disabled = false; button.textContent = projectPdfLabel(); }
      }
      else { toast('Your print-ready PDF is ready.'); await refreshProjects(job.project_id); renderProject(); }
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
    state.current = await api(`/api/projects/${encodeURIComponent(id)}`);
    state.openStage = null;
    const content = state.current.stages.find((stage) => stage.stage === 'content');
    state.batch = Array.from({length:content?.total || 0},(_,i)=>i+1).find(
      (number) => !(state.current.completed_batches || []).includes(number)
    ) || 1;
    const saved = sessionStorage.getItem('studio-job-' + id); state.job = saved || null;
    renderProject();
  } catch (error) { toast(error.message); }
}
function showForm() { $('#form-error').classList.add('hidden'); $('#new-dialog').showModal(); }

$('#new-book').addEventListener('click', showForm);
$('#quit-studio').addEventListener('click', async () => {
  try { await api('/api/quit', {method:'POST'}); } catch {}
  $('#main').innerHTML = '<div class="welcome card"><h1>Studio is closed.</h1><p class="lead">Your accepted answers and PDFs are saved on this PC. Use the launcher whenever you want to continue.</p></div>';
  toast('Workbook Studio closed.');
});
$('#close-dialog').addEventListener('click', () => $('#new-dialog').close());
$('#cancel-dialog').addEventListener('click', () => $('#new-dialog').close());
$('#book-form').elements.namedItem('year').value = new Date().getFullYear();
$('#book-form').addEventListener('submit', async (event) => {
  event.preventDefault(); const form = event.currentTarget;
  if (!form.reportValidity()) return;
  const values = Object.fromEntries(new FormData(form));
  values.pages = Number(values.pages); values.year = Number(values.year);
  const submit = form.querySelector('[type="submit"]'); submit.disabled = true;
  try {
    const project = await api('/api/projects', {method:'POST', body:JSON.stringify(values)});
    $('#new-dialog').close(); form.reset(); form.elements.namedItem('year').value = new Date().getFullYear();
    await refreshProjects(project.id); await openProject(project.id);
    toast('Workbook created. Start with a prompt when you are ready.');
  } catch (error) { const box = $('#form-error'); box.textContent = error.message; box.classList.remove('hidden'); }
  finally { submit.disabled = false; }
});

(async () => {
  try {
    const session = await api('/api/session'); state.token = session.token;
    await refreshProjects();
    const requested = new URLSearchParams(location.search).get('project');
    if (requested) await openProject(requested); else welcome();
  } catch (error) { $('#main').innerHTML = `<div class="notice notice-error">${safe(error.message)}</div>`; }
})();
