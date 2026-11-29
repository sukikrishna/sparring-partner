import json

from fastapi.testclient import TestClient

from sparring_partner import agents, llm
from sparring_partner.agents import worksheet
from sparring_partner.api import app
from sparring_partner.corpus import load_case
from sparring_partner.llm import StubLLMClient
from sparring_partner.schemas import (
    Citation,
    WorksheetEntryRef,
    WorksheetMaterial,
    WorksheetNote,
    WorksheetUpdate,
)

client = TestClient(app)

# A sentence that only appears in the Border Authority officer's restricted instructions.
OFFICER_ONLY = "possibly as many as one in five"


def _note(section="underneath", side="own", text="The Mayor fears the reserve runs out in three weeks.", cites=None):
    cites = cites or (("finance-memo", 27),)
    return WorksheetNote(section=section, side=side, text=text, citations=[Citation(doc_id=d, paragraph=n) for d, n in cites])


def _material(text="The reserve covers about three weeks.", *cites, kind="answer"):
    cites = cites or (("finance-memo", 27),)
    return WorksheetMaterial(kind=kind, text=text, question="How long can we pay?", citations=[Citation(doc_id=d, paragraph=n) for d, n in cites])


def _run(case, role_id, notes, existing=(), material=None):
    stub = StubLLMClient({WorksheetUpdate: lambda call: WorksheetUpdate(items=list(notes))})
    out = agents.update_worksheet(stub, case, case.role(role_id), list(existing), material or [_material()])
    return out, stub


# ------------------------------------------------------------------ sides


def test_side_names_come_from_the_case():
    alpha = load_case("alpha-camp")
    assert worksheet.side_names(alpha, alpha.role("fwb")) == ("Food Without Borders", "Camp Commander")
    assert worksheet.side_names(alpha, alpha.role("commander")) == ("Camp Commander", "Food Without Borders")


def test_side_names_fall_back_to_role_names(qiso):
    assert worksheet.side_names(qiso, qiso.role("mayor")) == ("Mayor of Qiso", "Officer of the Border Authority")


# ------------------------------------------------------------ postprocessing


def test_a_valid_entry_is_kept_with_its_source(qiso):
    out, _ = _run(qiso, "mayor", [_note()])
    assert [(n.section, n.side, n.text) for n in out] == [("underneath", "own", "The Mayor fears the reserve runs out in three weeks.")]
    assert out[0].citations == [Citation(doc_id="finance-memo", paragraph=27)]


def test_sections_about_both_sides_always_use_both(qiso):
    out, _ = _run(qiso, "mayor", [_note("shared_facts", "own", "Both sides accept that 6,000 people are in Qiso.")])
    assert out[0].side == "both"


def test_a_one_sided_section_needs_a_side(qiso):
    # "both" for a stated position cannot be filed: it is left out rather than guessed
    assert _run(qiso, "mayor", [_note("position", "both")])[0] == []
    assert _run(qiso, "mayor", [_note("red_line", "other", "The officer will not accept delays.")])[0][0].side == "other"


def test_entries_must_cite_real_paragraphs_of_visible_documents(qiso):
    out, _ = _run(
        qiso,
        "mayor",
        [
            _note(text="Grounded.", cites=[("finance-memo", 27), ("finance-memo", 27), ("finance-memo", 999), ("hq-instructions", 1)]),
            _note(text="Only an invisible document.", cites=[("hq-instructions", 1)]),
            _note(text="Only a paragraph that does not exist.", cites=[("finance-memo", 500)]),
        ],
    )
    assert [n.text for n in out] == ["Grounded."]
    assert out[0].citations == [Citation(doc_id="finance-memo", paragraph=27)]  # repeats, bad and invisible ones dropped


def test_at_most_three_citations_are_kept(qiso):
    out, _ = _run(qiso, "mayor", [_note(text="Many sources.", cites=[("finance-memo", n) for n in (18, 24, 25, 26, 27)])])
    assert len(out[0].citations) == 3


def test_repeats_are_not_added_again(qiso):
    existing = [WorksheetEntryRef(section="underneath", side="own", text="The Mayor fears the reserve runs out in three weeks.")]
    out, _ = _run(
        qiso,
        "mayor",
        [
            _note(text="The mayor fears that the reserve runs out in three weeks."),  # the same, reworded
            _note(text="The police chief is on twelve-hour shifts.", cites=[("police-memo", 6)]),
            _note(text="The police chief is on twelve hour shifts.", cites=[("police-memo", 6)]),  # repeated within the batch
            _note("alternative", "own", "The Mayor fears the reserve runs out in three weeks."),  # another section: fine
        ],
        existing,
    )
    assert [(n.section, n.text) for n in out] == [
        ("underneath", "The police chief is on twelve-hour shifts."),
        ("alternative", "The Mayor fears the reserve runs out in three weeks."),
    ]


def test_ids_become_titles_and_oversized_or_empty_text_is_dropped(qiso):
    title = qiso.document("finance-memo", "mayor").title
    out, _ = _run(qiso, "mayor", [_note(text="  The finance-memo   says\nso.  "), _note(text="   "), _note(text="x" * 401)])
    assert [n.text for n in out] == [f"The “{title}” says so."]


# ------------------------------------------------------------ the prompt


def test_prompt_has_the_existing_sheet_the_material_and_its_paragraphs(qiso):
    existing = [WorksheetEntryRef(section="red_line", side="own", text="No food to militia.")]
    msgs = worksheet.build_messages(qiso, qiso.role("mayor"), existing, [_material(kind="supported")])
    text = json.dumps(msgs)
    assert "Red lines:" in text and "(own) No food to militia." in text
    assert "The reserve covers about three weeks." in text and "How long can we pay?" in text
    assert "a passage of the negotiator's notes that the documents confirm" in text
    assert "<paragraph doc=" in text and "finance-memo" in text
    assert 'Own side (\\"own\\"): Mayor of Qiso' in text


def test_prompt_respects_the_information_barrier(qiso):
    """Even if a client cites a document the role cannot see, its text never reaches the model."""
    bad = _material("A claim.", ("hq-instructions", 2), ("finance-memo", 27))
    mayor = json.dumps(worksheet.build_messages(qiso, qiso.role("mayor"), [], [bad]))
    officer = json.dumps(worksheet.build_messages(qiso, qiso.role("border-officer"), [], [bad]))
    assert OFFICER_ONLY not in mayor
    assert "hq-instructions" not in mayor
    assert OFFICER_ONLY in officer or "hq-instructions" in officer  # positive control


def test_system_prompt_defines_every_section_and_the_rules():
    for section in ("position", "underneath", "shared_facts", "shared_values", "contested_facts", "clashing_values", "option", "alternative", "red_line"):
        assert section in worksheet.SYSTEM
    assert "Never invent" in worksheet.SYSTEM and "Do not repeat" in worksheet.SYSTEM
    assert "by its title in quotation marks" in worksheet.SYSTEM  # from the shared principles


def test_without_a_model_or_material_there_is_nothing_to_add(qiso):
    assert agents.update_worksheet(None, qiso, qiso.role("mayor"), [], [_material()]) == []
    stub = StubLLMClient({WorksheetUpdate: lambda call: WorksheetUpdate(items=[_note()])})
    assert agents.update_worksheet(stub, qiso, qiso.role("mayor"), [], []) == []
    assert stub.calls == []


# ------------------------------------------------------------------ API


def _body(**over):
    body = {
        "case_id": "qiso",
        "role_id": "mayor",
        "existing": [],
        "material": [{"kind": "answer", "text": "The reserve covers about three weeks.", "question": "q", "citations": [{"doc_id": "finance-memo", "paragraph": 27}]}],
    }
    body.update(over)
    return body


def test_api_without_a_model_returns_an_empty_list():
    r = client.post("/api/worksheet", json=_body())
    assert r.status_code == 200 and r.json() == []


def test_api_returns_validated_entries():
    llm.set_client(StubLLMClient({WorksheetUpdate: lambda c: WorksheetUpdate(items=[_note(), _note(text="Invisible.", cites=[("hq-instructions", 1)])])}))
    r = client.post("/api/worksheet", json=_body())
    assert r.status_code == 200
    assert [n["text"] for n in r.json()] == ["The Mayor fears the reserve runs out in three weeks."]
    assert r.json()[0]["citations"] == [{"doc_id": "finance-memo", "paragraph": 27}]


def test_api_rejects_bad_requests():
    assert client.post("/api/worksheet", json=_body(role_id="nobody")).status_code == 404
    assert client.post("/api/worksheet", json=_body(material=[])).status_code == 422
    assert client.post("/api/worksheet", json=_body(existing=[{"section": "nonsense", "side": "own", "text": "x"}])).status_code == 422
    bad_kind = _body()
    bad_kind["material"][0]["kind"] = "rumour"
    assert client.post("/api/worksheet", json=bad_kind).status_code == 422
