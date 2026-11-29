import json
import pytest
from fastapi.testclient import TestClient

from sparring_partner import config, llm
from sparring_partner.api import app
from sparring_partner.schemas import Citation, DocAnswer, Gap, GapSet, RecheckResult, SupportedPassage, SupportSet

client = TestClient(app)


def test_health_offline():
    body = client.get("/api/health").json()
    assert body["status"] == "ok" and body["llm"] is False


def test_cases_and_role_view():
    ids = [c["id"] for c in client.get("/api/cases").json()["cases"]]
    assert "qiso" in ids
    view = client.get("/api/cases/qiso", params={"role": "mayor"}).json()
    doc_ids = {d["id"] for d in view["documents"]}
    assert "finance-memo" in doc_ids and "hq-instructions" not in doc_ids
    assert view["role"]["starter_notes"]
    assert "source" not in view["documents"][0]


def test_unknown_case_and_role():
    assert client.get("/api/cases/nope", params={"role": "mayor"}).status_code == 404
    assert client.get("/api/cases/qiso", params={"role": "nobody"}).status_code == 404
    assert client.get("/api/cases/..%2Fsecrets", params={"role": "x"}).status_code == 404


def test_raw_corpus_files_are_not_served():
    assert client.get("/data/cases/qiso.json").status_code == 404
    assert client.get("/data/cases/index.json").status_code == 200


def test_document_chat_respects_barrier():
    r = client.post(
        "/api/chat/document",
        json={"case_id": "qiso", "role_id": "mayor", "doc_id": "hq-instructions", "question": "x"},
    )
    assert r.status_code == 404


def test_document_chat_offline():
    r = client.post(
        "/api/chat/document",
        json={"case_id": "qiso", "role_id": "mayor", "doc_id": "finance-memo", "question": "when is compensation paid"},
    )
    assert r.status_code == 200
    assert 27 in r.json()["cited_paragraphs"]


def test_document_chat_receives_the_gap_card():
    stub = llm.StubLLMClient(
        {DocAnswer: lambda c: DocAnswer(answer="ok", cited_paragraphs=[27], key_finding=None, follow_ups=[])}
    )
    llm.set_client(stub)
    card = {
        "quote": "BA pays 6 SD per person per day",
        "title": "Stadium costs are covered",
        "question": "What would it cost?",
        "assumption": "Compensation covers costs.",
        "verdict": "contradicted",
        "basis": "conflicting_information",
        "finding": "The memo says compensation arrives only after 90 days.",
        "evidence": [{"doc_id": "finance-memo", "paragraph": 27}],
    }
    body = {"case_id": "qiso", "role_id": "mayor", "doc_id": "finance-memo", "notes": "my notes here", "question": "when?", "gap": card}
    r = client.post("/api/chat/document", json=body)
    assert r.status_code == 200
    prompt = json.dumps(stub.calls[0]["messages"])
    for part in ("my notes here", "Stadium costs are covered", "Compensation covers costs.", "arrives only after 90 days", "[27]"):
        assert part in prompt, part
    # an unknown kind of card is rejected rather than passed to the model
    assert client.post("/api/chat/document", json={**body, "gap": {**card, "verdict": "purple"}}).status_code == 422


def test_gaps_request_needs_no_limit_but_rejects_nonsense():
    body = {"case_id": "qiso", "role_id": "mayor", "notes": "x"}
    assert client.post("/api/gaps", json=body).status_code == 503  # valid request, no model configured
    assert client.post("/api/gaps", json={**body, "max_gaps": 0}).status_code == 422
    assert client.post("/api/gaps", json={**body, "max_gaps": 1000}).status_code == 422


def test_gaps_offline_is_503():
    r = client.post("/api/gaps", json={"case_id": "qiso", "role_id": "mayor", "notes": "some notes"})
    assert r.status_code == 503
    assert "language model" in r.json()["detail"]


def test_gaps_with_stub():
    notes = "police can handle gathering people at the stadium."
    llm.set_client(
        llm.StubLLMClient(
            {
                GapSet: lambda c: GapSet(
                    gaps=[
                        Gap(
                            quote=notes,
                            title="Police capacity",
                            question="How many officers?",
                            assumption="Police can do it",
                            lens="Resources",
                            doc_ids=["police-memo"],
                            verdict="contradicted",
                            basis="conflicting_information",
                            finding="The police chief says the force has 22 officers.",
                            evidence=[Citation(doc_id="police-memo", paragraph=6), Citation(doc_id="police-memo", paragraph=999)],
                            severity="high",
                        )
                    ]
                )
            }
        )
    )
    r = client.post("/api/gaps", json={"case_id": "qiso", "role_id": "mayor", "notes": notes})
    assert r.status_code == 200
    assert r.json()[0]["doc_ids"] == ["police-memo"]
    assert r.json()[0]["verdict"] == "contradicted"
    assert r.json()[0]["basis"] == "conflicting_information"
    assert r.json()[0]["finding"] == "The police chief says the force has 22 officers."
    assert r.json()[0]["evidence"] == [{"doc_id": "police-memo", "paragraph": 6}]  # impossible paragraph dropped


def test_gaps_ignore_list_reaches_the_prompt_and_filters():
    notes = "police can handle gathering people at the stadium."
    stub = llm.StubLLMClient(
        {
            GapSet: lambda c: GapSet(
                gaps=[
                    Gap(
                        quote=notes,
                        title="Police capacity",
                        question="How many officers?",
                        assumption="Police can do it",
                        lens="Resources",
                        doc_ids=["police-memo"],
                        verdict="uncertain",
                        basis="no_reliable_evidence",
                        finding="No reliable evidence",
                        evidence=[],
                        severity="high",
                    )
                ]
            )
        }
    )
    llm.set_client(stub)
    body = {"case_id": "qiso", "role_id": "mayor", "notes": notes, "ignore": ["police can handle gathering people"]}
    r = client.post("/api/gaps", json=body)
    assert r.status_code == 200
    assert r.json() == []  # the model flagged a passage the negotiator already dismissed
    assert "<skip>police can handle gathering people</skip>" in json.dumps(stub.calls[0]["messages"])


def test_supported_offline_is_empty():
    r = client.post("/api/supported", json={"case_id": "qiso", "role_id": "mayor", "notes": "some notes"})
    assert r.status_code == 200
    assert r.json() == []


def test_supported_with_stub():
    notes = "church is hosting ~900 in halls and homes."
    llm.set_client(
        llm.StubLLMClient(
            {
                SupportSet: lambda c: SupportSet(
                    passages=[SupportedPassage(quote=notes, citations=[Citation(doc_id="church-letter", paragraph=7)])]
                )
            }
        )
    )
    r = client.post("/api/supported", json={"case_id": "qiso", "role_id": "mayor", "notes": notes})
    assert r.status_code == 200
    assert r.json() == [{"quote": notes, "citations": [{"doc_id": "church-letter", "paragraph": 7}]}]


def test_recheck_offline_similarity():
    gap = {"quote": "police can handle gathering people at the stadium"}
    same = client.post("/api/recheck", json={"case_id": "qiso", "role_id": "mayor", "gap": gap, "revised_passage": gap["quote"]})
    assert same.json()["resolved"] is False
    new = client.post(
        "/api/recheck",
        json={"case_id": "qiso", "role_id": "mayor", "gap": gap, "revised_passage": "ask the chief what is feasible first"},
    )
    assert new.json()["resolved"] is True


def test_recheck_uses_model_when_available():
    llm.set_client(llm.StubLLMClient({RecheckResult: lambda c: RecheckResult(resolved=False, explanation="still assumes")}))
    r = client.post(
        "/api/recheck",
        json={"case_id": "qiso", "role_id": "mayor", "gap": {"quote": "a b c"}, "revised_passage": "x y z"},
    )
    assert r.json() == {"resolved": False, "explanation": "still assumes"}


def test_structure_offline():
    r = client.post("/api/structure", json={"case_id": "qiso", "role_id": "mayor", "notes": "what I want: keep calm."})
    assert r.status_code == 200
    assert r.json()["objective"]


def test_session_logging_disabled_by_default():
    assert client.post("/api/sessions", json={"session_id": "s"}).status_code == 403


def test_session_logging_enabled(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ACCEPT_SESSION_LOGS", True)
    monkeypatch.setattr(config, "SESSION_LOG_DIR", tmp_path)
    r = client.post("/api/sessions", json={"session_id": "abc/../x", "events": []})
    assert r.status_code == 200
    saved = list(tmp_path.iterdir())
    assert len(saved) == 1 and saved[0].name.endswith("-abcx.json")


@pytest.mark.parametrize("path", ["/", "/js/main.js", "/css/app.css", "/data/demo/qiso-mayor.json"])
def test_static_files(path):
    assert client.get(path).status_code == 200


@pytest.mark.parametrize(
    "env, expected",
    [
        ({"AWS_BEARER_TOKEN_BEDROCK": "k"}, "bedrock"),
        ({"ANTHROPIC_API_KEY": "k"}, "anthropic"),
        ({"ANTHROPIC_API_KEY": "k", "AWS_BEARER_TOKEN_BEDROCK": "k"}, "anthropic"),
        ({"AWS_BEARER_TOKEN_BEDROCK": "k", "SPARRING_PROVIDER": "anthropic"}, "anthropic"),
        ({}, "anthropic"),
    ],
)
def test_provider_selection(monkeypatch, env, expected):
    for name in ("AWS_BEARER_TOKEN_BEDROCK", "ANTHROPIC_AWS_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "SPARRING_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert config._provider() == expected


def test_start_here_is_visible_to_role():
    client = TestClient(app)
    for case in client.get("/api/cases").json()["cases"]:
        for role in case["roles"]:
            view = client.get(f"/api/cases/{case['id']}?role={role['id']}").json()
            visible = {d["id"] for d in view["documents"]}
            assert view["role"]["start_here"], (case["id"], role["id"])
            assert set(view["role"]["start_here"]) <= visible


def test_static_files_are_revalidated():
    client = TestClient(app)
    assert client.get("/").headers.get("cache-control") == "no-cache"
    assert client.get("/js/main.js").headers.get("cache-control") == "no-cache"


def test_frontend_files_carry_the_release_version():
    """Every module import and asset link is versioned, so browsers never mix releases."""
    import re

    from sparring_partner import __version__

    web = config.WEB_DIR
    html = (web / "index.html").read_text()
    assert f'css/app.css?v={__version__}"' in html
    assert f'js/main.js?v={__version__}"' in html
    for path in (web / "js").glob("*.js"):
        for spec in re.findall(r"from '(\./[^']+)'", path.read_text()):
            assert spec.endswith(f".js?v={__version__}"), (path.name, spec)
