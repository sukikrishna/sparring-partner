"""The two chats that generate AI insights.

- Document chat ("rabbit hole"): scoped to one document, aware of the
  negotiator's notes and, optionally, the gap that led them there. Its
  history never leaks into other chats.
- Case chat: answers across every document the role can see, using
  retrieval. This is where general, non-gap insights come from.

Both return an optional ``key_finding``: a one-sentence, self-contained
insight the frontend can save to the synthesis board, with provenance.
"""

from __future__ import annotations

from .. import config
from ..llm import LLMClient, cached_block
from ..retrieval import BM25Index, Passage, index_for
from ..schemas import CaseAnswer, ChatTurn, Citation, DocAnswer, Document, GapRef, Case, Role
from .negotiation import SOCRATIC
from .common import PRINCIPLES, format_document, history_messages, humanize_ids, role_header

# =============================================================================
# Document chat
# =============================================================================

DOC_SYSTEM = (
    PRINCIPLES
    + """
Task: answer the negotiator's questions about ONE open document. Use only that document. Cite the \
paragraph numbers ([n]) you rely on. If the document does not address the question, say so plainly \
and suggest what kind of source might.

If the negotiator came here from a card about a passage of their notes, you are given the passage, \
the card (its colour and what it rests on, the assumption, the question it raised, its finding, and \
the paragraphs of this document it points to) and their notes. Help them test that passage against \
this document. Treat the card's finding as a starting point to check, not as a fact: say whether this \
document actually supports, contradicts or says nothing about it, and let them draw the conclusion. \
After answering, you may end your `answer` with one short question (counted within its sentences) \
that helps them examine the reasoning behind their passage, but not when they asked a plain factual \
question, and never instead of an answer. Keep that question out of `follow_ups`, which are questions \
they could ask this document next.

`key_finding`: one sentence a busy negotiator could act on later, understandable without the chat \
(name the source, e.g. "The finance memo estimates..."). Null if nothing new was found.

How to phrase that closing question. """
    + SOCRATIC
)


_VERDICT_TEXT = {
    "contradicted": "red: reliable documents weigh against this passage",
    "uncertain": "amber: the documents give no reliable basis to judge either way",
    "supported": "green: the documents support this passage",
}
_BASIS_TEXT = {
    "conflicting_information": "a document conflicts with what the passage claims",
    "incomplete_analysis": "the documents show the passage overlooks something that matters",
    "balanced_evidence": "reliable documents point both ways",
    "no_reliable_evidence": "no reliable evidence either way",
}


def format_card(gap: GapRef, doc: Document) -> str:
    """The card the negotiator opened this document from, as context for the chat."""
    lines = [
        "They opened this document from a card about this passage of their notes (the passage is part of the notes above):",
        f"<passage>{gap.quote}</passage>",
        "The card:",
    ]
    if gap.title:
        lines.append(f"- Title: {gap.title}")
    if gap.verdict:
        why = _BASIS_TEXT.get(gap.basis, "")
        lines.append(f"- Kind: {_VERDICT_TEXT[gap.verdict]}" + (f" ({why})" if why and gap.verdict != "supported" else ""))
    if gap.assumption:
        lines.append(f"- Assumption the passage rests on: {gap.assumption}")
    if gap.question:
        lines.append(f"- Question it raised: {gap.question}")
    if gap.finding and gap.basis != "no_reliable_evidence":
        lines.append(f"- Finding: {gap.finding}")
    here = sorted({c.paragraph for c in gap.evidence if c.doc_id == doc.id and 1 <= c.paragraph <= len(doc.paragraphs)})
    if here:
        lines.append("- Paragraphs of this document the card points to: " + ", ".join(f"[{n}]" for n in here))
    elif gap.evidence:
        lines.append("- The card points to paragraphs in other documents, not this one.")
    return "\n".join(lines)


def build_doc_messages(
    case: Case,
    role: Role,
    doc: Document,
    notes: str,
    gap: GapRef | None,
    history: list[ChatTurn],
    question: str,
) -> list[dict]:
    context = f"The negotiator's current notes:\n<notes>\n{notes or '(empty)'}\n</notes>"
    if gap:
        context += "\n\n" + format_card(gap, doc)
    first = {
        "role": "user",
        "content": [
            cached_block(role_header(case, role) + "\n\nThe open document:\n\n" + format_document(doc)),
            {"type": "text", "text": context},
        ],
    }
    ack = {"role": "assistant", "content": "Understood. I will answer from this document only."}
    return [first, ack, *history_messages(history), {"role": "user", "content": question}]


def doc_chat(
    llm: LLMClient | None,
    case: Case,
    role: Role,
    doc: Document,
    question: str,
    notes: str = "",
    gap: GapRef | None = None,
    history: list[ChatTurn] | None = None,
) -> DocAnswer:
    if llm is None:
        return _offline_doc_answer(doc, question)
    answer = llm.parse(
        task="doc_chat",
        system=DOC_SYSTEM,
        messages=build_doc_messages(case, role, doc, notes, gap, history or [], question),
        output_format=DocAnswer,
    )
    valid = [n for n in answer.cited_paragraphs if 1 <= n <= len(doc.paragraphs)]
    docs = case.visible_documents(role.id)
    return answer.model_copy(update={
        "answer": humanize_ids(answer.answer, docs),
        "key_finding": humanize_ids(answer.key_finding, docs) if answer.key_finding else answer.key_finding,
        "cited_paragraphs": sorted(set(valid)),
        "follow_ups": [humanize_ids(q, docs) for q in answer.follow_ups[:2]],
    })


def _excerpt(text: str, limit: int = 220) -> str:
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def _offline_doc_answer(doc: Document, question: str) -> DocAnswer:
    hits = BM25Index.from_documents([doc]).search(question, k=3)
    if not hits:
        return DocAnswer(
            answer="No language model is configured, and no paragraph in this document matches your "
            "question's keywords. Try different words, or read the document directly.",
            cited_paragraphs=[],
            key_finding=None,
            follow_ups=[],
        )
    lines = [f"[{h.paragraph}] {_excerpt(h.text)}" for h in hits]
    return DocAnswer(
        answer="No language model is configured, so here are the passages in this document that best "
        "match your question:\n" + "\n".join(lines),
        cited_paragraphs=sorted(h.paragraph for h in hits),
        key_finding=None,
        follow_ups=[],
    )


# =============================================================================
# Case chat
# =============================================================================

CASE_SYSTEM = (
    PRINCIPLES
    + """
Task: answer the negotiator's question using the retrieved passages from their case documents. \
Each passage is labelled with a document id and paragraph number. Cite every passage you rely on \
in `citations`. Point out where sources disagree. If the passages do not answer the question, say \
so; do not fill the gap from general knowledge.

`key_finding`: one self-contained sentence worth saving (name the sources), or null.
"""
)


def format_passages(passages: list[Passage]) -> str:
    return "\n\n".join(
        f'<passage doc="{p.doc_id}" title="{p.doc_title}" paragraph="{p.paragraph}">\n{p.text}\n</passage>'
        for p in passages
    )


def retrieve_for_case_chat(case: Case, role: Role, question: str, history: list[ChatTurn]) -> list[Passage]:
    # Fold in the previous user turn so follow-ups like "and the police?" still retrieve well.
    recent = [t.content for t in history if t.role == "user"][-1:]
    query = " ".join(recent + [question])
    return index_for(case, role.id).search(query, k=config.CASE_CHAT_K)


def build_case_messages(
    case: Case,
    role: Role,
    notes: str,
    passages: list[Passage],
    history: list[ChatTurn],
    question: str,
) -> list[dict]:
    first = {
        "role": "user",
        "content": [
            cached_block(role_header(case, role)),
            {"type": "text", "text": f"The negotiator's current notes:\n<notes>\n{notes or '(empty)'}\n</notes>"},
        ],
    }
    ack = {"role": "assistant", "content": "Understood."}
    final = {
        "role": "user",
        "content": "Retrieved passages:\n\n" + (format_passages(passages) or "(none)") + f"\n\nQuestion: {question}",
    }
    return [first, ack, *history_messages(history), final]


def case_chat(
    llm: LLMClient | None,
    case: Case,
    role: Role,
    question: str,
    notes: str = "",
    history: list[ChatTurn] | None = None,
) -> CaseAnswer:
    history = history or []
    passages = retrieve_for_case_chat(case, role, question, history)
    if llm is None:
        return _offline_case_answer(passages)
    answer = llm.parse(
        task="case_chat",
        system=CASE_SYSTEM,
        messages=build_case_messages(case, role, notes, passages, history, question),
        output_format=CaseAnswer,
    )
    visible = {d.id: len(d.paragraphs) for d in case.visible_documents(role.id)}
    citations = [c for c in answer.citations if c.doc_id in visible and 1 <= c.paragraph <= visible[c.doc_id]]
    unique = list({(c.doc_id, c.paragraph): c for c in citations}.values())
    docs = case.visible_documents(role.id)
    return answer.model_copy(update={
        "answer": humanize_ids(answer.answer, docs),
        "key_finding": humanize_ids(answer.key_finding, docs) if answer.key_finding else answer.key_finding,
        "citations": unique,
        "follow_ups": [humanize_ids(q, docs) for q in answer.follow_ups[:2]],
    })


def _offline_case_answer(passages: list[Passage]) -> CaseAnswer:
    top = passages[:4]
    if not top:
        return CaseAnswer(
            answer="No language model is configured, and no passage matches your question's keywords.",
            citations=[],
            key_finding=None,
            follow_ups=[],
        )
    lines = [f"{p.doc_title} [{p.paragraph}]: {_excerpt(p.text)}" for p in top]
    return CaseAnswer(
        answer="No language model is configured, so here are the best-matching passages across your "
        "documents:\n" + "\n".join(lines),
        citations=[Citation(doc_id=p.doc_id, paragraph=p.paragraph) for p in top],
        key_finding=None,
        follow_ups=[],
    )
