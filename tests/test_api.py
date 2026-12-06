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
        ({"HUIT_API_KEY": "k"}, "huit"),
        ({"HUIT_API_KEY": "k", "ANTHROPIC_API_KEY": "k"}, "huit"),
        ({"HUIT_API_KEY": "k", "SPARRING_PROVIDER": "anthropic"}, "anthropic"),
    ],
)
def test_provider_selection(monkeypatch, env, expected):
    for name in (*config.HUIT_KEY_VARS, *config.BEDROCK_KEY_VARS, *config.ANTHROPIC_KEY_VARS, "SPARRING_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert config._provider() == expected


@pytest.mark.parametrize(
    "primary, env, expected",
    [
        ("huit", {"ANTHROPIC_API_KEY": "k"}, "anthropic"),  # the Claude API backs up HUIT
        ("huit", {}, None),  # no Claude API key, no backup
        ("anthropic", {"ANTHROPIC_API_KEY": "k"}, None),  # never backs up itself
        ("huit", {"ANTHROPIC_API_KEY": "k", "SPARRING_FALLBACK_PROVIDER": "none"}, None),
    ],
)
def test_backup_provider(monkeypatch, primary, env, expected):
    for name in (*config.ANTHROPIC_KEY_VARS, "SPARRING_FALLBACK_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert config._fallback_provider(primary) == expected


def test_backup_is_used_only_when_the_main_provider_is_unavailable():
    from pydantic import BaseModel

    from sparring_partner.llm import FallbackClient, LLMError, StubLLMClient

    class Out(BaseModel):
        x: int

    class Down:
        def __init__(self, unavailable):
            self.unavailable, self.calls = unavailable, 0

        def parse(self, **_):
            self.calls += 1
            raise LLMError("main failed", unavailable=self.unavailable)

    backup = StubLLMClient({Out: lambda call: Out(x=1)})
    args = {"task": "gaps", "system": "s", "messages": [], "output_format": Out}
    assert FallbackClient(Down(True), backup).parse(**args).x == 1  # outage, budget cap: backup answers
    with pytest.raises(LLMError):
        FallbackClient(Down(False), backup).parse(**args)  # a refusal is not retried elsewhere
    assert len(backup.calls) == 1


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


# ------------------------------------------------------------------ sign-in


@pytest.fixture
def locked(monkeypatch):
    """The app with an access code set (as on the hosted study deployment)."""
    monkeypatch.setattr(config, "ACCESS_CODE", "blue-heron-42")
    monkeypatch.setattr(config, "AUTH_SECRET", "")
    return TestClient(app)


def test_everything_needs_sign_in_when_an_access_code_is_set(locked):
    page = locked.get("/", follow_redirects=False)
    assert page.status_code == 303 and page.headers["location"].startswith("/login.html?next=/")
    assert locked.get("/js/main.js", follow_redirects=False).status_code == 303
    assert locked.get("/data/demo/qiso-mayor.json", follow_redirects=False).status_code == 303
    assert locked.get("/api/cases").status_code == 401
    assert locked.post("/api/gaps", json={}).status_code == 401
    # the sign-in page and the health check stay reachable
    assert locked.get("/login.html").status_code == 200
    assert locked.get("/api/health").json()["sign_in"] is True


def test_sign_in_with_the_right_code_only(locked):
    assert locked.post("/api/login", json={"code": "wrong"}).status_code == 401
    assert "sp_session" not in locked.cookies
    ok = locked.post("/api/login", json={"code": " blue-heron-42 "})  # stray spaces are forgiven
    assert ok.status_code == 200
    assert "httponly" in ok.headers["set-cookie"].lower()
    assert locked.get("/api/cases").status_code == 200
    assert locked.get("/").status_code == 200
    locked.post("/api/logout")
    assert locked.get("/api/cases").status_code == 401


def test_forged_or_expired_sessions_are_rejected(locked):
    import time

    from sparring_partner import api as api_module

    past = int(time.time()) - 10
    locked.cookies.set("sp_session", f"{past}.{api_module._sign(past)}")
    assert locked.get("/api/cases").status_code == 401  # expired
    future = int(time.time()) + 3600
    locked.cookies.set("sp_session", f"{future}.{'0' * 64}")
    assert locked.get("/api/cases").status_code == 401  # bad signature
    locked.cookies.set("sp_session", f"{future}.{api_module._sign(future)}")
    assert locked.get("/api/cases").status_code == 200


def test_the_app_is_open_without_an_access_code():
    assert TestClient(app).get("/api/cases").status_code == 200


@pytest.mark.parametrize("path", [
    "/data/cases/qiso.json", "//data/cases/qiso.json", "/data//cases/qiso.json", "/data/cases//qiso.json",
    "/data/cases/./qiso.json", "/data/cases/%2e/qiso.json", "/data/./cases/qiso.json",
])
def test_case_files_with_every_role_are_never_served(path):
    """The full corpus files hold all roles' documents: path tricks must not reach them."""
    res = TestClient(app).get(path)
    assert res.status_code == 404 and '"documents"' not in res.text
    assert TestClient(app).get("/data/cases/index.json").status_code == 200


def test_no_sign_in_outlasts_the_session_length(locked):
    import time

    from sparring_partner import api as api_module

    far = int(time.time()) + 10 * 365 * 86400  # forged by someone who knows the code
    locked.cookies.set("sp_session", f"{far}.{api_module._sign(far)}")
    assert locked.get("/api/cases").status_code == 401


@pytest.mark.parametrize("cookie", ["9999999999.é", "1" * 5000 + "." + "a" * 64, "x", ".", "12.zz"])
def test_malformed_cookies_are_just_signed_out(locked, cookie):
    raw = {"cookie": f"sp_session={cookie}".encode("latin-1")}  # as raw bytes, the way a browser may send them
    assert locked.get("/api/cases", headers=raw).status_code == 401
    assert locked.get("/login.html", headers=raw).status_code == 200


def test_login_with_a_broken_body_is_refused_not_an_error(locked):
    res = locked.post("/api/login", content=b"\xff\xfe{", headers={"content-type": "application/json"})
    assert res.status_code == 401


def test_a_study_can_be_limited_to_one_role(monkeypatch):
    """With SPARRING_ALLOWED_ROLES, no request can read another role's documents."""
    monkeypatch.setattr(config, "ALLOWED_ROLES", {"alpha-camp:fwb"})
    c = TestClient(app)
    assert c.get("/api/cases/alpha-camp?role=fwb").status_code == 200
    assert c.get("/api/cases/alpha-camp?role=commander").status_code == 404
    assert c.get("/api/cases/qiso?role=mayor").status_code == 404
    assert c.post("/api/chat/document", json={"case_id": "alpha-camp", "role_id": "commander", "doc_id": "commander-rolecard",
                                              "question": "q", "notes": ""}).status_code == 404
    for url in ("/api/cases", "/data/cases/index.json"):
        listed = c.get(url).json()["cases"]
        assert [(x["id"], [r["id"] for r in x["roles"]]) for x in listed] == [("alpha-camp", ["fwb"])]


@pytest.mark.parametrize("typed", ["blue-heron-42", "Blue Heron 42", "BLUEHERON42", " blue_heron-42 "])
def test_access_code_forgives_capitals_spaces_and_hyphens(locked, typed):
    assert locked.post("/api/login", json={"code": typed}).status_code == 200


def test_access_code_still_needs_the_right_words(locked):
    assert locked.post("/api/login", json={"code": "blue-heron-43"}).status_code == 401
