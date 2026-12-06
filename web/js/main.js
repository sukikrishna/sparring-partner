// Entry point: picks the case, role and mode, loads data, wires the columns.

import {
  demoScripts, detectBackend, hasBackend, hasModel, listCases, loadCase, loadDemoScript, modelName, signInRequired, signOut,
} from './api.js?v=0.5.0';
import { initEditor, loadNotes, readNotes, refreshPlaceholder, setStatus, syncMarks } from './editor.js?v=0.5.0';
import { initSources, openInLibrary, renderSources } from './sources.js?v=0.5.0';
import {
  changed, exportSession, log, registerRenderer, resetSession, restore, save, state,
} from './store.js?v=0.5.0';
import { initSynthesis, renderSynthesis } from './synthesis.js?v=0.5.0';
import { $, $$, download, el } from './util.js?v=0.5.0';

function selectGap(id) {
  const gap = state.gaps.find((g) => g.id === id);
  if (!gap) return;
  state.selectedGapId = id;
  state.selectedSupportId = null;
  state.rightTab = 'gaps';
  syncMarks();
  log('gap_selected', { gapId: id, n: gap.n, verdict: gap.verdict });
  setBriefOpen(false); // the role brief has done its job once work starts
  changed('right');
  reveal('src');
}

/** A green passage: show where the documents support it. */
function selectSupport(id) {
  if (!state.supported.some((s) => s.id === id)) return;
  state.selectedSupportId = id;
  state.selectedGapId = null;
  state.rightTab = 'gaps';
  syncMarks();
  log('support_selected', { supportId: id });
  setBriefOpen(false);
  changed('right');
  reveal('src');
}

registerRenderer('left', renderSynthesis);
registerRenderer('right', renderSources);

// ------------------------------------------------------- collapsible panels

const LAYOUT_KEY = 'sparring-partner:layout';

const STACKED = window.matchMedia('(max-width: 1180px)');

function applyLayout(layout) {
  for (const side of ['ai', 'src']) {
    const collapsed = Boolean(layout[side]);
    $('#app').classList.toggle(`${side}-collapsed`, collapsed);
    $(`#col-${side}`).classList.toggle('collapsed', collapsed);
    $(`#resize-${side}`).classList.toggle('inactive', collapsed); // nothing to resize beside a collapsed panel
    for (const btn of $$(`[data-collapse="${side}"]`)) btn.setAttribute('aria-expanded', String(!collapsed));
  }
  applyWidths();
}

function readLayout() {
  try { return JSON.parse(localStorage.getItem(LAYOUT_KEY)) || {}; } catch { return {}; }
}

function saveLayout() {
  try { localStorage.setItem(LAYOUT_KEY, JSON.stringify(layout)); } catch { /* ignore */ }
}

let layout = {};

function setCollapsed(side, collapsed, { focus = false } = {}) {
  if (Boolean(layout[side]) === collapsed) return;
  layout = { ...layout, [side]: collapsed };
  applyLayout(layout);
  log('layout', { panel: side, collapsed });
  saveLayout();
  // Keep keyboard focus on the visible counterpart of the control that was used.
  if (focus) $(collapsed ? `#col-${side} .rail` : `#col-${side} .collapse-btn`)?.focus();
}

// ------------------------------------------------------- resizable columns
//
// The two drag handles sit between the columns. Dragging one moves the border between its two
// neighbours; the third column keeps its width. Widths are kept as proportions (fr units), so the
// layout still scales with the window, and are remembered in the browser.

const MIN_WIDTH = { ai: 220, mid: 320, src: 240 };
const FALLBACK_WIDTH = { ai: 300, mid: 520, src: 420 }; // stand-ins for a collapsed panel's width
const HANDLE_PX = 8;
const COLS = { ai: '#col-ai', mid: '.col-human', src: '#col-src' };

/** Put the saved widths into the grid. Without saved widths the stylesheet's defaults apply. */
function applyWidths() {
  const app = $('#app');
  const w = layout.widths;
  if (STACKED.matches || !w) { app.style.gridTemplateColumns = ''; return; }
  const side = (k) => (layout[k] ? '44px' : `minmax(${MIN_WIDTH[k]}px, ${w[k]}fr)`);
  app.style.gridTemplateColumns = `${side('ai')} ${HANDLE_PX}px minmax(${MIN_WIDTH.mid}px, ${w.mid}fr) ${HANDLE_PX}px ${side('src')}`;
}

/** Current pixel widths of the three columns (a collapsed panel keeps its remembered width). */
function measureColumns() {
  const out = {};
  for (const [k, sel] of Object.entries(COLS)) {
    out[k] = (k !== 'mid' && layout[k]) ? (layout.widths?.[k] ?? FALLBACK_WIDTH[k]) : $(sel).getBoundingClientRect().width;
  }
  return out;
}

/** Widths after moving the border of `handle` by `dx` pixels, from the widths at the start. */
function dragged(handle, dx, base) {
  const [grow, shrink] = handle === 'ai' ? ['ai', 'mid'] : ['mid', 'src'];
  const total = base[grow] + base[shrink];
  const next = Math.max(MIN_WIDTH[grow], Math.min(total - MIN_WIDTH[shrink], base[grow] + dx));
  return { ...base, [grow]: next, [shrink]: total - next };
}

function setWidths(widths) {
  layout = { ...layout, widths: Object.fromEntries(Object.entries(widths).map(([k, v]) => [k, Math.round(v * 10) / 10])) };
  applyWidths();
}

function wireResizers() {
  for (const handle of ['ai', 'src']) {
    const bar = $(`#resize-${handle}`);
    let start = null;
    bar.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 || STACKED.matches) return;
      e.preventDefault();
      try { bar.setPointerCapture(e.pointerId); } catch { /* no active pointer (synthetic event) */ }
      start = { x: e.clientX, base: measureColumns() };
      bar.classList.add('dragging');
      $('#app').classList.add('resizing');
      document.body.classList.add('resizing-cols');
    });
    bar.addEventListener('pointermove', (e) => {
      if (start) setWidths(dragged(handle, e.clientX - start.x, start.base));
    });
    const finish = () => {
      if (!start) return;
      start = null;
      bar.classList.remove('dragging');
      $('#app').classList.remove('resizing');
      document.body.classList.remove('resizing-cols');
      log('layout', { resized: handle, widths: layout.widths });
      saveLayout();
    };
    bar.addEventListener('pointerup', finish);
    bar.addEventListener('pointercancel', finish);
    // Keyboard: arrows move the border (Shift for bigger steps).
    bar.addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      e.preventDefault();
      const step = (e.shiftKey ? 96 : 24) * (e.key === 'ArrowLeft' ? -1 : 1);
      setWidths(dragged(handle, step, measureColumns()));
      saveLayout();
    });
    // Double-click: back to the default proportions.
    bar.addEventListener('dblclick', () => {
      const { widths, ...rest } = layout;
      layout = rest;
      applyWidths();
      log('layout', { resized: handle, reset: true });
      saveLayout();
    });
  }
  STACKED.addEventListener('change', applyWidths);
}

/** Make sure a side panel is visible (expanded, and on screen when panels are stacked). */
function reveal(side) {
  setCollapsed(side, false);
  if (STACKED.matches) $(`#col-${side}`).scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function wireLayout() {
  layout = readLayout();
  // Saved widths are applied without the grid's transition, so the page does not animate into place on load.
  const app = $('#app');
  app.classList.add('resizing');
  applyLayout(layout);
  wireResizers();
  requestAnimationFrame(() => requestAnimationFrame(() => app.classList.remove('resizing')));
  for (const btn of $$('[data-collapse]')) {
    btn.addEventListener('click', () => setCollapsed(btn.dataset.collapse, !layout[btn.dataset.collapse], { focus: true }));
  }
}

// ------------------------------------------------------------------ routing

/**
 * For now the app opens straight into one negotiation, with no start screen, no case menu and no
 * Live/Demo toggle. Set this to null to bring the case picker back (everything it needs is still here).
 */
const FIXED_START = { caseId: 'alpha-camp', roleId: 'fwb' };

function readHash() {
  const p = new URLSearchParams(location.hash.slice(1));
  return { caseId: p.get('case'), roleId: p.get('role'), mode: p.get('mode') };
}

function writeHash() {
  if (FIXED_START) return; // one fixed case: nothing to put in the address
  const p = new URLSearchParams({ case: state.caseId, role: state.roleId, mode: state.mode });
  history.replaceState(null, '', `#${p}`);
}

// ------------------------------------------------------------------ topbar

let cases = [];

function renderTopbar() {
  const select = $('#case-select');
  select.textContent = '';
  for (const c of cases) {
    const group = el('optgroup', { label: c.title });
    for (const r of c.roles) {
      group.append(el('option', {
        value: `${c.id}/${r.id}`,
        text: `${c.title} — ${r.name}`,
        selected: c.id === state.caseId && r.id === state.roleId,
      }));
    }
    select.append(group);
  }

  const demoBtn = $('#mode-demo'), liveBtn = $('#mode-live');
  demoBtn.setAttribute('aria-pressed', String(state.mode === 'demo'));
  liveBtn.setAttribute('aria-pressed', String(state.mode === 'live'));
  liveBtn.disabled = !hasModel();
  liveBtn.title = hasModel()
    ? `Answers generated by ${modelName()} from your case documents`
    : hasBackend()
      ? 'No model configured on the server (set ANTHROPIC_API_KEY and restart)'
      : 'Live mode needs the Python server (see README)';
  demoBtn.title = state.demo
    ? 'Prepared gaps and answers for this scenario, plus passage search'
    : 'Passage search only';
  $('#mode-note').textContent = state.mode === 'live' ? modelName() : state.demo ? '' : 'Passage search only';
}

// ------------------------------------------------------------------ loading

// Each load gets a number; a load that finishes after a newer one started (or
// after the user went back to the start screen) is dropped.
let loadSeq = 0;
const cancelLoads = () => { loadSeq++; document.body.classList.remove('loading'); };

async function loadSession({ caseId, roleId, mode }, { saveCurrent = true } = {}) {
  const seq = ++loadSeq;
  document.body.classList.add('loading');
  // The current session stays intact (and is what gets saved) until the new
  // case has fully loaded, so leaving mid-load can never overwrite saved work.
  if (saveCurrent) save();

  let data, demo;
  try {
    data = await loadCase(caseId, roleId);
    demo = await loadDemoScript(caseId, data.role.id);
  } catch (err) {
    if (seq === loadSeq) showFatal(`Could not load case “${caseId}”: ${err.message}`);
    return;
  }
  if (seq !== loadSeq) return;

  state.caseId = caseId;
  state.roleId = data.role.id;
  state.mode = mode === 'live' && hasModel() ? 'live' : 'demo';
  resetSession();
  state.caseData = data;
  state.docsById = Object.fromEntries(data.documents.map((d) => [d.id, d]));
  state.demo = demo;

  const restored = restore();
  if (!restored) log('session_started', { caseId, roleId: data.role.id, mode: state.mode });

  $('#role-brief-title').textContent = `${data.role.name}`;
  $('#role-brief-partner').textContent = data.role.counterpart || '';
  $('#role-brief-partner-row').hidden = !data.role.counterpart;
  $('#role-brief-text').textContent = data.role.brief;
  renderStartHere(data);
  // Newcomers see the brief and the reading list; once gaps are found it makes room for the notes.
  setBriefOpen(!state.gapsChecked);

  loadNotes();
  writeHash();
  renderTopbar();
  renderSynthesis();
  renderSources();
  if (restored && (state.gapsChecked || state.worksheet.length)) setStatus('Session restored', 'ok');
  document.body.classList.remove('loading');
}

function renderStartHere(data) {
  const docs = (data.role.start_here || []).map((id) => state.docsById[id]).filter(Boolean);
  $('#start-here').hidden = !docs.length;
  $('#start-here-label').textContent = docs.length === 1 ? 'Start with this document' : 'Start with these documents';
  $('#start-here-list').replaceChildren(...docs.map((d) => el('li', {}, el('span', {},
    el('button', {
      type: 'button',
      className: 'link-btn',
      text: d.title,
      title: `Open “${d.title}” in Source Documents`,
      onClick: () => { openInLibrary(d.id); reveal('src'); },
    }),
    el('span', { className: 'doc-type', text: d.kind })))));
}

function setBriefOpen(open) {
  $('#role-brief').toggleAttribute('open', open);
  $('#brief-toggle').setAttribute('aria-expanded', String(open));
}

// ------------------------------------------------------------------ start screen

async function renderHome() {
  const scripted = new Set(await demoScripts());
  const ordered = [...cases].sort((a, b) => Number(b.roles.some((r) => scripted.has(`${b.id}-${r.id}`))) - Number(a.roles.some((r) => scripted.has(`${a.id}-${r.id}`))));
  $('#home-cases').replaceChildren(...ordered.map((c) => el('article', { className: 'case-card' },
    el('h2', { text: c.title }),
    el('p', { text: c.summary }),
    el('div', { className: 'role-row' },
      el('span', { className: 'role-label', text: 'Play as' }),
      ...c.roles.map((r) => el('button', {
        type: 'button',
        className: 'role-btn',
        onClick: () => openCase(c.id, r.id),
      }, r.name, scripted.has(`${c.id}-${r.id}`) ? el('span', { className: 'demo-tag', text: 'scripted demo' }) : null))),
  )));
}

function showHome({ push = true } = {}) {
  cancelLoads();
  if (state.caseData) save();
  document.body.classList.add('at-home');
  $('#home').hidden = false;
  if (location.hash) {
    const url = location.pathname + location.search;
    if (push) history.pushState(null, '', url); else history.replaceState(null, '', url);
  }
  window.scrollTo(0, 0);
}

async function openCase(caseId, roleId, { push = true, mode = state.mode || 'demo' } = {}) {
  const first = !state.caseData;
  if (push) history.pushState(null, '', `#${new URLSearchParams({ case: caseId, role: roleId, mode })}`);
  document.body.classList.remove('at-home');
  $('#home').hidden = true;
  await loadSession({ caseId, roleId, mode }, { saveCurrent: !first });
  if (first) refreshPlaceholder();
  window.scrollTo(0, 0); // on phones the start screen may have been scrolled down
}

/** Back/forward and edited links: show whatever the address now says. */
function followAddress() {
  if (FIXED_START) return; // the address carries nothing to follow
  const wanted = readHash();
  const c = cases.find((x) => x.id === wanted.caseId);
  if (!c) { if (!document.body.classList.contains('at-home')) showHome({ push: false }); return; }
  const r = c.roles.find((x) => x.id === wanted.roleId) || c.roles[0];
  const mode = wanted.mode === 'live' && hasModel() ? 'live' : 'demo';
  // While another case is still loading, the screen is about to change: always follow the address.
  const onScreen = !document.body.classList.contains('at-home') && !document.body.classList.contains('loading')
    && state.caseId === c.id && state.roleId === r.id && state.mode === mode;
  if (!onScreen) openCase(c.id, r.id, { push: false, mode });
}

function showFatal(message) {
  document.body.classList.remove('loading');
  $('#app').replaceChildren(el('div', { className: 'fatal' },
    el('h2', { text: 'Something went wrong' }),
    el('p', { text: message }),
    el('p', { text: 'If you are running from a clone, build the corpus with `sparring-partner ingest` and serve the app with `sparring-partner serve`.' })));
}

// ------------------------------------------------------------------ actions

function wireTopbar() {
  $('#case-select').addEventListener('change', (e) => {
    const [caseId, roleId] = e.target.value.split('/');
    openCase(caseId, roleId); // a history entry, like opening it from the start screen
  });
  $('#mode-demo').addEventListener('click', () => {
    if (state.mode !== 'demo') loadSession({ caseId: state.caseId, roleId: state.roleId, mode: 'demo' });
  });
  $('#mode-live').addEventListener('click', () => {
    if (state.mode !== 'live' && hasModel()) loadSession({ caseId: state.caseId, roleId: state.roleId, mode: 'live' });
  });
  $('#reset').addEventListener('click', () => {
    if (!confirm('Start over? This clears your notes and chats for this case and role.')) return;
    log('session_reset');
    resetSession({ clearStorage: true });
    loadSession({ caseId: state.caseId, roleId: state.roleId, mode: state.mode }, { saveCurrent: false });
  });
  $('#export').addEventListener('click', () => {
    log('session_exported');
    const data = exportSession(readNotes());
    const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
    download(`sparring-partner-${state.caseId}-${state.roleId}-${stamp}.json`, JSON.stringify(data, null, 2));
  });
  $('#help').addEventListener('click', () => $('#help-dialog').showModal());
  $('#sign-out').addEventListener('click', () => { log('signed_out'); save(); signOut(); });
  $('#home-link').addEventListener('click', () => { if (!FIXED_START) showHome(); });
  window.addEventListener('popstate', followAddress);
  $('#brief-toggle').addEventListener('click', () => setBriefOpen(!$('#role-brief').hasAttribute('open')));
  window.addEventListener('beforeunload', save);
}

// ------------------------------------------------------------------ boot

async function boot() {
  window.__spBooted = true;
  initEditor({ selectGap, selectSupport, firstGaps: () => setBriefOpen(false) });
  initSources({ selectGap, selectSupport });
  initSynthesis({ openDoc: (docId, paragraph) => { openInLibrary(docId, paragraph); reveal('src'); } });
  wireTopbar();
  wireLayout();

  await detectBackend();
  $('#sign-out').hidden = !signInRequired();
  try {
    cases = await listCases();
  } catch (err) {
    showFatal(`No case index found (${err.message}).`);
    return;
  }
  if (!cases.length) { showFatal('No cases have been built yet.'); return; }

  // One fixed negotiation: straight in, no start screen. Live whenever a model is configured; without
  // one the app still works as passage search over the documents.
  const fixed = FIXED_START && cases.find((c) => c.id === FIXED_START.caseId);
  if (fixed) {
    document.body.classList.add('fixed-start');
    if (location.hash) history.replaceState(null, '', location.pathname + location.search); // an old link to another case means nothing now
    const role = fixed.roles.find((r) => r.id === FIXED_START.roleId) || fixed.roles[0];
    await loadSession({ caseId: fixed.id, roleId: role.id, mode: hasModel() ? 'live' : 'demo' });
    refreshPlaceholder();
    welcomeOnce();
    return;
  }

  // A link with a case in it opens that case; otherwise start on the case list.
  const wanted = readHash();
  const caseEntry = cases.find((c) => c.id === wanted.caseId);
  if (!caseEntry) {
    document.body.classList.remove('loading');
    await renderHome();
    showHome();
    welcomeOnce();
    return;
  }
  renderHome();
  const roleEntry = caseEntry.roles.find((r) => r.id === wanted.roleId) || caseEntry.roles[0];
  await loadSession({ caseId: caseEntry.id, roleId: roleEntry.id, mode: wanted.mode || 'demo' });
  refreshPlaceholder();
  welcomeOnce();
}

/** Show "How it works" the first time someone opens the app in this browser. */
function welcomeOnce() {
  let seen = true;
  try {
    seen = Boolean(localStorage.getItem('sparring-partner:seen-help'));
    localStorage.setItem('sparring-partner:seen-help', '1');
  } catch { /* storage unavailable: skip the welcome */ }
  if (!seen) $('#help-dialog').showModal();
}

boot();
