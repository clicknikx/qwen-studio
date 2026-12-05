/* Qwen Studio — creative agent panel (Lutheos) */
(() => {
'use strict';
const Q = window.QS;
const { api, toast, esc } = Q;
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const LS_KEY = 'qs_agent_session';

const A = {
  session: null, busy: false, attachments: [], images: {}, cards: {}, jobCard: {}, live: null, thinking: null,
};

const GEN_TOOLS = { generate_image: 'Generating', edit_image: 'Editing', remove_background: 'Cutting out', run_task: 'Running preset', make_animation: 'Animating', look_at_image: 'Looking' };
const STARTERS = [
  { t: 'Product hero shot', p: 'Turn the product in my photo into a premium ad shot on wet black stone with dramatic rim light. Keep the label exactly.', att: true },
  { t: 'Sticker pack', p: 'Make 3 transparent sticker designs of a cat astronaut, thick white outline, then pick the best one.' },
  { t: 'Try it on', p: 'Put the clothes from the other images on the person in the first image. Keep face and pose.', att: true },
  { t: 'Poster with text', p: 'Design a 2K poster for a jazz night called "BLUE NOTE", Aug 14, art-deco style. Check the spelling.' },
  { t: 'Cut out + new scene', p: 'Cut out the subject of my photo, then place it on a sunny beach at golden hour.', att: true },
  { t: 'Day to night animation', p: 'Make a 4-frame animation of the current image going from day to night.' },
];

// ------------------------------------------------------------------ panel
function toggle(force) {
  const open = force ?? !$('#layout').classList.contains('agent-open');
  $('#layout').classList.toggle('agent-open', open);
  $('#agentToggle').classList.toggle('on', open);
  setTimeout(() => { Q.refreshStage(); Q.fitPainter(); }, 220);
  if (open) { checkKey(); $('#agentInput').focus(); }
}
function checkKey() {
  const ok = !!Q.S.settings?.lutheos_key_set;
  $('#agentNoKey').classList.toggle('hidden', ok);
  if (Q.S.settings) $('#agentModel').textContent = `Lutheos · ${Q.S.settings.lutheos_model} · vision ${Q.S.settings.lutheos_vision_model}`;
  return ok;
}

// ------------------------------------------------------------------ attachments
function attach(it) {
  if (!it || !it.key) return;
  if (A.attachments.find((a) => a.key === it.key)) return;
  if (A.attachments.length >= 10) return toast('Up to 10 images per message', 'bad');
  A.attachments.push(it); renderAttach();
}
function renderAttach() {
  $('#attachRow').innerHTML = A.attachments.map((a, i) =>
    `<div class="att" title="${esc(a.name || a.key)}"><img src="${a.url}"><button data-i="${i}" title="Remove">${ICON('x')}</button></div>`).join('');
}
async function uploadFiles(files) {
  files = files.filter((f) => f && f.type.startsWith('image/'));
  if (!files.length) return;
  const fd = new FormData();
  files.slice(0, 10).forEach((f) => fd.append('images', f, f.name || 'pasted.png'));
  const ph = files.slice(0, 10).map(() => ({ key: 'uploading-' + Math.random(), url: '', name: 'uploading…' }));
  try {
    const r = await api('/api/upload', { method: 'POST', body: fd });
    r.files.forEach((f) => attach({ key: f.filename, url: f.url, name: f.original_name }));
  } catch (e) { toast('Upload failed: ' + e.message, 'bad'); }
  return ph;
}
async function attachGallery(id) {
  try { const it = await api(`/api/gallery/${encodeURIComponent(id)}`); attach({ key: it.id, url: it.url, name: it.prompt }); }
  catch (e) { toast(e.message, 'bad'); }
}

// ------------------------------------------------------------------ rendering
function md(s) {
  let h = esc(s);
  h = h.replace(/```([\s\S]*?)```/g, (_, c) => `<pre class="mono">${c}</pre>`);
  h = h.replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>');
  h = h.replace(/(^|[\s(])@(\d{1,3})\b/g, (m, pre, n) => {
    const im = A.images['@' + n];
    return `${pre}<span class="hchip" data-h="@${n}">${im ? `<img src="${im.url}">` : ''}@${n}</span>`;
  });
  return h.split(/\n{2,}/).map((p) => {
    if (/^\s*[-*•] /m.test(p)) return '<ul>' + p.split('\n').map((l) => `<li>${l.replace(/^\s*[-*•] /, '')}</li>`).join('') + '</ul>';
    return `<p>${p.replace(/\n/g, '<br>')}</p>`;
  }).join('');
}
function splitNext(text) {
  const m = (text || '').match(/\n?\s*NEXT:\s*(.+)\s*$/i);
  if (!m) return [text, []];
  return [text.slice(0, m.index).trim(), m[1].split('|').map((x) => x.trim().replace(/^["']|["']$/g, '')).filter(Boolean).slice(0, 4)];
}
function box() { return $('#agentMsgs'); }
function add(el) {
  const b = box();
  if (A.thinking && A.thinking.parentNode === b) b.insertBefore(el, A.thinking); else b.appendChild(el);
  b.scrollTop = 1e9; return el;
}
function node(cls, html) { const el = document.createElement('div'); el.className = cls; el.innerHTML = html; return el; }
function registerImage(i) {
  if (i.handle) A.images[i.handle] = { url: i.url, id: i.id || i.key, handle: i.handle, prompt: i.prompt || i.label || '' };
}
function imgCard(i) {
  registerImage(i);
  return `<div class="rcard" data-h="${esc(i.handle || '')}" data-id="${esc(i.id || '')}" data-url="${esc(i.url)}">
    <img src="${i.url}" loading="lazy" title="${esc(i.prompt || '')}">
    ${i.handle ? `<span class="hbadge">${esc(i.handle)}</span>` : ''}${i.has_alpha ? '<span class="abadge">alpha</span>' : ''}
    <div class="rops">
      <button data-a="vary" title="Make 2 variations">${ICON('layers')}Vary</button>
      <button data-a="edit" title="Edit with an instruction">${ICON('pencil')}Edit</button>
      <button data-a="cutout" title="Cut out the subject">${ICON('scissors')}</button>
      <button data-a="attach" title="Attach to next message">${ICON('clip')}</button>
      <button data-a="studio" title="Add to the studio references">${ICON('arrow')}</button>
      <button data-a="dl" title="Download">${ICON('download')}</button>
    </div></div>`;
}

function renderEmpty() {
  box().innerHTML = `<div class="agent-empty">
    <h3>Ask for an image or an edit</h3>
    <p>I can generate, edit with up to 10 images, cut out subjects, write text into images, check results and build animations. Attach photos with the clip button, drop them here or paste them.</p>
    <div class="starter-grid">${STARTERS.map((s, i) => `<button data-i="${i}"><b>${esc(s.t)}</b><span>${esc(s.p)}</span>${s.att ? '<em>needs a photo</em>' : ''}</button>`).join('')}</div>
  </div>`;
}

function setThinking(on, label = 'Thinking…') {
  if (on) {
    if (!A.thinking) A.thinking = node('thinking', '');
    A.thinking.innerHTML = `<span class="dots"><i></i><i></i><i></i></span> ${esc(label)}`;
    if (A.thinking.parentNode !== box()) box().appendChild(A.thinking);
    box().scrollTop = 1e9;
  } else if (A.thinking) { A.thinking.remove(); }
}

function handleEvent(ev, live) {
  const t = ev.type;
  if (t === 'session') { A.session = ev.session_id; try { localStorage.setItem(LS_KEY, A.session); } catch { /* ignore */ } }
  else if (t === 'user') {
    $('.agent-empty', box())?.remove();
    (ev.images || []).forEach(registerImage);
    add(node('msg user', `${ev.images?.length ? `<div class="u-imgs">${ev.images.map((i) => `<span class="u-img"><img src="${i.url}"><b>${esc(i.handle)}</b></span>`).join('')}</div>` : ''}${esc(ev.content || '')}`));
    if (live) setThinking(true);
  } else if (t === 'thinking') { if (live && !A.live) setThinking(true); }
  else if (t === 'delta') {
    if (!A.live) { A.live = add(node('msg assistant streaming', '')); A.liveText = ''; setThinking(false); }
    A.liveText += ev.content;
    A.live.textContent = splitNext(A.liveText)[0].replace(/\n?\s*NEXT:.*$/is, '');
    box().scrollTop = 1e9;
  } else if (t === 'assistant') {
    const [body, next] = splitNext(ev.content);
    const el = A.live || add(node('msg assistant', ''));
    el.classList.remove('streaming');
    el.innerHTML = md(body);
    if (next.length) el.insertAdjacentHTML('beforeend', `<div class="next">${next.map((n) => `<button>${esc(n)}</button>`).join('')}</div>`);
    if (!body && !next.length) el.remove();
    A.live = null;
  } else if (t === 'tool_call') {
    A.live = null;
    const quiet = !GEN_TOOLS[ev.name];
    const label = GEN_TOOLS[ev.name] || ev.name.replace(/_/g, ' ');
    const brief = briefArgs(ev.name, ev.arguments);
    const card = node(`tcard${quiet ? ' quiet' : ''}`, `
      <div class="tc-h"><span class="tc-ic">${live ? '<span class="spin"></span>' : ICON('check')}</span><b>${esc(label)}</b><span class="tc-b">${brief}</span><span class="tc-t"></span></div>
      ${quiet ? '' : '<div class="tc-prog hidden"><div class="tc-bar"><i></i></div><span class="tc-st"></span></div><div class="tc-prev hidden"><img></div>'}
      <div class="tc-body"></div>
      <details class="tc-raw"><summary>details</summary><pre>${esc(JSON.stringify(ev.arguments, null, 2))}</pre></details>`);
    A.cards[ev.id] = card; add(card);
    if (live) setThinking(true, quiet ? 'Working…' : (ev.name === 'look_at_image' ? 'Looking at the images…' : 'Running on the GPU…'));
  } else if (t === 'jobs') {
    const card = A.cards[ev.tool_id]; if (!card) return;
    card.dataset.jobs = ev.jobs.join(',');
    ev.jobs.forEach((j) => (A.jobCard[j] = card));
    const p = $('.tc-prog', card);
    if (p) { p.classList.remove('hidden'); $('.tc-st', card).textContent = `${ev.jobs.length} image${ev.jobs.length > 1 ? 's' : ''} · ~${Math.round(ev.eta * ev.jobs.length)}s`; }
  } else if (t === 'tool_result') {
    const card = A.cards[ev.id]; if (!card) return;
    card.classList.add(ev.ok ? 'ok' : 'fail');
    $('.tc-ic', card).innerHTML = ICON(ev.ok ? 'check' : 'x');
    $('.tc-t', card).textContent = ev.seconds ? `${ev.seconds}s` : '';
    $('.tc-prog', card)?.classList.add('hidden');
    $('.tc-prev', card)?.classList.add('hidden');
    const r = ev.result || {};
    const body = $('.tc-body', card);
    const imgs = [...(r.images || []), ...((r.items || []).slice(0, 8))];
    if (r.url && r.filename) imgs.push({ ...r, handle: '' });
    if (imgs.length) { body.innerHTML = `<div class="rgrid n${Math.min(imgs.length, 4)}">${imgs.map(imgCard).join('')}</div>`; card.classList.remove('quiet'); }
    if (r.answer) body.insertAdjacentHTML('beforeend', `<div class="tc-answer">${md(r.answer)}</div>`);
    if (!ev.ok || (r.errors && r.errors.length)) body.insertAdjacentHTML('beforeend', `<div class="tc-err">${esc(r.error || r.errors.join('; '))}</div>`);
    $('.tc-raw pre', card).textContent += '\n→ ' + JSON.stringify(r, null, 2).slice(0, 4000);
    if (imgs.length && live) Q.loadGallery(true);
    if (live) setThinking(true);
  } else if (t === 'error') { A.live = null; add(node('msg error', esc(ev.message))); if (/key/i.test(ev.message)) checkKey(); }
  else if (t === 'stopped') { A.live = null; add(node('note', 'Stopped.')); }
  else if (t === 'done') { setThinking(false); A.live = null; }
}
function briefArgs(name, a) {
  if (!a) return '';
  const imgs = (a.images || (a.image ? [a.image] : [])).map((x) => `<span class="mini">${esc(x)}</span>`).join(' ');
  const txt = a.prompt || a.question || a.text || a.subject || a.task_id || a.query || '';
  const extra = [a.count > 1 ? `×${a.count}` : '', a.transparent ? 'RGBA' : '', a.megapixels >= 3 ? '2K' : '', a.quality || ''].filter(Boolean).join(' · ');
  return `${imgs} ${esc(String(txt).slice(0, 90))}${String(txt).length > 90 ? '…' : ''}${extra ? ` <span class="mini">${esc(extra)}</span>` : ''}`;
}

// live job progress from the studio websocket
document.addEventListener('qs:progress', (e) => {
  const card = A.jobCard[e.detail.id]; if (!card) return;
  const p = e.detail.p;
  const bar = $('.tc-bar i', card); if (bar) bar.style.width = `${p.pct}%`;
  const jobs = (card.dataset.jobs || '').split(',');
  const k = jobs.indexOf(e.detail.id);
  const st = $('.tc-st', card); if (st) st.textContent = `${jobs.length > 1 ? `image ${k + 1}/${jobs.length} · ` : ''}${p.status}`;
});
document.addEventListener('qs:preview', (e) => {
  const card = A.jobCard[e.detail.id]; if (!card) return;
  const pv = $('.tc-prev', card); if (!pv) return;
  pv.classList.remove('hidden'); $('img', pv).src = e.detail.data;
});

// ------------------------------------------------------------------ send / stop
async function send(textOverride) {
  if (A.busy) return stop();
  const text = (textOverride ?? $('#agentInput').value).trim();
  if (!text && !A.attachments.length) return $('#agentInput').focus();
  if (!checkKey()) { toast('Add your Lutheos API key first', 'bad'); return Q.openSettings(); }
  const atts = A.attachments.map((a) => a.key);
  if (textOverride === undefined) $('#agentInput').value = '';
  A.attachments = []; renderAttach(); hideMention();
  setBusy(true);
  try {
    const resp = await fetch('/api/agent/chat', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: A.session, message: text || 'Here are some images.', ui_state: Q.uiState(), attachments: atts }),
    });
    if (!resp.ok) { let d = ''; try { d = (await resp.json()).detail; } catch { /* */ } throw new Error(d || `${resp.status} ${resp.statusText}`); }
    const reader = resp.body.getReader(); const dec = new TextDecoder(); let buf = '';
    for (;;) {
      const { value, done } = await reader.read(); if (done) break;
      buf += dec.decode(value, { stream: true });
      let k;
      while ((k = buf.indexOf('\n\n')) >= 0) {
        const chunk = buf.slice(0, k); buf = buf.slice(k + 2);
        const line = chunk.split('\n').find((l) => l.startsWith('data: ')); if (!line) continue;
        try { handleEvent(JSON.parse(line.slice(6)), true); } catch (err) { console.error(err); }
      }
    }
  } catch (e) { add(node('msg error', esc('Agent: ' + e.message))); }
  finally { setThinking(false); setBusy(false); }
}
async function stop() {
  if (!A.session) return;
  setThinking(true, 'Stopping…');
  try { await api('/api/agent/stop', { json: { session_id: A.session } }); } catch (e) { toast(e.message, 'bad'); }
}
function setBusy(b) {
  A.busy = b;
  const s = $('#agentSend'); s.innerHTML = b ? `${ICON('stop')}Stop` : 'Send'; s.classList.toggle('stop', b);
}

// ------------------------------------------------------------------ sessions
async function loadSession(id) {
  try {
    const d = await api(`/api/agent/sessions/${id}`);
    A.session = d.id; A.images = {}; A.cards = {}; A.jobCard = {}; A.live = null;
    try { localStorage.setItem(LS_KEY, d.id); } catch { /* ignore */ }
    box().innerHTML = '';
    d.images.forEach((i) => registerImage({ ...i, id: i.key }));
    d.transcript.forEach((ev) => handleEvent(ev, false));
    $('#agentTitle').textContent = d.title || 'Agent';
    if (d.busy) add(node('note', 'The agent is still working on this chat — results will appear in the gallery.'));
    if (!d.transcript.length) renderEmpty();
    box().scrollTop = 1e9;
  } catch { newChat(); }
}
function newChat() {
  A.session = null; A.images = {}; A.cards = {}; A.jobCard = {}; A.live = null;
  try { localStorage.removeItem(LS_KEY); } catch { /* ignore */ }
  $('#agentTitle').textContent = 'Agent';
  renderEmpty();
}
async function showHistory() {
  const h = $('#agentHistory');
  if (!h.classList.contains('hidden')) return h.classList.add('hidden');
  try {
    const list = await api('/api/agent/sessions');
    h.innerHTML = list.length ? list.map((s) => `<div class="hrow${s.id === A.session ? ' cur' : ''}" data-id="${s.id}">
      <span class="ht">${esc(s.title)}</span><span class="muted small">${s.images} img · ${new Date(s.updated * 1000).toLocaleDateString()}</span>
      <button data-del="${s.id}" title="Delete chat">${ICON('x')}</button></div>`).join('') : '<div class="muted small" style="padding:10px">No past chats.</div>';
    h.classList.remove('hidden');
  } catch (e) { toast(e.message, 'bad'); }
}

// ------------------------------------------------------------------ @ mentions
function mentionQuery() {
  const ta = $('#agentInput'); const pos = ta.selectionStart;
  const m = ta.value.slice(0, pos).match(/@(\d*)$/);
  return m ? { q: m[1], start: pos - m[0].length, end: pos } : null;
}
function showMention() {
  const mq = mentionQuery(); const pop = $('#mentionPop');
  const list = Object.values(A.images).filter((i) => !mq?.q || i.handle.slice(1).startsWith(mq.q)).slice(-12).reverse();
  if (!mq || !list.length) return hideMention();
  pop.innerHTML = list.map((i, k) => `<button data-h="${i.handle}" class="${k === 0 ? 'sel' : ''}"><img src="${i.url}"><b>${i.handle}</b><span>${esc((i.prompt || '').slice(0, 50))}</span></button>`).join('');
  pop.classList.remove('hidden');
}
function hideMention() { $('#mentionPop').classList.add('hidden'); }
function insertMention(h) {
  const mq = mentionQuery(); const ta = $('#agentInput');
  if (!mq) { ta.value += h + ' '; } else { ta.value = ta.value.slice(0, mq.start) + h + ' ' + ta.value.slice(mq.end); ta.selectionStart = ta.selectionEnd = mq.start + h.length + 1; }
  hideMention(); ta.focus();
}

// ------------------------------------------------------------------ bindings
function bind() {
  $('#agentToggle').onclick = () => toggle();
  $('#agentClose').onclick = () => toggle(false);
  $('#agentNew').onclick = newChat;
  $('#agentHistoryBtn').onclick = showHistory;
  $('#agentHistory').addEventListener('click', async (e) => {
    const del = e.target.closest('[data-del]');
    if (del) {
      e.stopPropagation();
      if (!confirm('Delete this chat? (Images stay in the gallery.)')) return;
      await api(`/api/agent/sessions/${del.dataset.del}`, { method: 'DELETE' });
      if (del.dataset.del === A.session) newChat();
      $('#agentHistory').classList.add('hidden'); showHistory(); return;
    }
    const row = e.target.closest('.hrow'); if (row) { $('#agentHistory').classList.add('hidden'); loadSession(row.dataset.id); }
  });
  $('#openSettingsLink').onclick = (e) => { e.preventDefault(); Q.openSettings(); };
  $('#agentSend').onclick = () => send();
  $('#agentUpload').onclick = () => $('#agentFile').click();
  $('#agentFile').addEventListener('change', (e) => { uploadFiles([...e.target.files]); e.target.value = ''; });
  $('#agentAddCurrent').onclick = () => {
    const c = Q.S.current; if (!c) return toast('No image in the viewport');
    attach({ key: c.id || c.filename, url: c.url, name: c.prompt });
  };
  $('#agentAddRefs').onclick = () => {
    const refs = Q.refs(); if (!refs.length) return toast('The studio reference tray is empty');
    refs.forEach((r) => attach({ key: r.filename, url: r.url, name: r.original_name }));
  };
  $('#attachRow').addEventListener('click', (e) => { const b = e.target.closest('button'); if (b) { A.attachments.splice(+b.dataset.i, 1); renderAttach(); } });
  $('#attachRow').addEventListener('dblclick', (e) => { const im = e.target.closest('img'); if (im) Q.openLightbox(im.src); });

  const ta = $('#agentInput');
  ta.addEventListener('keydown', (e) => {
    const pop = $('#mentionPop');
    if (!pop.classList.contains('hidden')) {
      const items = $$('button', pop); const i = items.findIndex((b) => b.classList.contains('sel'));
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); const n = (i + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length; items.forEach((b, k) => b.classList.toggle('sel', k === n)); return; }
      if (e.key === 'Enter' || e.key === 'Tab') { e.preventDefault(); insertMention(items[Math.max(0, i)].dataset.h); return; }
      if (e.key === 'Escape') { hideMention(); return; }
    }
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
  });
  ta.addEventListener('input', () => { showMention(); ta.style.height = 'auto'; ta.style.height = Math.min(180, ta.scrollHeight) + 'px'; });
  ta.addEventListener('blur', () => setTimeout(hideMention, 150));
  $('#mentionPop').addEventListener('mousedown', (e) => { const b = e.target.closest('button'); if (b) { e.preventDefault(); insertMention(b.dataset.h); } });

  // paste images into the chat
  $('#agentPanel').addEventListener('paste', (e) => {
    const files = [...(e.clipboardData?.items || [])].filter((i) => i.kind === 'file' && i.type.startsWith('image/')).map((i) => i.getAsFile());
    if (files.length) { e.preventDefault(); uploadFiles(files); }
  });
  // drag & drop: files, gallery thumbnails, studio references
  const panel = $('#agentPanel'); let depth = 0;
  panel.addEventListener('dragenter', (e) => { e.preventDefault(); depth++; $('#agentDropHint').classList.remove('hidden'); panel.classList.add('dropping'); });
  panel.addEventListener('dragleave', () => { if (--depth <= 0) { depth = 0; $('#agentDropHint').classList.add('hidden'); panel.classList.remove('dropping'); } });
  panel.addEventListener('dragover', (e) => e.preventDefault());
  panel.addEventListener('drop', (e) => {
    e.preventDefault(); e.stopPropagation(); depth = 0; $('#agentDropHint').classList.add('hidden'); panel.classList.remove('dropping');
    const gid = e.dataTransfer.getData('text/x-gallery');
    const ref = e.dataTransfer.getData('text/x-ref');
    const rc = e.dataTransfer.getData('text/x-handle');
    if (gid) attachGallery(gid);
    else if (ref) attach({ key: ref, url: `/api/image/${ref}?type=input`, name: ref });
    else if (rc) { const im = A.images[rc]; if (im) attach({ key: im.id, url: im.url, name: rc }); }
    else uploadFiles([...e.dataTransfer.files]);
    $('#agentInput').focus();
  });

  // message area interactions
  box().addEventListener('click', async (e) => {
    const st = e.target.closest('.starter-grid button');
    if (st) { const s = STARTERS[+st.dataset.i]; $('#agentInput').value = s.p; $('#agentInput').focus(); if (s.att && !A.attachments.length) toast('Attach a photo first: clip button, drop it here or Ctrl+V'); return; }
    const nx = e.target.closest('.next button'); if (nx) return send(nx.textContent);
    const chip = e.target.closest('.hchip'); if (chip) { const im = A.images[chip.dataset.h]; if (im) showImg(im); return; }
    const card = e.target.closest('.rcard'); if (!card) return;
    const h = card.dataset.h; const id = card.dataset.id; const url = card.dataset.url;
    const act = e.target.closest('button')?.dataset.a;
    if (!act) return showImg({ id, url });
    if (act === 'vary') send(`Make 2 variations of ${h}`);
    else if (act === 'cutout') send(`Remove the background of ${h}`);
    else if (act === 'edit') { const ta2 = $('#agentInput'); ta2.value = `Edit ${h}: `; ta2.focus(); ta2.selectionStart = ta2.selectionEnd = ta2.value.length; }
    else if (act === 'attach') attach({ key: id, url, name: h });
    else if (act === 'studio') { Q.setMode('edit'); await Q.addFromGallery(id); toast(`${h} added to the studio references`, 'ok'); }
    else if (act === 'dl') { const a = document.createElement('a'); a.href = url; a.download = ''; a.click(); }
  });
  box().addEventListener('dragstart', (e) => {
    const card = e.target.closest('.rcard'); if (!card) return;
    e.dataTransfer.setData('text/x-gallery', card.dataset.id); e.dataTransfer.setData('text/x-handle', card.dataset.h);
  });
  document.addEventListener('click', (e) => { if (!e.target.closest('#agentHistory, #agentHistoryBtn')) $('#agentHistory').classList.add('hidden'); });
}
async function showImg(im) {
  if (!im.id) return Q.openLightbox(im.url);
  try { Q.showItem(await api(`/api/gallery/${encodeURIComponent(im.id)}`)); }
  catch { Q.showItem({ url: im.url, filename: im.id }); }
}

function init() {
  bind();
  let sid = null;
  try { sid = localStorage.getItem(LS_KEY); } catch { /* ignore */ }
  if (sid) loadSession(sid); else renderEmpty();
  setTimeout(checkKey, 800);
}

window.QSAgent = { attach, open: () => toggle(true), toggle, send };
document.addEventListener('DOMContentLoaded', init);
})();
