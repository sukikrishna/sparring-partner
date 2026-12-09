// One interface over the two ways answers are produced:
//  - demo: hand-written script for the bundled scenario, plus passage search
//  - live: the Python backend calling Claude
// Every function returns plain objects in the same shape for both modes.

import { api } from './api.js?v=0.5.1';
import { Index, excerpt } from './search.js?v=0.5.1';
import { state } from './store.js?v=0.5.1';
import { normalize, similarity, sleep } from './util.js?v=0.5.1';

let caseIndex = null;
let caseIndexKey = null;

function index() {
  const key = `${state.caseId}:${state.roleId}`;
  if (caseIndexKey !== key) {
    caseIndex = new Index(state.caseData.documents);
    caseIndexKey = key;
  }
  return caseIndex;
}

const isLive = () => state.mode === 'live';

const base = () => ({ case_id: state.caseId, role_id: state.roleId });

const toHistory = (msgs) =>
  msgs.filter((m) => !m.pending && !m.error && m.text).map((m) => ({ role: m.role === 'user' ? 'user' : 'assistant', content: m.text }));

// Pretend latency in demo mode so the interaction reads like a real exchange.
const thinking = () => sleep(450 + Math.random() * 350);

function matchScripted(entries, question) {
  const q = question.toLowerCase();
  const exact = entries.find((e) => e.q.toLowerCase() === q);
  if (exact) return exact;
  let best = null, bestScore = 0;
  for (const e of entries) {
    const score = e.keys.reduce((n, k) => n + (q.includes(k.toLowerCase()) ? (k.includes(' ') ? 2 : 1) : 0), 0);
    if (score > bestScore) { best = e; bestScore = score; }
  }
  return bestScore >= 2 || (best && bestScore >= 1 && q.split(/\s+/).length <= 6) ? best : null;
}

// ------------------------------------------------------------------ gaps

/** One gap in the shape the interface uses: camelCase evidence, and always a verdict. */
const NO_EVIDENCE = 'No reliable evidence';
/** "No reliable evidence", optionally followed by what the problem is; anything else becomes the bare phrase. */
const noEvidenceFinding = (f) => (typeof f === 'string' && f.toLowerCase().startsWith(NO_EVIDENCE.toLowerCase()) ? f : NO_EVIDENCE);
/** The highlight colour of a gap: red only where a document conflicts with the passage. */
export const colourOf = (basis) => (basis === 'conflicting_information' ? 'contradicted' : 'uncertain');

const shapeGap = (g) => {
  const verdict = g.verdict === 'contradicted' ? 'contradicted' : 'uncertain';
  const evidence = (g.evidence || []).map((c) => ({ docId: c.doc_id ?? c.docId, paragraph: c.paragraph }));
  // What the gap rests on, as the server judged it.
  const RED = ['conflicting_information', 'incomplete_analysis'];
  const basis = verdict === 'contradicted'
    ? (RED.includes(g.basis) ? g.basis : 'conflicting_information')
    : (g.basis === 'balanced_evidence' && evidence.length ? 'balanced_evidence' : 'no_reliable_evidence');
  // Its colour: only conflicting information is red. Incomplete analysis is amber, with the uncertain kinds.
  return { ...g, verdict: colourOf(basis), basis, finding: basis === 'no_reliable_evidence' ? noEvidenceFinding(g.finding) : (g.finding || ''), evidence };
};

/** Returns {gaps: [...], message}. `ignore`: passages the writer already marked "not a gap". */
export async function findGaps(notesText, ignore = []) {
  if (isLive()) {
    const gaps = await api.gaps({ ...base(), notes: notesText, ignore: ignore.slice(-50) });
    return { gaps: gaps.map(shapeGap), message: gaps.length ? '' : 'No load-bearing gaps found in these notes.' };
  }
  await thinking();
  if (!state.demo) {
    return { gaps: [], message: 'Gap finding for this case needs live mode (a configured model). The library and passage search still work.' };
  }
  const text = normalize(notesText);
  const found = state.demo.gaps.filter((g) => text.includes(normalize(g.quote))).map(shapeGap);
  const message = found.length
    ? (found.length < state.demo.gaps.length ? 'Scripted demo: only gaps whose passages are still in your notes are shown.' : '')
    : 'The scripted demo only recognises the starter notes. Reset the demo, or switch to live mode to analyse your own writing.';
  return { gaps: found, message };
}

/**
 * Passages of the notes that the documents confirm, for the green highlights:
 * {passages: [{quote, citations: [{docId, paragraph}]}], error}. A nice-to-have, so it never fails the gap check.
 */
export async function findSupported(notesText) {
  const shape = (list) => list.map((p) => ({
    quote: p.quote,
    citations: (p.citations || []).map((c) => ({ docId: c.doc_id ?? c.docId, paragraph: c.paragraph })),
  }));
  try {
    if (isLive()) return { passages: shape(await api.supported({ ...base(), notes: notesText })), error: null };
    const text = normalize(notesText);
    return { passages: shape((state.demo?.supported || []).filter((p) => text.includes(normalize(p.quote)))), error: null };
  } catch (err) {
    // Never fails the gap check, but the caller is told, so a failure is not mistaken for "nothing is supported".
    return { passages: [], error: err.message || 'the request failed' };
  }
}

// ------------------------------------------------------------------ chats

/** Suggested questions for a document thread (demo script only). */
export function suggestionsForDoc(docId, gapId, askedIds) {
  if (!state.demo || isLive()) return [];
  const entries = (state.demo.doc_qa[docId] || []).filter((e) => !askedIds.has(e.id));
  const scriptGap = gapId && state.gaps.find((g) => g.id === gapId)?.scriptId;
  return entries.sort((a, b) => (b.gaps.includes(scriptGap) ? 1 : 0) - (a.gaps.includes(scriptGap) ? 1 : 0)).slice(0, 3);
}

export function suggestionsForCase(askedIds) {
  if (!state.demo || isLive()) return [];
  return state.demo.case_qa.filter((e) => !askedIds.has(e.id)).slice(0, 4);
}

/** The card a document chat was opened from, in the shape the server expects: all of it, not just the question. */
function cardForChat(card) {
  return {
    quote: card.quote,
    title: card.title || '',
    question: card.question || '',
    assumption: card.assumption || '',
    verdict: card.kind || null, // 'contradicted' | 'uncertain' | 'supported'
    basis: card.basis || '',
    finding: card.finding || '',
    evidence: (card.evidence || []).map((c) => ({ doc_id: c.docId, paragraph: c.paragraph })),
  };
}

export async function askDocument({ docId, gap, question, history, notes }) {
  if (isLive()) {
    const r = await api.docChat({
      ...base(),
      doc_id: docId,
      notes,
      gap: gap ? cardForChat(gap) : null,
      history: toHistory(history),
      question,
    });
    return { text: r.answer, cites: r.cited_paragraphs, keyFinding: r.key_finding, followUps: r.follow_ups };
  }
  await thinking();
  const scripted = state.demo && matchScripted(state.demo.doc_qa[docId] || [], question);
  if (scripted) {
    return { text: scripted.answer, cites: scripted.cites, keyFinding: scripted.key_finding, followUps: [], qaId: scripted.id };
  }
  const d = state.docsById[docId];
  const hits = new Index([d]).search(question, 3);
  if (!hits.length) {
    return {
      text: 'This is the scripted demo, so I can only answer the prepared questions, and no paragraph in this document matches your wording. Try a suggested question, or switch to live mode.',
      cites: [], keyFinding: null, followUps: [],
    };
  }
  return {
    text: 'Scripted demo: I can only answer the prepared questions. These paragraphs best match yours:\n' +
      hits.map((h) => `¶${h.paragraph} ${excerpt(h.text)}`).join('\n'),
    cites: hits.map((h) => h.paragraph).sort((a, b) => a - b),
    keyFinding: null, followUps: [], passagesOnly: true,
  };
}

export async function askCase({ question, history, notes }) {
  if (isLive()) {
    const r = await api.caseChat({ ...base(), notes, history: toHistory(history), question });
    return {
      text: r.answer,
      citations: r.citations.map((c) => ({ docId: c.doc_id, paragraph: c.paragraph })),
      keyFinding: r.key_finding,
      followUps: r.follow_ups,
    };
  }
  await thinking();
  const scripted = state.demo && matchScripted(state.demo.case_qa, question);
  if (scripted) {
    return {
      text: scripted.answer,
      citations: scripted.citations.map((c) => ({ docId: c.doc_id, paragraph: c.paragraph })),
      keyFinding: scripted.key_finding, followUps: [], qaId: scripted.id,
    };
  }
  const hits = index().search(question, 4);
  if (!hits.length) {
    return { text: 'No passage in your documents matches those words. Try rephrasing.', citations: [], keyFinding: null, followUps: [] };
  }
  return {
    text: (state.demo ? 'Scripted demo: I can only answer the prepared questions. ' : 'No model is configured. ') +
      'These passages best match yours:\n' +
      hits.map((h) => `${h.title} ¶${h.paragraph}: ${excerpt(h.text, 160)}`).join('\n'),
    citations: hits.map((h) => ({ docId: h.docId, paragraph: h.paragraph })),
    keyFinding: null, followUps: [], passagesOnly: true,
  };
}

// ------------------------------------------------------------- worksheet

/**
 * Ask the server what is new for the worksheet in some new material: chat answers or supported passages,
 * [{kind: 'answer'|'supported', text, question?, citations: [{docId, paragraph}]}].
 * Returns [{section, side, text, sources: [{docId, paragraph}]}]. Needs live mode; never throws.
 */
export async function updateWorksheet(existing, material) {
  if (!isLive()) return [];
  const notes = await api.worksheet({
    ...base(),
    existing: existing.map((e) => ({ section: e.section, side: e.side, text: e.text })),
    material: material.map((m) => ({
      kind: m.kind,
      text: m.text,
      question: m.question || '',
      citations: (m.citations || []).map((c) => ({ doc_id: c.docId, paragraph: c.paragraph })),
    })),
  });
  return notes.map((n) => ({
    section: n.section,
    side: n.side,
    text: n.text,
    sources: (n.citations || []).map((c) => ({ docId: c.doc_id, paragraph: c.paragraph })),
  }));
}

// ------------------------------------------------------------------ recheck

/** Decide whether an edited passage still rests on the gap's assumption. */
export async function recheck(gap, revised, notes) {
  const sim = similarity(gap.quote, revised);
  if (!revised.trim()) return { resolved: true, explanation: 'Passage removed.' };
  if (sim >= 0.97) return { resolved: false, explanation: 'Unchanged.' };
  if (!isLive()) {
    return sim < 0.6
      ? { resolved: true, explanation: 'Rewritten substantially.' }
      : { resolved: false, explanation: 'Only lightly edited. In the scripted demo a passage counts as resolved once it is substantially rewritten.' };
  }
  return api.recheck({
    ...base(),
    gap: { quote: gap.quote, question: gap.question || '', assumption: gap.assumption || '' },
    revised_passage: revised,
    notes,
  });
}
