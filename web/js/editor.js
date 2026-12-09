// Your strategy notes (centre column): a plain contenteditable for free-flow notes. The AI never
// writes here; it only adds highlights that point at passages worth checking:
//   green  = the documents support it      (span.supported)
//   red    = the documents contradict it   (mark[data-verdict="contradicted"])
//   amber  = the documents leave it open   (mark[data-verdict="uncertain"])

import * as engine from './engine.js?v=0.5.2';
import { feedWorksheet } from './synthesis.js?v=0.5.2';
import { changed, doc, gapById, log, renumberGaps, state } from './store.js?v=0.5.2';
import {
  $, $$, BARE_BULLET, LEGACY_LABELS, SCAFFOLD_LABELS, UNSURE_LABEL, debounce, el, escapeHTML, normalize, plural, stripScaffold, uid,
} from './util.js?v=0.5.2';

const editor = () => $('#editor');
let onSelectGap = () => {};
let onSelectSupport = () => {};
let onFirstGaps = () => {};

export function initEditor({ selectGap, selectSupport, firstGaps }) {
  onSelectGap = selectGap;
  if (selectSupport) onSelectSupport = selectSupport;
  if (firstGaps) onFirstGaps = firstGaps;
  const ed = editor();
  try { document.execCommand('defaultParagraphSeparator', false, 'p'); } catch { /* old browsers */ }

  ed.addEventListener('beforeinput', (e) => {
    // The notes are plain text; only the starter questions are bold. No bold, italic or underline.
    if (e.inputType.startsWith('format')) { e.preventDefault(); return; }
    // Text and new lines typed at the edge of a highlight belong outside it.
    if (e.inputType.startsWith('insert')) escapeMarkEdge();
  });
  ed.addEventListener('input', (e) => {
    tidyMarks(e.inputType || '');
    tidyFormatting();
    const pruned = pruneHighlights();
    updatePlaceholder();
    persist();
    if (pruned) changed('right');
    if (state.gaps.length) setStatus('Edited · press “Find gaps” to re-check');
  });
  ed.addEventListener('paste', (e) => {
    e.preventDefault();
    const text = (e.clipboardData || window.clipboardData).getData('text/plain');
    document.execCommand('insertText', false, text);
  });
  ed.addEventListener('click', (e) => {
    // The click that ends a drag-selection is not a request to open a card.
    const picked = window.getSelection();
    if (picked && !picked.isCollapsed && ed.contains(picked.anchorNode)) return;
    // Highlights can nest (a narrow one inside a wider one); the innermost is the one clicked.
    const hit = e.target.closest('mark[data-gap], span.supported[data-support]');
    if (!hit) return;
    if (hit.matches('mark')) onSelectGap(hit.dataset.gap); else onSelectSupport(hit.dataset.support);
  });
  ed.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); findGaps(); }
  });
  $('#find-gaps').addEventListener('click', findGaps);
}

const persist = debounce(() => {
  state.notesHTML = editor().innerHTML;
  changed('leftStale');
}, 400);

export function setStatus(text, tone = '') {
  const s = $('#status');
  s.textContent = text;
  s.dataset.tone = tone;
}

// ---------------------------------------------------------------- content

export function loadNotes() {
  const ed = editor();
  if (state.notesHTML) {
    ed.innerHTML = withCurrentQuestions(state.notesHTML);
  } else {
    const text = state.caseData.role.starter_notes || '';
    // One Enter is one new line, so paragraphs of the starter notes are separated by an empty line, as typed.
    ed.innerHTML = SCAFFOLD_HTML + text
      .split(/\n\s*\n/)
      .filter((p) => p.trim())
      .map((p) => `<p>${escapeHTML(p.trim()).replace(/\n/g, '<br>')}</p>`)
      .join('<p><br></p>');
    state.notesHTML = ed.innerHTML;
  }
  syncMarks();
  if (pruneHighlights()) { renumberGaps(); refreshBadges(); }
  state.notesHTML = ed.innerHTML;
  setStatus('');
  updatePlaceholder();
}

// Pre-filled questions: real content (they stay once the writer starts), not a placeholder. Each is
// a bold line followed by a "- " to start a list of answers, and an empty line before the next
// question. Everything else in the notes is not bold.
const SCAFFOLD_HTML = SCAFFOLD_LABELS.map((q) => `<p><b>${escapeHTML(q)}</b></p><p>-&nbsp;</p><p><br></p>`).join('');

/** Notes saved with the earlier wording of the questions get the current wording. */
function withCurrentQuestions(html) {
  let out = LEGACY_LABELS.reduce((h, [old, now]) => h.split(`<b>${escapeHTML(old)}</b>`).join(`<b>${escapeHTML(now)}</b>`), html);
  // Notes saved before the "unsure" question existed get it, just above the plan question.
  const plan = `<p><b>${escapeHTML(SCAFFOLD_LABELS[3])}</b></p>`;
  if (!out.includes(`<b>${escapeHTML(UNSURE_LABEL)}</b>`) && out.includes(plan)) {
    out = out.replace(plan, `<p><b>${escapeHTML(UNSURE_LABEL)}</b></p><p>-&nbsp;</p><p><br></p>${plan}`);
  }
  return out;
}

/** True while the writer has written nothing beyond the pre-filled questions. */
export function isBlank(text = readNotes()) {
  return !stripScaffold(text);
}

// The hint shows only while there is nothing but the questions, and goes with the first character.
function updatePlaceholder() {
  editor().classList.toggle('is-empty', isBlank());
}

/** The notes as plain text, paragraphs separated by blank lines. */
export function readNotes() {
  const ed = editor();
  const BLOCK = /^(P|DIV|UL|OL|H[1-6]|BLOCKQUOTE)$/;
  const out = [];
  let loose = ''; // text typed straight into the editor, outside any paragraph
  const flush = () => { if (loose.trim()) out.push(loose.trim()); loose = ''; };
  for (const node of ed.childNodes) {
    if (node.nodeType === 1 && BLOCK.test(node.tagName)) {
      flush();
      const t = node.innerText.trim();
      if (t && !BARE_BULLET.test(t)) out.push(t); // an unused "-" is not part of the notes
    } else if (node.nodeType === 3) loose += node.data;
    else if (node.nodeType === 1) loose += node.tagName === 'BR' ? '\n' : node.textContent;
  }
  flush();
  return out.join('\n\n').replace(/\u200b/g, '').replace(/\u00a0/g, ' ').replace(/\n{3,}/g, '\n\n').trim();
}

// ---------------------------------------------------------------- marks

/**
 * Locate `quote` in the editor's text nodes. Returns [{node, start, end}] segments or null; the
 * array also carries `range`, the match's [start, end) in the editor's text, for overlap checks.
 */
function locate(quote, root = editor()) {
  const chars = []; // [node, offset] per character, null for block boundaries
  let full = '';
  let lastBlock = null;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const block = node.parentElement.closest('p, div, li, h1, h2, h3') || root;
    if (lastBlock && block !== lastBlock) { full += '\n'; chars.push(null); }
    lastBlock = block;
    for (let i = 0; i < node.data.length; i++) {
      if (node.data[i] === ZWSP) continue; // hidden caret-room characters are not text
      full += node.data[i];
      chars.push([node, i]);
    }
  }
  const esc = (t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/'/g, "['\u2019]").replace(/"/g, '["\u201c\u201d]');
  // Words are separated by spaces. Only where the text marks a split highlight (SPLIT, see
  // markedText) may the match run over a line break; a quote never spills into the next paragraph.
  const parts = String(quote).split(SPLIT).map((s) => normalize(s).split(' ').filter(Boolean)).filter((p) => p.length);
  if (!parts.length) return null;
  const re = new RegExp(parts.map((p) => p.map(esc).join('[ \\t\\u00a0]+')).join('[\\s\\u00a0]+'), 'i');
  const m = re.exec(full);
  if (!m) return null;
  const segments = [];
  for (let i = m.index; i < m.index + m[0].length; i++) {
    const c = chars[i];
    if (!c) continue;
    const [node, off] = c;
    const last = segments[segments.length - 1];
    if (last && last.node === node && last.end === off) last.end = off + 1;
    else segments.push({ node, start: off, end: off + 1 });
  }
  segments.range = [m.index, m.index + m[0].length];
  return segments;
}

// A highlight must not swallow what is typed next to it. Chrome extends an inline element when you
// type at its edge, and clones it into the new line when you press Enter, so before an insertion we
// move the caret just outside the highlight; afterwards empty clones and repeated badges are tidied.
// The number badge is drawn by CSS, so the caret could never stand behind it: each numbered
// highlight is followed by a zero-width character that gives the caret somewhere to go.

const ZWSP = '​';
const EDGE = 'mark[data-gap], span.supported';

function escapeMarkEdge() {
  const sel = window.getSelection();
  if (!sel.rangeCount || !sel.isCollapsed || !editor().contains(sel.anchorNode)) return;
  const origin = sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement;
  const mark = origin && origin.closest(EDGE);
  if (!mark) return;
  const edge = (side) => {
    const r = document.createRange();
    r.selectNodeContents(mark);
    if (side === 'end') r.setStart(sel.anchorNode, sel.anchorOffset);
    else r.setEnd(sel.anchorNode, sel.anchorOffset);
    return r.toString() === '';
  };
  const atEnd = edge('end');
  if (!atEnd && !edge('start')) return; // inside the passage: editing it is the point
  const sibling = atEnd ? mark.nextSibling : mark.previousSibling;
  let target = sibling && sibling.nodeType === 3 ? sibling : null;
  if (!target) {
    target = document.createTextNode(ZWSP);
    if (atEnd) mark.after(target); else mark.before(target);
  }
  sel.collapse(target, atEnd ? (target.data.startsWith(ZWSP) ? 1 : 0) : target.data.length);
}

/** Put a hidden character behind every numbered highlight so the caret can stand after its badge. */
function ensureCaretRoom() {
  for (const mark of $$('mark[data-n]', editor())) {
    const next = mark.nextSibling;
    if (!(next && next.nodeType === 3 && next.data.startsWith(ZWSP))) mark.after(document.createTextNode(ZWSP));
  }
}

// Runs after every edit. It never moves the caret: restoring it by character offset used to throw
// it back to the end of the previous line after Enter.
function tidyMarks(inputType = '') {
  const ed = editor();
  for (const m of $$('mark[data-gap]', ed)) {
    if (!m.textContent) m.replaceWith(...m.childNodes); // empty clone left by Enter
  }
  refreshBadges();
  // A green passage the writer has rewritten is no longer known to be supported.
  for (const span of $$('span.supported', ed)) {
    if (!span.textContent) span.replaceWith(...span.childNodes);
    else if (span.textContent !== span.dataset.orig) {
      span.classList.remove('supported', 'selected');
      for (const a of ['title', 'data-support', 'data-orig']) span.removeAttribute(a);
    }
  }
  sweepCaretRoom();
  // Not while deleting: a Backspace that removes the hidden character must not be undone.
  if (!inputType.startsWith('delete')) ensureCaretRoom();
}

/** Hidden caret-room characters belong right behind a numbered highlight; any others are leftovers. */
function sweepCaretRoom() {
  const walker = document.createTreeWalker(editor(), NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walker.nextNode()) if (walker.currentNode.data.includes(ZWSP)) nodes.push(walker.currentNode);
  for (const node of nodes) {
    const prev = node.previousSibling;
    const keepFirst = prev && prev.nodeType === 1 && prev.matches('mark[data-n]');
    for (let i = node.data.length - 1; i >= 0; i--) {
      if (node.data[i] === ZWSP && !(keepFirst && i === 0)) node.deleteData(i, 1); // keeps the caret where it was
    }
  }
}

/** Only the last piece of a split highlight carries the number badge, and it carries the current number. */
function refreshBadges() {
  const pieces = new Map();
  for (const m of $$('mark[data-gap]', editor())) {
    if (!pieces.has(m.dataset.gap)) pieces.set(m.dataset.gap, []);
    pieces.get(m.dataset.gap).push(m);
  }
  for (const [id, list] of pieces) {
    list.forEach((m) => m.removeAttribute('data-n'));
    const gap = gapById(id);
    if (gap) list[list.length - 1].dataset.n = gap.n;
  }
}

// ----------------------------------------------------------- plain text only

const QUESTIONS = SCAFFOLD_LABELS.map(normalize); // normalised, so typographic quotes compare equal
const isQuestion = (node) => QUESTIONS.includes(normalize(node.textContent.replace(/\u200b/g, '')));
const blockOf = (node) => (node.nodeType === 1 ? node : node.parentElement)?.closest('p, div, li');

/**
 * The notes are plain text; only the starter questions are bold. Chrome carries bold into the line
 * after a question, and copies a highlight's colour onto text typed over it as an inline-styled
 * span. After every edit that kind of formatting is taken off again, so a highlight that has gone
 * leaves nothing behind.
 */
function tidyFormatting() {
  const ed = editor();
  const unwrapList = [
    ...$$('b, strong', ed).filter((n) => !isQuestion(n)),
    ...$$('span, font', ed).filter((n) => !n.classList.contains('supported') && !n.dataset.support),
  ];
  const styled = $$('[style]', ed);
  if (!unwrapList.length && !styled.length) return;
  const sel = window.getSelection();
  const inside = sel.rangeCount && ed.contains(sel.anchorNode);
  const caret = inside ? saveCaret() : null;
  const block = inside ? blockOf(sel.anchorNode) : null;
  for (const n of styled) n.removeAttribute('style');
  for (const n of unwrapList) {
    const parent = n.parentNode;
    if (!parent) continue;
    n.replaceWith(...n.childNodes);
    parent.normalize();
  }
  if (caret) restoreCaret(caret);
  else if (block && ed.contains(block)) sel.collapse(block, 0);
}

function marksFor(gapId) {
  return $$(`mark[data-gap="${gapId}"]`, editor());
}

/** Wrap each located segment of a gap's passage in a highlight. */
function wrapSegments(gap, segments) {
  if (!segments) return false;
  segments.forEach((seg, i) => {
    const range = document.createRange();
    range.setStart(seg.node, seg.start);
    range.setEnd(seg.node, seg.end);
    const mark = el('mark', { dataset: { gap: gap.id, verdict: gap.verdict } });
    if (i === segments.length - 1) mark.dataset.n = gap.n;
    mark.title = gap.question || gap.title;
    try { range.surroundContents(mark); } catch { /* range crosses an element; skip segment */ }
  });
  return true;
}

/**
 * Highlight a gap's passage. Highlights may nest, and the narrower one must end up innermost so it
 * shows on top and is the one a click reaches: gaps already highlighted inside this passage are
 * lifted out, this one is wrapped, and they are put back.
 */
function wrap(gap) {
  const first = locate(gap.quote);
  if (!first) return false;
  const [a, b] = first.range;
  const inner = state.gaps
    .filter((g) => g.id !== gap.id && marksFor(g.id).length)
    .map((g) => ({ g, text: markedText(g.id) }))
    .filter(({ text }) => {
      const r = locate(text)?.range;
      return r && r[0] >= a && r[1] <= b && r[1] - r[0] < b - a;
    });
  // Green passages inside this one are lifted out the same way, so each green ends up on top of the gap.
  const greens = state.supported.filter((sp) => {
    const r = locate(sp.quote)?.range;
    return r && r[0] >= a && r[1] <= b && r[1] - r[0] < b - a && $(`span[data-support="${sp.id}"]`, editor());
  });
  for (const { g } of inner) unwrap(g.id);
  for (const sp of greens) unwrapGreen(sp.id);
  wrapSegments(gap, locate(gap.quote));
  for (const { g, text } of inner) wrapSegments(g, locate(text));
  for (const sp of greens) wrapGreen(sp);
  return true;
}

/** Take a gap's highlight off completely, including the hidden caret character behind its badge. */
function unwrap(gapId) {
  for (const mark of marksFor(gapId)) {
    const parent = mark.parentNode;
    const next = mark.nextSibling;
    if (mark.dataset.n && next && next.nodeType === 3 && next.data.startsWith(ZWSP)) next.data = next.data.slice(1);
    while (mark.firstChild) parent.insertBefore(mark.firstChild, mark);
    mark.remove();
    parent.normalize();
  }
}

/** The text a gap's highlight covers right now (the writer may have edited it). */
function markedText(gapId) {
  let out = '', lastBlock = null;
  for (const m of marksFor(gapId)) {
    const block = blockOf(m);
    if (lastBlock && block !== lastBlock) out += SPLIT; // split over two lines: keep the words apart
    out += m.textContent;
    lastBlock = block;
  }
  return out.replace(/\u200b/g, '');
}

/** Joins the pieces of a highlight that Enter split over two lines (a paragraph separator). */
const SPLIT = '\u2029';

/** A range's text, with line breaks (<br>) as new lines and hidden caret characters left out. */
function textWithBreaks(range) {
  const frag = range.cloneContents();
  for (const br of frag.querySelectorAll('br')) br.replaceWith('\n');
  return frag.textContent.replace(/\u200b/g, '');
}

/**
 * The sentence a gap's highlight sits in, and the one after it on the same line. Text typed at the
 * edge of a highlight goes outside it (so it does not swallow new writing), so a writer who qualifies
 * a flagged passage ("possibly ...", "... (need to check)") changes the sentence, not the highlight.
 * Comparing sentences catches that, without re-checking every other gap in the same paragraph.
 */
function sentenceAround(gapId, { next = true } = {}) {
  const marks = marksFor(gapId);
  if (!marks.length) return '';
  const first = marks[0], last = marks[marks.length - 1];
  const startBlock = blockOf(first) || editor(), endBlock = blockOf(last) || editor();
  const before = document.createRange();
  before.setStart(startBlock, 0);
  before.setEndBefore(first);
  const after = document.createRange();
  after.setStartAfter(last);
  after.setEnd(endBlock, endBlock.childNodes.length);
  let b = textWithBreaks(before), a = textWithBreaks(after);
  const end = [...b.matchAll(/[.!?](?=\s)|\n/g)].pop(); // the previous sentence ends here
  if (end) b = b.slice(end.index + 1);
  // ...and runs to the end of the next sentence on the same line, since a qualification is often
  // added as a sentence of its own ("... in food. Not sure, need to check.").
  const ends = [...a.matchAll(/[.!?](?=\s|$)|\n/g)];
  const lineEnd = ends.findIndex((m) => m[0] === '\n');
  const want = next ? (/[.!?]\s*$/.test(markedText(gapId)) ? 0 : 1) : -1; // -1: up to the end of its own sentence
  const stop = ends[lineEnd === -1 ? Math.min(want, ends.length - 1) : Math.min(want, lineEnd)];
  if (want === -1) {
    const own = /[.!?]\s*$/.test(markedText(gapId)) ? null : ends[0];
    a = own ? a.slice(0, own.index + 1) : (/[.!?]\s*$/.test(markedText(gapId)) ? '' : a);
  } else if (stop) a = a.slice(0, stop.index + 1);
  return normalize(b + markedText(gapId) + a);
}

/**
 * Drop what no longer has text behind it: a gap whose highlight is gone (the writer deleted the
 * passage) and a green passage that was rewritten or deleted. Returns whether anything went.
 */
function pruneHighlights() {
  const before = state.gaps.length + state.supported.length;
  const gone = state.gaps.filter((g) => !marksFor(g.id).length);
  if (gone.length) {
    for (const g of gone) log('gap_removed', { gapId: g.id, n: g.n, reason: 'text deleted' });
    state.gaps = state.gaps.filter((g) => !gone.includes(g));
    renumberGaps();
    refreshBadges();
  }
  // A green passage stays while its text is as it was: drawn on the text, or hidden under a gap's highlight.
  state.supported = state.supported.filter((s) => $(`span.supported[data-support="${s.id}"]`, editor()) || coveredByGap(s));
  if (state.selectedGapId && !gapById(state.selectedGapId)) state.selectedGapId = null;
  if (state.selectedSupportId && !state.supported.some((s) => s.id === state.selectedSupportId)) state.selectedSupportId = null;
  return before !== state.gaps.length + state.supported.length;
}

// ------------------------------------------------- passages the documents support

function supportTitle(item) {
  const refs = (item.citations || [])
    .map((c) => { const d = doc(c.docId); return d ? `${d.title} ¶${c.paragraph}` : null; })
    .filter(Boolean);
  return 'Supported by the documents. Click to see where.' + (refs.length ? ` (${refs.join('; ')})` : '');
}

/**
 * Add newly found passages the documents confirm. Greens already there stay: like a gap, a green
 * lasts until its text is edited, whatever the latest run of the support finder did or did not
 * return. A passage under a gap's highlight is kept too (the gap wins the highlight, see wrapGreen):
 * it stays in the list on the right and is referenced from the gap's card.
 */
function applySupported(items) {
  for (const item of items) {
    const entry = { id: uid('sup'), quote: item.quote, citations: item.citations || [] };
    if (wrapGreen(entry) || coveredByGap(entry)) state.supported.push(entry);
  }
}

/**
 * Highlight one green passage in the notes; returns whether anything was drawn. Green may sit inside
 * a wider gap's highlight (the supported clause shows on top), but the gap wins the highlight on the
 * same or less text: those parts are left to the gap.
 */
function wrapGreen(entry) {
  const segments = locate(entry.quote);
  if (!segments) return false;
  const title = supportTitle(entry);
  for (const seg of segments) {
    if (seg.node.parentElement.closest('span[data-support]')) continue;
    const mark = seg.node.parentElement.closest('mark[data-gap]');
    if (mark && markedText(mark.dataset.gap).length <= entry.quote.length) continue;
    const range = document.createRange();
    range.setStart(seg.node, seg.start);
    range.setEnd(seg.node, seg.end);
    const span = el('span', { className: 'supported', dataset: { support: entry.id, orig: seg.node.data.slice(seg.start, seg.end) } });
    span.title = title;
    try { range.surroundContents(span); } catch { /* range crosses an element; skip segment */ }
  }
  return Boolean($(`span.supported[data-support="${entry.id}"]`, editor()));
}

/** Take one green passage's highlight off the text (its entry in the list stays). */
function unwrapGreen(id) {
  for (const span of $$(`span[data-support="${id}"]`, editor())) {
    const parent = span.parentNode;
    while (span.firstChild) parent.insertBefore(span.firstChild, span);
    span.remove();
    parent.normalize();
  }
}

/** Where the existing green passages are in the notes. */
function greenRanges() {
  return state.supported.map((sp) => locate(sp.quote)?.range).filter(Boolean);
}

/** The range a gap's highlight covers in the notes. */
function gapRange(gap) {
  const text = markedText(gap.id);
  return text ? locate(text)?.range || null : null;
}

/** Is this green passage still in the notes as written, with a gap's highlight over it? */
function coveredByGap(entry) {
  const r = locate(entry.quote)?.range;
  return Boolean(r) && state.gaps.some((g) => { const gr = gapRange(g); return gr && overlap(r, gr); });
}

/** Draw any green passage that is in the list but not on the text (its gap has gone, for example). */
function ensureGreens() {
  for (const entry of state.supported) {
    if (!$(`span.supported[data-support="${entry.id}"]`, editor())) wrapGreen(entry);
  }
}

/**
 * The green passages that overlap a gap's passage, for the "also supported" line on its card:
 * [{entry, whole}], where `whole` means a green passage covers all of the gap's text.
 */
export function supportOverlapping(gapId) {
  const gap = gapById(gapId);
  const gr = gap && gapRange(gap);
  if (!gr) return [];
  const out = [];
  for (const entry of state.supported) {
    const r = locate(entry.quote)?.range;
    if (r && overlap(r, gr)) out.push({ entry, whole: insideRange(gr, r) });
  }
  return out;
}

/** The gaps that overlap a green passage, for the matching line on its card. */
export function gapsOverlapping(supportId) {
  const entry = state.supported.find((sp) => sp.id === supportId);
  const r = entry && locate(entry.quote)?.range;
  if (!r) return [];
  return state.gaps.filter((g) => { const gr = gapRange(g); return gr && overlap(r, gr); });
}

/** The passages from the support finder that are not already green (a green is never doubled). */
function freshGreens(passages) {
  const existing = greenRanges();
  const out = [];
  for (const item of passages) {
    const range = locate(item.quote)?.range;
    if (!range || [...existing, ...out.map((o) => o.range)].some((r) => overlap(range, r))) continue;
    out.push({ item, range });
  }
  return out;
}

/** Is the first match inside the second, give or take a few characters (a full stop, a space)? */
const insideRange = ([a, b], [c, d], slack = 3) => a >= c - slack && b <= d + slack;

/** Visible characters (hidden caret-room ones excluded) before a point in the editor. */
function visibleOffset(node, offset) {
  const pre = document.createRange();
  pre.selectNodeContents(editor());
  pre.setEnd(node, offset);
  return pre.toString().replace(/​/g, '').length;
}

/**
 * The selection as visible-character offsets {anchor, focus}, or null if it is not inside the
 * editor's text. Saved before the highlights are rewritten, so a caret or a selected passage
 * survives it.
 */
function saveCaret() {
  const sel = window.getSelection();
  const ed = editor();
  // A caret anchored on an element (an empty line) survives our edits as it is; restoring it by a
  // character offset would jump it back to the end of the previous line.
  if (!sel.rangeCount || !ed.contains(sel.anchorNode) || !ed.contains(sel.focusNode)) return null;
  if (sel.anchorNode.nodeType !== 3 || sel.focusNode.nodeType !== 3) return null;
  return { anchor: visibleOffset(sel.anchorNode, sel.anchorOffset), focus: visibleOffset(sel.focusNode, sel.focusOffset) };
}

/** The [text node, offset] at a visible-character offset. */
function pointAt(offset) {
  const walker = document.createTreeWalker(editor(), NodeFilter.SHOW_TEXT);
  let left = offset; // visible characters only, so hidden ones added meanwhile do not shift it
  while (walker.nextNode()) {
    const node = walker.currentNode;
    let seen = 0;
    for (let i = 0; i <= node.data.length; i++) {
      if (seen === left) return [node, i];
      if (i < node.data.length && node.data[i] !== ZWSP) seen++;
    }
    left -= seen;
  }
  return null;
}

function restoreCaret(saved) {
  if (!saved) return;
  const a = pointAt(saved.anchor);
  const f = saved.focus === saved.anchor ? a : pointAt(saved.focus);
  if (a && f) window.getSelection().setBaseAndExtent(a[0], a[1], f[0], f[1]);
}

/** Make the highlights match the gap list: its gaps marked, nothing else. */
export function syncMarks() {
  const caret = saveCaret();
  for (const mark of $$('mark[data-gap]', editor())) {
    if (!gapById(mark.dataset.gap)) unwrap(mark.dataset.gap);
  }
  // Widest first, so that narrower highlights nest inside wider ones.
  const missing = state.gaps.filter((g) => !marksFor(g.id).length).sort((x, y) => y.quote.length - x.quote.length);
  for (const gap of missing) wrap(gap);
  ensureGreens(); // a green that a gap had covered shows again once the gap is gone
  ensureCaretRoom();
  refreshBadges();
  for (const mark of $$('mark[data-gap]', editor())) {
    mark.dataset.verdict = gapById(mark.dataset.gap)?.verdict || 'uncertain';
    mark.classList.toggle('selected', mark.dataset.gap === state.selectedGapId);
  }
  for (const span of $$('span.supported', editor())) {
    span.classList.toggle('selected', span.dataset.support === state.selectedSupportId);
  }
  restoreCaret(caret);
  state.notesHTML = editor().innerHTML;
}

export function scrollToGap(gapId) {
  const mark = marksFor(gapId)[0];
  if (mark) mark.scrollIntoView({ behavior: 'smooth', block: 'center' });
}

export function scrollToSupport(id) {
  const span = $(`span.supported[data-support="${id}"]`, editor());
  if (span) { span.scrollIntoView({ behavior: 'smooth', block: 'center' }); return; }
  // Hidden under a gap's highlight: go to the text itself.
  const entry = state.supported.find((sp) => sp.id === id);
  const segments = entry && locate(entry.quote);
  if (segments?.length) segments[0].node.parentElement.scrollIntoView({ behavior: 'smooth', block: 'center' });
}

/** Select a phrase from the notes (used by the structured view's provenance links). */
export function revealPhrase(phrase) {
  const segments = phrase && locate(phrase);
  if (!segments) return false;
  const first = segments[0], last = segments[segments.length - 1];
  const range = document.createRange();
  range.setStart(first.node, first.start);
  range.setEnd(last.node, last.end);
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
  first.node.parentElement.scrollIntoView({ behavior: 'smooth', block: 'center' });
  return true;
}

// ---------------------------------------------------------------- finding gaps
//
// One button does both jobs: highlights whose passage was edited are re-checked (and disappear if
// the assumption is gone), and the whole text is read again for new passages worth examining.

let running = false;

export async function findGaps() {
  if (running) return;
  const notes = readNotes();
  if (isBlank(notes)) { setStatus('Write some notes first.', 'warn'); return; }
  running = true;
  log('find_gaps_requested', { chars: notes.length });
  const btn = $('#find-gaps');
  btn.disabled = true;
  const session = state.sessionId;
  setStatus(state.mode === 'live' ? 'Reading your notes against the case documents…' : 'Checking your notes…', 'busy');
  try {
    pruneHighlights(); // a passage the writer deleted takes its gap with it
    const live = state.mode === 'live';
    const aroundAtStart = Object.fromEntries(state.gaps.map((g) => [g.id, sentenceAround(g.id)]));
    const edited = editedGaps();
    // Live: the fresh analysis below decides what becomes of an edited highlight. The scripted demo has
    // no model, so it keeps a simple rule (a passage that is rewritten a lot counts as resolved).
    // (The demo can only judge a rewritten highlight; an edit around it changes nothing there.)
    const rechecked = live ? [] : await recheckEdited(edited.filter(([, , own]) => own), notes);
    if (state.sessionId !== session) return; // case, role or Reset changed mid-run
    const [rawFound, support] = await Promise.all([engine.findGaps(notes, activeIgnored().map((i) => i.text.replace(/\u2029/g, ' '))), engine.findSupported(notes)]);
    if (state.sessionId !== session) return;
    // Greens already there stay; only passages that are not green yet are added.
    const newGreens = freshGreens(support.passages);
    const ranges = [...greenRanges(), ...newGreens.map((g) => g.range)];
    const found = withoutUnsupportedClaims(rawFound, ranges);
    let resolved = 0, updated = 0, same = 0, fresh = found;
    for (const g of state.gaps) delete g.reanalysed; // "Updated after your edit" refers to the latest run only
    if (live) ({ resolved, updated, same, rest: fresh } = settleEdited(edited, found));
    else resolved = commitRechecks(rechecked);
    const added = commitNew(fresh);
    const covered = dropContradictedAmber(ranges);
    const first = !state.gapsChecked;
    state.gapsChecked = true;
    state.notesCheckedText = notes;
    renumberGaps();
    // A fresh check starts from the overview: nothing in focus, and the right-hand side showing the list.
    state.selectedGapId = null;
    state.selectedSupportId = null;
    state.rightTab = 'gaps';
    syncMarks();
    rememberSentences(aroundAtStart, new Set(edited.map(([g]) => g.id)));
    applySupported(newGreens.map((g) => g.item));
    // Passages the documents just confirmed go to the worksheet too (in the background).
    feedWorksheet(newGreens.map((g) => ({ kind: 'supported', text: g.item.quote, citations: g.item.citations })));
    const supportedCount = state.supported.length;
    state.notesHTML = editor().innerHTML;
    if (first && added.count) onFirstGaps(); // make room for the highlights
    const stillOpen = rechecked.filter(([gap, , r]) => !r.resolved && gapById(gap.id)).length + same;
    const green = supportedCount ? ` · ${supportedCount} supported by documents (green)` : '';
    const failed = support.error ? ` · could not check which passages the documents support (${support.error}); your green passages are unchanged` : '';
    const tone = support.error || (added.message && !state.gaps.length) ? 'warn' : resolved ? 'ok' : '';
    setStatus(summary({ added: added.count, resolved, stillOpen, updated, covered, message: added.message }) + green + failed, tone);
    changed('left', 'right');
  } catch (err) {
    setStatus(`Could not check notes: ${err.message}`, 'error');
    log('error', { where: 'find_gaps', message: err.message });
  } finally {
    running = false;
    btn.disabled = false;
  }
}

function summary({ added, resolved, stillOpen, updated, covered, message }) {
  const open = state.gaps.length;
  if (!open && !resolved && message) return message;
  const parts = [];
  if (resolved) parts.push(`${plural(resolved, 'gap')} resolved by your edit`);
  if (updated) parts.push(`${plural(updated, 'gap')} re-analysed after your edit`);
  if (covered) parts.push(`${plural(covered, 'gap')} removed: the documents support that passage`);
  if (stillOpen) parts.push(`${plural(stillOpen, 'edited passage')} still ${stillOpen === 1 ? 'rests' : 'rest'} on the assumption`);
  if (added) parts.push(`${plural(added, 'new gap')}`);
  parts.push(open ? `${open} open · click a highlight to examine it` : 'no open gaps');
  return parts.join(' · ');
}

/** Highlights whose text the writer has changed since they were created or last checked: [[gap, text]]. */
function editedGaps() {
  return state.gaps
    .map((gap) => {
      const text = markedText(gap.id);
      const own = Boolean(text) && normalize(text) !== normalize(gap.checkedText ?? gap.quote);
      const around = gap.around !== undefined && sentenceAround(gap.id) !== gap.around;
      const sentence = own || (gap.sentence !== undefined && sentenceAround(gap.id, { next: false }) !== gap.sentence);
      return [gap, text, own, own || around, sentence];
    })
    .filter(([, text, , edited]) => text && edited)
    .map(([gap, text, own, , sentence]) => [gap, text, own, sentence]);
}

/**
 * Remember the sentence each highlight sits in now, to notice edits around it before the next check.
 * `before` holds the sentences as they were when the run started: a gap the run did not deal with,
 * whose sentence the writer changed while the analysis was running, keeps its old baseline, so that
 * edit is still noticed next time.
 */
function rememberSentences(before = {}, settled = new Set()) {
  for (const g of state.gaps) {
    const now = sentenceAround(g.id);
    if (!settled.has(g.id) && g.id in before && before[g.id] !== now && g.around !== undefined) continue;
    g.around = now;
    g.sentence = sentenceAround(g.id, { next: false });
  }
}

/** Scripted demo only: ask whether each edited highlight still rests on its assumption. Changes no state. */
async function recheckEdited(edited, notes) {
  return Promise.all(edited.map(async ([gap, text]) => [gap, text, await engine.recheck(gap, text, notes)]));
}

/**
 * Live mode: what becomes of a highlight the writer has edited is decided by the fresh analysis,
 * which reads the whole notes against all the documents.
 *  - It raises the passage again: the old card is replaced by the new one (question, colour, finding,
 *    evidence) and the highlight moves to the new quote.
 *  - It does not raise it: the gap is resolved, and the highlight goes.
 * Gaps nobody edited are left as they are. Returns the fresh gaps that no edited highlight took over.
 */
function settleEdited(edited, found) {
  const fresh = found.gaps.map((g) => ({ g, range: locate(g.quote)?.range })).filter((x) => x.range);
  const unedited = state.gaps.filter((g) => !edited.some(([e]) => e === g));
  const uneditedRanges = unedited.map((g) => { const t = markedText(g.id); return t && locate(t)?.range; }).filter(Boolean);
  const taken = new Set();
  let resolved = 0, updated = 0, same = 0;
  // Work out every match first: refreshing a card takes its highlight off, which would shift the others.
  const plan = edited.map(([gap, text, own, sentence]) => {
    const mine = locate(text)?.range;
    let best = null, bestScore = 0;
    for (const x of fresh) {
      if (taken.has(x.g) || !mine) continue;
      if (uneditedRanges.some((r) => nearlySame(x.range, r))) continue; // that one belongs to a gap nobody edited
      const score = iou(x.range, mine);
      if (overlap(x.range, mine) && score > bestScore) { best = x; bestScore = score; }
    }
    if (best) taken.add(best.g);
    return { gap, text, own, sentence, best, known: Boolean(mine) };
  });
  for (const { gap, text, own, sentence, best, known } of plan) {
    if (best) {
      // Only a card whose content changed says "Updated after your edit".
      const changed = ['title', 'question', 'finding', 'verdict', 'basis'].some((k) => normalize(best.g[k] || '') !== normalize(gap[k] || ''));
      unwrap(gap.id); // syncMarks puts it back on the new quote
      Object.assign(gap, {
        quote: best.g.quote, title: best.g.title, question: best.g.question, assumption: best.g.assumption,
        lens: best.g.lens, verdict: best.g.verdict, basis: best.g.basis, finding: best.g.finding,
        evidence: best.g.evidence, doc_ids: best.g.doc_ids, severity: best.g.severity, statusNote: '',
      });
      if (changed) { gap.reanalysed = Date.now(); updated++; } else if (sentence) same++; // the card says so until the next "Find gaps"
      delete gap.checkedText;
      log('gap_reanalysed', { gapId: gap.id, n: gap.n, verdict: gap.verdict, basis: gap.basis, changed });
    } else if (known) {
      // A rewritten highlight is remembered, so the same words are not raised again. One whose
      // words are unchanged (only the sentence around it was edited) is not: if a later analysis
      // raises it again, it comes back.
      if (own) remember(text, 'resolved');
      state.gaps = state.gaps.filter((g) => g !== gap);
      resolved++;
      log('gap_resolved', { gapId: gap.id, n: gap.n, explanation: 'no longer raised by the analysis' });
    }
  }
  return { resolved, updated, same, rest: { gaps: found.gaps.filter((g) => !taken.has(g)), message: found.message } };
}

/** Remember a passage so that unchanged text is not raised again. */
function remember(text, how) {
  const t = (text || '').trim();
  if (!t || state.ignored.some((i) => normalize(i.text) === normalize(t))) return;
  state.ignored.push({ text: t, how, at: new Date().toISOString() });
  if (state.ignored.length > 200) state.ignored.splice(0, state.ignored.length - 200);
}

/** Remembered passages that are still in the notes as written (an edited passage is fair game again). */
function activeIgnored() {
  return state.ignored.filter((i) => locate(i.text));
}

/** Resolved gaps are removed: the highlight goes, and nothing is listed as "completed". */
function commitRechecks(results) {
  let resolved = 0;
  for (const [gap, text, r] of results) {
    if (r.resolved) {
      remember(text, 'resolved');
      state.gaps = state.gaps.filter((g) => g.id !== gap.id);
      resolved++;
      log('gap_resolved', { gapId: gap.id, n: gap.n, explanation: r.explanation });
    } else {
      gap.checkedText = text;
      if (r.explanation && r.explanation !== 'Unchanged.') gap.statusNote = r.explanation;
    }
  }
  return resolved;
}

/** Do two matches in the notes ([start, end) each) overlap by a good part of the shorter one? */
function overlap([a, b], [c, d]) {
  const common = Math.min(b, d) - Math.max(a, c);
  return common > 0 && common >= 0.4 * Math.min(b - a, d - c);
}

/** Do two matches cover nearly the same text? (A narrower passage inside a wider one is a different gap.) */
function nearlySame(x, y) {
  return iou(x, y) >= 0.8;
}

/** Intersection over union of two matches in the notes. */
function iou([a, b], [c, d]) {
  const common = Math.min(b, d) - Math.max(a, c);
  return common > 0 ? common / (Math.max(b, d) - Math.min(a, c)) : 0;
}

/** Is this passage already covered by a gap's highlight? */
function alreadyHighlighted(range) {
  return state.gaps.some((g) => {
    const text = markedText(g.id);
    const r = text && locate(text)?.range;
    return r && nearlySame(range, r);
  });
}

/** Does this match overlap a remembered passage that is still in the notes? */
function overlapsIgnored(segments) {
  return activeIgnored().some((i) => {
    const r = locate(i.text)?.range;
    return r ? overlap(segments.range, r) : false;
  });
}

/**
 * The two finders run side by side and know nothing of each other. A gap that says "No reliable
 * evidence" about a passage the support finder found plainly stated in a document contradicts it
 * (the evidence was found), so that gap is dropped. Any other gap on a supported passage stays: a
 * true claim can still be incomplete or in conflict with other documents, and the gap wins the
 * highlight there while the green is kept alongside (list, and a line on the gap's card).
 */
function withoutUnsupportedClaims({ gaps, message }, ranges) {
  const kept = gaps.filter((g) => {
    if (g.basis !== 'no_reliable_evidence') return true;
    const r = locate(g.quote)?.range;
    const clash = r && ranges.some((gr) => overlap(r, gr));
    if (clash) log('gap_dropped', { quote: g.quote, reason: 'the documents support this passage' });
    return !clash;
  });
  return { gaps: kept, message };
}

/** The same rule for gaps already on the notes when a green passage turns up over them. Returns how many went. */
function dropContradictedAmber(ranges) {
  const gone = state.gaps.filter((g) => {
    if (g.basis !== 'no_reliable_evidence') return false;
    const r = gapRange(g);
    return r && ranges.some((gr) => overlap(r, gr));
  });
  for (const g of gone) log('gap_dropped', { gapId: g.id, quote: g.quote, reason: 'the documents support this passage' });
  state.gaps = state.gaps.filter((g) => !gone.includes(g));
  return gone.length;
}

/** Add newly found gaps, never re-raising a passage that is flagged, dismissed or already resolved. */
function commitNew({ gaps, message }) {
  let count = 0;
  const added = []; // ranges of the gaps added in this batch, which have no highlight yet
  for (const g of gaps) {
    const segments = locate(g.quote);
    if (!segments) continue;
    if (alreadyHighlighted(segments.range) || added.some((r) => nearlySame(segments.range, r))) continue;
    if (overlapsIgnored(segments)) continue;
    added.push(segments.range);
    state.gaps.push({ ...g, scriptId: g.id || null, id: uid('gap'), n: state.gaps.length + 1, status: 'open', statusNote: '' });
    count++;
  }
  log('find_gaps_result', { added: count, total: state.gaps.length });
  return { count, message };
}

/** "Not a gap": the highlight goes, and the passage is remembered while its text stays as it is. */
export function dismissGap(gapId) {
  const gap = gapById(gapId);
  if (!gap) return;
  remember(markedText(gapId) || gap.quote, 'dismissed');
  state.gaps = state.gaps.filter((g) => g.id !== gapId);
  renumberGaps();
  if (state.selectedGapId === gapId) state.selectedGapId = null;
  syncMarks();
  log('gap_dismissed', { gapId, n: gap.n });
  changed('left', 'right');
}

export function refreshPlaceholder() { updatePlaceholder(); }
