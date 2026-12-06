"""Worksheet: keeps the negotiator's preparation sheet up to date.

As the negotiator chats with the documents (or as passages of their notes turn out to be supported
by them), new material arrives. This agent reads it against what is already on the sheet and files
only what is new, as short statements under the right section and side, each with the document
paragraphs it rests on. It adds; it never rewrites or removes (the negotiator can edit and delete).
"""

from __future__ import annotations

from ..llm import LLMClient
from ..schemas import (
    SIDED_SECTIONS,
    Case,
    Citation,
    Role,
    WorksheetEntryRef,
    WorksheetMaterial,
    WorksheetNote,
    WorksheetUpdate,
)
from .common import PRINCIPLES, humanize_ids, normalize, role_header, similarity

SYSTEM = (
    PRINCIPLES
    + """
Task: you keep the negotiator's preparation worksheet. You are given NEW MATERIAL (an answer from a \
chat about the case documents, or a passage of the negotiator's own notes that the documents confirm) \
together with the paragraphs it rests on, and what is ALREADY on the worksheet. Add only what is new \
and useful.

The sections follow two negotiation tools. The iceberg of each side:
- position (own/other): what a side says it wants or demands, in its own terms: its visible position \
(what).
- underneath (own/other): what lies underneath it: the reasoning behind the position (how), and the \
side's needs, fears, motives and values (why). Record a motive only where the material states it or \
it follows directly, and attribute it to its source ("the guards' message says they..."); never infer \
one.
The island of agreement between the sides (facts are about the situation; norms are about what ought \
to happen: rights, obligations, priorities, principles):
- shared_facts (both): agreed facts: facts both sides accept, or that the documents establish for \
both.
- shared_values (both): convergent norms: values, norms or goals the sides share.
- contested_facts (both): facts the sides dispute, or on which sources conflict.
- clashing_values (both): divergent norms: values or norms that pull the sides apart.
The common shared space and its limits:
- option (both): a possible deal, trade or package that appears in the material.
- alternative (own/other): what a side will do, or has, if there is no agreement.
- red_line (own/other): what a side will not concede.

Rules:
- Record only what the material states or what follows directly from it and its paragraphs. Never \
invent. Do not give advice or opinions. For a passage of the negotiator's notes, record the confirmed \
fact, not their plan or their guesses.
- side "own" is the negotiator's own side and "other" the counterpart. Sections marked (both) always \
use side "both". Attribute something to a side only when the material ties it to that side. A \
statement about another party (guards, militia, officials) is recorded only if it bears on one of the \
two sides' position, needs or alternatives (phrase it about that side), or is a contested fact or an \
option; otherwise leave it out.
- Do not repeat what is already on the worksheet, even in other words. If nothing is new, return an \
empty list.
- One plain sentence per entry, under 35 words; name the source in words where it helps ("the \
Country Director writes...").
- Every entry cites the (document id, paragraph) it rests on, using only the paragraphs shown with \
the new material.
"""
)

SECTION_LABELS = {
    "position": "Stated position",
    "underneath": "What lies underneath",
    "shared_facts": "Shared facts",
    "shared_values": "Shared values",
    "contested_facts": "Contested facts",
    "clashing_values": "Clashing values",
    "option": "Options on the table",
    "alternative": "Alternative if there is no agreement",
    "red_line": "Red lines",
}

KIND_LABELS = {
    "supported": "a passage of the negotiator's notes that the documents confirm",
    "answer": "a chat answer",
}


def side_names(case: Case, role: Role) -> tuple[str, str]:
    """Names of the negotiator's own side and of the counterpart's side."""
    own = role.side or role.name
    other = role.counterpart or "the other side"
    for r in case.roles:
        if r.name == role.counterpart:
            other = r.side or r.name
    return own, other


def build_messages(
    case: Case, role: Role, existing: list[WorksheetEntryRef], material: list[WorksheetMaterial]
) -> list[dict]:
    own, other = side_names(case, role)
    docs = {d.id: d for d in case.visible_documents(role.id)}

    sheet = []
    for section, label in SECTION_LABELS.items():
        rows = [e for e in existing if e.section == section]
        if rows:
            sheet.append(f"{label}:")
            sheet += [f"  - ({e.side}) {e.text}" for e in rows]
    already = "\n".join(sheet) or "(nothing yet)"

    blocks: list[str] = []
    seen: set[tuple[str, int]] = set()
    for i, m in enumerate(material, start=1):
        body = [f'<material n="{i}" kind="{KIND_LABELS[m.kind]}">']
        if m.question:
            body.append(f"Question asked: {m.question}")
        body.append(m.text)
        for c in m.citations:
            doc = docs.get(c.doc_id)
            if doc and 1 <= c.paragraph <= len(doc.paragraphs) and (c.doc_id, c.paragraph) not in seen:
                seen.add((c.doc_id, c.paragraph))
                body.append(
                    f'<paragraph doc="{doc.id}" title="{doc.title}" n="{c.paragraph}">'
                    f"{doc.paragraphs[c.paragraph - 1]}</paragraph>"
                )
        body.append("</material>")
        blocks.append("\n".join(body))

    text = (
        role_header(case, role)
        + f'\n\nOwn side ("own"): {own}. Other side ("other"): {other}.'
        + f"\n\nALREADY ON THE WORKSHEET:\n{already}"
        + "\n\nNEW MATERIAL:\n"
        + "\n\n".join(blocks)
    )
    return [{"role": "user", "content": text}]


def postprocess(
    result: WorksheetUpdate, case: Case, role: Role, existing: list[WorksheetEntryRef]
) -> list[WorksheetNote]:
    """Keep only well-formed, grounded, new entries: a valid side for the section, real paragraphs, no repeats."""
    docs = {d.id: d for d in case.visible_documents(role.id)}
    out: list[WorksheetNote] = []
    for note in result.items:
        sided = note.section in SIDED_SECTIONS
        if sided and note.side == "both":
            continue  # which side? unknowable: leave it out rather than guess
        side = note.side if sided else "both"
        text = humanize_ids(" ".join(note.text.split()), docs.values())
        if not text or len(text) > 400:
            continue
        citations: list[Citation] = []
        for c in note.citations:
            doc = docs.get(c.doc_id)
            if doc and 1 <= c.paragraph <= len(doc.paragraphs) and c not in citations:
                citations.append(c)
        if not citations:
            continue  # nothing to point at: not grounded
        same = [e.text for e in existing if e.section == note.section and e.side == side]
        same += [n.text for n in out if n.section == note.section and n.side == side]
        if any(_repeats(text, other) for other in same):
            continue
        out.append(WorksheetNote(section=note.section, side=side, text=text, citations=citations[:3]))
    return out


def _repeats(a: str, b: str) -> bool:
    x, y = normalize(a).lower(), normalize(b).lower()
    return x in y or y in x or similarity(a, b) >= 0.6


def update_worksheet(
    llm: LLMClient | None,
    case: Case,
    role: Role,
    existing: list[WorksheetEntryRef],
    material: list[WorksheetMaterial],
) -> list[WorksheetNote]:
    """New entries for the worksheet. Needs a model: without one there is nothing to add."""
    if llm is None or not material:
        return []
    result = llm.parse(
        task="worksheet",
        system=SYSTEM,
        messages=build_messages(case, role, existing, material),
        output_format=WorksheetUpdate,
    )
    return postprocess(result, case, role, existing)
