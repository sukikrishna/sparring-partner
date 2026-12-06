import json

from sparring_partner import agents
from sparring_partner.agents import chat, gaps, support
from sparring_partner.agents.structure import heuristic_structure
from sparring_partner.agents.common import anchor_quote, history_messages, humanize_ids
from sparring_partner.llm import StubLLMClient
from sparring_partner.schemas import (
    CaseAnswer,
    ChatTurn,
    Citation,
    DocAnswer,
    FrameItem,
    Gap,
    GapRef,
    GapSet,
    Insight,
    IslandOfAgreement,
    PartyView,
    StructuredView,
    SupportedPassage,
    SupportSet,
)

NOTES = (
    "honestly the stadium might be ok. BA pays 6 SD per person per day so that should mostly cover it.\n\n"
    "police can handle gathering people at the stadium."
)

# A sentence that only appears in the Border Authority officer's restricted instructions.
OFFICER_ONLY = "possibly as many as one in five"


def _gap(**kw):
    base = dict(
        quote="BA pays 6 SD per person per day so that should mostly cover it.",
        title="Costs covered",
        question="What would it cost?",
        assumption="Compensation covers costs.",
        lens="Resources",
        doc_ids=["finance-memo"],
        verdict="contradicted",
        basis="conflicting_information",
        finding="The finance memo says compensation is paid only after 90 days.",
        evidence=[Citation(doc_id="finance-memo", paragraph=27)],
        severity="high",
    )
    base.update(kw)
    return Gap(**base)


# ------------------------------------------------------------- quote anchoring


def test_anchor_quote_exact_and_whitespace():
    assert anchor_quote("police can handle gathering people", NOTES) == "police can handle gathering people"
    assert anchor_quote("police  can\nhandle gathering people", NOTES) == "police can handle gathering people"


def test_anchor_quote_fuzzy_sentence():
    fixed = anchor_quote("BA pays 6 SD per person per day so this should mostly cover it", NOTES)
    assert fixed == "BA pays 6 SD per person per day so that should mostly cover it."


def test_anchor_quote_rejects_invented_text():
    assert anchor_quote("We will walk away if they refuse", NOTES) is None


def test_history_alternates():
    msgs = history_messages(
        [ChatTurn(role="assistant", content="hi"), ChatTurn(role="user", content="a"), ChatTurn(role="user", content="b")]
    )
    roles = [m["role"] for m in msgs]
    assert roles == ["user", "assistant", "user", "assistant"]
    assert msgs[2]["content"] == "a\n\nb"


# ------------------------------------------------------------------ gaps


def test_find_gaps_postprocesses(qiso):
    stub = StubLLMClient(
        {
            GapSet: lambda call: GapSet(
                gaps=[
                    _gap(severity="medium"),
                    _gap(
                        quote="police can handle gathering people at the stadium",
                        doc_ids=["hq-instructions", "police-memo"],
                        evidence=[Citation(doc_id="police-memo", paragraph=6)],
                    ),
                    _gap(quote="This sentence is not in the notes at all."),
                    _gap(quote="BA pays 6 SD per person per day so that should mostly cover it."),  # duplicate
                    _gap(  # only documents the role cannot see
                        quote="police can handle gathering",
                        doc_ids=["hq-instructions"],
                        verdict="uncertain",
                        basis="no_reliable_evidence",
                        evidence=[],
                    ),
                ]
            )
        }
    )
    out = agents.find_gaps(stub, qiso, qiso.role("mayor"), NOTES, max_gaps=4)
    assert [g.quote for g in out] == [
        "police can handle gathering people at the stadium",
        "BA pays 6 SD per person per day so that should mostly cover it.",
    ]
    assert out[0].doc_ids == ["police-memo"]  # invisible document dropped
    for g in out:
        assert g.quote in NOTES


def test_find_gaps_validates_evidence_and_skips_ignored(qiso):
    stub = StubLLMClient(
        {
            GapSet: lambda call: GapSet(
                gaps=[
                    _gap(
                        doc_ids=["finance-memo", "police-memo"],
                        evidence=[
                            Citation(doc_id="police-memo", paragraph=6),
                            Citation(doc_id="finance-memo", paragraph=27),
                            Citation(doc_id="finance-memo", paragraph=27),  # repeated
                            Citation(doc_id="finance-memo", paragraph=500),  # no such paragraph
                            Citation(doc_id="hq-instructions", paragraph=1),  # invisible to the mayor
                            Citation(doc_id="ba-letter", paragraph=9),  # a real document the model forgot to list
                        ],
                    ),
                    _gap(quote="police can handle gathering people at the stadium", doc_ids=["police-memo"]),
                ]
            )
        }
    )
    out = agents.find_gaps(stub, qiso, qiso.role("mayor"), NOTES, ignore=["police can handle gathering people"])
    assert len(out) == 1  # the second passage overlaps one the negotiator dismissed
    assert out[0].verdict == "contradicted" and out[0].basis == "conflicting_information"
    assert [(c.doc_id, c.paragraph) for c in out[0].evidence] == [("finance-memo", 27), ("police-memo", 6), ("ba-letter", 9)]
    assert out[0].doc_ids == ["finance-memo", "police-memo", "ba-letter"]  # a cited document is always worth reading
    assert "<skip>police can handle gathering people</skip>" in json.dumps(stub.calls[0]["messages"])


def _run_one(qiso, **kw):
    stub = StubLLMClient({GapSet: lambda call: GapSet(gaps=[_gap(**kw)])})
    out = agents.find_gaps(stub, qiso, qiso.role("mayor"), NOTES)
    assert len(out) == 1
    return out[0]


def _run_all(qiso, *gaps_):
    stub = StubLLMClient({GapSet: lambda call: GapSet(gaps=list(gaps_))})
    return agents.find_gaps(stub, qiso, qiso.role("mayor"), NOTES)


def test_red_without_a_verifiable_paragraph_is_dropped_not_relabelled(qiso):
    """Turning it into "No reliable evidence" would claim the documents were checked and found silent."""
    assert _run_all(qiso, _gap(verdict="contradicted", evidence=[Citation(doc_id="finance-memo", paragraph=999)])) == []
    assert _run_all(qiso, _gap(verdict="contradicted", evidence=[])) == []


def test_incomplete_analysis_is_a_kind_of_red(qiso):
    g = _run_one(qiso, verdict="contradicted", basis="incomplete_analysis", finding="The note ignores the 90-day delay.")
    assert (g.verdict, g.basis) == ("contradicted", "incomplete_analysis")
    assert g.finding == "The note ignores the 90-day delay." and g.evidence
    assert _run_all(qiso, _gap(verdict="contradicted", basis="incomplete_analysis", evidence=[])) == []  # needs a paragraph


def test_no_reliable_evidence_opens_with_the_fixed_phrase_and_highlights_nothing(qiso):
    g = _run_one(qiso, verdict="uncertain", basis="no_reliable_evidence", finding="Probably fine?", evidence=[Citation(doc_id="finance-memo", paragraph=27)])
    assert (g.verdict, g.basis, g.finding, g.evidence) == ("uncertain", "no_reliable_evidence", "No reliable evidence", [])


def test_no_reliable_evidence_keeps_the_models_explanation_of_the_problem(qiso):
    title = qiso.document("finance-memo", "mayor").title
    why = "No reliable evidence: only an unverified forwarded chat (finance-memo) says so."
    g = _run_one(qiso, verdict="uncertain", basis="no_reliable_evidence", finding=why, evidence=[])
    assert g.finding == f"No reliable evidence: only an unverified forwarded chat (“{title}”) says so." and g.evidence == []
    g = _run_one(qiso, verdict="uncertain", basis="no_reliable_evidence", finding="no reliable evidence: the documents are silent on it.", evidence=[])
    assert g.finding.startswith("no reliable evidence")  # case-insensitive match on the opening phrase


def test_balanced_evidence_keeps_its_paragraphs_and_its_statement(qiso):
    cites = [Citation(doc_id="finance-memo", paragraph=27), Citation(doc_id="finance-memo", paragraph=26)]
    g = _run_one(qiso, verdict="uncertain", basis="balanced_evidence", finding="The memo and the letter disagree on timing.", evidence=cites)
    assert (g.verdict, g.basis) == ("uncertain", "balanced_evidence")
    assert g.finding == "The memo and the letter disagree on timing."
    assert [c.paragraph for c in g.evidence] == [26, 27]


def test_balanced_evidence_without_paragraphs_is_dropped(qiso):
    assert _run_all(qiso, _gap(verdict="uncertain", basis="balanced_evidence", finding="x", evidence=[])) == []


def test_red_basis_is_always_conflicting_information(qiso):
    g = _run_one(qiso, verdict="contradicted", basis="balanced_evidence", finding="")
    assert g.basis == "conflicting_information" and g.finding  # a missing statement gets a generic one


def test_gap_prompt_asks_for_the_narrowest_quote():
    assert "NARROWEST span" in gaps.SYSTEM
    assert "separate" in gaps.SYSTEM and "never the whole sentence" in gaps.SYSTEM


def test_support_prompt_quotes_the_notes_and_accepts_a_partys_own_position(qiso):
    assert "NEGOTIATOR'S NOTES" in support.SYSTEM and "never from a document" in support.SYSTEM
    assert "states its own position" in support.SYSTEM
    msg = json.dumps(support.build_messages(qiso, qiso.role("mayor"), "n", 3))
    assert "not from the documents" in msg


def test_gap_prompt_states_the_rules_for_red_and_amber():
    text = gaps.SYSTEM
    assert "reliable documents weigh against the passage" in text
    assert "directly or in part" in text
    assert 'starts with "No reliable evidence"' in text
    assert "conflicting_information" in text and "incomplete_analysis" in text and "balanced_evidence" in text
    assert "merely because its source is partisan" in text  # a party's own statement is evidence of its own position


def test_gap_prompt_is_not_picky_about_hedged_or_brief_passages():
    """Advisor feedback: hedged claims and claims that are right in outline should not be flagged."""
    text = gaps.SYSTEM
    assert "already marked as tentative" in text and '"potentially"' in text
    assert 'never flag it as "no reliable evidence"' in text
    assert "not for missing detail, nuance or elaboration" in text
    assert "The bar for qualifying is high" in text and "Every passage that clears this bar should be returned" in text
    assert "What am I unsure about, and what do I still need to find out?" in text  # matches the notes' third question


def test_there_is_no_limit_on_the_number_of_gaps_by_default(qiso):
    sentences = [f"claim number {i} about the stadium plan." for i in range(7)]
    notes = " ".join(sentences)
    stub = StubLLMClient({GapSet: lambda call: GapSet(gaps=[_gap(quote=q, title=f"Gap {i}") for i, q in enumerate(sentences)])})
    out = agents.find_gaps(stub, qiso, qiso.role("mayor"), notes)
    assert len(out) == 7  # nothing is cut off at some fixed number
    assert "Return every gap that qualifies." in json.dumps(stub.calls[0]["messages"])
    assert "Return at most" not in json.dumps(stub.calls[0]["messages"])
    # an explicit cap is still honoured for API callers who ask for one
    capped = agents.find_gaps(stub, qiso, qiso.role("mayor"), notes, max_gaps=3)
    assert len(capped) == 3
    assert "Return at most 3 gaps." in json.dumps(stub.calls[1]["messages"])


def test_gap_prompt_contains_only_visible_documents(qiso):
    """Information barrier: the mayor's prompt never includes the officer's private documents."""
    mayor_prompt = json.dumps(gaps.build_messages(qiso, qiso.role("mayor"), NOTES, 4))
    officer_prompt = json.dumps(gaps.build_messages(qiso, qiso.role("border-officer"), NOTES, 4))
    assert OFFICER_ONLY not in mayor_prompt
    assert OFFICER_ONLY in officer_prompt  # positive control
    assert "Weekly shortfall" in mayor_prompt and "Weekly shortfall" not in officer_prompt


def test_case_chat_prompt_respects_barrier(qiso):
    passages = chat.retrieve_for_case_chat(qiso, qiso.role("mayor"), "military-age men armed groups one in five", [])
    msgs = json.dumps(chat.build_case_messages(qiso, qiso.role("mayor"), NOTES, passages, [], "q"))
    assert OFFICER_ONLY not in msgs


# --------------------------------------------------------------- supported passages

SUPPORT_NOTES = "church is hosting ~900 in halls and homes. police can handle gathering people at the stadium."


def _passage(quote, *cites):
    return SupportedPassage(quote=quote, citations=[Citation(doc_id=d, paragraph=n) for d, n in cites])


def test_find_supported_postprocesses(qiso):
    stub = StubLLMClient(
        {
            SupportSet: lambda call: SupportSet(
                passages=[
                    _passage("church is hosting ~900 in halls and homes", ("church-letter", 7), ("church-letter", 7)),
                    _passage("church is hosting ~900 in halls and homes", ("finance-memo", 29)),  # duplicate quote
                    _passage("The moon is made of cheese and nobody can tell me otherwise", ("church-letter", 7)),  # invented
                    _passage("police can handle gathering people", ("hq-instructions", 2), ("police-memo", 999)),  # no valid cite
                    _passage("police can handle gathering people at the stadium", ("hq-instructions", 2), ("police-memo", 6)),
                ]
            )
        }
    )
    out = agents.find_supported(stub, qiso, qiso.role("mayor"), SUPPORT_NOTES)
    assert [p.quote for p in out] == [
        "church is hosting ~900 in halls and homes",
        "police can handle gathering people at the stadium",
    ]
    assert out[0].citations == [Citation(doc_id="church-letter", paragraph=7)]  # repeated citation collapsed
    assert out[1].citations == [Citation(doc_id="police-memo", paragraph=6)]  # invisible document dropped
    for p in out:
        assert p.quote in SUPPORT_NOTES


def test_there_is_no_limit_on_supported_passages_by_default(qiso):
    sentences = [f"fact number {i} about the camp." for i in range(9)]
    notes = " ".join(sentences)
    stub = StubLLMClient({SupportSet: lambda call: SupportSet(passages=[_passage(q, ("church-letter", 7)) for q in sentences])})
    assert len(agents.find_supported(stub, qiso, qiso.role("mayor"), notes)) == 9  # not cut off at 6
    assert "Return every supported passage." in json.dumps(stub.calls[0]["messages"])
    assert "Return at most" not in json.dumps(stub.calls[0]["messages"])
    assert len(agents.find_supported(stub, qiso, qiso.role("mayor"), notes, max_passages=4)) == 4  # an explicit cap still works


def test_find_supported_without_model_or_notes_is_empty(qiso):
    assert agents.find_supported(None, qiso, qiso.role("mayor"), SUPPORT_NOTES) == []
    stub = StubLLMClient({SupportSet: lambda call: SupportSet(passages=[])})
    assert agents.find_supported(stub, qiso, qiso.role("mayor"), "  ") == []
    assert stub.calls == []


def test_support_prompt_respects_barrier(qiso):
    mayor_prompt = json.dumps(support.build_messages(qiso, qiso.role("mayor"), SUPPORT_NOTES, 6))
    officer_prompt = json.dumps(support.build_messages(qiso, qiso.role("border-officer"), SUPPORT_NOTES, 6))
    assert OFFICER_ONLY not in mayor_prompt
    assert OFFICER_ONLY in officer_prompt  # positive control


# ------------------------------------------------------- document titles, not ids


def test_humanize_ids_uses_titles_and_leaves_ordinary_words_alone(qiso):
    docs = qiso.visible_documents("mayor")
    fm = qiso.document("finance-memo", "mayor").title
    pr = qiso.document("protocols", "mayor").title
    out = humanize_ids('The memo (finance-memo) and "finance-memo", `finance-memo` ¶27; also finance-memo2.', docs)
    assert out == f"The memo (“{fm}”) and “{fm}”, “{fm}” ¶27; also finance-memo2."
    # "protocols" is an ordinary word as well as an id: only a clear id use is replaced
    assert humanize_ids("Under the protocols, see protocols ¶13 and \"protocols\".", docs) == f"Under the protocols, see “{pr}” ¶13 and “{pr}”."
    # ids of documents the role cannot see are never touched, and text without ids is unchanged
    assert humanize_ids("hq-instructions says so", docs) == "hq-instructions says so"
    assert humanize_ids("", docs) == "" and humanize_ids("plain", []) == "plain"


def test_prompts_tell_the_model_to_use_titles_not_ids():
    from sparring_partner.agents.common import PRINCIPLES

    assert "by its title in quotation marks, never by its id" in PRINCIPLES


def test_gap_text_says_titles_not_ids(qiso):
    title = qiso.document("finance-memo", "mayor").title
    g = _run_one(
        qiso,
        finding="The finance-memo says compensation arrives only after 90 days.",
        question="What does finance-memo ¶27 imply?",
        assumption="Compensation covers costs (see finance-memo).",
    )
    assert "finance-memo" not in g.finding + g.question + g.assumption
    assert g.finding == f"The “{title}” says compensation arrives only after 90 days."
    assert g.question == f"What does “{title}” ¶27 imply?"


def test_chat_answers_say_titles_not_ids(qiso):
    title = qiso.document("police-memo", "mayor").title
    doc = qiso.document("police-memo", "mayor")
    stub = StubLLMClient({DocAnswer: lambda c: DocAnswer(answer="police-memo says 22 officers.", cited_paragraphs=[6], key_finding="police-memo: 22.", follow_ups=["Ask police-memo more?"])})
    ans = agents.doc_chat(stub, qiso, qiso.role("mayor"), doc, "How many officers?")
    assert ans.answer == f"“{title}” says 22 officers."
    assert ans.key_finding == f"“{title}”: 22." and ans.follow_ups == [f"Ask “{title}” more?"]
    stub = StubLLMClient({CaseAnswer: lambda c: CaseAnswer(answer="See police-memo.", citations=[], key_finding=None, follow_ups=[])})
    assert agents.case_chat(stub, qiso, qiso.role("mayor"), "q").answer == f"See “{title}”."


# ------------------------------------------------------------------ chats


def test_doc_chat_filters_bad_citations(qiso):
    doc = qiso.document("police-memo", "mayor")
    stub = StubLLMClient(
        {DocAnswer: lambda c: DocAnswer(answer="22 officers.", cited_paragraphs=[6, 6, 99, 0], key_finding="k", follow_ups=["a", "b", "c"])}
    )
    ans = agents.doc_chat(stub, qiso, qiso.role("mayor"), doc, "How many officers?")
    assert ans.cited_paragraphs == [6]
    assert len(ans.follow_ups) == 2
    first = stub.calls[0]["messages"][0]["content"][0]
    assert first["cache_control"] == {"type": "ephemeral"}
    assert "22 sworn officers" in first["text"]


def test_doc_chat_gets_the_whole_card_and_the_notes(qiso):
    doc = qiso.document("finance-memo", "mayor")
    gap = GapRef(
        quote="BA pays 6 SD per person per day so that should mostly cover it.",
        title="Stadium costs are covered",
        question="What would it cost?",
        assumption="Compensation covers costs.",
        verdict="contradicted",
        basis="incomplete_analysis",
        finding="The note ignores that compensation arrives only after 90 days.",
        evidence=[Citation(doc_id="finance-memo", paragraph=27), Citation(doc_id="ba-letter", paragraph=9)],
    )
    stub = StubLLMClient({DocAnswer: lambda c: DocAnswer(answer="a", cited_paragraphs=[27], key_finding=None, follow_ups=[])})
    agents.doc_chat(stub, qiso, qiso.role("mayor"), doc, "When is compensation paid?", NOTES, gap)
    context = stub.calls[0]["messages"][0]["content"][1]["text"]
    assert NOTES in context  # the notes the passage comes from
    assert "<passage>BA pays 6 SD per person per day so that should mostly cover it.</passage>" in context
    for part in (
        "Stadium costs are covered",
        "red:",
        "overlooks something that matters",
        "Compensation covers costs.",
        "What would it cost?",
        "arrives only after 90 days",
        "[27]",
    ):
        assert part in context, part
    assert "[9]" not in context  # a paragraph of another document is not this document's
    assert "other documents" not in context  # ...but this one does have paragraphs the card points to


def test_doc_chat_card_for_a_supported_passage_and_for_other_documents(qiso):
    doc = qiso.document("police-memo", "mayor")
    card = chat.format_card(
        GapRef(quote="church is hosting ~900", verdict="supported", evidence=[Citation(doc_id="church-letter", paragraph=7)]), doc
    )
    assert "green: the documents support this passage" in card
    assert "points to paragraphs in other documents" in card
    assert "Finding" not in card and "Question" not in card
    no_evidence = chat.format_card(GapRef(quote="q", verdict="uncertain", basis="no_reliable_evidence", finding="No reliable evidence"), doc)
    assert "no reliable evidence either way" in no_evidence and "- Finding:" not in no_evidence


def test_case_chat_filters_citations_to_visible_docs(qiso):
    stub = StubLLMClient(
        {
            CaseAnswer: lambda c: CaseAnswer(
                answer="x",
                citations=[
                    Citation(doc_id="finance-memo", paragraph=27),
                    Citation(doc_id="finance-memo", paragraph=27),
                    Citation(doc_id="hq-instructions", paragraph=1),
                    Citation(doc_id="finance-memo", paragraph=500),
                ],
                key_finding=None,
                follow_ups=[],
            )
        }
    )
    ans = agents.case_chat(stub, qiso, qiso.role("mayor"), "When is compensation paid?")
    assert [(c.doc_id, c.paragraph) for c in ans.citations] == [("finance-memo", 27)]


def test_offline_answers_are_extractive(qiso):
    doc = qiso.document("finance-memo", "mayor")
    ans = agents.doc_chat(None, qiso, qiso.role("mayor"), doc, "compensation paid after 90 days")
    assert 27 in ans.cited_paragraphs
    assert ans.key_finding is None
    case_ans = agents.case_chat(None, qiso, qiso.role("mayor"), "how many sworn officers")
    assert case_ans.citations


# -------------------------------------------------------------- structure


def _view(**overrides):
    empty = []
    view = dict(
        objective=[FrameItem(text="Keep calm", basis="notes", ref="stadium might be ok")],
        parties=[PartyView(party="You", position=[], interests=[FrameItem(text="x", basis="insight", ref="nope")], values=[])],
        island_of_agreement=IslandOfAgreement(convergent_facts=empty, contested_facts=empty, shared_norms=empty, divergent_norms=empty),
        stakeholders=[FrameItem(text="Police", basis="notes", ref="not actually in notes")],
        red_lines=[],
        alternatives=[],
        options=[FrameItem(text="i", basis="insight", ref="ins-1")],
        open_questions=[],
    )
    view.update(overrides)
    return StructuredView(**view)


def test_structure_verifies_provenance(qiso):
    stub = StubLLMClient({StructuredView: lambda c: _view()})
    insights = [Insight(id="ins-1", text="t", author="ai", origin="doc-chat")]
    view = agents.structure(stub, qiso, qiso.role("mayor"), NOTES, insights)
    assert view.objective[0].ref == "stadium might be ok"
    assert view.parties[0].interests[0].basis == "framework"  # unknown insight id downgraded
    assert view.stakeholders[0].ref == ""  # ref not found in notes cleared
    assert view.options[0].basis == "insight"
    assert '<insight id="ins-1"' in stub.calls[0]["messages"][0]["content"][1]["text"]


def test_heuristic_structure_never_invents():
    from sparring_partner.schemas import Role

    role = Role(id="r", name="Mayor", brief="", counterpart="officer")
    view = heuristic_structure(role, "What I want: keep families together. We will never use force.", [])
    assert any("keep families together" in i.text for i in view.objective)
    assert any("never use force" in i.text for i in view.red_lines)
    assert all(i.basis == "framework" for i in view.open_questions)


def test_negotiation_framework_reaches_every_agent():
    """Practitioner guidance (facts and norms, the iceberg, stakeholders) is shared by all agents."""
    from importlib import import_module

    from sparring_partner.agents import chat, negotiation, support, worksheet

    # the package exports functions named recheck and structure, so take the modules themselves
    recheck, structure = (import_module(f"sparring_partner.agents.{m}") for m in ("recheck", "structure"))

    for system in (gaps.SYSTEM, chat.DOC_SYSTEM, chat.CASE_SYSTEM, support.SYSTEM, worksheet.SYSTEM,
                   structure.SYSTEM, recheck.SYSTEM):
        assert negotiation.FRAMEWORK in system
    # Socratic questions where the tool asks the negotiator something
    assert negotiation.SOCRATIC in gaps.SYSTEM and negotiation.SOCRATIC in chat.DOC_SYSTEM
    assert "motives are hypotheses by nature" in gaps.SYSTEM
    assert 'Never flag a motive as "no reliable evidence"' in gaps.SYSTEM
    assert gaps.SYSTEM.index("Phrasing the `question`") > gaps.SYSTEM.index("Task:")  # after gaps are defined
    assert "Keep that question out of `follow_ups`" in chat.DOC_SYSTEM
    assert "island of agreement" in worksheet.SYSTEM.lower()
