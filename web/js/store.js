// Application state, persistence (per case/role/mode in localStorage) and the
// interaction event log used for exports and user studies.

import { uid } from './util.js?v=0.5.1';

const VERSION = 2;

export const state = {
  // session identity
  sessionId: uid('session'),
  mode: 'demo', // 'demo' | 'live'
  caseId: null,
  roleId: null,

  // loaded data (not persisted)
  caseData: null,
  docsById: {},
  demo: null,

  // human-only
  notesHTML: '',
  notesCheckedText: '',

  // gaps: only the ones still open. Addressed, deleted or dismissed gaps are removed, not archived.
  gaps: [], // {id, n, quote, title, question, assumption, lens, verdict, doc_ids, evidence, severity, statusNote}
  gapsChecked: false,
  selectedGapId: null,
  // passages of the notes the documents confirm (green): {id, quote, citations: [{docId, paragraph}]}
  supported: [],
  selectedSupportId: null,
  // passages the writer marked "not a gap" (or revised until they were fine): {text, how, at}.
  // Kept only so that "Find gaps" does not raise unchanged text again.
  ignored: [],

  // right column
  rightTab: 'gaps', // 'gaps' | 'library' | 'ask'
  libraryDocId: null,
  gapDocId: {}, // gap or supported-passage id -> docId currently open for it
  libraryFilter: '',

  // chats: threadKey -> [{id, role, text, cites, citations, followUps, pending, error}]
  threads: {},

  // AI-Synthesis column
  // The worksheet: entries filled in from chats and from supported passages of the notes.
  // {id, section, side: 'own'|'other'|'both', text, sources: [{docId, paragraph}], origin: 'chat'|'notes', fresh, edited, at}
  worksheet: [],
  sheetTab: 'sides', // 'sides' | 'agree' | 'deals'

  events: [],
};

const PERSISTED = [
  'sessionId', 'notesHTML', 'notesCheckedText', 'gaps', 'gapsChecked', 'selectedGapId',
  'supported', 'selectedSupportId', 'ignored',
  'rightTab', 'libraryDocId', 'gapDocId', 'threads', 'worksheet', 'sheetTab', 'events',
];

const storageKey = () => `sparring-partner:v${VERSION}:${state.caseId}:${state.roleId}:${state.mode}`;

function storage() {
  try { return window.localStorage; } catch { return null; }
}

export function save() {
  const s = storage();
  if (!s || !state.caseId) return;
  const data = {};
  for (const k of PERSISTED) data[k] = state[k];
  try { s.setItem(storageKey(), JSON.stringify(data)); } catch { /* quota or privacy mode */ }
}

/** Restore a saved session for the current case/role/mode. Returns true if found. */
export function restore() {
  const s = storage();
  if (!s) return false;
  let raw = null;
  try { raw = s.getItem(storageKey()); } catch { return false; }
  if (!raw) return false;
  try {
    const data = JSON.parse(raw);
    for (const k of PERSISTED) if (k in data) state[k] = data[k];
    migrateGaps();
    // Chats that were waiting when the page closed will never resolve.
    for (const msgs of Object.values(state.threads)) {
      for (const m of msgs) if (m.pending) { m.pending = false; m.error = 'Interrupted before an answer arrived.'; }
    }
    return true;
  } catch {
    return false;
  }
}

/** Sessions saved by earlier versions kept resolved and dismissed gaps; those are now just remembered text. */
function migrateGaps() {
  const keep = [];
  for (const g of state.gaps) {
    if (g.status && g.status !== 'open') {
      const text = (g.checkedText || g.quote || '').trim();
      if (text && !state.ignored.some((i) => i.text === text)) state.ignored.push({ text, how: g.status, at: null });
    } else {
      const gap = { verdict: 'uncertain', basis: 'no_reliable_evidence', finding: 'No reliable evidence', evidence: [], ...g };
      // Saved before incomplete analysis turned amber: only conflicting information stays red.
      if (gap.basis === 'incomplete_analysis') gap.verdict = 'uncertain';
      keep.push(gap);
    }
  }
  state.gaps = keep;
  state.gaps.forEach((g, i) => { g.n = i + 1; });
}

/** Reset in-memory session state. With clearStorage, also forget the saved copy. */
export function resetSession({ clearStorage = false } = {}) {
  if (clearStorage) {
    const s = storage();
    try { s && s.removeItem(storageKey()); } catch { /* ignore */ }
  }
  Object.assign(state, {
    sessionId: uid('session'),
    notesHTML: '', notesCheckedText: '',
    gaps: [], gapsChecked: false, selectedGapId: null,
    supported: [], selectedSupportId: null, ignored: [],
    rightTab: 'gaps', libraryDocId: null, gapDocId: {}, libraryFilter: '',
    threads: {}, worksheet: [], sheetTab: 'sides', events: [],
  });
}

// ---------------------------------------------------------------- rendering

const renderers = {};
export function registerRenderer(name, fn) { renderers[name] = fn; }

/** Re-render the named parts (default: both side columns) and persist. */
export function changed(...parts) {
  const list = parts.length ? parts : ['left', 'right'];
  for (const p of list) renderers[p] && renderers[p]();
  save();
}

// ---------------------------------------------------------------- event log

export function log(type, data = {}) {
  state.events.push({ t: new Date().toISOString(), type, ...data });
  if (state.events.length > 5000) state.events.splice(0, state.events.length - 5000);
}

// ---------------------------------------------------------------- selectors

export const gapById = (id) => state.gaps.find((g) => g.id === id) || null;
export const supportById = (id) => state.supported.find((s) => s.id === id) || null;
export const doc = (id) => state.docsById[id] || null;
export const thread = (key) => (state.threads[key] ||= []);

/** Chat threads are keyed by what the writer came from (a gap, a supported passage, or the library) and the document. */
export function threadKey({ gapId = null, docId = null, scope = 'doc' }) {
  if (scope === 'case') return 'case';
  return `${gapId || 'library'}::${docId}`;
}

/** Keep the gap numbers 1..n with no holes after gaps have been removed. */
export function renumberGaps() {
  state.gaps.forEach((g, i) => { g.n = i + 1; });
}

export function exportSession(notesText) {
  return {
    format: 'sparring-partner-session',
    version: VERSION,
    exported_at: new Date().toISOString(),
    session_id: state.sessionId,
    mode: state.mode,
    case_id: state.caseId,
    role_id: state.roleId,
    notes: notesText,
    gaps: state.gaps,
    supported: state.supported,
    dismissed_passages: state.ignored,
    threads: state.threads,
    worksheet: state.worksheet,
    events: state.events,
  };
}
