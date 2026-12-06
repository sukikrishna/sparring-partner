# Design notes

## Scope

The current focus is the interface between a person and the case material:
helping a negotiator parse and understand the documents, test their own
reasoning against them, and find where claims are unsupported, contested or
inconsistent, whether in their own notes or between sources (for example,
conflicting figures, rumour versus official statements, one party's account
versus another's).

Rehearsal against a simulated counterpart (role play / replay) is deliberately
out of scope for now. It is planned for a later phase, once the document-
understanding interface is validated with users. The role-scoped corpora and
information barrier built for this version are designed so that a counterpart
agent can later be restricted to the other role's documents.

## Principles

1. **Separate human and AI space.** The negotiator's own strategy lives in a
   column the AI never writes to. AI output lives in its own column, always
   labelled with where it came from.
2. **Ask, don't tell.** Flagged passages come with a question rather than a
   verdict. AI-framed questioning has been shown to improve people's ability to
   spot flawed reasoning (Danry et al., 2023, *Don't Just Tell Me, Ask Me*).
3. **Ground everything in the case.** Every AI claim cites a document and
   paragraph; answers say so when the documents are silent or one-sided.
4. **Go down rabbit holes without polluting context.** Each document gets its
   own chat, aware of the overall strategy but isolated from other chats.

## Version 1 (`prototypes/v1/`)

A single static page with a fictional procurement case. Three columns:
AI-Synthesis, Human-Only, Source Documents. The strategy text was pre-written
with three highlighted flaws; clicking a highlight opened one source document
and a scripted chat; key findings from the chat were added under that flaw's
tab on the synthesis side. Editing a highlighted passage enough cleared it.

## Version 2: what changed and why

### Feedback that shaped this version

- *The AI-Synthesis column should be more free-flow.* Users should be able to
  keep general notes, comments and ideas there, not only findings tied to a
  flagged passage. That raises the question of where non-gap AI insights come
  from, since in v1 every insight came from a gap's document chat.
- *The Human-Only column looked too polished.* With real users it will hold
  rough, free-flow thinking. The AI side could then present that thinking in a
  more useful format that uses negotiation concepts.

### Responses

**Free-flow synthesis board.** The board now holds three kinds of cards, each
labelled: findings from document chats, findings from a new case-wide chat, and
the negotiator's own notes. Cards are filed under a gap or under *General*, and
can be moved. Findings are saved automatically (an earlier "ask me first" option was removed).

**New sources of general insight.**
- *Library:* every document the role can see is browsable, each with its own
  chat, independent of any gap.
- *Ask all documents:* a case-wide chat that retrieves passages from every
  visible document and cites them.
- *Your notes:* typed directly on the board, marked as human.

**Free-flow notes, structured on demand.** The centre column (Human-Only in v1, now "Your strategy notes") now starts
with rough notes (lower case, fragments, half-formed plans) and nothing is
highlighted until the user asks for a check. A *Structured view* tab restates
the notes in negotiation-framework terms:

- the *iceberg* (position, interests, values) for each party,
- the *island of agreement* (convergent and contested facts, shared and
  divergent norms),
- stakeholders, red lines, alternatives to agreement, options,
- open questions the framework raises that the notes do not answer.

The structurer may reorganise but not add substance: every item links to the
phrase in the notes it restates (click to select it in the editor), to a saved
insight, or is marked as a framework question. Gaps in the user's thinking
show up as empty sections and open questions rather than AI-supplied answers.

**Real cases and documents.** v2 runs on the course simulation cases, ingested
from their original files, with role-specific document sets.

**One button.** v1 had separate *Find gaps* and *Submit changes* buttons. v2
has a single *Find gaps*: it re-checks highlighted passages the writer edited (in
live mode a model judges whether the revision still rests on the assumption) and
reads the whole text again for new gaps. A passage the writer resolved or
dismissed is never raised again; dismissed gaps can be reopened.

**Infrastructure.** A Python backend with Claude-powered agents, offline
fallbacks, an information barrier between roles, session export and an
interaction log for studies, tests and CI.

## Version 3: what changed and why

- **Three kinds of judgement, three colours.** The interface used to show gaps
  (amber) and, separately, passages the documents confirm (green). A gap is now
  either *contradicted* (red: a document says otherwise) or *uncertain* (amber:
  the documents are silent, mixed or one-sided), so the colour tells the
  negotiator what kind of second look is needed.
- **Red and amber say what they rest on.** The line between them is which way the
  evidence points: red when reliable documents weigh against the passage (even in
  part), amber only when there is no reliable basis either way. Each gap states this
  in its `basis` and `finding`: red names the conflicting information and links to
  its paragraphs; amber says exactly "No reliable evidence", or names what is
  genuinely balanced and links to both sides. The server downgrades any claim its
  evidence cannot back.
- **Edited highlights are re-analysed, not just re-checked.** A separate yes/no re-check that
  never saw the documents could only ask whether a rewritten claim hedged itself, so a
  reworded claim never cleared its gap, and the card (question, colour, "No reliable
  evidence") stayed frozen at what it said when the gap was created. Now the fresh analysis
  decides: it refreshes the card if it raises the passage again, and the gap clears if it
  does not. The cap of four gaps per run is gone.
- **Documents are named by title.** Raw ids such as `contact-note-3` never reach the screen:
  the model is told to use titles, and any id that still appears in its text is replaced.
- **The synthesis column is a worksheet that fills itself.** It has three tabs (sides and needs,
  agreement and conflict, deal options) laid out as cards per side. Nobody asks for it: after each chat
  answer, and when passages of the notes are confirmed by the documents, the new material is filed
  under the right section and side, each entry with its source paragraphs, labelled as AI, and editable.
  It replaces the structured view, which reorganised the notes on demand; the worksheet is built from
  what the documents establish instead. Two sides only for now (the other parties appear in the text
  of entries).
- **One negotiation, straight in.** The app opens directly into the FWB delegate case in Live mode (no
  start screen, case menu or mode toggle); one constant brings them back.
- **Greens last, and gaps and greens coexist.** A green stays until its text is edited (it used
  to be rebuilt on every press, so it flickered with the support finder's variation, and a failed
  request wiped them all). When a gap lands on a green passage, the gap keeps the highlight and
  the green is kept in the list and referenced from the gap's card; only an amber "No reliable
  evidence" gap on a supported passage is dropped.
- **Specific highlights.** Each highlight covers only the part of a sentence the issue is
  about; separate issues in one sentence get separate, nested highlights. "No reliable
  evidence" now says what the problem is (silent, or the only source is an unverified chat).
- **Two kinds of red.** *Conflicting information* (a document says otherwise) and
  *incomplete analysis* (nothing contradicts the passage, but the documents show it
  leaves out something that matters). Both are red because both mean the plan needs
  work; the label says which.
- **The Rabbit Hole sees the card.** A document chat opened from a gap or a green
  passage receives the whole card and the notes, not just the question.
- **Show the evidence in the document.** Every document that opens on the right
  has the paragraphs that bear on the passage highlighted in its colour, and
  opens at the first of them. A green passage gets its own card showing where
  the support is, with the same per-document chat.
- **Dealt-with gaps disappear.** Resolved, deleted and dismissed gaps are removed
  from the list and the notes rather than shown as "completed". Only the text of
  dismissed passages is remembered, so unchanged text is not flagged again.
- **Synthesis board removed for now.** The AI-Synthesis column keeps only the
  structured view. Chat answers are no longer saved automatically; the board's
  role in the design (a place to collect findings) is an open question again.
- **Prompts rewritten around interests and pressures** (*What are my core
  interests and pressures (and why)?*, *What are the other side's interests and
  pressures? What makes me believe that?*, *How do I move forward? Why do I
  think that may work?*), each asking for a reason, to put assumptions on the page.
- **Plain-text notes.** Bold is reserved for the three questions; Enter is one
  new line; styling that the browser copies onto text typed over a highlight is
  stripped, so a highlight that has gone leaves nothing behind.

## Version 3.1: after the first advisor walkthrough

- **Editing around a highlight counts as editing it.** Text typed at the edge of a
  highlight goes outside it, so a writer who qualified a flagged passage
  ("possibly …", "… (need to check)") never changed the highlighted words, and the gap
  was never re-checked: it stayed however the passage was revised. Now a gap is
  re-checked when its sentence, or the next sentence on the same line, changes (not the
  whole paragraph, which would re-check unrelated gaps). A gap cleared only because the
  text around it changed is not remembered as "not a gap", so a later analysis can raise
  it again; a rewritten highlight is remembered as before. A highlight split over two
  lines by Enter is still found, so it can be resolved too. The card is marked as
  updated only when its content actually changed.
- **Less picky gaps.** The gap finder no longer flags passages the writer has already
  hedged ("potentially", "need to check") as "No reliable evidence", nor passages that
  are right in outline but brief; "incomplete analysis" is for omissions that would change
  the plan. Gap cards and the gap list say plainly that the AI can make mistakes and
  that "Not a gap" is a fine answer, including for things known from experience.
- **The card says when it has changed.** A card rewritten after an edit carries
  *Updated after your edit* and flashes once.
- **Room for the Rabbit Hole.** The document and its chat share the pane through a
  draggable divider (remembered per browser); the chat gets the larger part by default.
- **Why this document?** A document opened for a gap with no highlighted paragraph says it
  is suggested background.
- **Four guiding questions.** A third question, *What am I unsure about, and what do I
  still need to find out?*, gives uncertainty a place of its own (the gap finder treats what
  is written there as acknowledged), and *How do I move forward?* became *What will I propose,
  and why might the other side accept it? What will I do if we can't agree?*, which also asks
  for the alternative to a deal. Saved notes are migrated.
- **One starting document** (the role card, or the Country Director's message for FWB),
  and no paragraph counts in the library (they read as a rating of importance).

## Version 3.2: hosting the user study

- **Harvard's Bedrock gateway first.** Model calls go to HUIT AI Services (Sonnet 5.5
  through a US-only inference profile, billed to the project's portal app); the Claude
  API takes over only when the gateway is unavailable (outage, budget cap, rejected
  key), never for a refused or malformed answer.
- **One shared access code.** A study needs the app kept private, not accounts: one
  code, a signed cookie per browser, and every request (pages, data, API) checked
  in one place. On Vercel all traffic goes through the Python app for that reason,
  which also stops the per-role corpus files being served as plain static files.
- **Practitioner guidance in the prompts (draft for review).** Every agent now reads a short
  frame from frontline humanitarian negotiation practice (the CCHN Field Manual and trainers'
  prompts): facts and norms and the island of agreement, the iceberg (position, reasoning,
  motives, deeper layers more speculative) and stakeholders (power, urgency, legitimacy).
  Questions on gap cards, and optionally at the end of a document-chat answer, follow a
  Socratic stance; interpretations of motives are treated as hypotheses rather than flagged
  for lacking a document; the worksheet's sections are defined in iceberg and island-of-
  agreement terms. The wording lives in `sparring_partner/agents/negotiation.py`, so a
  practitioner's edits land in one place. The interface is unchanged.
- **The role barrier covers every path.** The corpus files are refused on the
  normalised path, so variants such as `//data/cases/x.json` no longer reach them.

## Open questions

- **Argument map.** Visualising the strategy as an argument map (with
  counterarguments attached to specific claims) could complement the text view;
  it needs more screen space and probably its own window.
- **Devil's advocate.** Should the system generate counterarguments
  deliberately, even where documents are silent? That trades grounding for
  coverage.
- **Over-reliance.** Findings are now always saved automatically; does that
  lead to less careful reading? The event log makes this testable.
- **Updating structure from chats.** When a chat changes the negotiator's mind,
  should the structured view update automatically, or only when they edit
  their own notes?

## Later phase: rehearsal

Not part of the current work. A simulated counterpart, restricted to the other
role's documents, would let negotiators replay and test a revised strategy.
It will build on the per-role corpora and barrier already in place.
