// Source Documents column: the list of gaps and supported passages, the document that belongs to
// one of them (its relevant paragraphs highlighted, with its own chat, "Rabbit Hole"), the full
// document library, and a case-wide chat for questions that are not about one passage.

import * as engine from './engine.js?v=0.4.1';
import { dismissGap, gapsOverlapping, readNotes, scrollToGap, scrollToSupport, supportOverlapping } from './editor.js?v=0.4.1';
import {
  changed, doc, gapById, log, state, supportById, thread, threadKey,
} from './store.js?v=0.4.1';
import { feedWorksheet } from './synthesis.js?v=0.4.1';
import { $, $$, button, el, flash, humanizeIds, plural, uid } from './util.js?v=0.4.1';

/** Text from the model with any document ids shown as the document's title. */
const say = (text) => humanizeIds(text, state.docsById);

let selectGap = () => {};
let selectSupport = () => {};

export function initSources(opts) {
  selectGap = opts.selectGap;
  selectSupport = opts.selectSupport;
}

/** What each kind of highlight rests on, in words: red points at conflicting information, amber is
 *  either "No reliable evidence" or genuinely balanced evidence, green is support. */
const BASIS_LABEL = {
  conflicting_information: 'Conflicting information',
  incomplete_analysis: 'Incomplete analysis',
  balanced_evidence: 'Balanced evidence',
  no_reliable_evidence: 'No reliable evidence',
  supported: 'Supported',
};
/** What the highlighted paragraphs in a document are called, per kind. */
const HIGHLIGHT_NOTE = {
  conflicting_information: ['conflicting paragraph', 'conflicting paragraphs'],
  incomplete_analysis: ['paragraph showing what is missing', 'paragraphs showing what is missing'],
  balanced_evidence: ['paragraph with balanced evidence', 'paragraphs with balanced evidence'],
  supported: ['supporting paragraph', 'supporting paragraphs'],
};

// ===================================================================== tabs

export function renderSources() {
  renderTabs();
  const body = $('#src-body');
  const scrollers = Object.fromEntries($$('[data-scroll-key]', body).map((n) => [n.dataset.scrollKey, n.scrollTop]));
  body.textContent = '';
  if (state.rightTab === 'library') body.append(renderLibrary());
  else if (state.rightTab === 'ask') body.append(renderCaseChat());
  else body.append(renderGapsTab());
  for (const n of $$('[data-scroll-key]', body)) {
    if (n.dataset.scrollKey in scrollers) n.scrollTop = scrollers[n.dataset.scrollKey];
  }
  for (const msgs of $$('.msgs', body)) msgs.scrollTop = msgs.scrollHeight;
}

function renderTabs() {
  const tabs = $('#src-tabs');
  tabs.textContent = '';
  const defs = [
    ['gaps', 'Gaps', state.gapsChecked ? String(state.gaps.length) : ''],
    ['library', 'Library', String(state.caseData.documents.length)],
    ['ask', 'Ask all documents', ''],
  ];
  for (const [id, label, count] of defs) {
    tabs.append(el('button', {
      type: 'button',
      className: 'tab-btn',
      attrs: { role: 'tab', 'aria-selected': String(state.rightTab === id) },
      onClick: () => { state.rightTab = id; log('tab', { column: 'sources', tab: id }); changed('right'); },
    }, label, count ? el('span', { className: 'count' }, count) : null));
  }
}

// ===================================================================== gaps

/** What a card on the right is about: a gap (red or amber) or a supported passage (green). */
const focusOfGap = (g) => ({
  id: g.id, kind: g.verdict, basis: g.basis, finding: g.finding || '', n: g.n, title: g.title, quote: g.quote,
  question: g.question || '', assumption: g.assumption || '',
  docIds: g.doc_ids, evidence: g.evidence || [],
});
const focusOfSupport = (sp) => ({
  id: sp.id, kind: 'supported', basis: 'supported', finding: '', n: null, title: '', quote: sp.quote, question: '', assumption: '',
  docIds: [...new Set(sp.citations.map((c) => c.docId))], evidence: sp.citations,
});

/** The focus whose document was last scrolled to its first highlighted paragraph. */
let lastFocusId = null;
const scrolledTo = new Set();

function renderGapsTab() {
  const support = state.selectedSupportId && supportById(state.selectedSupportId);
  if (support) return renderFocus(focusOfSupport(support));
  const gap = state.selectedGapId && gapById(state.selectedGapId);
  if (gap) return renderFocus(focusOfGap(gap));
  lastFocusId = null;

  const wrap = el('div', { className: 'intro', dataset: { scrollKey: 'gaps' } });
  if (!state.gapsChecked) {
    wrap.append(
      el('h3', { text: 'Write first, then find gaps' }),
      el('p', { text: 'Your notes can be as rough as you like. When you are ready, press “Find gaps”. Passages the documents contradict turn red, ones they leave open turn amber, and ones they confirm turn green. Click a highlight to see the documents behind it.' }),
      el('p', { text: 'You can also browse the Library or ask a question across all documents at any time.' }),
    );
    return wrap;
  }
  wrap.append(el('h3', { text: state.gaps.length ? 'Pick a gap to work on' : 'No open gaps' }));
  if (state.gaps.length) {
    wrap.append(el('p', { text: 'Click a highlighted passage in your notes, or choose one below. Its source documents open here, with the relevant paragraphs highlighted.' }));
    wrap.append(el('p', { className: 'muted small', text: 'These are prompts for a second look, not marks. The AI can make mistakes: if you disagree with one, dismiss it with “Not a gap”.' }));
  } else if (!state.supported.length) {
    wrap.append(el('p', { text: 'Nothing in your notes needs a second look right now. Edit your notes and press “Find gaps” again to re-check.' }));
  }
  const list = el('ul', { className: 'gaplist' });
  for (const g of state.gaps) {
    list.append(el('li', {}, el('button', {
      type: 'button',
      className: `gaprow v-${g.verdict}`,
      onClick: () => selectGap(g.id),
    },
    el('span', { className: `num v-${g.verdict}`, text: g.n }),
    el('span', { className: 'gaprow-text' },
      el('span', { className: 'gaprow-title', text: say(g.title) }),
      el('span', { className: 'gaprow-sub', text: say(g.question) })),
    el('span', { className: `verdict-pill v-${g.verdict}`, text: BASIS_LABEL[g.basis] }),
    )));
  }
  wrap.append(list);

  if (state.supported.length) {
    wrap.append(el('h4', { className: 'list-head', text: 'Supported by the documents' }));
    const ok = el('ul', { className: 'gaplist' });
    for (const sp of state.supported) {
      const refs = sp.citations.map((c) => doc(c.docId)).filter(Boolean);
      ok.append(el('li', {}, el('button', {
        type: 'button',
        className: 'gaprow v-supported',
        onClick: () => selectSupport(sp.id),
      },
      el('span', { className: 'num v-supported', text: '✓' }),
      el('span', { className: 'gaprow-text' },
        el('span', { className: 'gaprow-title quote', text: `“${sp.quote}”` }),
        el('span', { className: 'gaprow-sub', text: [...new Set(refs.map((d) => d.title))].join(' · ') })),
      )));
    }
    wrap.append(ok);
  }
  return wrap;
}

/** One card: what the passage is, its documents with the relevant paragraphs highlighted, and a chat. */
function renderFocus(focus) {
  if (focus.id !== lastFocusId) { scrolledTo.clear(); lastFocusId = focus.id; }
  const isGap = focus.kind !== 'supported';
  // The description and the chat share the column: while the description is showing, the chat is
  // just its input line; clicking into the chat expands it and folds the description away.
  const box = el('div', { className: 'gap-detail has-desc' + (chatOpen.has(focus.id) ? ' chat-open' : '') });
  const docIds = focus.docIds.filter((id) => doc(id));
  const docId = state.gapDocId[focus.id] && docIds.includes(state.gapDocId[focus.id]) ? state.gapDocId[focus.id] : docIds[0];

  const back = () => { state.selectedGapId = null; state.selectedSupportId = null; changed('left', 'right'); };
  // A card rewritten by the latest run flashes once the first time it is shown, so the change is noticed.
  const current = isGap ? gapById(focus.id) : null;
  const flashCard = Boolean(current?.reanalysed) && current.flashedAt !== current.reanalysed;
  if (flashCard) current.flashedAt = current.reanalysed; // saved with the gap, so a reload does not flash it again
  box.append(el('div', { className: `gapcard v-${focus.kind}` + (flashCard ? ' just-updated' : '') },
    el('div', { className: 'gapcard-row' },
      button(isGap ? '← All gaps' : '← All', back, 'link-btn'),
      el('span', { className: 'spacer' }),
      button('Show description ▾', () => setChatOpen(box, focus.id, false), 'link-btn gapcard-show', {
        title: 'Show the description (folds the chat back to one line)',
      }),
      button('Show in notes', () => (isGap ? scrollToGap(focus.id) : scrollToSupport(focus.id)), 'link-btn'),
      isGap ? button('Not a gap', () => dismissGap(focus.id), 'link-btn', { title: 'Dismiss this highlight. It stays off while that text is unchanged.' }) : null,
    ),
    el('div', { className: 'gapcard-title' },
      el('span', { className: `num v-${focus.kind}`, text: isGap ? focus.n : '✓' }),
      el('span', { text: isGap ? say(gapById(focus.id)?.title) : 'Supported by the documents' }),
      el('span', { className: `verdict-pill v-${focus.kind}`, text: BASIS_LABEL[focus.basis] }),
      isGap && gapById(focus.id)?.reanalysed
        ? el('span', { className: 'updated-pill', text: '↻ Updated after your edit', title: 'You edited this passage; the latest “Find gaps” re-analysed it and rewrote this card.' })
        : null,
    ),
    el('div', { className: 'gapcard-desc' },
      isGap
        ? el('p', { className: 'gapcard-q' }, el('span', { className: 'ai-mark', text: '✦ ' }), say(focus.question))
        : el('p', { className: 'gapcard-q plain' }, `“${focus.quote}”`),
      !isGap ? el('p', { className: 'gapcard-note', text: 'The highlighted paragraphs below state this plainly.' }) : null,
      isGap ? renderFinding(focus) : null,
      isGap ? renderAlsoSupported(focus) : renderAlsoFlagged(focus),
      isGap && gapById(focus.id)?.statusNote ? el('p', { className: 'gapcard-note', text: say(gapById(focus.id).statusNote) }) : null,
      isGap ? el('p', { className: 'gapcard-note gapcard-disclaimer', text: 'The AI can make mistakes. If you don’t think this is a gap, or you know otherwise from experience, click “Not a gap”.' }) : null,
    ),
  ));

  if (docIds.length > 1 || !docIds.length) {
    const chips = el('div', { className: 'docchips', attrs: { role: 'tablist', 'aria-label': 'Documents for this passage' } },
      el('span', { className: 'docchips-label', text: 'Read:' }));
    for (const id of docIds) {
      chips.append(el('button', {
        type: 'button',
        className: 'docchip',
        attrs: { 'aria-selected': String(id === docId), role: 'tab' },
        onClick: () => { state.gapDocId[focus.id] = id; log('doc_opened', { docId: id, gapId: focus.id }); changed('right'); },
      }, doc(id).title));
    }
    box.append(chips);
  }
  if (docId) box.append(renderDocPane(docId, focus));
  return box;
}

const clip = (text, n = 60) => (text.length > n ? `${text.slice(0, n - 1).trimEnd()}…` : text);

/**
 * On a gap's card: the documents can support a passage and still leave a gap on it (a true claim
 * can be incomplete). The gap wins the highlight, so say so here and link to the green card.
 */
function renderAlsoSupported(focus) {
  const found = supportOverlapping(focus.id);
  if (!found.length) return null;
  const whole = found.some((f) => f.whole);
  const box = el('div', { className: 'gapcard-also' },
    el('span', { className: 'also-label', text: `✓ The documents also support ${whole ? 'this passage' : 'part of this passage'}: ` }));
  for (const { entry } of found) {
    box.append(button(`“${clip(entry.quote)}”`, () => selectSupport(entry.id), 'link-btn', { title: 'See where the documents support it' }));
  }
  return box;
}

/** On a green card: the gaps that sit on the same passage (the highlight in the notes belongs to them). */
function renderAlsoFlagged(focus) {
  const found = gapsOverlapping(focus.id);
  if (!found.length) return null;
  const box = el('div', { className: 'gapcard-also flagged' }, el('span', { className: 'also-label', text: 'This passage is also flagged: ' }));
  for (const g of found) box.append(button(`${g.n}. ${clip(say(g.title), 50)}`, () => selectGap(g.id), 'link-btn'));
  return box;
}

/**
 * The explicit statement of what a red or amber highlight rests on. Red names the conflicting
 * information and links to it; amber says "No reliable evidence", or what is balanced and where.
 */
function renderFinding(focus) {
  // For "No reliable evidence" the finding is the phrase plus, after a colon, what the problem is.
  const detail = focus.basis === 'no_reliable_evidence'
    ? focus.finding.replace(/^no reliable evidence\s*:?\s*/i, '')
    : focus.finding;
  const box = el('div', { className: `gapcard-finding v-${focus.kind}` },
    el('span', { className: 'finding-label', text: BASIS_LABEL[focus.basis] }),
    detail ? el('span', { className: 'finding-text', text: `${focus.basis === 'no_reliable_evidence' ? ': ' : ' '}${say(detail)}` }) : null);
  // The evidence, grouped by document: a short title and one small chip per paragraph.
  const byDoc = new Map();
  for (const c of focus.evidence) if (doc(c.docId)) byDoc.set(c.docId, [...(byDoc.get(c.docId) || []), c]);
  if (byDoc.size) {
    const refs = el('div', { className: 'finding-refs' });
    for (const [docId, cites] of byDoc) {
      const d = doc(docId);
      const short = d.title.length > 34 ? `${d.title.slice(0, 33).trimEnd()}…` : d.title;
      refs.append(el('span', { className: 'finding-doc' },
        el('span', { className: 'finding-doc-title', text: short, title: d.title }),
        ...cites.map((c) => button(`¶${c.paragraph}`, () => showEvidence(focus.id, c), 'cite', { title: `Go to ¶${c.paragraph} of “${d.title}”` }))));
    }
    box.append(refs);
  }
  return box;
}

/** Open the document an evidence reference points at and flash the paragraph. */
function showEvidence(focusId, c) {
  state.gapDocId[focusId] = c.docId;
  log('evidence_opened', { gapId: focusId, docId: c.docId, paragraph: c.paragraph });
  changed('right');
  requestAnimationFrame(() => flashParagraph(c.paragraph, $('#src-body')));
}

/** Gaps whose chat is expanded (and description folded). Display state only; not saved. */
const chatOpen = new Set();

function setChatOpen(box, id, open) {
  if (open) chatOpen.add(id); else chatOpen.delete(id);
  box.classList.toggle('chat-open', open);
  if (!open && box.contains(document.activeElement)) document.activeElement.blur();
  const bar = $('.pane-split', box);
  if (bar) bar.tabIndex = open ? 0 : -1; // hidden while the chat is folded: not a keyboard stop either
  const msgs = $('.msgs', box);
  if (open && msgs) requestAnimationFrame(() => { msgs.scrollTop = msgs.scrollHeight; });
}

// ================================================================== library

function renderLibrary() {
  if (state.libraryDocId && doc(state.libraryDocId)) {
    const box = el('div', { className: 'gap-detail' });
    box.append(el('div', { className: 'gapcard-row lib-back' },
      button('← Library', () => { state.libraryDocId = null; changed('right'); }, 'link-btn'),
      el('span', { className: 'muted small', text: 'Not linked to a gap' }),
    ));
    box.append(renderDocPane(state.libraryDocId, null));
    return box;
  }

  const wrap = el('div', { className: 'library', dataset: { scrollKey: 'library' } });
  const input = el('input', {
    type: 'search',
    className: 'lib-filter',
    placeholder: 'Filter by title or words in the text…',
    value: state.libraryFilter,
    attrs: { 'aria-label': 'Filter documents' },
  });
  const list = el('div', { className: 'lib-list' });
  const draw = () => {
    const q = input.value.trim().toLowerCase();
    list.textContent = '';
    const groups = new Map();
    for (const d of state.caseData.documents) {
      let hits = 0;
      if (q) {
        hits = d.paragraphs.filter((p) => p.toLowerCase().includes(q)).length;
        if (!hits && !d.title.toLowerCase().includes(q)) continue;
      }
      if (!groups.has(d.kind)) groups.set(d.kind, []);
      groups.get(d.kind).push([d, hits]);
    }
    if (!groups.size) list.append(el('p', { className: 'muted', text: 'No documents match.' }));
    for (const [kind, docs] of groups) {
      list.append(el('div', { className: 'lib-kind', text: kind }));
      for (const [d, hits] of docs) {
        const threadLen = (state.threads[threadKey({ docId: d.id })] || []).filter((m) => m.role === 'user').length;
        list.append(el('button', {
          type: 'button',
          className: 'lib-item',
          onClick: () => { state.libraryDocId = d.id; log('doc_opened', { docId: d.id, gapId: null }); changed('right'); },
        },
        el('span', { className: 'lib-title', text: d.title }),
        // Paragraph counts were dropped: readers took them for a rating of importance.
        el('span', { className: 'lib-meta' },
          [hits ? plural(hits, 'match', 'matches') : '', threadLen ? `${plural(threadLen, 'question')} asked` : ''].filter(Boolean).join(' · ')),
        ));
      }
    }
  };
  input.addEventListener('input', () => { state.libraryFilter = input.value; draw(); });
  draw();
  wrap.append(
    el('p', { className: 'muted small', text: `Every document available to you as ${state.caseData.role.name}. Open one to read it and ask about it.` }),
    input, list,
  );
  return wrap;
}

// ============================================================ doc + chat pane

function renderDocPane(docId, focus) {
  const d = doc(docId);
  const pane = el('div', { className: 'docpane' });
  if (!d) {
    pane.append(el('p', { className: 'muted', text: 'This document is not available to your role.' }));
    return pane;
  }
  const key = threadKey({ gapId: focus?.id, docId });
  const cited = new Set((state.threads[key] || []).flatMap((m) => m.cites || []));
  // The paragraphs of this document that bear on the passage, shown in its colour.
  const relevant = new Set((focus?.evidence || []).filter((c) => c.docId === docId).map((c) => c.paragraph));

  const scroll = el('div', { className: 'doc-scroll', tabIndex: 0, attrs: { 'aria-label': 'Document text' }, dataset: { scrollKey: `doc:${docId}` } });
  d.paragraphs.forEach((text, i) => {
    const n = i + 1;
    scroll.append(el('div', {
      className: 'doc-p' + (cited.has(n) ? ' cited' : '') + (relevant.has(n) ? ` hl v-${focus.kind}` : ''),
      id: `para-${n}`,
    },
    el('span', { className: 'pn', text: `¶${n}` }),
    el('span', { className: text.includes(' | ') ? 'doc-row' : '', text }),
    ));
  });
  // Open the document at its first relevant paragraph.
  const scrollKey = `${focus?.id}:${docId}`;
  if (relevant.size && !scrolledTo.has(scrollKey)) {
    scrolledTo.add(scrollKey);
    requestAnimationFrame(() => {
      const first = $('.doc-p.hl', scroll);
      if (first && scroll.isConnected) scroll.scrollTop = Math.max(0, first.offsetTop - 6);
    });
  }
  pane.append(el('section', { className: 'docbox' },
    el('header', { className: 'doc-head' },
      el('div', { className: 'doc-type', text: d.kind }),
      el('div', { className: 'doc-title', text: d.title }),
      relevant.size
        ? el('div', { className: `doc-hl-note v-${focus.kind}`, text: `${plural(relevant.size, ...(HIGHLIGHT_NOTE[focus.basis] || ['relevant paragraph']))} highlighted` })
        : focus
          ? el('div', { className: 'doc-hl-note none', text: focus.basis === 'no_reliable_evidence'
            ? 'Suggested background: no paragraph settles this passage, but this document covers the topic.'
            : 'Suggested background: no specific paragraph highlighted.' })
          : null,
    ),
    scroll,
  ));
  pane.append(renderSplit(pane, Boolean(focus) && !chatOpen.has(focus.id)));
  pane.append(renderChat({ scope: 'doc', key, docId, gap: focus }));
  applyShare(pane, readShare());
  return pane;
}

// The document and its chat share the pane. A handle between them moves the border; the share is
// remembered in this browser. By default the chat gets the larger part, so answers have room.
const SHARE_KEY = 'sparring-partner:doc-share';
const DEFAULT_SHARE = 0.4; // the document's part of the pane
const MIN_DOC = 90, MIN_CHAT = 150;

function readShare() {
  try { const v = Number(localStorage.getItem(SHARE_KEY)); return v > 0 && v < 1 ? v : DEFAULT_SHARE; } catch { return DEFAULT_SHARE; }
}
function saveShare(v) {
  try { if (v === null) localStorage.removeItem(SHARE_KEY); else localStorage.setItem(SHARE_KEY, String(v)); } catch { /* ignore */ }
}
function applyShare(pane, share) {
  pane.style.setProperty('--doc-grow', String(share));
  pane.style.setProperty('--chat-grow', String(1 - share));
}

function renderSplit(pane, folded) {
  const bar = el('div', {
    className: 'pane-split',
    tabIndex: folded ? -1 : 0,
    title: 'Drag to give the document or the chat more room · double-click to reset',
    attrs: { role: 'separator', 'aria-orientation': 'horizontal', 'aria-label': 'Resize the document and the chat' },
  });
  const parts = () => [$('.docbox', pane), $('.chatbox', pane)];
  /** The share that puts the border at `y` (client pixels), kept within the minimum sizes. */
  const shareAt = (y) => {
    const [d, c] = parts();
    const top = d.getBoundingClientRect().top;
    const total = d.offsetHeight + c.offsetHeight;
    // The stylesheet's minimum heights (larger when the columns are stacked) are the real limits.
    const minDoc = Math.max(MIN_DOC, parseFloat(getComputedStyle(d).minHeight) || 0);
    const minChat = Math.max(MIN_CHAT, parseFloat(getComputedStyle(c).minHeight) || 0);
    if (total <= minDoc + minChat) return readShare();
    return Math.min(1 - minChat / total, Math.max(minDoc / total, (y - top) / total));
  };
  let dragging = false;
  bar.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    dragging = true;
    try { bar.setPointerCapture(e.pointerId); } catch { /* synthetic event */ }
    bar.classList.add('dragging');
    document.body.classList.add('resizing-rows');
  });
  bar.addEventListener('pointermove', (e) => { if (dragging) applyShare(pane, shareAt(e.clientY)); });
  const finish = () => {
    if (!dragging) return;
    dragging = false;
    bar.classList.remove('dragging');
    document.body.classList.remove('resizing-rows');
    const share = Number(pane.style.getPropertyValue('--doc-grow'));
    saveShare(Math.round(share * 1000) / 1000);
    log('layout', { docShare: share });
  };
  bar.addEventListener('pointerup', finish);
  bar.addEventListener('pointercancel', finish);
  bar.addEventListener('dblclick', () => { saveShare(null); applyShare(pane, DEFAULT_SHARE); });
  bar.addEventListener('keydown', (e) => {
    if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
    e.preventDefault();
    const [d] = parts();
    const y = d.getBoundingClientRect().bottom + (e.key === 'ArrowUp' ? -24 : 24);
    const share = shareAt(y);
    applyShare(pane, share);
    saveShare(share);
  });
  return bar;
}

function renderCaseChat() {
  const box = el('div', { className: 'casechat' });
  box.append(el('div', { className: 'intro compact' },
    el('h3', { text: 'Ask across all your documents' }),
    el('p', { text: 'For questions that are not about one passage: answers cite paragraphs from any document you can see.' }),
  ));
  box.append(renderChat({ scope: 'case', key: 'case' }));
  return box;
}

// ===================================================================== chat

function renderChat(ctx) {
  const box = el('section', { className: 'chatbox' + (ctx.scope === 'case' ? ' tall' : ''), dataset: { key: ctx.key } });
  const label = ctx.scope === 'case'
    ? el('span', {}, el('b', { text: 'Case chat' }), ' · all documents')
    : el('span', {}, el('b', { text: 'Rabbit Hole' }), ' · this document only');
  box.append(el('div', { className: 'chat-head' }, label));
  box.append(el('div', { className: 'msgs', attrs: { 'aria-live': 'polite' } }));
  box.append(el('div', { className: 'chips' }));
  const input = el('input', {
    type: 'text',
    placeholder: ctx.scope === 'case' ? 'Ask anything about the case…' : 'Rabbit Hole: ask about this document…',
    attrs: { 'aria-label': ctx.scope === 'case' ? 'Your question' : 'Rabbit Hole: your question' },
  });
  // In a gap's view the chat starts as this one line; clicking into it opens the conversation.
  input.addEventListener('focus', () => {
    const root = box.closest('.gap-detail.has-desc');
    if (root && ctx.gap && !root.classList.contains('chat-open')) setChatOpen(root, ctx.gap.id, true);
  });
  box.append(el('form', {
    className: 'composer',
    onSubmit: (e) => { e.preventDefault(); const v = input.value.trim(); if (v) { input.value = ''; ask(ctx, v); } },
  }, input, el('button', { type: 'submit', text: 'Ask' })));
  fillChat(box, ctx);
  return box;
}

/** Re-render the messages and suggestions of a visible chat without touching its input. */
export function refreshThread(key) {
  const box = $(`.chatbox[data-key="${CSS.escape(key)}"]`);
  if (!box) return;
  const [gapPart, docId] = key === 'case' ? [null, null] : key.split('::');
  const gap = gapPart && gapPart !== 'library' ? gapById(gapPart) : null;
  fillChat(box, { scope: key === 'case' ? 'case' : 'doc', key, docId, gap });
  // Keep the "cited" paragraph markers in sync with the conversation.
  if (docId) {
    const cited = new Set((state.threads[key] || []).flatMap((m) => m.cites || []));
    for (const p of $$('.doc-p', box.parentElement)) p.classList.toggle('cited', cited.has(Number(p.id.slice(5))));
  }
}

function fillChat(box, ctx) {
  const msgsEl = $('.msgs', box);
  const chipsEl = $('.chips', box);
  const msgs = state.threads[ctx.key] || [];
  msgsEl.textContent = '';
  if (!msgs.length) {
    msgsEl.append(el('p', { className: 'muted small empty-chat', text: ctx.scope === 'case'
      ? 'Ask a question, or start with a suggestion below.'
      : 'Ask about this document. Answers stay in this chat and do not mix with other documents.' }));
  }
  for (const m of msgs) msgsEl.append(renderMessage(m, ctx));
  msgsEl.scrollTop = msgsEl.scrollHeight;

  chipsEl.textContent = '';
  if (ctx.scope !== 'case') return; // the Rabbit Hole offers no suggested questions
  const asked = new Set(msgs.filter((m) => m.qaId).map((m) => m.qaId));
  const askedText = new Set(msgs.filter((m) => m.role === 'user').map((m) => m.text.toLowerCase()));
  const last = [...msgs].reverse().find((m) => m.role === 'assistant' && !m.pending);
  const suggestions = engine.suggestionsForCase(asked).map((s) => s.q);
  const follow = (last?.followUps || []).map(say);
  for (const q of [...follow, ...suggestions].filter((q) => !askedText.has(q.toLowerCase())).slice(0, 4)) {
    chipsEl.append(button(q, () => ask(ctx, q)));
  }
}

function renderMessage(m, ctx) {
  if (m.role === 'user') return el('div', { className: 'msg user', text: m.text });
  const node = el('div', { className: 'msg ai' }, el('div', { className: 'who', text: '✦ AI' }));
  if (m.pending) {
    node.append(el('span', { className: 'typing', text: ctx.scope === 'case' ? 'Searching your documents…' : 'Reading the document…' }));
    return node;
  }
  if (m.error) {
    node.classList.add('err');
    node.append(el('span', { text: `Something went wrong: ${m.error}` }));
    return node;
  }
  node.append(el('div', { className: 'msg-text', text: say(m.text) }));

  if (m.cites?.length) {
    const cs = el('div', { className: 'cites' }, 'Source: ');
    for (const n of m.cites) cs.append(button(`¶${n}`, () => flashParagraph(n, $(`.chatbox[data-key="${CSS.escape(ctx.key)}"]`)?.parentElement), 'cite'));
    node.append(cs);
  }
  if (m.citations?.length) {
    const cs = el('div', { className: 'cites' }, 'Sources: ');
    for (const c of m.citations) {
      const d = doc(c.docId);
      if (!d) continue;
      cs.append(button(`${d.title} ¶${c.paragraph}`, () => openInLibrary(c.docId, c.paragraph), 'cite', { title: d.title }));
    }
    node.append(cs);
  }
  return node;
}

async function ask(ctx, question) {
  const msgs = thread(ctx.key);
  const history = msgs.slice();
  msgs.push({ id: uid('m'), role: 'user', text: question });
  const pending = { id: uid('m'), role: 'assistant', pending: true };
  msgs.push(pending);
  refreshThread(ctx.key);
  log('question_asked', { scope: ctx.scope, docId: ctx.docId || null, gapId: ctx.gap?.id || null, question });
  try {
    const notes = readNotes();
    const r = ctx.scope === 'case'
      ? await engine.askCase({ question, history, notes })
      : await engine.askDocument({ docId: ctx.docId, gap: ctx.gap, question, history, notes });
    Object.assign(pending, {
      pending: false,
      text: r.text,
      cites: r.cites || [],
      citations: r.citations || [],
      passagesOnly: Boolean(r.passagesOnly),
      followUps: r.followUps || [],
      qaId: r.qaId || null,
    });
    log('answer_received', { scope: ctx.scope, qaId: r.qaId || null });
    // What the answer established goes to the worksheet (in the background, grounded in what it cites).
    if (!r.passagesOnly) {
      feedWorksheet([{
        kind: 'answer',
        question,
        text: r.text,
        citations: ctx.scope === 'case'
          ? (r.citations || [])
          : (r.cites || []).map((n) => ({ docId: ctx.docId, paragraph: n })),
      }]);
    }
  } catch (err) {
    pending.pending = false;
    pending.error = err.message;
    log('error', { where: 'chat', message: err.message });
  }
  refreshThread(ctx.key);
  changed('leftStale');
}

// ================================================================ navigation

export function flashParagraph(n, root = document) {
  const p = $(`#para-${n}`, root || document);
  if (!p) return;
  p.scrollIntoView({ behavior: 'smooth', block: 'center' });
  flash(p);
}

/** Open a document in the Library tab and highlight a paragraph. */
export function openInLibrary(docId, paragraph) {
  if (!doc(docId)) return;
  state.rightTab = 'library';
  state.libraryDocId = docId;
  log('doc_opened', { docId, gapId: null, via: 'citation' });
  changed('right');
  if (paragraph) requestAnimationFrame(() => flashParagraph(paragraph, $('#src-body')));
}
