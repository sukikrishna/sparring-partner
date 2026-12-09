// AI-Synthesis column: the negotiation worksheet.
//
// Three tabs (Sides & needs, Agreement & conflict, Deal options) that start empty and fill by
// themselves as the negotiator works: from the answers of the document chats and from passages of the
// notes that the documents confirm (green). Every entry says where it came from, links to the
// document paragraphs it rests on, and can be edited or deleted. The worksheet only ever adds; it
// never touches the negotiator's own notes.

import * as engine from './engine.js?v=0.5.2';
import { changed, log, state } from './store.js?v=0.5.2';
import { $, button, el, humanizeIds, normalize, uid } from './util.js?v=0.5.2';

let openDoc = () => {};
export function initSynthesis(opts) {
  if (opts?.openDoc) openDoc = opts.openDoc;
}

// ------------------------------------------------------------------ layout of the sheet

const TABS = [
  {
    id: 'sides', n: '01', label: 'Sides & needs', title: 'What each side wants',
    intro: 'This starts empty. It fills in by itself as you ask the documents questions (right) and as “Find gaps” confirms passages of your notes (green).',
  },
  {
    id: 'agree', n: '02', label: 'Agreement & conflict', title: 'Where you agree and where you do not',
    intro: 'The facts and values the two sides share, and the ones that pull them apart.',
  },
  {
    id: 'deals', n: '03', label: 'Deal options', title: 'What a deal could look like',
    intro: 'Trades that could be on the table, what each side does if there is no deal, and what it will not give up.',
  },
];

/** The two sides' names: the negotiator's own, and the counterpart's. */
function sideNames() {
  const role = state.caseData?.role || {};
  const own = role.side || role.name || 'Your side';
  const counterpart = (state.caseData?.roles || []).find((r) => r.name === role.counterpart);
  const other = counterpart?.side || counterpart?.name || role.counterpart || 'The other side';
  return { own, other };
}

/** Cards and fields of each tab. A field is one section (and side) of the worksheet. */
function layout(tabId) {
  const { own, other } = sideNames();
  const sides = [['own', own, 'own'], ['other', other, 'other']];
  if (tabId === 'sides') {
    return sides.map(([side, name, tone], i) => ({
      title: `${i + 1} · ${name}`, tone,
      fields: [
        { section: 'position', side, label: 'Stated position' },
        { section: 'underneath', side, label: 'What lies underneath (needs, fears, values, motives)' },
      ],
    }));
  }
  if (tabId === 'agree') {
    return [
      { title: 'Where you agree', tone: 'own', fields: [
        { section: 'shared_facts', side: 'both', label: 'Shared facts' },
        { section: 'shared_values', side: 'both', label: 'Shared values and norms' },
      ] },
      { title: 'Where you disagree', tone: 'other', fields: [
        { section: 'contested_facts', side: 'both', label: 'Contested facts' },
        { section: 'clashing_values', side: 'both', label: 'Clashing values and norms' },
      ] },
    ];
  }
  return [
    { title: 'Options on the table', tone: 'both', fields: [
      { section: 'option', side: 'both', label: 'Trades and packages that could be part of a deal' },
    ] },
    { title: 'If there is no agreement', tone: 'both', fields: sides.map(([side, name]) => (
      { section: 'alternative', side, label: `${name}: its alternative` })) },
    { title: 'Red lines', tone: 'both', fields: sides.map(([side, name]) => (
      { section: 'red_line', side, label: `${name}: what it will not concede` })) },
  ];
}

const SECTION_TAB = {
  position: 'sides', underneath: 'sides',
  shared_facts: 'agree', shared_values: 'agree', contested_facts: 'agree', clashing_values: 'agree',
  option: 'deals', alternative: 'deals', red_line: 'deals',
};

const itemsOf = (tabId) => state.worksheet.filter((it) => SECTION_TAB[it.section] === tabId);
const say = (text) => humanizeIds(text, state.docsById);

// ------------------------------------------------------------------ rendering

export function renderSynthesis() {
  const body = $('#ai-body');
  const scroll = body.scrollTop;
  body.textContent = '';
  const tab = TABS.find((t) => t.id === state.sheetTab) || TABS[0];
  body.append(el('div', { className: 'sheet' },
    el('h3', { className: 'sheet-title', text: 'Live preparation sheet' }),
    renderTabs(tab),
    // A message belongs to the session it was written in (not to the next participant's, after Reset).
    el('p', { className: 'sheet-status', id: 'sheet-status', dataset: { tone: status.session === state.sessionId ? status.tone : '' }, attrs: { role: 'status', 'aria-live': 'polite' }, text: status.session === state.sessionId ? status.text : '' }),
    el('h4', { className: 'sheet-section' }, el('span', { className: 'sheet-n', text: tab.n }), tab.title),
    el('p', { className: 'sheet-intro', text: state.mode === 'live' || state.worksheet.length
      ? tab.intro
      : 'The sheet fills from the AI’s answers, so it needs Live mode (a configured model). Passage search still works.' }),
    ...layout(tab.id).map(renderCard),
  ));
  body.scrollTop = scroll;
  // What the writer is looking at counts as seen: new entries here stop being flagged on the next draw.
  for (const it of itemsOf(tab.id)) it.fresh = false;
}

function renderTabs(current) {
  return el('div', { className: 'sheet-tabs', attrs: { role: 'tablist' } }, ...TABS.map((t) => {
    const items = itemsOf(t.id);
    const unseen = t.id !== current.id && items.some((it) => it.fresh);
    const sub = t.id === current.id ? 'Current' : items.length ? `${items.length} ${items.length === 1 ? 'entry' : 'entries'}` : 'Empty';
    return el('button', {
      type: 'button',
      className: 'sheet-tab' + (t.id === current.id ? ' current' : ''),
      attrs: { role: 'tab', 'aria-selected': String(t.id === current.id) },
      onClick: () => { state.sheetTab = t.id; log('tab', { column: 'worksheet', tab: t.id }); changed('left'); },
    },
    el('span', { className: 'sheet-tab-n', text: t.n }),
    el('span', { className: 'sheet-tab-text' }, el('b', { text: t.label }), el('i', { text: sub })),
    unseen ? el('span', { className: 'sheet-dot', title: 'New entries', attrs: { 'aria-label': 'New entries' } }) : null);
  }));
}

function renderCard(card) {
  return el('section', { className: `sheet-card tone-${card.tone}` },
    el('header', { className: 'sheet-card-head', text: card.title }),
    ...card.fields.map(renderField));
}

function renderField(field) {
  const entries = state.worksheet.filter((it) => it.section === field.section && it.side === field.side);
  return el('div', { className: 'sheet-field' },
    el('div', { className: 'sheet-label', text: field.label }),
    entries.length
      ? el('ul', { className: 'sheet-items' }, ...entries.map(renderEntry))
      : el('div', { className: 'sheet-empty', text: 'Not discussed yet.' }));
}

function renderEntry(item) {
  const li = el('li', { className: 'sheet-item' + (item.fresh ? ' fresh' : ''), dataset: { id: item.id } });
  const text = el('span', { className: 'sheet-text', text: say(item.text) });
  const refs = el('span', { className: 'sheet-refs' });
  for (const s of item.sources || []) {
    const d = state.docsById[s.docId];
    if (!d) continue;
    refs.append(button(`${d.title.length > 34 ? `${d.title.slice(0, 33).trimEnd()}…` : d.title} ¶${s.paragraph}`,
      () => openDoc(s.docId, s.paragraph), 'cite', { title: `Open “${d.title}” at ¶${s.paragraph}` }));
  }
  li.append(
    text,
    el('span', { className: 'sheet-meta' },
      el('span', { className: 'sheet-origin', text: item.origin === 'notes' ? '✎ from your notes' : '✦ from a chat' }),
      item.edited ? el('span', { className: 'sheet-origin', text: 'edited' }) : null,
      refs,
      el('span', { className: 'sheet-actions' },
        button('✎', () => editEntry(item, li, text), 'icon-btn', { 'aria-label': 'Edit entry', title: 'Edit' }),
        button('×', () => { removeEntry(item.id); }, 'icon-btn', { 'aria-label': 'Delete entry', title: 'Delete' }))),
  );
  return li;
}

function removeEntry(id) {
  state.worksheet = state.worksheet.filter((it) => it.id !== id);
  log('worksheet_removed', { id });
  changed('left');
}

/** Edit an entry in place: Enter or leaving the box saves, Escape cancels. */
function editEntry(item, li, textEl) {
  const box = el('textarea', { className: 'sheet-edit', rows: 2, attrs: { 'aria-label': 'Edit entry' } });
  box.value = say(item.text);
  textEl.replaceWith(box);
  box.focus();
  let done = false;
  const finish = (save) => {
    if (done) return;
    done = true;
    const value = box.value.trim();
    if (save && value && value !== say(item.text)) {
      item.text = value;
      item.edited = true;
      log('worksheet_edited', { id: item.id });
    }
    changed('left');
  };
  box.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); finish(true); }
    if (e.key === 'Escape') { e.preventDefault(); finish(false); }
  });
  box.addEventListener('blur', () => finish(true));
}

// ------------------------------------------------------------------ filling the sheet

/**
 * What the sheet is doing, shown under its tabs: an update in progress, what the last one added and
 * where, or why it failed. Updates run in the background, so without this a failed or empty update
 * looked like a broken sheet.
 */
const status = { text: '', tone: '', session: null };

function setStatus(text, tone = '') {
  Object.assign(status, { text, tone, session: state.sessionId });
  const line = $('#sheet-status');
  if (line) { line.textContent = text; line.dataset.tone = tone; }
}

/** "2 in Sides & needs, 1 in Deal options" for the entries just added. */
function whereAdded(entries) {
  const counts = new Map();
  for (const it of entries) {
    const tab = TABS.find((x) => x.id === SECTION_TAB[it.section]);
    if (tab) counts.set(tab.label, (counts.get(tab.label) || 0) + 1);
  }
  return [...counts].map(([label, n]) => `${n} in ${label}`).join(', ');
}

const sleep = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

/** One worksheet update at a time, so two answers arriving together cannot race or repeat each other. */
let queue = Promise.resolve();

/**
 * Hand new material to the worksheet: [{kind: 'answer'|'supported', text, question?, citations}].
 * Runs in the background (live mode only); whatever is new appears on the sheet when it is ready.
 */
export function feedWorksheet(material) {
  const usable = (material || []).filter((m) => m.text && m.citations?.length);
  if (state.mode !== 'live' || !usable.length) return;
  const session = state.sessionId;
  const fromNotes = usable.every((m) => m.kind === 'supported');
  queue = queue.then(async () => {
    if (state.sessionId !== session) return;
    setStatus(fromNotes ? 'Updating the sheet from passages the documents confirm…' : 'Updating the sheet from your latest answer…', 'busy');
    let notes = null, lastError = null;
    for (let attempt = 0; attempt < 2 && !notes; attempt++) { // one retry: a brief network or gateway hiccup
      try {
        notes = await engine.updateWorksheet(state.worksheet, usable);
      } catch (err) {
        lastError = err;
        log('error', { where: 'worksheet', attempt: attempt + 1, message: err.message });
        if (attempt === 0) await sleep(2000);
      }
      if (state.sessionId !== session) return; // case, role or Reset changed meanwhile
    }
    if (!notes) {
      setStatus(`Could not update the sheet (${(lastError?.message || 'no answer').replace(/[.\s]+$/, '')}). It will try again with your next question.`, 'error');
      return;
    }
    const before = state.worksheet.length;
    const added = addEntries(notes, fromNotes ? 'notes' : 'chat');
    log('worksheet_updated', { material: usable.length, added });
    setStatus(added
      ? `Added ${added} ${added === 1 ? 'entry' : 'entries'}: ${whereAdded(state.worksheet.slice(before))}.`
      : (fromNotes ? 'Nothing new to add from the confirmed passages.' : 'Nothing new to add from that answer.'), added ? 'ok' : '');
    // Not while the writer is editing an entry: redrawing would take the text box away. The new
    // entries are saved now and show up as soon as the edit is finished.
    if (added) changed($('.sheet-edit') ? 'saveOnly' : 'left');
  });
}

/** Add what is new; an entry already on the sheet in the same place is not added twice. */
function addEntries(notes, origin) {
  let added = 0;
  for (const n of notes) {
    const same = state.worksheet.some((it) => it.section === n.section && it.side === n.side && normalize(it.text).toLowerCase() === normalize(n.text).toLowerCase());
    if (same) continue;
    state.worksheet.push({
      id: uid('ws'), section: n.section, side: n.side, text: n.text, sources: n.sources, origin,
      fresh: true, edited: false, at: new Date().toISOString(),
    });
    added++;
  }
  return added;
}
