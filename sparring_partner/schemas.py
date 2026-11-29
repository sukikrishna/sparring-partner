"""Data models: the case corpus, agent outputs, and API payloads.

Agent output models are passed to Claude as structured-output schemas, so
their field descriptions double as instructions. Keep them precise.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# =============================================================================
# Corpus
# =============================================================================


class Document(BaseModel):
    id: str
    title: str
    kind: str = Field(description="Short genre label, e.g. 'Memo', 'Group chat', 'News'.")
    #: Role ids that may see this document. Shared documents list every role.
    visible_to: list[str]
    paragraphs: list[str]
    source: str = Field(default="", description="Path of the raw file, relative to the raw dir.")


class Role(BaseModel):
    id: str
    name: str
    #: Who the user is in this role and what they are preparing for.
    brief: str
    counterpart: str = ""
    #: Short name of the party this role speaks for ("Food Without Borders"), shown on the worksheet.
    #: Falls back to the role name.
    side: str = ""
    #: Starting notes shown in the Human-Only editor for this role (may be empty).
    starter_notes: str = ""
    #: Documents a newcomer to this role should read first, in order.
    start_here: list[str] = Field(default_factory=list)


class Case(BaseModel):
    id: str
    title: str
    summary: str
    roles: list[Role]
    documents: list[Document]

    def role(self, role_id: str) -> Role:
        for r in self.roles:
            if r.id == role_id:
                return r
        raise KeyError(f"case {self.id!r} has no role {role_id!r}")

    def visible_documents(self, role_id: str) -> list[Document]:
        """The information barrier: only documents this role is allowed to see."""
        self.role(role_id)  # validate
        return [d for d in self.documents if role_id in d.visible_to]

    def document(self, doc_id: str, role_id: str) -> Document:
        for d in self.visible_documents(role_id):
            if d.id == doc_id:
                return d
        raise KeyError(f"document {doc_id!r} is not visible to role {role_id!r}")


# =============================================================================
# Agent outputs
# =============================================================================

Lens = Literal[
    "Facts",
    "Interests",
    "Stakeholders",
    "Leverage",
    "Alternatives",
    "Red lines",
    "Resources",
    "Process",
    "Relationship",
]


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doc_id: str
    paragraph: int


GapBasis = Literal["conflicting_information", "incomplete_analysis", "balanced_evidence", "no_reliable_evidence"]

#: The two kinds of red (verdict "contradicted").
RED_BASES = ("conflicting_information", "incomplete_analysis")

#: The finding of every gap whose documents give no reliable basis to judge either way.
NO_RELIABLE_EVIDENCE = "No reliable evidence"


class Gap(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quote: str = Field(
        description="An EXACT, verbatim substring of the negotiator's notes: the narrowest span that carries the "
        "questionable assumption (a parenthetical, clause or phrase if that is all that is in question, not the "
        "whole sentence). Copy characters exactly; do not paraphrase."
    )
    title: str = Field(description="3-7 word label for the gap, e.g. 'Stadium costs are covered'.")
    question: str = Field(
        description="A single probing question that leads the negotiator to examine the assumption "
        "themselves. Do not state the answer."
    )
    assumption: str = Field(description="The assumption the passage relies on, stated plainly.")
    lens: Lens = Field(description="Which negotiation lens the gap belongs to.")
    doc_ids: list[str] = Field(
        description="1-3 document ids (from the provided list) worth reading about the passage, most relevant "
        "first. They need not all appear in `evidence`."
    )
    verdict: Literal["contradicted", "uncertain"] = Field(
        description="Which way the evidence points. 'contradicted' (red): reliable documents weigh against the "
        "passage, either because they conflict with it or because they show it leaves out something that matters. "
        "Choose it whenever you can point to a specific paragraph from a reliable source that does this. "
        "'uncertain' (amber): the documents give no reliable basis to judge either way. Choose it only when you "
        "cannot point to such a paragraph."
    )
    basis: GapBasis = Field(
        description="Why. For contradicted gaps: 'conflicting_information' when a document states something that "
        "conflicts with what the passage claims (one conflicting fact, figure, rule or statement is enough); "
        "'incomplete_analysis' when no document contradicts the passage but the documents show that its analysis "
        "overlooks something that matters (a stakeholder, constraint, cost, risk or consequence). For uncertain "
        "gaps: 'no_reliable_evidence' when the documents are silent or the only sources are rumour, social media or "
        "unverified; 'balanced_evidence' when reliable documents genuinely point both ways and neither outweighs "
        "the other."
    )
    finding: str = Field(
        description="One sentence stating what the evidence shows, naming the source. For "
        "'conflicting_information': what the conflicting document says. For 'incomplete_analysis': what the "
        "passage overlooks and where the documents show it. For 'balanced_evidence': what points each way. For "
        "'no_reliable_evidence': 'No reliable evidence', then after a colon one short clause on the problem: the "
        "documents are silent, or what the only source is and why it does not count."
    )
    evidence: list[Citation] = Field(
        description="(document id, 1-based paragraph number) pairs. For 'conflicting_information': the paragraphs "
        "that conflict with the passage. For 'incomplete_analysis': the paragraphs that show what it overlooks. "
        "Both need at least one. For 'balanced_evidence': the reliable paragraphs on both sides. For "
        "'no_reliable_evidence': an empty list."
    )
    severity: Literal["high", "medium", "low"]


class GapSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gaps: list[Gap]


class DocAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(description="2-5 sentence answer grounded only in the open document.")
    cited_paragraphs: list[int] = Field(description="1-based paragraph numbers the answer relies on.")
    key_finding: str | None = Field(
        description="One self-contained sentence worth saving to the synthesis board, or null if the "
        "answer contains nothing new or the document is silent."
    )
    follow_ups: list[str] = Field(description="Up to 2 short follow-up questions the negotiator could ask next.")


class SupportedPassage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quote: str = Field(
        description="An EXACT, verbatim substring of the NEGOTIATOR'S NOTES (never of a document): just the clause "
        "of the notes whose claim the documents confirm. Copy characters exactly; do not paraphrase."
    )
    citations: list[Citation] = Field(
        description="1-2 (document id, 1-based paragraph number) pairs where the documents state it plainly."
    )


class SupportSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    passages: list[SupportedPassage]


class CaseAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(description="2-6 sentence answer grounded only in the provided passages.")
    citations: list[Citation]
    key_finding: str | None = Field(
        description="One self-contained sentence worth saving to the synthesis board, or null."
    )
    follow_ups: list[str] = Field(description="Up to 2 short follow-up questions.")


Basis = Literal["notes", "insight", "framework"]


class FrameItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    basis: Basis = Field(
        description="'notes' if restated from the negotiator's own notes, 'insight' if taken from a saved "
        "insight, 'framework' if it is a prompt the framework raises that the notes do not answer."
    )
    ref: str = Field(
        description="For 'notes': the short verbatim phrase from the notes it restates. For 'insight': the "
        "insight id. For 'framework': empty string."
    )


class PartyView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    party: str
    position: list[FrameItem] = Field(description="What they say they want (the visible demand).")
    interests: list[FrameItem] = Field(description="Why they want it: needs, concerns, pressures.")
    values: list[FrameItem] = Field(description="Underlying norms, identity, principles.")


class IslandOfAgreement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    convergent_facts: list[FrameItem]
    contested_facts: list[FrameItem]
    shared_norms: list[FrameItem]
    divergent_norms: list[FrameItem]


class StructuredView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objective: list[FrameItem]
    parties: list[PartyView] = Field(description="Your own side first, then the counterpart, then others.")
    island_of_agreement: IslandOfAgreement
    stakeholders: list[FrameItem] = Field(description="Who influences the counterpart, and how.")
    red_lines: list[FrameItem]
    alternatives: list[FrameItem] = Field(description="What you will do if no agreement is reached (BATNA).")
    options: list[FrameItem] = Field(description="Possible trades or packages the notes mention or imply.")
    open_questions: list[FrameItem] = Field(
        description="Questions the framework raises that the notes and insights leave unanswered."
    )


class RecheckResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolved: bool = Field(description="True if the revised text no longer relies on the flagged assumption.")
    explanation: str = Field(description="One sentence on why.")


# =============================================================================
# Negotiation worksheet (the AI-Synthesis column)
# =============================================================================

WorksheetSection = Literal[
    "position",  # tab 1: a side's stated position
    "underneath",  # tab 1: needs, fears, values and motives behind it
    "shared_facts",  # tab 2: where the sides agree
    "shared_values",
    "contested_facts",  # tab 2: where they disagree
    "clashing_values",
    "option",  # tab 3: a possible deal, trade or package
    "alternative",  # tab 3: what a side does if there is no agreement
    "red_line",  # tab 3: what a side will not concede
]
WorksheetSide = Literal["own", "other", "both"]

#: Sections that belong to one side. The others are about both sides (side "both").
SIDED_SECTIONS = ("position", "underneath", "alternative", "red_line")


class WorksheetNote(BaseModel):
    """One entry for the worksheet: a short statement, filed under a section, with its source paragraphs."""

    model_config = ConfigDict(extra="forbid")

    section: WorksheetSection = Field(description="Which part of the worksheet the statement belongs to.")
    side: WorksheetSide = Field(
        description="'own' (the negotiator's side) or 'other' (the counterpart) for position, underneath, "
        "alternative and red_line; 'both' for every other section."
    )
    text: str = Field(description="One plain sentence (under 35 words) stating it, grounded in the material.")
    citations: list[Citation] = Field(
        description="1-3 (document id, 1-based paragraph number) pairs the statement rests on, taken only from "
        "the paragraphs given with the new material."
    )


class WorksheetUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[WorksheetNote] = Field(description="Only what is new for the worksheet; empty if nothing is.")


# =============================================================================
# API payloads
# =============================================================================


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class GapRef(BaseModel):
    """The card a chat is attached to, if any (chats can also be general): a gap, or a supported passage."""

    quote: str
    question: str = ""
    assumption: str = ""
    title: str = ""
    #: What the highlight was: a gap (red 'contradicted' / amber 'uncertain') or 'supported' (green).
    verdict: Literal["contradicted", "uncertain", "supported"] | None = None
    basis: str = ""
    finding: str = ""
    #: The paragraphs the card points to.
    evidence: list[Citation] = Field(default_factory=list)


class Insight(BaseModel):
    id: str
    text: str
    author: Literal["human", "ai"]
    origin: str = ""


class GapsRequest(BaseModel):
    case_id: str
    role_id: str
    notes: str
    #: No limit by default: every passage that qualifies is returned. An explicit cap is still accepted.
    max_gaps: int | None = Field(default=None, ge=1, le=100)
    #: Passages the negotiator marked "not a gap": never flag them (or text overlapping them) again.
    ignore: list[str] = Field(default_factory=list, max_length=50)


class DocChatRequest(BaseModel):
    case_id: str
    role_id: str
    doc_id: str
    notes: str = ""
    gap: GapRef | None = None
    history: list[ChatTurn] = []
    question: str


class CaseChatRequest(BaseModel):
    case_id: str
    role_id: str
    notes: str = ""
    history: list[ChatTurn] = []
    question: str


class StructureRequest(BaseModel):
    case_id: str
    role_id: str
    notes: str
    insights: list[Insight] = []


class WorksheetEntryRef(BaseModel):
    """What is already on the worksheet, so that the model adds only what is new."""

    section: WorksheetSection
    side: WorksheetSide
    text: str


class WorksheetMaterial(BaseModel):
    """New material for the worksheet: a chat answer, or a passage of the notes the documents support."""

    kind: Literal["answer", "supported"]
    text: str
    question: str = ""
    citations: list[Citation] = Field(default_factory=list)


class WorksheetRequest(BaseModel):
    case_id: str
    role_id: str
    existing: list[WorksheetEntryRef] = Field(default_factory=list, max_length=300)
    material: list[WorksheetMaterial] = Field(min_length=1, max_length=8)


class RecheckRequest(BaseModel):
    case_id: str
    role_id: str
    gap: GapRef
    revised_passage: str
    notes: str = ""
