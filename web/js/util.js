// Small DOM and text helpers shared across modules.

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

/** Create an element. `props` may include className, text, title, on{Event}, dataset, attrs. */
export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value == null || value === false) continue;
    if (key === 'className') node.className = value;
    else if (key === 'text') node.textContent = value;
    else if (key === 'dataset') Object.assign(node.dataset, value);
    else if (key === 'attrs') for (const [a, v] of Object.entries(value)) { if (v != null) node.setAttribute(a, v); }
    else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2).toLowerCase(), value);
    else node[key] = value;
  }
  for (const child of children.flat()) {
    if (child == null || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function button(label, onClick, className = '', attrs = {}) {
  return el('button', { type: 'button', className, onClick, attrs }, label);
}

/**
 * Replace document ids that made it into text from the model with the document's title in quotes.
 * Ids with a hyphen or a digit (contact-note-3) are replaced wherever they appear; an id that is also an
 * ordinary word (protocols) only where it is clearly used as an id: quoted, in backticks, or before ¶.
 * (Mirrors humanize_ids in the Python package.)
 */
export function humanizeIds(text, docsById) {
  const docs = Object.values(docsById || {});
  if (!text || !docs.length) return text;
  const ids = docs.map((d) => d.id).sort((a, b) => b.length - a.length);
  const distinct = ids.filter((i) => i.includes('-') || /\d/.test(i));
  const plain = ids.filter((i) => !distinct.includes(i));
  const alt = (list) => list.map((i) => i.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|');
  const name = (id) => `\u201c${docsById[id].title}\u201d`;
  let out = text;
  if (distinct.length) {
    out = out.replace(new RegExp(`(^|[^\\w-])[\`"\u201c]?(${alt(distinct)})(?![\\w-])[\`"\u201d]?`, 'g'), (_, before, id) => before + name(id));
  }
  if (plain.length) {
    out = out.replace(new RegExp(`[\`"\u201c](${alt(plain)})[\`"\u201d]`, 'g'), (_, id) => name(id));
    out = out.replace(new RegExp(`(^|[^\\w-])(${alt(plain)})(?= \u00b6)`, 'g'), (_, before, id) => before + name(id));
  }
  return out;
}

export const escapeHTML = (s) =>
  String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

export const normalize = (s) =>
  (s || '')
    .replace(/[‘’]/g, "'")
    .replace(/[“”]/g, '"')
    .replace(/\s+/g, ' ')
    .trim();

/** The questions pre-filled (in bold) in the notes editor. They are structure, not the writer's own words. */
export const SCAFFOLD_LABELS = [
  'What are my core interests and pressures (and why)?',
  'What are the other side’s interests and pressures? What makes me believe that?',
  'What am I unsure about, and what do I still need to find out?',
  'What will I propose, and why might the other side accept it? What will I do if we can’t agree?',
];
/** The question that gives uncertainty its own place (added later; inserted into older saved notes). */
export const UNSURE_LABEL = SCAFFOLD_LABELS[2];
/** The earlier wording, so sessions saved before the change still open cleanly. */
export const LEGACY_LABELS = [
  ['What do I want?', SCAFFOLD_LABELS[0]],
  ['What does the other side want?', SCAFFOLD_LABELS[1]],
  ['What’s my plan?', SCAFFOLD_LABELS[3]],
  ['How do I move forward? Why do I think that may work?', SCAFFOLD_LABELS[3]],
];
/** A line that is only a list marker: the "-" pre-filled under each question, before anything is written. */
export const BARE_BULLET = /^[\s\u00a0]*[-–•*][\s\u00a0]*$/;
export const stripScaffold = (text) =>
  [...SCAFFOLD_LABELS, ...LEGACY_LABELS.map(([old]) => old)]
    .reduce((t, label) => t.split(label).join(''), text || '')
    .split('\n').filter((line) => !BARE_BULLET.test(line)).join('\n').trim();

const wordSet = (s) => new Set((normalize(s).toLowerCase().match(/[\p{L}\p{N}]+/gu) || []));

/** Jaccard similarity over word sets (0..1). */
export function similarity(a, b) {
  const A = wordSet(a), B = wordSet(b);
  if (!A.size || !B.size) return 0;
  let inter = 0;
  A.forEach((w) => { if (B.has(w)) inter++; });
  return inter / (A.size + B.size - inter);
}

export function uid(prefix = 'id') {
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
}

export function hash(text) {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) { h ^= text.charCodeAt(i); h = Math.imul(h, 16777619); }
  return (h >>> 0).toString(36);
}

export function debounce(fn, ms) {
  let t;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}

export function download(filename, text, type = 'application/json') {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = el('a', { href: url, download: filename });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Restart a CSS animation class on a node. */
export function flash(node, cls = 'flash') {
  if (!node) return;
  node.classList.remove(cls);
  void node.offsetWidth;
  node.classList.add(cls);
}

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export function plural(n, word, pluralWord = word + 's') {
  return `${n} ${n === 1 ? word : pluralWord}`;
}
