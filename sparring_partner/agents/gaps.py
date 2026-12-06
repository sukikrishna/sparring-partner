"""Gap finder: flags passages in the negotiator's notes that rest on an
assumption the case documents call into question.

Each gap is anchored to an exact span of the notes (so the editor can
highlight it), framed as a question rather than a verdict, and linked to the
documents the negotiator should read.
"""

from __future__ import annotations

from ..llm import LLMClient, LLMError, cached_block
from ..schemas import NO_RELIABLE_EVIDENCE, RED_BASES, Case, Citation, Gap, GapSet, Role
from .common import PRINCIPLES, anchor_quote, format_documents, humanize_ids, normalize, role_header
from .negotiation import SOCRATIC

SYSTEM = (
    PRINCIPLES
    + """
Task: read the negotiator's working notes against the case documents and find the passages whose \
reasoning most needs another look before the negotiation.

A good gap:
- is a load-bearing assumption: if it is wrong, the negotiator's plan fails, costs them leverage, \
or harms someone. Typical lenses: facts (numbers, who said what), the counterpart's or a \
stakeholder's interests, the negotiator's real resources and capacity, alternatives if talks \
fail, red lines, process and sequencing, relationships and trust;
- is contradicted, complicated or left unsupported by specific passages in the documents you can \
point to;
- is classified by `verdict`, by which way the evidence points:
  - "contradicted" (red): reliable documents weigh against the passage, directly or in part. If you can \
point to a specific paragraph from a reliable source that does this, choose it. Red has two kinds, in \
`basis`:
    - "conflicting_information": a document states something that conflicts with what the passage \
claims. One conflicting fact, figure, rule or statement is enough, and so is credible evidence that the \
plan probably will not work.
    - "incomplete_analysis": no document contradicts the passage, but the documents show that its \
analysis overlooks something that matters: a stakeholder, a constraint, a cost, a risk or a consequence \
it does not consider. Use it only when you can point to the specific paragraph that shows what is \
missing; do not use it for a generic "could say more".
  - "uncertain" (amber): the documents give no reliable basis to judge either way. Use it only when you \
cannot point to such a paragraph.
    - A source that states the passage's claim in its own voice is evidence of that claim as the \
source's own position or intention (for example a guard saying what the guards will do), even if the \
source is a party with a stake. It is weak evidence only for wider facts the source could not know. \
Do not call a passage "no reliable evidence" merely because its source is partisan.
- states why, explicitly, in `basis`, `finding` and `evidence`:
  - conflicting_information: `finding` says in one sentence what the conflicting document says (name \
the source); `evidence` lists the paragraphs that conflict with the passage.
  - incomplete_analysis: `finding` says in one sentence what the passage overlooks and where the \
documents show it (name the source); `evidence` lists the paragraphs that show it.
  - uncertain because the documents are silent or the only sources are rumour, social media or \
unverified: basis "no_reliable_evidence"; `evidence` is empty; `finding` starts with "No reliable \
evidence" and then, after a colon, says in one short clause what the problem is: either that the \
documents are silent on it, or what the only source is and why it does not count (name it), for \
example "No reliable evidence: only an unverified forwarded chat (contact-note-6) in which one guard \
says he has not been paid in six weeks."
  - uncertain because reliable documents genuinely point both ways: basis "balanced_evidence"; \
`finding` says in one sentence what points each way (name the sources); `evidence` lists the reliable \
paragraphs on both sides;
- is phrased, in `question`, as one probing question that makes the negotiator check the evidence \
themselves. The question does not give the answer and does not tell them what to do; what the \
documents say belongs in `finding`.

Phrasing the `question`. """
    + SOCRATIC
    + """

Not a gap (do not flag these):
- A passage the negotiator has already marked as tentative or still to be checked, with words such as \
"potentially", "maybe", "probably", "I think", "need to check" or a question mark. They already know \
it is uncertain, so never flag it as "no reliable evidence". Flag it only if a document contradicts it \
or shows something that would change their plan.
- Anything written under the question "What am I unsure about, and what do I still need to find out?": the negotiator has marked it as an open question, so treat it like a tentative passage (above).
- A passage that is right in outline but brief. If the documents broadly agree with it, it is not a \
gap just because they say more. "incomplete_analysis" is for an omission that would change what the \
negotiator should do or expect, not for missing detail, nuance or elaboration.
- A short summary that the notes develop elsewhere (judge the notes as a whole, not line by line).
- An interpretation of a side's motives or values (the deep part of the iceberg) merely because no \
document states the motive: motives are hypotheses by nature. Flag it only if a reliable document \
points against it ("contradicted", "conflicting_information") or shows something the interpretation \
overlooks ("contradicted", "incomplete_analysis"). Never flag a motive as "no reliable evidence". A \
motive written tentatively ("they probably want...") is covered by the first point above.
The bar for qualifying is high: a passage qualifies only if an experienced negotiation coach would \
raise it with this negotiator. Being flagged for things they already know, or for detail that would not \
change their plan, makes people stop listening. Every passage that clears this bar should be returned.

Rules:
- `quote` must be copied verbatim from the notes (an exact substring), and must be the NARROWEST span \
that carries the issue: if only a parenthetical, a clause or a phrase is in question, quote only that, \
never the whole sentence. If different parts of one sentence raise different issues, return a separate \
gap for each part, each with its own narrow quote. The highlight in the notes covers exactly the quote.
- Each quote must be distinct; do not flag the same passage twice.
- Only cite document ids from the provided documents.
- `doc_ids` are the documents worth reading about the passage; they need not all appear in `evidence`. \
Cite only paragraphs that exist, using the numbers in square brackets.
- Return every passage that qualifies, most severe first. Do not pad the list with weak ones: each gap needs \
specific documents you can point to.
"""
)


def build_messages(case: Case, role: Role, notes: str, max_gaps: int | None = None, ignore: list[str] | None = None) -> list[dict]:
    docs = case.visible_documents(role.id)
    skip = ""
    if ignore:
        skip = (
            "\n\nThe negotiator has already looked at these passages and said they are not gaps. Do not flag "
            "them, or any text that overlaps them:\n"
            + "\n".join(f"<skip>{t}</skip>" for t in ignore)
        )
    return [
        {
            "role": "user",
            "content": [
                cached_block(role_header(case, role) + "\n\nCase documents:\n\n" + format_documents(docs)),
                {
                    "type": "text",
                    "text": f"The negotiator's working notes:\n<notes>\n{notes}\n</notes>\n\n"
                    + (f"Return at most {max_gaps} gaps." if max_gaps else "Return every gap that qualifies.")
                    + skip,
                },
            ],
        }
    ]


def _overlaps(quote: str, others: list[str]) -> bool:
    q = normalize(quote).lower()
    for other in others:
        o = normalize(other).lower()
        if o and (q in o or o in q):
            return True
    return False


def _consistent(gap: Gap, quote: str, doc_ids: list[str], evidence: list[Citation]) -> Gap | None:
    """Make the verdict, its stated basis and its evidence agree, so what is shown can be trusted.

    Red and "balanced" amber need at least one real paragraph behind them. A gap whose evidence cannot
    be verified is dropped: it is not turned into "No reliable evidence", because that would claim the
    documents were checked and found silent. Only the model's own "uncertain, no evidence" stays: it
    never carries paragraphs, and its finding always opens with "No reliable evidence" (the model may
    add, after a colon, what the problem is).
    """
    update: dict = {"quote": quote, "doc_ids": doc_ids}
    if gap.verdict == "contradicted":
        if not evidence:
            return None
        update.update(
            basis=gap.basis if gap.basis in RED_BASES else "conflicting_information",
            evidence=evidence,
            finding=gap.finding.strip() or "The documents show a problem here (see the highlighted paragraphs).",
        )
    elif gap.basis == "balanced_evidence":
        if not evidence:
            return None
        update.update(
            evidence=evidence,
            finding=gap.finding.strip() or "Reliable documents point both ways (see the highlighted paragraphs).",
        )
    else:
        # The model's own words for what the problem is stay, as long as they open with the fixed phrase.
        said = gap.finding.strip()
        update.update(
            basis="no_reliable_evidence",
            finding=said[:300] if said.lower().startswith(NO_RELIABLE_EVIDENCE.lower()) else NO_RELIABLE_EVIDENCE,
            evidence=[],
        )
    return gap.model_copy(update=update)


def postprocess(
    result: GapSet, case: Case, role: Role, notes: str, max_gaps: int | None = None, ignore: list[str] | None = None
) -> list[Gap]:
    """Anchor quotes to the notes, drop invalid citations, duplicates and ignored passages."""
    docs = {d.id: d for d in case.visible_documents(role.id)}
    seen: set[str] = set()
    gaps: list[Gap] = []
    for gap in result.gaps:
        quote = anchor_quote(gap.quote, notes)
        if not quote or normalize(quote).lower() in seen or _overlaps(quote, ignore or []):
            continue
        doc_ids = [d for d in gap.doc_ids if d in docs]
        evidence: list[Citation] = []
        for c in gap.evidence:
            doc = docs.get(c.doc_id)
            if doc and 1 <= c.paragraph <= len(doc.paragraphs) and c not in evidence:
                evidence.append(c)
        # A document the model cites as evidence is always worth reading, even if it left it out of doc_ids.
        for c in evidence:
            if c.doc_id not in doc_ids:
                doc_ids.append(c.doc_id)
        doc_ids = doc_ids[:5]
        if not doc_ids:
            continue
        evidence = [c for c in evidence if c.doc_id in doc_ids]
        evidence.sort(key=lambda c: (doc_ids.index(c.doc_id), c.paragraph))
        gap = gap.model_copy(update={  # say "Note from a camp guard", not "contact-note-3"
            field: humanize_ids(getattr(gap, field), docs.values()) for field in ("finding", "question", "assumption", "title")
        })
        checked = _consistent(gap, quote, doc_ids, evidence[:6])
        if checked is None:
            continue
        seen.add(normalize(quote).lower())
        gaps.append(checked)
    rank = {"high": 0, "medium": 1, "low": 2}
    gaps.sort(key=lambda g: rank[g.severity])
    return gaps[:max_gaps] if max_gaps else gaps


def find_gaps(
    llm: LLMClient | None, case: Case, role: Role, notes: str, max_gaps: int | None = None, ignore: list[str] | None = None
) -> list[Gap]:
    if not notes.strip():
        return []
    if llm is None:
        raise LLMError("Finding gaps needs a language model. Set ANTHROPIC_API_KEY or use the scripted demo.")
    result = llm.parse(
        task="gaps",
        system=SYSTEM,
        messages=build_messages(case, role, notes, max_gaps, ignore),
        output_format=GapSet,
    )
    return postprocess(result, case, role, notes, max_gaps, ignore)
