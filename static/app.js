/* Qwen Studio 3 — frontend */
(() => {
'use strict';
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const ASPECT_LIST = ['1:1', '4:3', '3:4', '16:9', '9:16', '3:2', '2:3', '21:9', '9:21', '2:1'];
const ASPECTS = { '1:1': [1, 1], '16:9': [16, 9], '9:16': [9, 16], '4:3': [4, 3], '3:4': [3, 4], '3:2': [3, 2], '2:3': [2, 3], '21:9': [21, 9], '9:21': [9, 21], '2:1': [2, 1] };
const QUALITY = { fast: 16, balanced: 25, high: 40, max: 50 };
const LUTHEOS_MODELS = ['glm-5.3-flash', 'deepseek-v4.1-flash', 'kimi-k3.1-pro', 'glm-5.3-flash-abliterated', 'deepseek-v4.1-flash-abliterated', 'glm-5.3-abliterated'];
const MAX_REFS = 10;

const S = {
  mode: 'create', refs: [], aspect: '1:1', mp: 1, quality: 'balanced', count: 1, stepsTouched: false,
  current: null, view: 'result', bg: 'checker', task: null, galFilter: 'all', galQuery: '', galOffset: 0, galTotal: 0,
  jobs: new Map(), myJobs: new Set(), lastSeed: null, seq: [], meta: null, settings: null, status: null,
  agentSession: null, agentBusy: false, attachments: [],
  region: { method: 'mask', tool: 'brush', color: '#ff2d2d', size: 48, ops: [], redo: [], invert: false },
};

// ------------------------------------------------------------------ utils
function toast(msg, kind = '') {
  const t = document.createElement('div');
  t.className = `toast ${kind}`;
  t.textContent = msg;
  $('#toasts').appendChild(t);
  setTimeout(() => t.remove(), kind === 'bad' ? 7000 : 3500);
}
async function api(path, opts = {}) {
  const o = { ...opts };
  if (o.json !== undefined) { o.method = o.method || 'POST'; o.headers = { 'Content-Type': 'application/json' }; o.body = JSON.stringify(o.json); delete o.json; }
  const r = await fetch(path, o);
  let data = null;
  try { data = await r.json(); } catch { /* empty */ }
  if (!r.ok) throw new Error((data && (data.detail || data.error)) || `${r.status} ${r.statusText}`);
  return data;
}
function sizeFromAspect(aspect, mp) {
  const [a, b] = ASPECTS[aspect] || [1, 1];
  const px = Math.max(0.1, Math.min(4.2, mp)) * 1024 * 1024;
  const w = Math.round(Math.sqrt(px * a / b) / 32) * 32;
  const h = Math.round(Math.sqrt(px * b / a) / 32) * 32;
  return [Math.max(256, Math.min(3072, w)), Math.max(256, Math.min(3072, h))];
}
function editCanvas(ref, res) {
  if (!ref || !ref.width) return null;
  if (res > 0) {
    const r = ref.width / ref.height;
    return [Math.max(32, Math.round(Math.sqrt(res * res * r) / 32) * 32), Math.max(32, Math.round(Math.sqrt(res * res / r) / 32) * 32)];
  }
  return [Math.round(ref.width / 32) * 32, Math.round(ref.height / 32) * 32];
}
function fitBox(el, nw, nh, maxUp = 1.5) {
  const r = el.getBoundingClientRect();
  const s = Math.min(r.width / nw, r.height / nh, maxUp);
  return [Math.max(1, Math.floor(nw * s)), Math.max(1, Math.floor(nh * s))];
}
function loadImg(src) {
  return new Promise((res, rej) => { const i = new Image(); i.onload = () => res(i); i.onerror = rej; i.src = src; });
}
function isTyping(e) { const t = e.target; return t && (t.tagName === 'TEXTAREA' || t.tagName === 'INPUT' || t.tagName === 'SELECT' || t.isContentEditable); }
function setSeg(id, v) { $$(`#${id} button`).forEach((b) => b.classList.toggle('active', b.dataset.v === String(v))); }
function bindSeg(id, fn) {
  $(`#${id}`).addEventListener('click', (e) => {
    const b = e.target.closest('button'); if (!b || !b.dataset.v) return;
    setSeg(id, b.dataset.v); fn(b.dataset.v);
  });
}

// ------------------------------------------------------------------ boot
async function boot() {
  buildAspects();
  bindControls();
  bindRefs();
  bindRegion();
  bindStage();
  bindGallery();
  bindSettings();
  bindKeys();
  connectWS();
  try {
    S.meta = await api('/api/meta');
    buildTasks();
    buildStyles();
    fillSelect($('#sampler'), S.meta.models.sampler);
    fillSelect($('#scheduler'), S.meta.models.scheduler);
  } catch (e) { toast('Could not load studio metadata: ' + e.message, 'bad'); }
  await loadSettings();
  buildStarters();
  setMode('create');
  pollStatus();
  setInterval(pollStatus, 5000);
  loadGallery(true);
}

function fillSelect(sel, items, value) {
  sel.innerHTML = items.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
  if (value !== undefined && items.includes(value)) sel.value = value;
  else if (value) { sel.insertAdjacentHTML('afterbegin', `<option value="${esc(value)}">${esc(value)}</option>`); sel.value = value; }
}

async function loadSettings() {
  try {
    S.settings = await api('/api/settings');
    $('#sampler').value = S.settings.sampler;
    $('#scheduler').value = S.settings.scheduler;
    if (!S.stepsTouched) { $('#steps').value = QUALITY[S.quality]; $('#stepsVal').textContent = QUALITY[S.quality]; }
    $('#agentModel').textContent = `Lutheos · ${S.settings.lutheos_model}`;
    $('#agentNoKey').classList.toggle('hidden', S.settings.lutheos_key_set);
  } catch (e) { /* ignore */ }
}

// ------------------------------------------------------------------ status / websocket
async function pollStatus() {
  try {
    const st = await api('/api/status');
    S.status = st;
    const chip = $('#engineChip');
    chip.classList.toggle('ok', st.comfy_online); chip.classList.toggle('bad', !st.comfy_online);
    $('#engineText').textContent = st.comfy_online ? (st.device || 'Engine online') : 'Engine offline';
    if (st.vram_total) {
      const used = (st.vram_total - st.vram_free) / 2 ** 30, tot = st.vram_total / 2 ** 30;
      $('#vramChip').textContent = `VRAM ${used.toFixed(1)}/${tot.toFixed(0)} GB`;
    }
    updateEstimate();
  } catch {
    $('#engineChip').classList.add('bad'); $('#engineText').textContent = 'Studio server offline';
  }
}

function connectWS() {
  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`);
  ws.onmessage = (ev) => {
    let m; try { m = JSON.parse(ev.data); } catch { return; }
    if (m.type === 'hello') { (m.jobs || []).forEach((j) => S.jobs.set(j.id, j)); renderQueue(); }
    else if (m.type === 'job') onJob(m.job);
    else if (m.type === 'progress') onProgress(m.job_id, m.progress);
    else if (m.type === 'preview') onPreview(m.job_id, m.data);
    else if (m.type === 'result') onResult(m.job_id, m.item);
    else if (m.type === 'ui') onAgentUI(m);
  };
  ws.onclose = () => setTimeout(connectWS, 1500);
}

function activeJob() {
  for (const j of S.jobs.values()) if (j.status === 'running') return j;
  return null;
}
function pendingCount() { let n = 0; for (const j of S.jobs.values()) if (j.status === 'queued' || j.status === 'running') n++; return n; }

function onJob(job) {
  document.dispatchEvent(new CustomEvent('qs:job', { detail: job }));
  S.jobs.set(job.id, job);
  if (job.status === 'error') toast(`Generation failed: ${job.error}`, 'bad');
  if (job.status === 'done' && job.params && job.params.final_prompt !== job.params.prompt && S.myJobs.has(job.id)) {
    const fp = $('#finalPrompt'); fp.classList.remove('hidden');
    fp.innerHTML = `<b>Sent to model:</b> ${esc(job.params.final_prompt)}`;
  }
  renderQueue(); updateProgressUI();
}
function onProgress(id, p) { document.dispatchEvent(new CustomEvent('qs:progress', { detail: { id, p } })); const j = S.jobs.get(id); if (j) { j.progress = p; updateProgressUI(); renderQueueBars(); } }
function onPreview(id, data) {
  document.dispatchEvent(new CustomEvent('qs:preview', { detail: { id, data } }));
  const j = activeJob(); if (!j || j.id !== id) return;
  const lp = $('#livePreview'); lp.src = data; lp.classList.remove('hidden');
}
async function onResult(jobId, item) {
  prependGallery(item);
  const job = S.jobs.get(jobId);
  showItem(item);
  if (job) S.lastSeed = job.seed;
  if (S.myJobs.has(jobId) && $('#chainMode').checked && (S.mode === 'edit' || S.mode === 'region')) {
    try {
      if (!S.seq.length && job && job.params.references[0]) S.seq.push({ key: job.params.references[0], url: `/api/image/${job.params.references[0]}?type=input` });
      S.seq.push({ key: item.id, url: item.url });
      renderSeq();
      const ref = await api('/api/refs/from-gallery', { json: { image: item.id } });
      S.refs[0] = ref; renderRefs();
      if (S.mode === 'region') { S.region.ops = []; S.region.redo = []; await loadPainter(); }
    } catch (e) { toast('Chain failed: ' + e.message, 'bad'); }
  }
}

function updateProgressUI() {
  const j = activeJob();
  const n = pendingCount();
  $('#queueCount').textContent = n;
  $('#stopBtn').classList.toggle('hidden', n === 0);
  $('#goText').textContent = n ? `Generate · ${n} in queue` : 'Generate';
  const prog = $('#progress');
  if (!j) { prog.classList.add('hidden'); $('#livePreview').classList.add('hidden'); $('#livePreview').removeAttribute('src'); return; }
  prog.classList.remove('hidden');
  const p = j.progress || { pct: 0, status: 'Queued' };
  $('#ringFg').style.strokeDashoffset = 100.5 * (1 - p.pct / 100);
  $('#ringPct').textContent = `${p.pct}%`;
  $('#progStatus').textContent = p.status;
  const el = j.started ? Math.round(Date.now() / 1000 - j.started) : 0;
  const more = n > 1 ? ` · ${n - 1} more queued` : '';
  $('#progSub').textContent = `${j.params.width}×${j.params.height} · ${j.params.steps} steps · ${el}s / ~${j.eta}s${more}`;
}
setInterval(() => { if (activeJob()) updateProgressUI(); }, 1000);

// ------------------------------------------------------------------ modes
function setMode(mode) {
  S.mode = mode;
  $$('#modeTabs .mode').forEach((b) => b.classList.toggle('active', b.dataset.mode === mode));
  const t = S.task;
  const usesRefs = mode === 'edit' || mode === 'region' || (mode === 'tasks' && t && t.refs[1] > 0);
  $('#tasksCard').classList.toggle('hidden', mode !== 'tasks');
  $('#refsCard').classList.toggle('hidden', !usesRefs);
  $('#regionCard').classList.toggle('hidden', mode !== 'region');
  $('#customSizeWrap').classList.toggle('hidden', !usesRefs);
  $('#refResWrap').classList.toggle('hidden', !usesRefs);
  $('#promptTitle').textContent = { create: 'Prompt', edit: 'Edit instruction', region: 'What to change in the region', tasks: 'Prompt (from preset)' }[mode];
  $('#prompt').placeholder = {
    create: 'Describe the image. Put exact text in quotes: a café chalkboard that says "FRESH BREAD DAILY"…',
    edit: 'e.g. Put the jacket from <image2> on the person in <image1>, keep the face and background unchanged',
    region: S.region.method === 'mask' ? 'e.g. A cowboy riding a horse' : 'e.g. Remove the watch in the blue circle, make the hair in the red circle black',
    tasks: 'Pick a task above — the prompt is filled in for you and stays editable',
  }[mode];
  $('#dzHint').textContent = mode === 'region' ? 'Image 1 is painted on · extra images can be referenced as <image2>…' : 'Image 1 is the edit target · PNG with alpha keeps transparency';
  if (mode === 'region') { S.view = 'paint'; loadPainter(); } else if (S.view === 'paint') S.view = 'result';
  refreshStage();
  updateSizeUI(); renderTags(); updateRefsTitle();
}

// ------------------------------------------------------------------ controls
function buildAspects() {
  $('#aspectGrid').innerHTML = ASPECT_LIST.map((a) => {
    const [x, y] = ASPECTS[a]; const k = 16 / Math.max(x, y);
    return `<button class="aspect${a === S.aspect ? ' active' : ''}" data-a="${a}"><i style="width:${x * k}px;height:${y * k}px"></i>${a}</button>`;
  }).join('');
  $('#aspectGrid').addEventListener('click', (e) => {
    const b = e.target.closest('.aspect'); if (!b) return;
    S.aspect = b.dataset.a; $$('.aspect').forEach((x) => x.classList.toggle('active', x === b)); updateSizeUI();
  });
}
function setAspect(a) { S.aspect = a; $$('.aspect').forEach((x) => x.classList.toggle('active', x.dataset.a === a)); updateSizeUI(); }

function buildStyles() {
  $('#styleRow').innerHTML = (S.meta.styles || []).map(([n, s]) => `<button class="style" data-s="${esc(s)}">${esc(n)}</button>`).join('');
  $('#styleRow').addEventListener('click', (e) => {
    const b = e.target.closest('.style'); if (!b) return;
    const p = $('#prompt'); p.value = p.value.trim() ? `${p.value.trim().replace(/[.,]$/, '')}, ${b.dataset.s}` : b.dataset.s; p.focus();
  });
}

function buildStarters() {
  const st = [
    ['Typography poster', 'A vintage travel poster for "KYOTO" with the subtitle "Spring Festival 2026", cherry blossoms, bold art-deco lettering', false, '3:4'],
    ['Transparent sticker', 'a cute cartoon cat astronaut sticker with a thick white outline', true, '1:1'],
    ['2K landscape', 'misty Norwegian fjord at sunrise, a red wooden cabin on the shore, glassy water reflections, ultra-detailed', false, '16:9'],
    ['Product shot', 'a matte black perfume bottle labeled "NOIR 07" on wet slate, dramatic rim light, water droplets', false, '4:5'],
  ];
  $('#starters').innerHTML = st.map((s, i) => `<button data-i="${i}">${esc(s[0])}</button>`).join('');
  $('#starters').addEventListener('click', (e) => {
    const b = e.target.closest('button'); if (!b) return;
    const s = st[+b.dataset.i];
    setMode('create'); $('#prompt').value = s[1]; $('#transparent').checked = s[2];
    setAspect(ASPECTS[s[3]] ? s[3] : '3:4');
    if (s[0] === '2K landscape') { S.mp = 4; setSeg('mpSeg', 4); updateSizeUI(); }
    $('#prompt').focus();
  });
}

function bindControls() {
  $('#modeTabs').addEventListener('click', (e) => { const b = e.target.closest('.mode'); if (b) setMode(b.dataset.mode); });
  bindSeg('mpSeg', (v) => { S.mp = parseFloat(v); updateSizeUI(); });
  bindSeg('qualitySeg', (v) => { S.quality = v; S.stepsTouched = false; $('#steps').value = QUALITY[v]; $('#stepsVal').textContent = QUALITY[v]; updateEstimate(); });
  $('#steps').addEventListener('input', (e) => { S.stepsTouched = true; $('#stepsVal').textContent = e.target.value; setSeg('qualitySeg', ''); updateEstimate(); });
  $('#cfg').addEventListener('input', (e) => { $('#cfgVal').textContent = parseFloat(e.target.value).toFixed(1); updateEstimate(); });
  $('#refRes').addEventListener('input', (e) => { $('#refResVal').textContent = e.target.value; updateSizeUI(); });
  $('#customSize').addEventListener('change', updateSizeUI);
  $('#countMinus').onclick = () => { S.count = Math.max(1, S.count - 1); $('#countVal').textContent = S.count; updateEstimate(); };
  $('#countPlus').onclick = () => { S.count = Math.min(8, S.count + 1); $('#countVal').textContent = S.count; updateEstimate(); };
  $('#seedDice').onclick = () => { $('#seed').value = Math.floor(Math.random() * 2 ** 40); };
  $('#seedLast').onclick = () => { if (S.lastSeed) $('#seed').value = S.lastSeed; else toast('No previous seed yet'); };
  $('#clearPromptBtn').onclick = () => { $('#prompt').value = ''; $('#finalPrompt').classList.add('hidden'); $('#prompt').focus(); };
  $('#enhanceBtn').onclick = enhancePrompt;
  $('#generateBtn').onclick = generate;
  $('#stopBtn').onclick = async () => { try { const r = await api('/api/jobs/cancel', { json: {} }); toast(`Cancelled ${r.cancelled}`); } catch (e) { toast(e.message, 'bad'); } };
  $('#queueChip').onclick = () => { setSeg('galFilter', 'queue'); S.galFilter = 'queue'; showDockList(); };
}

function updateSizeUI() {
  const usesRefs = !$('#refsCard').classList.contains('hidden');
  const custom = $('#customSize').checked;
  const showSize = !usesRefs || custom;
  $('#sizeBlock').classList.toggle('hidden', !showSize);
  let wh;
  if (showSize) wh = sizeFromAspect(S.aspect, S.mp);
  else wh = editCanvas(S.refs[0], +$('#refRes').value);
  $('#sizeReadout').textContent = wh ? `${wh[0]} × ${wh[1]} px` : '';
  S._wh = wh || sizeFromAspect(S.aspect, S.mp);
  updateEstimate();
}
function currentSteps() { return S.stepsTouched ? +$('#steps').value : QUALITY[S.quality]; }
function updateEstimate() {
  const sps = (S.status && S.status.sec_per_step_mp) || 0.9;
  const [w, h] = S._wh || [1024, 1024];
  const nrefs = $('#refsCard').classList.contains('hidden') ? 0 : S.refs.length;
  const one = sps * currentSteps() * (w * h / 1048576) * (1 + 0.15 * nrefs) * (+$('#cfg').value > 1 ? 2 : 1) + 3;
  const t = Math.round(one * S.count);
  $('#goMeta').textContent = `~${t < 90 ? t + 's' : Math.round(t / 6) / 10 + ' min'} · Ctrl+Enter`;
}

// ------------------------------------------------------------------ tasks
function buildTasks() {
  const cats = {};
  S.meta.tasks.forEach((t) => (cats[t.category] = cats[t.category] || []).push(t));
  $('#taskGrid').innerHTML = Object.entries(cats).map(([c, ts]) => `<div class="task-cat">${esc(c)}</div>` +
    ts.map((t) => `<button class="task" data-id="${t.id}" title="${esc(t.hint)}">${esc(t.name)}</button>`).join('')).join('');
  $('#taskGrid').addEventListener('click', (e) => { const b = e.target.closest('.task'); if (b) selectTask(b.dataset.id); });
  $('#taskField').addEventListener('input', renderTaskPrompt);
}
function selectTask(id) {
  const t = S.meta.tasks.find((x) => x.id === id); if (!t) return;
  S.task = t;
  if (S.mode !== 'tasks') setMode('tasks');
  $$('.task').forEach((b) => b.classList.toggle('active', b.dataset.id === id));
  $('#taskFieldWrap').classList.remove('hidden');
  $('#taskFieldLabel').textContent = t.field;
  $('#taskField').placeholder = t.example;
  $('#taskField').value = '';
  $('#taskHelp').textContent = t.hint + (t.refs[0] ? `  Needs ${t.refs[0]}${t.refs[1] > t.refs[0] ? '–' + t.refs[1] : ''} image(s).` : '');
  $('#transparent').checked = !!t.transparent;
  if (t.aspect) setAspect(t.aspect);
  $('#customSize').checked = !!t.custom_size;
  setMode('tasks');
  renderTaskPrompt();
  $('#taskField').focus();
}
function renderTaskPrompt() {
  const t = S.task; if (!t) return;
  const text = $('#taskField').value.trim() || (t.empty_template ? '' : t.example);
  const n = Math.max(t.refs[0], Math.min(S.refs.length, t.refs[1]));
  const tags = Array.from({ length: n || 1 }, (_, i) => `<image${i + 1}>`).join(', ');
  const others = Array.from({ length: Math.max(1, n - 1) }, (_, i) => `<image${i + 2}>`).join(', ');
  const tpl = (!$('#taskField').value.trim() && t.empty_template) ? t.empty_template : t.template;
  $('#prompt').value = tpl.replaceAll('{text}', text).replaceAll('{tags}', tags).replaceAll('{others}', others).trim();
}
function updateRefsTitle() {
  let need = '';
  if (S.mode === 'tasks' && S.task && S.task.refs[1]) need = ` · needs ${S.task.refs[0]}${S.task.refs[1] > S.task.refs[0] ? '–' + S.task.refs[1] : ''}`;
  if (S.mode === 'region') need = ' · image 1 is painted';
  $('#refCount').textContent = `${S.refs.length}/${MAX_REFS}${need}`;
}

// ------------------------------------------------------------------ references
function bindRefs() {
  const dz = $('#dropzone');
  $('#fileInput').addEventListener('change', (e) => { uploadFiles([...e.target.files]); e.target.value = ''; });
  ['dragenter', 'dragover'].forEach((t) => dz.addEventListener(t, (e) => { e.preventDefault(); dz.classList.add('over'); }));
  ['dragleave', 'drop'].forEach((t) => dz.addEventListener(t, () => dz.classList.remove('over')));
  dz.addEventListener('drop', (e) => { e.preventDefault(); handleDrop(e); });
  // allow dropping files anywhere on the viewport too
  $('#viewport').addEventListener('dragover', (e) => e.preventDefault());
  $('#viewport').addEventListener('drop', (e) => { e.preventDefault(); handleDrop(e); });
  document.addEventListener('paste', (e) => {
    if (e.target.closest && e.target.closest('#agentPanel')) return;
    if (isTyping(e) && e.target.id !== 'prompt') return;
    const files = [...(e.clipboardData?.items || [])].filter((i) => i.kind === 'file' && i.type.startsWith('image/')).map((i) => i.getAsFile());
    if (files.length) { e.preventDefault(); uploadFiles(files); }
  });
  $('#clearRefsBtn').onclick = () => { S.refs = []; renderRefs(); if (S.mode === 'region') loadPainter(); };
  $('#addFromCurrentBtn').onclick = () => { if (S.current) addFromGallery(S.current.id || S.current.filename); else toast('No image in the viewport'); };
}
async function handleDrop(e) {
  const gid = e.dataTransfer.getData('text/x-gallery');
  if (gid) return addFromGallery(gid);
  const files = [...e.dataTransfer.files].filter((f) => f.type.startsWith('image/'));
  if (files.length) uploadFiles(files);
}
async function uploadFiles(files) {
  if (!files.length) return;
  if (S.mode === 'create') setMode('edit');
  const room = MAX_REFS - S.refs.length;
  if (room <= 0) return toast('Maximum 10 images', 'bad');
  const fd = new FormData();
  files.slice(0, room).forEach((f) => fd.append('images', f, f.name || 'pasted.png'));
  try {
    const r = await api('/api/upload', { method: 'POST', body: fd });
    S.refs.push(...r.files); renderRefs();
    if (S.mode === 'region') loadPainter();
    if (files.length > room) toast(`Only ${room} added (max 10)`);
  } catch (e) { toast('Upload failed: ' + e.message, 'bad'); }
}
async function addFromGallery(key, asTarget = false) {
  try {
    const ref = await api('/api/refs/from-gallery', { json: { image: key } });
    if (asTarget) S.refs.unshift(ref); else S.refs.push(ref);
    S.refs = S.refs.slice(0, MAX_REFS);
    renderRefs();
    if (S.mode === 'region') loadPainter();
    return ref;
  } catch (e) { toast(e.message, 'bad'); }
}
function addRefObj(ref) { if (S.refs.length >= MAX_REFS) return toast('Maximum 10 images', 'bad'); S.refs.push(ref); renderRefs(); }
function renderRefs() {
  $('#refTray').innerHTML = S.refs.map((r, i) => `
    <div class="ref${i === 0 ? ' target' : ''}" draggable="true" data-i="${i}" title="${esc(r.original_name || r.filename)} · ${r.width}×${r.height}">
      <img src="${r.url}" alt="">
      <span class="n">${i + 1}</span>${r.has_alpha ? '<span class="alpha">alpha</span>' : ''}
      <div class="ops">
        <button data-op="del" title="Remove">${ICON('x')}</button>
        <button data-op="rot" title="Rotate 90°">${ICON('rotate')}</button>
        <button data-op="flip" title="Flip">${ICON('flip')}</button>
        ${i ? '<button data-op="first" title="Make image 1">1</button>' : ''}
      </div>
    </div>`).join('');
  updateRefsTitle(); renderTags(); updateSizeUI();
  if (S.mode === 'tasks') renderTaskPrompt();
}
document.addEventListener('DOMContentLoaded', () => {
  const tray = $('#refTray');
  tray.addEventListener('click', async (e) => {
    const b = e.target.closest('button[data-op]'); if (!b) return;
    const i = +b.closest('.ref').dataset.i; const r = S.refs[i];
    if (b.dataset.op === 'del') S.refs.splice(i, 1);
    else if (b.dataset.op === 'first') { S.refs.splice(i, 1); S.refs.unshift(r); }
    else {
      try {
        const nr = await api('/api/refs/rotate', { json: { filename: r.filename, op: b.dataset.op === 'flip' ? 'flip' : 'rotate', degrees: 90 } });
        nr.url += `&t=${Date.now()}`; S.refs[i] = nr;
      } catch (err) { return toast(err.message, 'bad'); }
    }
    renderRefs(); if (S.mode === 'region' && i === 0 || (b.dataset.op === 'first' && S.mode === 'region')) loadPainter();
  });
  tray.addEventListener('dblclick', (e) => { const el = e.target.closest('.ref'); if (el) openLightbox(S.refs[+el.dataset.i].url); });
  let dragI = null;
  tray.addEventListener('dragstart', (e) => { const el = e.target.closest('.ref'); if (el) { dragI = +el.dataset.i; e.dataTransfer.effectAllowed = 'copyMove'; e.dataTransfer.setData('text/x-ref', S.refs[dragI].filename); } });
  tray.addEventListener('dragover', (e) => { const el = e.target.closest('.ref'); if (el && dragI !== null) { e.preventDefault(); $$('.ref').forEach((x) => x.classList.toggle('drag-over', x === el)); } });
  tray.addEventListener('drop', (e) => {
    const el = e.target.closest('.ref'); if (!el || dragI === null) return;
    e.preventDefault(); e.stopPropagation();
    const to = +el.dataset.i; const [m] = S.refs.splice(dragI, 1); S.refs.splice(to, 0, m); dragI = null; renderRefs();
    if (S.mode === 'region') loadPainter();
  });
  tray.addEventListener('dragend', () => { dragI = null; $$('.ref').forEach((x) => x.classList.remove('drag-over')); });
});

function renderTags() {
  const show = !$('#refsCard').classList.contains('hidden') && S.refs.length > 0;
  const n = S.refs.length + (S.mode === 'region' && S.region.method === 'mask' ? 0 : 0);
  $('#tagRow').classList.toggle('hidden', !show);
  $('#tagRow').innerHTML = show ? '<span class="muted small">Insert:</span>' + Array.from({ length: n }, (_, i) => `<button class="tag" data-t="<image${i + 1}>">&lt;image${i + 1}&gt;</button>`).join('') : '';
}
document.addEventListener('click', (e) => {
  const b = e.target.closest('.tag'); if (!b) return;
  const p = $('#prompt'); const s = p.selectionStart ?? p.value.length;
  p.value = p.value.slice(0, s) + b.dataset.t + p.value.slice(p.selectionEnd ?? s);
  p.focus(); p.selectionStart = p.selectionEnd = s + b.dataset.t.length;
});

// ------------------------------------------------------------------ generate
function buildRequest() {
  const req = {
    prompt: $('#prompt').value.trim(),
    negative_prompt: $('#negative').value.trim(),
    transparent: $('#transparent').checked,
    aspect_ratio: S.aspect, megapixels: S.mp, count: S.count,
    cfg: +$('#cfg').value, sampler: $('#sampler').value, scheduler: $('#scheduler').value,
    seed: $('#seed').value === '' ? -1 : +$('#seed').value,
    source: 'ui',
  };
  if (S.stepsTouched) req.steps = +$('#steps').value; else req.quality = S.quality;
  const usesRefs = !$('#refsCard').classList.contains('hidden');
  if (usesRefs) {
    req.references = S.refs.map((r) => r.filename);
    req.ref_resolution = +$('#refRes').value;
    req.custom_size = $('#customSize').checked;
  }
  if (S.mode === 'tasks' && S.task) req.task = S.task.id;
  return req;
}

async function generate() {
  const req = buildRequest();
  if (S.mode === 'tasks') {
    if (!S.task) return toast('Pick a task preset first', 'bad');
    if (S.task.refs[0] > S.refs.length) return toast(`"${S.task.name}" needs at least ${S.task.refs[0]} image(s)`, 'bad');
    if (S.task.refs[1] === 0) delete req.references; else req.references = req.references.slice(0, S.task.refs[1]);
  }
  if ((S.mode === 'edit') && !S.refs.length) return toast('Add at least one image to edit', 'bad');
  if (!req.prompt && !(req.transparent && req.references && req.references.length)) { $('#prompt').focus(); return toast('Write a prompt first', 'bad'); }
  const btn = $('#generateBtn'); btn.disabled = true;
  try {
    if (S.mode === 'region') {
      if (!S.refs.length) throw new Error('Add the image you want to edit');
      if (!S.region.ops.length) throw new Error('Paint the region on the image first');
      if (S.region.method === 'mask') {
        const blob = await exportMask();
        const up = await uploadBlob(blob, 'mask.png');
        req.mask = up.filename; req.keep_unmasked = $('#keepUnmasked').checked; req.mask_feather = +$('#feather').value;
      } else {
        const blob = await exportAnnotated();
        const up = await uploadBlob(blob, 'annotated.png');
        req.references = [up.filename, ...S.refs.slice(1).map((r) => r.filename)];
      }
    }
    const r = await api('/api/generate', { json: req });
    trackJobs(r.jobs);
    $('#finalPrompt').classList.add('hidden');
    renderQueue(); updateProgressUI();
  } catch (e) { toast(e.message, 'bad'); }
  finally { btn.disabled = false; }
}
function trackJobs(jobs) {
  // the websocket may already have delivered a newer state (running/done) for these jobs
  jobs.forEach((j) => { S.myJobs.add(j.id); if (!S.jobs.has(j.id)) S.jobs.set(j.id, j); });
}
async function uploadBlob(blob, name) {
  const fd = new FormData(); fd.append('images', blob, name);
  const r = await api('/api/upload', { method: 'POST', body: fd });
  return r.files[0];
}

async function enhancePrompt() {
  const p = $('#prompt').value.trim();
  if (!p) return toast('Write something to enhance first');
  const b = $('#enhanceBtn'); b.classList.add('busy'); b.querySelector('span').textContent = 'Enhancing…';
  try {
    const r = await api('/api/enhance', { json: { prompt: p, mode: S.mode === 'create' ? 'create' : 'edit', n_refs: S.refs.length, transparent: $('#transparent').checked } });
    $('#prompt').value = r.prompt;
  } catch (e) { toast(e.message, 'bad'); if (/key/i.test(e.message)) openSettings(); }
  finally { b.classList.remove('busy'); b.querySelector('span').textContent = 'Enhance'; }
}

// ------------------------------------------------------------------ stage
function bindStage() {
  bindSeg('viewSeg', (v) => { S.view = v; refreshStage(); });
  bindSeg('bgSeg', (v) => { S.bg = v; $('#viewport').className = `viewport bg-${v}`; });
  $('#mainImg').onclick = () => S.current && openLightbox(S.current.url);
  $('#lightbox').onclick = () => $('#lightbox').classList.add('hidden');
  $('#actDownload').onclick = () => { if (!S.current) return; const a = document.createElement('a'); a.href = S.current.url; a.download = S.current.filename; a.click(); };
  $('#actCopy').onclick = async () => {
    if (!S.current) return;
    try { const b = await (await fetch(S.current.url)).blob(); await navigator.clipboard.write([new ClipboardItem({ [b.type]: b })]); toast('Copied', 'ok'); }
    catch { toast('Copy failed — right-click the image instead', 'bad'); }
  };
  $('#actFav').onclick = async () => {
    if (!S.current?.id) return;
    try { const r = await api(`/api/gallery/${S.current.id}/favorite`, { json: {} }); S.current.favorite = r.favorite; refreshStage(); loadGallery(true); } catch (e) { toast(e.message, 'bad'); }
  };
  $('#actReuse').onclick = () => S.current && reuseSettings(S.current);
  $('#actRef').onclick = () => { if (!S.current) return; if (S.mode === 'create') setMode('edit'); addFromGallery(S.current.id || S.current.filename); };
  $('#actTarget').onclick = async () => { if (!S.current) return; setMode('edit'); await addFromGallery(S.current.id || S.current.filename, true); };
  $('#actRegion').onclick = async () => {
    if (!S.current) return;
    const ref = await api('/api/refs/from-gallery', { json: { image: S.current.id || S.current.filename } }).catch((e) => toast(e.message, 'bad'));
    if (!ref) return;
    S.refs = [ref, ...S.refs.filter((r) => r.filename !== ref.filename)].slice(0, MAX_REFS);
    S.region.ops = []; S.region.redo = [];
    renderRefs(); setMode('region');
  };
  $('#actCutout').onclick = async () => {
    if (!S.current) return;
    try {
      const r = await api('/api/generate', { json: { prompt: 'Remove the background, and output a PNG image', references: [S.current.id || S.current.filename], transparent: true, task: 'cutout', quality: S.quality, source: 'ui' } });
      trackJobs(r.jobs); updateProgressUI(); toast('Extracting subject…');
    } catch (e) { toast(e.message, 'bad'); }
  };
  $('#actSeq').onclick = () => { if (!S.current) return; S.seq.push({ key: S.current.id || S.current.filename, url: S.current.url }); renderSeq(); };
  $('#actDelete').onclick = async () => {
    if (!S.current?.id) return;
    if (!confirm('Delete this image from the gallery? (It is moved to the ComfyUI output trash folder.)')) return;
    try { await api(`/api/gallery/${S.current.id}`, { method: 'DELETE' }); S.current = null; refreshStage(); loadGallery(true); } catch (e) { toast(e.message, 'bad'); }
  };
  // compare slider
  const box = $('#compareWrap');
  let dragging = false;
  const setX = (cx) => { const r = $('#cmpBox').getBoundingClientRect(); const x = Math.max(0, Math.min(1, (cx - r.left) / r.width)); $('#cmpBox').style.setProperty('--x', `${x * 100}%`); };
  box.addEventListener('pointerdown', (e) => { dragging = true; box.setPointerCapture(e.pointerId); setX(e.clientX); });
  box.addEventListener('pointermove', (e) => dragging && setX(e.clientX));
  box.addEventListener('pointerup', () => (dragging = false));
  window.addEventListener('resize', () => { refreshStage(); });
  // seq
  $('#seqClear').onclick = () => { S.seq = []; renderSeq(); };
  $('#seqMake').onclick = async () => {
    if (S.seq.length < 2) return toast('Add at least two frames');
    try {
      const r = await api('/api/animate', { json: { images: S.seq.map((f) => f.key), fps: +$('#seqFps').value, format: $('#seqFmt').value, pingpong: $('#seqPing').checked } });
      showAnimation(r);
    } catch (e) { toast(e.message, 'bad'); }
  };
  $('#seqFrames').addEventListener('click', (e) => { const b = e.target.closest('button'); if (b) { S.seq.splice(+b.dataset.i, 1); renderSeq(); } });
}

function showItem(item) {
  S.current = item;
  if (S.mode === 'region') S.view = 'result';
  setSeg('viewSeg', S.view === 'compare' ? 'compare' : 'result');
  if (S.view === 'paint') S.view = 'result';
  refreshStage();
  $$('.gal').forEach((g) => g.classList.toggle('active', g.dataset.id === item.id));
}
function showAnimation(r) {
  S.current = { filename: r.filename, url: r.url, kind: 'anim' };
  S.view = 'result'; refreshStage();
  toast(`Animation ready (${r.frames} frames)`, 'ok');
}

function refreshStage() {
  const it = S.current;
  const painting = S.mode === 'region' && S.view === 'paint';
  $('#painter').classList.toggle('hidden', !painting);
  const hasCmp = !!(it && it.references && it.references.length);
  $('#compareTab').disabled = !hasCmp;
  const view = (S.view === 'compare' && hasCmp) ? 'compare' : 'result';
  $('#emptyState').classList.toggle('hidden', !!it || painting);
  $('#imgWrap').classList.toggle('hidden', !it || painting || view !== 'result');
  $('#compareWrap').classList.toggle('hidden', !it || painting || view !== 'compare');
  $('#stageActions').style.visibility = it ? 'visible' : 'hidden';
  if (S.mode === 'region') {
    // in region mode the view switch toggles between painting and the last result
    $('#viewSeg').innerHTML = `<button data-v="paint" class="${painting ? 'active' : ''}">Paint</button><button data-v="result" class="${!painting && view === 'result' ? 'active' : ''}">Result</button><button data-v="compare" id="compareTab" class="${!painting && view === 'compare' ? 'active' : ''}" ${hasCmp ? '' : 'disabled'}>Compare</button>`;
  } else if ($('#viewSeg button[data-v="paint"]')) {
    $('#viewSeg').innerHTML = `<button data-v="result" class="${view === 'result' ? 'active' : ''}">Result</button><button data-v="compare" id="compareTab" class="${view === 'compare' ? 'active' : ''}" ${hasCmp ? '' : 'disabled'}>Compare</button>`;
  }
  if (painting) { $('#resultMeta').textContent = S.refs[0] ? `Painting on image 1 · ${S.refs[0].width}×${S.refs[0].height}` : ''; fitPainter(); return; }
  if (!it) { $('#resultMeta').textContent = ''; return; }
  $('#actFav').classList.toggle('on', !!it.favorite);
  ['actFav', 'actDelete', 'actReuse'].forEach((id) => ($(`#${id}`).disabled = !it.id));
  const bits = [];
  if (it.width) bits.push(`${it.width}×${it.height}`);
  if (it.seed) bits.push(`seed ${it.seed}`);
  if (it.steps) bits.push(`${it.steps} steps`);
  if (it.elapsed) bits.push(`${it.elapsed}s`);
  if (it.has_alpha) bits.push('RGBA');
  if (it.task) bits.push(it.task);
  $('#resultMeta').textContent = bits.join(' · ');
  $('#resultMeta').title = it.prompt || '';
  if (view === 'result') {
    const img = $('#mainImg');
    const size = (w, h) => { const [bw, bh] = fitBox($('#imgWrap'), w, h, 1.25); $('#frame').style.width = bw + 'px'; $('#frame').style.height = bh + 'px'; };
    if (it.width) size(it.width, it.height);
    img.onload = () => { if (!it.width) size(img.naturalWidth, img.naturalHeight); };
    if (img.getAttribute('src') !== it.url) img.src = it.url;
    $('#frameCap').innerHTML = `<b>${esc(it.filename || '')}</b>${it.width ? ` · ${it.width}×${it.height}` : ''}${it.has_alpha ? ' · RGBA' : ''}`;
  }
  else {
    const a = `/api/image/${it.references[0]}?type=input`;
    $('#cmpA').src = a; $('#cmpB').src = it.url;
    const w = it.width || 1024, h = it.height || 1024;
    const [bw, bh] = fitBox($('#compareWrap'), w, h);
    $('#cmpBox').style.width = bw + 'px'; $('#cmpBox').style.height = bh + 'px';
  }
}

function reuseSettings(it) {
  $('#prompt').value = it.prompt || '';
  $('#negative').value = it.negative_prompt || '';
  if (it.seed) $('#seed').value = it.seed;
  if (it.steps) { $('#steps').value = it.steps; $('#stepsVal').textContent = it.steps; S.stepsTouched = true; setSeg('qualitySeg', ''); }
  if (it.cfg) { $('#cfg').value = it.cfg; $('#cfgVal').textContent = (+it.cfg).toFixed(1); }
  if (it.sampler) $('#sampler').value = it.sampler;
  if (it.scheduler) $('#scheduler').value = it.scheduler;
  $('#transparent').checked = !!it.transparent;
  if (it.aspect_ratio && ASPECTS[it.aspect_ratio]) setAspect(it.aspect_ratio);
  if (it.megapixels) { S.mp = it.megapixels; setSeg('mpSeg', it.megapixels); }
  if (it.ref_resolution !== undefined) { $('#refRes').value = it.ref_resolution; $('#refResVal').textContent = it.ref_resolution; }
  $('#customSize').checked = !!it.custom_size;
  if (it.references && it.references.length) {
    Promise.all(it.references.map((f) => api('/api/refs/from-gallery', { json: { image: f } }).catch(() => null))).then((refs) => {
      S.refs = refs.filter(Boolean); setMode('edit'); renderRefs();
    });
  } else setMode('create');
  updateSizeUI();
  toast('Settings loaded — adjust and Generate', 'ok');
}

function openLightbox(url) { $('#lbImg').src = url; $('#lightbox').classList.remove('hidden'); }

function renderSeq() {
  $('#seqBar').classList.toggle('hidden', !S.seq.length);
  $('#seqFrames').innerHTML = S.seq.map((f, i) => `<div class="fr" title="frame ${i + 1}"><img src="${f.url}"><button data-i="${i}">${ICON('x')}</button></div>`).join('');
}

// ------------------------------------------------------------------ region painter
const P = { img: null, canvas: null, ctx: null, nw: 0, nh: 0, drawing: null, scale: 1, maskCanvas: null };

function bindRegion() {
  P.canvas = $('#paintCanvas'); P.ctx = P.canvas.getContext('2d');
  bindSeg('regionMethod', (v) => {
    S.region.method = v;
    $('#maskOpts').classList.toggle('hidden', v !== 'mask');
    $('#invertMaskBtn').classList.toggle('hidden', v !== 'mask');
    $('#swatches').classList.toggle('disabled', v === 'mask');
    $('#regionHint').textContent = v === 'mask'
      ? 'Paint the area to change, then describe what should appear there. The model gets the untouched original + a separate mask.'
      : 'Draw colored circles or marks on the image and refer to them: “remove the watch in the blue circle, make the hair in the red circle black”.';
    if (S.region.method === 'annotate' && S.region.color === '#ff2d2d' && S.region.tool === 'brush') { /* keep */ }
    setMode('region'); redraw();
  });
  $('#swatches').classList.add('disabled');
  bindSeg('regionTool', (v) => (S.region.tool = v));
  $('#swatches').addEventListener('click', (e) => {
    const b = e.target.closest('.sw'); if (!b) return;
    S.region.color = b.dataset.c; $$('.sw').forEach((x) => x.classList.toggle('active', x === b));
  });
  $('#brushSize').addEventListener('input', (e) => { S.region.size = +e.target.value; $('#brushVal').textContent = e.target.value; });
  $('#feather').addEventListener('input', (e) => ($('#featherVal').textContent = e.target.value));
  $('#undoBtn').onclick = undo; $('#redoBtn').onclick = redo;
  $('#clearPaintBtn').onclick = () => { if (S.region.ops.length) { S.region.redo = []; S.region.ops = []; redraw(); } };
  $('#invertMaskBtn').onclick = () => { S.region.invert = !S.region.invert; $('#invertMaskBtn').classList.toggle('on', S.region.invert); redraw(); toast(S.region.invert ? 'Mask inverted: unpainted area will be edited' : 'Mask normal'); };

  const c = P.canvas;
  const pt = (e) => { const r = c.getBoundingClientRect(); return [(e.clientX - r.left) * P.nw / r.width, (e.clientY - r.top) * P.nh / r.height]; };
  c.addEventListener('pointerdown', (e) => {
    if (!P.nw) return;
    c.setPointerCapture(e.pointerId);
    const [x, y] = pt(e);
    const color = S.region.method === 'mask' ? '#fff' : S.region.color;
    if (S.region.tool === 'ellipse') P.drawing = { type: 'ellipse', x0: x, y0: y, x1: x, y1: y, color, size: S.region.size };
    else P.drawing = { type: 'stroke', pts: [[x, y]], color, size: S.region.size, erase: S.region.tool === 'eraser' };
    S.region.ops.push(P.drawing); S.region.redo = []; redraw();
  });
  c.addEventListener('pointermove', (e) => {
    moveCursor(e);
    if (!P.drawing) return;
    const [x, y] = pt(e);
    if (P.drawing.type === 'ellipse') { P.drawing.x1 = x; P.drawing.y1 = y; } else P.drawing.pts.push([x, y]);
    redraw();
  });
  const end = () => {
    if (P.drawing && P.drawing.type === 'ellipse' && Math.abs(P.drawing.x1 - P.drawing.x0) < 4 && Math.abs(P.drawing.y1 - P.drawing.y0) < 4) { S.region.ops.pop(); redraw(); }
    P.drawing = null;
  };
  c.addEventListener('pointerup', end); c.addEventListener('pointercancel', end);
  c.addEventListener('pointerleave', () => ($('#brushCursor').style.display = 'none'));
  c.addEventListener('wheel', (e) => {
    e.preventDefault(); S.region.size = Math.max(4, Math.min(240, S.region.size + (e.deltaY < 0 ? 4 : -4)));
    $('#brushSize').value = S.region.size; $('#brushVal').textContent = S.region.size; moveCursor(e);
  }, { passive: false });
}
function moveCursor(e) {
  const cur = $('#brushCursor'); const r = P.canvas.getBoundingClientRect();
  if (S.region.tool === 'ellipse') { cur.style.display = 'none'; P.canvas.style.cursor = 'crosshair'; return; }
  P.canvas.style.cursor = 'none';
  const d = S.region.size * r.width / P.nw;
  cur.style.display = 'block'; cur.style.width = cur.style.height = d + 'px';
  cur.style.left = (e.clientX - r.left) + 'px'; cur.style.top = (e.clientY - r.top) + 'px';
}
function undo() { const op = S.region.ops.pop(); if (op) { S.region.redo.push(op); redraw(); } }
function redo() { const op = S.region.redo.pop(); if (op) { S.region.ops.push(op); redraw(); } }

async function loadPainter() {
  const ref = S.refs[0];
  $('#paintEmpty').classList.toggle('hidden', !!ref);
  $('#paintStack').classList.toggle('hidden', !ref);
  if (!ref) { P.nw = 0; return; }
  if (P.src !== ref.url) { S.region.ops = []; S.region.redo = []; }
  P.src = ref.url;
  const img = $('#paintBase');
  img.src = ref.url;
  try { P.img = await loadImg(ref.url); } catch { return; }
  P.nw = P.img.naturalWidth; P.nh = P.img.naturalHeight;
  P.canvas.width = P.nw; P.canvas.height = P.nh;
  P.maskCanvas = document.createElement('canvas'); P.maskCanvas.width = P.nw; P.maskCanvas.height = P.nh;
  fitPainter(); redraw();
}
function fitPainter() {
  if (!P.nw || $('#painter').classList.contains('hidden')) return;
  const [w, h] = fitBox($('#painter'), P.nw, P.nh, 2);
  const st = $('#paintStack'); st.style.width = w + 'px'; st.style.height = h + 'px';
  $('#paintBase').style.width = w + 'px'; $('#paintBase').style.height = h + 'px';
}
function drawOps(ctx, ops, { maskMode }) {
  ctx.lineCap = 'round'; ctx.lineJoin = 'round';
  for (const op of ops) {
    ctx.globalCompositeOperation = op.erase ? 'destination-out' : 'source-over';
    ctx.strokeStyle = ctx.fillStyle = maskMode ? '#fff' : op.color;
    if (op.type === 'stroke') {
      ctx.lineWidth = op.size;
      ctx.beginPath();
      op.pts.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      if (op.pts.length === 1) ctx.lineTo(op.pts[0][0] + 0.1, op.pts[0][1]);
      ctx.stroke();
    } else {
      const cx = (op.x0 + op.x1) / 2, cy = (op.y0 + op.y1) / 2, rx = Math.abs(op.x1 - op.x0) / 2, ry = Math.abs(op.y1 - op.y0) / 2;
      ctx.beginPath(); ctx.ellipse(cx, cy, Math.max(1, rx), Math.max(1, ry), 0, 0, Math.PI * 2);
      if (maskMode) ctx.fill(); else { ctx.lineWidth = Math.max(4, op.size / 4); ctx.stroke(); }
    }
  }
  ctx.globalCompositeOperation = 'source-over';
}
function redraw() {
  if (!P.nw) return;
  const ctx = P.ctx; ctx.clearRect(0, 0, P.nw, P.nh);
  if (S.region.method === 'mask') {
    const m = P.maskCanvas.getContext('2d'); m.clearRect(0, 0, P.nw, P.nh);
    drawOps(m, S.region.ops, { maskMode: true });
    if (S.region.invert) { m.globalCompositeOperation = 'xor'; m.fillStyle = '#fff'; m.fillRect(0, 0, P.nw, P.nh); m.globalCompositeOperation = 'source-over'; }
    ctx.drawImage(P.maskCanvas, 0, 0);
    ctx.globalCompositeOperation = 'source-in'; ctx.fillStyle = 'rgba(197,248,42,0.5)'; ctx.fillRect(0, 0, P.nw, P.nh);
    ctx.globalCompositeOperation = 'source-over';
  } else drawOps(ctx, S.region.ops, { maskMode: false });
}
function exportMask() {
  const c = document.createElement('canvas'); c.width = P.nw; c.height = P.nh;
  const x = c.getContext('2d');
  x.fillStyle = '#000'; x.fillRect(0, 0, P.nw, P.nh);
  const m = P.maskCanvas.getContext('2d'); m.clearRect(0, 0, P.nw, P.nh);
  drawOps(m, S.region.ops, { maskMode: true });
  if (S.region.invert) { m.globalCompositeOperation = 'xor'; m.fillStyle = '#fff'; m.fillRect(0, 0, P.nw, P.nh); m.globalCompositeOperation = 'source-over'; }
  x.drawImage(P.maskCanvas, 0, 0);
  return new Promise((r) => c.toBlob(r, 'image/png'));
}
function exportAnnotated() {
  const c = document.createElement('canvas'); c.width = P.nw; c.height = P.nh;
  const x = c.getContext('2d');
  x.drawImage(P.img, 0, 0);
  const layer = document.createElement('canvas'); layer.width = P.nw; layer.height = P.nh;
  drawOps(layer.getContext('2d'), S.region.ops, { maskMode: false });
  x.drawImage(layer, 0, 0);
  return new Promise((r) => c.toBlob(r, 'image/png'));
}

// ------------------------------------------------------------------ gallery & queue
function bindGallery() {
  bindSeg('galFilter', (v) => { S.galFilter = v; if (v === 'queue') showDockList(); else { showDockList(); loadGallery(true); } });
  let t; $('#galSearch').addEventListener('input', (e) => { clearTimeout(t); t = setTimeout(() => { S.galQuery = e.target.value; loadGallery(true); }, 250); });
  const g = $('#gallery');
  g.addEventListener('wheel', (e) => { if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) { g.scrollLeft += e.deltaY; e.preventDefault(); } }, { passive: false });
  g.addEventListener('scroll', () => { if (g.scrollLeft + g.clientWidth > g.scrollWidth - 300 && S.galOffset < S.galTotal && !S.galLoading) loadGallery(false); });
  g.addEventListener('click', (e) => {
    const el = e.target.closest('.gal'); if (!el) return;
    const item = S.galItems.find((x) => x.id === el.dataset.id); if (!item) return;
    const op = e.target.closest('button')?.dataset.op;
    if (op === 'ref') { if (S.mode === 'create') setMode('edit'); addFromGallery(item.id); }
    else if (op === 'fav') api(`/api/gallery/${item.id}/favorite`, { json: {} }).then(() => loadGallery(true));
    else if (op === 'agent') { window.QSAgent?.attach({ key: item.id, url: item.url }); window.QSAgent?.open(); }
    else showItem(item);
  });
  g.addEventListener('dragstart', (e) => { const el = e.target.closest('.gal'); if (el) e.dataTransfer.setData('text/x-gallery', el.dataset.id); });
  $('#openFolderBtn').onclick = async () => {
    try { const r = await api('/api/open-folder', { json: {} }); toast(`Opened ${r.path}`, 'ok'); } catch (e) { toast(e.message, 'bad'); }
  };
  $('#queueList').addEventListener('click', async (e) => {
    const b = e.target.closest('button[data-id]'); if (!b) return;
    await api('/api/jobs/cancel', { json: { job_id: b.dataset.id } }).catch((err) => toast(err.message, 'bad'));
  });
}
S.galItems = [];
function showDockList() {
  const q = S.galFilter === 'queue';
  $('#gallery').classList.toggle('hidden', q); $('#queueList').classList.toggle('hidden', !q);
  if (q) renderQueue();
}
async function loadGallery(reset) {
  if (S.galFilter === 'queue') return;
  if (reset) { S.galOffset = 0; S.galItems = []; }
  S.galLoading = true;
  try {
    const qs = new URLSearchParams({ q: S.galQuery, favorites: S.galFilter === 'fav', transparent: S.galFilter === 'alpha', limit: 60, offset: S.galOffset });
    const r = await api(`/api/gallery?${qs}`);
    S.galTotal = r.total; S.galOffset += r.items.length; S.galItems.push(...r.items);
    $('#galTotal').textContent = `${r.total} images`;
    renderGallery();
  } catch (e) { /* offline */ } finally { S.galLoading = false; }
}
function galHTML(it) {
  const ar = it.width && it.height ? Math.max(0.5, Math.min(1.8, it.width / it.height)) : 1;
  return `<div class="gal${S.current && S.current.id === it.id ? ' active' : ''}" data-id="${it.id}" style="--ar:${ar}" draggable="true" title="${esc(it.prompt || it.filename)}">
    <img src="${it.url}" loading="lazy" alt="">${it.favorite ? `<span class="fav">${ICON('star')}</span>` : ''}${it.has_alpha ? '<span class="atag">alpha</span>' : ''}
    <div class="gops"><button data-op="ref" title="Add as reference">${ICON('plus')}</button><button data-op="fav" title="Favorite">${ICON('star')}</button><button data-op="agent" title="Attach to agent chat">${ICON('chat')}</button></div></div>`;
}
function renderGallery() {
  $('#gallery').innerHTML = S.galItems.length ? S.galItems.map(galHTML).join('') : '<div class="gal-empty">No images yet. Your creations appear here.</div>';
}
function prependGallery(item) {
  if (S.galFilter !== 'all' || S.galQuery) return;
  S.galItems.unshift(item); S.galTotal++; S.galOffset++;
  $('#galTotal').textContent = `${S.galTotal} images`;
  renderGallery();
}
function renderQueue() {
  updateProgressUI();
  if ($('#queueList').classList.contains('hidden')) return;
  const jobs = [...S.jobs.values()].sort((a, b) => b.created - a.created).slice(0, 40);
  $('#queueList').innerHTML = jobs.length ? jobs.map((j) => `<div class="qi" data-job="${j.id}">
      <span class="st ${j.status}">${j.status}</span>
      <span class="pr" title="${esc(j.error || j.params.final_prompt)}">${j.source === 'agent' ? '<b class="src">agent</b> ' : ''}${esc(j.error ? 'Error: ' + j.error : j.params.prompt)}</span>
      <span class="bar"><i style="width:${j.progress?.pct || 0}%"></i></span>
      ${(j.status === 'queued' || j.status === 'running') ? `<button data-id="${j.id}" title="Cancel">${ICON('x')}</button>` : '<span></span>'}
    </div>`).join('') : '<div class="gal-empty">Queue is empty.</div>';
}
function renderQueueBars() {
  if ($('#queueList').classList.contains('hidden')) return;
  for (const j of S.jobs.values()) { const i = $(`.qi[data-job="${j.id}"] .bar i`); if (i) i.style.width = `${j.progress?.pct || 0}%`; }
}

// ------------------------------------------------------------------ agent bridge (agent.js)
function uiState() {
  return {
    mode: S.mode, prompt: $('#prompt').value, references: S.refs.map((r) => r.filename),
    current_image: S.current ? (S.current.id || S.current.filename) : null, transparent: $('#transparent').checked,
    aspect_ratio: S.aspect, megapixels: S.mp, quality: S.quality, task_id: S.task?.id || null,
  };
}
window.QS = {
  S, api, toast, esc, uiState, trackJobs, loadGallery, refreshStage, fitPainter, setMode,
  showItem: (it) => showItem(it), addFromGallery, openSettings: () => openSettings(), openLightbox: (u) => openLightbox(u),
  refs: () => S.refs,
};
function onAgentUI(m) {
  if (m.action === 'show' && m.item) showItem(m.item);
  else if (m.action === 'add_ref' && m.ref) { if (S.mode === 'create') setMode('edit'); addRefObj(m.ref); }
  else if (m.action === 'show_animation' && m.item) showAnimation(m.item);
  else if (m.action === 'gallery_changed') loadGallery(true);
  else if (m.action === 'settings_changed') loadSettings();
  else if (m.action === 'set_controls') {
    const c = m.controls || {};
    if (c.mode) setMode(c.mode);
    if (c.task_id) selectTask(c.task_id);
    if (c.references) { S.refs = c.references; if (S.mode === 'create') setMode('edit'); renderRefs(); if (S.mode === 'region') loadPainter(); }
    if (c.prompt !== undefined) $('#prompt').value = c.prompt;
    if (c.negative_prompt !== undefined) $('#negative').value = c.negative_prompt;
    if (c.transparent !== undefined) $('#transparent').checked = !!c.transparent;
    if (c.aspect_ratio) setAspect(c.aspect_ratio);
    if (c.megapixels) { S.mp = +c.megapixels; setSeg('mpSeg', c.megapixels); }
    if (c.quality) { S.quality = c.quality; S.stepsTouched = false; setSeg('qualitySeg', c.quality); $('#steps').value = QUALITY[c.quality]; $('#stepsVal').textContent = QUALITY[c.quality]; }
    if (c.count) { S.count = Math.max(1, Math.min(8, +c.count)); $('#countVal').textContent = S.count; }
    updateSizeUI();
    toast('Agent filled the controls — review and press Generate', 'ok');
  }
}

// ------------------------------------------------------------------ settings
function bindSettings() {
  $('#settingsBtn').onclick = openSettings;
  $$('#settingsModal [data-close]').forEach((b) => (b.onclick = () => $('#settingsModal').classList.add('hidden')));
  $('#settingsModal').addEventListener('click', (e) => { if (e.target.id === 'settingsModal') $('#settingsModal').classList.add('hidden'); });
  $('#testKey').onclick = async () => {
    const out = $('#keyTestOut'); out.textContent = 'Testing…';
    try {
      if ($('#setKey').value.trim()) await api('/api/settings', { json: { lutheos_api_key: $('#setKey').value.trim(), lutheos_model: $('#setModel').value } });
      const r = await api('/api/lutheos/test', { json: {} });
      out.innerHTML = `<span style="color:var(--ok)">Connected</span> · ${esc(r.model || '')} replied “${esc(r.reply || '')}”`;
      await loadSettings(); await loadLutheosModels();
    } catch (e) { out.innerHTML = `<span style="color:var(--bad)">${esc(e.message)}</span>`; }
  };
  $('#freeVram').onclick = async () => { try { await api('/api/free', { json: {} }); toast('Models unloaded', 'ok'); pollStatus(); } catch (e) { toast(e.message, 'bad'); } };
  $('#saveSettings').onclick = async () => {
    const data = {
      lutheos_model: $('#setModel').value, lutheos_vision_model: $('#setVision').value, agent_max_steps: +$('#setMaxSteps').value || 12,
      unet: $('#setUnet').value, unet_weight_dtype: $('#setDtype').value, text_encoder: $('#setClip').value, vae: $('#setVae').value,
      cache_device: $('#setCacheDev').value, cache_dtype: $('#setCacheDtype').value, default_steps: +$('#setSteps').value || 25,
    };
    const key = $('#setKey').value.trim(); if (key) data.lutheos_api_key = key;
    try { await api('/api/settings', { json: data }); $('#setKey').value = ''; await loadSettings(); $('#settingsModal').classList.add('hidden'); toast('Settings saved', 'ok'); }
    catch (e) { toast(e.message, 'bad'); }
  };
}
async function loadLutheosModels() {
  let list = LUTHEOS_MODELS;
  if (S.settings?.lutheos_key_set) { try { const r = await api('/api/lutheos/models'); if (r.models?.length) list = r.models; } catch { /* keep defaults */ } }
  fillSelect($('#setModel'), list, S.settings.lutheos_model);
  fillSelect($('#setVision'), list, S.settings.lutheos_vision_model);
}
async function openSettings() {
  await loadSettings();
  const s = S.settings, m = S.meta?.models || {};
  $('#keyHint').textContent = s.lutheos_key_set ? `(saved: ${s.lutheos_key_hint})` : '(not set)';
  $('#setKey').value = ''; $('#keyTestOut').textContent = '';
  $('#setMaxSteps').value = s.agent_max_steps;
  fillSelect($('#setUnet'), m.unet || [], s.unet);
  fillSelect($('#setDtype'), m.unet_weight_dtype || [], s.unet_weight_dtype);
  fillSelect($('#setClip'), m.text_encoder || [], s.text_encoder);
  fillSelect($('#setVae'), m.vae || [], s.vae);
  fillSelect($('#setCacheDev'), m.cache_device || [], s.cache_device);
  fillSelect($('#setCacheDtype'), m.cache_dtype || [], s.cache_dtype);
  $('#setSteps').value = s.default_steps;
  $('#settingsModal').classList.remove('hidden');
  loadLutheosModels();
}

// ------------------------------------------------------------------ keyboard
function bindKeys() {
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { if (e.target.closest && e.target.closest('#agentPanel')) return; e.preventDefault(); generate(); return; }
    if (e.key === 'Escape') { $('#lightbox').classList.add('hidden'); $('#settingsModal').classList.add('hidden'); return; }
    if (S.mode === 'region' && (e.ctrlKey || e.metaKey) && !isTyping(e)) {
      if (e.key.toLowerCase() === 'z') { e.preventDefault(); e.shiftKey ? redo() : undo(); return; }
      if (e.key.toLowerCase() === 'y') { e.preventDefault(); redo(); return; }
    }
    if (isTyping(e) || e.ctrlKey || e.metaKey || e.altKey) return;
    const k = e.key.toLowerCase();
    if (['1', '2', '3', '4'].includes(k)) setMode(['create', 'edit', 'region', 'tasks'][+k - 1]);
    else if (k === 'a') window.QSAgent?.toggle();
    else if (S.mode === 'region' && k === 'b') { S.region.tool = 'brush'; setSeg('regionTool', 'brush'); }
    else if (S.mode === 'region' && k === 'c') { S.region.tool = 'ellipse'; setSeg('regionTool', 'ellipse'); }
    else if (S.mode === 'region' && k === 'e') { S.region.tool = 'eraser'; setSeg('regionTool', 'eraser'); }
    else if (S.mode === 'region' && (k === '[' || k === ']')) { S.region.size = Math.max(4, Math.min(240, S.region.size + (k === ']' ? 8 : -8))); $('#brushSize').value = S.region.size; $('#brushVal').textContent = S.region.size; }
  });
}

document.addEventListener('DOMContentLoaded', boot);
})();
