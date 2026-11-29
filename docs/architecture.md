# Architecture

Sparring Partner is a small Python service plus a dependency-free browser app.

```
 cases_raw/  ──ingest──▶  web/data/cases/<case>.json  ──▶  FastAPI (sparring_partner.api)  ──▶  browser (web/)
 (docx, pdf)   manifests    corpus: documents, roles,        role-scoped data + agents           three columns
               in cases/    paragraphs, visibility           Claude via the Anthropic SDK
```

## Components

| Path | Responsibility |
|---|---|
| `cases/<id>/manifest.toml` | Declares a case: roles, briefs, starter notes, and every document with the roles allowed to see it. |
| `sparring_partner/ingest.py` | Extracts paragraphs from `.docx`/`.pdf`/`.txt`, applies manifest options (splitting, fix-ups), validates, writes the corpus JSON and `index.json`. |
| `sparring_partner/corpus.py` | Loads corpora; `role_view()` returns only what a role may see. |
| `sparring_partner/retrieval.py` | In-memory BM25 over paragraphs, cached per (case, role). No external search service. |
| `sparring_partner/llm.py` | `LLMClient` protocol; `ClaudeClient` (structured outputs, adaptive thinking, per-task effort, prompt caching, refusal fallback); `StubLLMClient` for tests. |
| `sparring_partner/agents/` | Gap finder, support finder, document chat, case chat, worksheet, recheck, structurer (no longer used by the interface). Each works offline with a retrieval-only or heuristic fallback. |
| `sparring_partner/api.py` | HTTP API and static file server. |
| `web/` | Vanilla ES modules, no build step. Works against the API or as static files. |

## The information barrier

The cases come from negotiation simulations in which each party holds
documents the other must not see. The current app is used by one person
preparing one side (no simulated counterpart yet), but each role still sees only
its own material. The barrier is enforced in one place, `Case.visible_documents(role_id)`,
and everything downstream goes through it:

- `GET /api/cases/{id}?role=` returns only visible documents;
- every agent builds its prompt from visible documents only (tests assert that
  text unique to the other role never appears in a prompt, with a positive
  control);
- retrieval indexes are built per role;
- model citations to documents outside the role are dropped;
- raw per-case JSON files are not served while the API is running.

Static hosting (no Python) cannot enforce the barrier because the corpus file is
public; the frontend filters by role for convenience only.

## How the AI's judgements reach the screen

*Find gaps* makes two model calls over the negotiator's notes and every visible document:

| Colour | Produced by | What it means | `basis` and `finding` | `evidence` (highlighted in the documents) |
|---|---|---|---|---|
| Red (`contradicted`), conflict | gap finder | reliable documents weigh against the passage, directly or in part: one conflicting fact, figure, rule or statement is enough, and so is credible evidence that the plan will probably not work | `conflicting_information`; one sentence naming what the conflicting document says | the conflicting paragraphs (at least one) |
| Red (`contradicted`), incomplete | gap finder | no document contradicts the passage, but the documents show its analysis overlooks something that matters (a stakeholder, constraint, cost, risk, consequence) | `incomplete_analysis`; one sentence on what is overlooked and where the documents show it | the paragraphs that show what is missing (at least one) |
| Amber (`uncertain`), nothing to go on | gap finder | the documents give no reliable basis either way: silent, or only rumour, social media or unverified sources | `no_reliable_evidence`; the finding opens with "No reliable evidence" and then says what the problem is (silent, or what the only source is and why it does not count) | none |
| Amber (`uncertain`), balanced | gap finder | reliable documents genuinely point both ways and neither outweighs the other | `balanced_evidence`; one sentence on what points each way | the paragraphs on both sides |
| Green (`supported`) | support finder | the documents plainly state it | n/a | the paragraphs that state it |

The rule of thumb for the red/amber line is *which way the evidence points*, not how much
the documents address the passage: if a specific paragraph from a reliable source cuts
against the passage, it is red. Each red or amber gap also carries a question and 1-3
`doc_ids` worth reading (they need not all appear in `evidence`). The server enforces
the table instead of trusting the model: a red or "balanced" gap whose paragraphs cannot be
verified is dropped (not relabelled "No reliable evidence", which would claim the documents
were checked and found silent), a cited document is always added to the reading list, and a
"No reliable evidence" gap never carries paragraphs. A source stating a claim in its own
voice counts as evidence of its own stated position even if it has a stake in the matter.

**Highlights are as narrow as the issue.** The gap finder is asked for the narrowest verbatim span
that carries the issue (a parenthetical or clause, not the whole sentence) and for separate gaps
when different parts of a sentence raise different issues. Highlights can nest: a narrow gap
inside a wider one is its own highlight, kept innermost so it shows on top and is the one a
click reaches; only near-identical passages count as duplicates. Green can sit inside a wider
gap; on the same or less text the gap keeps the highlight. The support finder is told to quote the notes, never
the documents (a quote that is not in the notes cannot be anchored and is discarded).

**No limit on gaps.** The gap finder returns every passage that qualifies (the API still accepts an
optional `max_gaps` for callers who want a cap).

**Edited highlights (live mode).** Each press of *Find gaps* analyses the whole notes afresh. For a
highlight whose text the writer has changed, the analysis decides: if it raises the same passage
again (overlapping the edited text), the old card is replaced by the new one (question, colour,
basis, finding, evidence) and the highlight moves to the new quote, keeping its number; if it does
not raise it, the gap is resolved and the highlight goes, and the revised text is remembered so it
is not raised again. Gaps nobody edited are never refreshed or dropped by a press. There is no
separate re-check call.

**Titles, not ids.** The model sees documents with ids (`contact-note-3`) but the negotiator should
only ever read titles ("Note from a camp guard"). Every agent is told to name documents by title in
quotation marks, and whatever ids still slip into the model's free text (findings, questions, chat
answers) are replaced with titles on the server (`humanize_ids`) and again in the browser at display
time (`humanizeIds`), which also covers sessions saved earlier. Ids with a hyphen or digit are replaced
anywhere; an id that is also an ordinary word (`protocols`) only where it is clearly an id (quoted, in
backticks, or before ¶).

**Greens last like gaps.** A green passage stays until its text is edited; a press of *Find gaps*
only adds passages that are not green yet, so what the (non-deterministic) support finder happens
to return on a given run never removes one. There is no cap on how many it returns. If the support
request fails, the greens you have are kept and the status line says so.

**A gap on a green passage.** The two finders run side by side and do not see each other, so a gap
and a green can land on the same text. The gap wins the highlight (a true claim can still be
incomplete or in conflict with another document), and the green is kept: it stays in the list on
the right, is drawn again if the gap goes away, and the gap's card says "The documents also
support this passage / part of this passage" with a link to the green card (which links back).
A green that is narrower than the gap is drawn on top inside the gap's highlight. The one
exception is an amber "No reliable evidence" gap that overlaps a green passage: the support finder
found the very evidence it says is missing, so that gap is dropped.

Clicking a highlight opens a card on the right. The paragraphs named in
`evidence` (or the citations, for green) are highlighted in the document in the
passage's colour, and the document opens at the first of them. Each card has its
own chat (*Rabbit Hole*), grounded in that one document. The chat is given the whole card
(the passage, the full notes, the card's title, kind and basis, assumption, question and
finding, and the paragraphs of this document it points to), and is told to treat the
finding as a starting point to check against the document, not as a fact.

Gaps that have been revised, deleted or dismissed are removed, not archived.
The browser remembers only the text of passages the negotiator dismissed (or
revised until they were fine), in `state.ignored`, so that unchanged text is not
flagged again. The same list is sent to the gap finder (`ignore`) so the model
does not spend its quota on passages already dismissed, and the server drops
any that come back anyway.

## The negotiation worksheet

The AI-Synthesis column is a *live preparation sheet* with three tabs. It starts empty and fills in
by itself, in the background, from two sources: the answers of the document chats (Rabbit Hole) and
of the case chat, and the passages of the notes that the support finder has just confirmed (green).

| Tab | Sections (`WorksheetSection`) |
|---|---|
| 01 Sides & needs | `position` and `underneath` (needs, fears, values, motives), for each of the two sides |
| 02 Agreement & conflict | `shared_facts`, `shared_values`, `contested_facts`, `clashing_values` |
| 03 Deal options | `option`, and for each side `alternative` (if there is no agreement) and `red_line` |

After each chat answer, and after Find gaps has found new green passages, the browser sends the new
material and what is already on the sheet to `POST /api/worksheet`. The worksheet agent
(`agents/worksheet.py`) is shown the new material with the text of the paragraphs it cites, and returns
only what is new, as one-sentence entries with a section, a side (`own`, `other`, or `both` for the
sections about both sides) and the paragraphs each rests on. The server then checks them: a side the
section allows, real paragraphs of documents the role can see (an entry with none is dropped as not
grounded), document ids turned into titles, and repeats of what is already there dropped. Only text
of visible documents ever reaches the model, whatever the client cites. The agent only adds; the
negotiator can edit or delete any entry. Updates are queued so that two answers arriving together
cannot race, and the sheet needs Live mode (without a model the endpoint returns nothing).

Chats still return an optional `key_finding`; the interface does not use it.

## Agents

All agents share a preamble (`agents/common.py: PRINCIPLES`): ground claims in
the documents, prefer questions to prescriptions, flag partisan or unverified
sources.

| Agent | Input | Output | Post-processing |
|---|---|---|---|
| Gap finder | role brief, all visible documents (cached), notes, passages to skip | `GapSet` (with `verdict` and `evidence`) | quotes anchored to exact spans of the notes (fuzzy match to a sentence if needed), duplicates, dismissed passages and invisible documents dropped, evidence limited to real paragraphs of the gap's documents, sorted by severity |
| Document chat | role brief + one document (cached), notes, optional gap, history | `DocAnswer` | paragraph numbers clamped to the document |
| Case chat | role brief, notes, top-k passages, history | `CaseAnswer` | citations restricted to visible documents, de-duplicated |
| Worksheet | role brief, the worksheet so far, new material with the paragraphs it cites | `WorksheetUpdate` | side valid for the section, citations restricted to real paragraphs of visible documents (none: dropped), ids to titles, repeats dropped. Empty without a model |
| Structurer | role brief, notes | `StructuredView` | provenance verified. Still served at `/api/structure`, but the interface no longer uses it |
| Support finder | role brief, all visible documents (cached), notes | `SupportSet` | quotes anchored to exact spans of the notes, duplicates dropped, citations restricted to visible documents and real paragraphs. Shown as green highlights; empty without a model |
| Recheck | original passage, assumption, revised passage | `RecheckResult` | Used by the scripted demo and the offline fallback only. In live mode the gap finder's fresh analysis decides what becomes of an edited highlight (see below); this agent never sees the documents, so it could only judge whether a passage hedged its claim. |

Model calls go through `client.beta.messages.parse` with a Pydantic schema, so
every response is validated. Configuration lives in `config.TASKS` (model and
effort per task) and environment variables (see the README).

## Frontend

```
web/js/
  main.js       boot, case/role/mode selection, top bar
  store.js      state, localStorage persistence per case/role/mode, event log, export
  api.js        backend detection, data loading, API calls
  engine.js     one interface over demo (scripted + passage search) and live (API) modes
  editor.js     Strategy-notes editor: the three highlight colours, Find gaps (new, refreshed and resolved gaps), "not a gap",
                plain-text clean-up (no bold except the questions, no stray styling)
  sources.js    gap and supported-passage cards, library, document and case chats
  synthesis.js  the worksheet (the AI-Synthesis column) and the queue that fills it
  search.js     client-side BM25 (mirrors retrieval.py)
```

The editor is never re-rendered by other components; highlights are added and
removed in place so the cursor and undo history survive. Highlights can span
several text nodes (each segment becomes its own `<mark>`).

## Modes

| Mode | Needs | Gaps | Chats | Worksheet |
|---|---|---|---|---|
| Scripted demo | nothing (static files) | prepared, for the starter notes of scripted roles | prepared answers; otherwise best-matching passages | stays empty (needs a model) |
| Live | Python server + Claude credentials | generated for any notes | generated, cited | filled from chat answers and confirmed passages |

The app currently opens straight into one fixed negotiation (`FIXED_START` in `web/js/main.js`: the FWB
delegate in the Alpha case), in Live mode when a model is configured and otherwise as passage search. The
start screen, case menu and Live/Demo toggle are hidden, not removed; set `FIXED_START` to `null` to bring
them back.

The server without credentials still serves data and retrieval-only answers
through the API (useful for development and tests).

## Session data

The browser keeps each session in `localStorage`, keyed by case, role and mode.
*Export session* downloads notes, gaps, supported passages, dismissed passages,
chat threads, the worksheet and a timestamped event log (gap selections, questions, saves, edits,
resolutions). For studies, `SPARRING_ACCEPT_SESSION_LOGS=1` enables
`POST /api/sessions`, which stores posted sessions under `sessions/`.
