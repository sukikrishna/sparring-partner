"""HTTP API and static file server.

    uvicorn sparring_partner.api:app --reload
    # or: sparring-partner serve

The API enforces the information barrier between roles: every endpoint takes
a role and only ever reads documents that role may see. Raw per-case corpus
files are therefore not served when the API is running.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import time
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, agents, config
from .corpus import CaseNotFound, list_cases, load_case, role_view
from .llm import LLMError, get_client
from .schemas import (
    CaseAnswer,
    CaseChatRequest,
    DocAnswer,
    DocChatRequest,
    Gap,
    GapsRequest,
    RecheckRequest,
    RecheckResult,
    StructuredView,
    StructureRequest,
    SupportedPassage,
    WorksheetNote,
    WorksheetRequest,
)

log = logging.getLogger("sparring_partner")

app = FastAPI(title="Sparring Partner", version=__version__)


@app.middleware("http")
async def _revalidate_static(request: Request, call_next):
    """Make browsers re-check the app's files on every load.

    The frontend is a set of ES modules without a build step or hashed file
    names, so a cached old module next to a new one can break the page.
    ``no-cache`` still allows cached copies; it only forces a cheap ETag check.
    """
    response = await call_next(request)
    response.headers.setdefault("Cache-Control", "no-cache")
    return response


# -------------------------------------------------------------------- access
#
# With SPARRING_ACCESS_CODE set, every page and API call needs a signed-in browser: a cookie
# holding an expiry time and its HMAC signature. On Vercel every request, static files
# included, goes through this app (see vercel.json), so nothing is reachable without it.

COOKIE = "sp_session"
#: Reachable without signing in: the sign-in page and its endpoint, and the health check.
PUBLIC_PATHS = {"/login.html", "/api/login", "/api/logout", "/api/health", "/robots.txt"}


def _auth_key() -> bytes:
    secret = config.AUTH_SECRET or f"sparring-partner-session:{config.ACCESS_CODE}"
    return hashlib.sha256(secret.encode()).digest()


def _sign(expires: int) -> str:
    return hmac.new(_auth_key(), f"v1.{expires}".encode(), hashlib.sha256).hexdigest()


def _session_cookie() -> tuple[str, int]:
    max_age = int(config.SESSION_HOURS * 3600)
    expires = int(time.time()) + max_age
    return f"{expires}.{_sign(expires)}", max_age


def signed_in(request: Request) -> bool:
    if not config.ACCESS_CODE:
        return True
    expires, _, sig = request.cookies.get(COOKIE, "").partition(".")
    # Malformed cookies are simply not a sign-in (never an error page).
    if not (expires.isdigit() and len(expires) <= 12 and re.fullmatch(r"[0-9a-f]{64}", sig)):
        return False
    now = time.time()
    # No sign-in lasts longer than SESSION_HOURS, even one forged by someone who knows the code.
    if not now <= int(expires) <= now + config.SESSION_HOURS * 3600 + 60:
        return False
    return hmac.compare_digest(sig, _sign(int(expires)))


@app.middleware("http")
async def _require_sign_in(request: Request, call_next):
    path = request.url.path
    if signed_in(request) or path in PUBLIC_PATHS:
        return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse(status_code=401, content={"detail": "Please sign in again."})
    target = path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse(f"/login.html?next={quote(target)}", status_code=303)


def _loose(code: str) -> str:
    """The access code as typed, forgiving capitals, spaces and hyphens ("Cedar Lantern" = "cedar-lantern")."""
    return re.sub(r"[\s\-_]+", "", code).lower()


def _is_https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "") == "https"


@app.post("/api/login")
async def login(request: Request) -> JSONResponse:
    if not config.ACCESS_CODE:
        return JSONResponse({"ok": True, "required": False})
    try:
        code = str((await request.json()).get("code", ""))
    except (ValueError, AttributeError):  # not JSON, not UTF-8, or not an object
        code = ""
    if not hmac.compare_digest(_loose(code).encode(), _loose(config.ACCESS_CODE).encode()):
        await asyncio.sleep(1)  # slows down guessing
        return JSONResponse(status_code=401, content={"detail": "That access code is not right."})
    value, max_age = _session_cookie()
    response = JSONResponse({"ok": True})
    response.set_cookie(COOKIE, value, max_age=max_age, httponly=True, samesite="lax", secure=_is_https(request), path="/")
    return response


@app.post("/api/logout")
def logout() -> JSONResponse:
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE, path="/")
    return response


@app.exception_handler(CaseNotFound)
async def _case_not_found(_: Request, err: CaseNotFound) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": f"Unknown case: {err.args[0]}"})


@app.exception_handler(LLMError)
async def _llm_error(_: Request, err: LLMError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(err)})


def _allowed(case_id: str, role_id: str) -> bool:
    return not config.ALLOWED_ROLES or f"{case_id}:{role_id}" in config.ALLOWED_ROLES


def _case_and_role(case_id: str, role_id: str):
    if not _allowed(case_id, role_id):
        raise HTTPException(404, f"Unknown role: {role_id}")
    case = load_case(case_id)
    try:
        return case, case.role(role_id)
    except KeyError as err:
        raise HTTPException(404, f"Unknown role: {role_id}") from err


# ---------------------------------------------------------------------- meta


@app.get("/api/health")
def health() -> dict:
    client = get_client()
    return {
        "status": "ok",
        "version": __version__,
        "llm": client is not None,
        "model": config.DEFAULT_MODEL if client is not None else None,
        "provider": config.PROVIDER if client is not None else None,
        "backup_provider": config.FALLBACK_PROVIDER if client is not None and config.FALLBACK_PROVIDER
        and config.has_credentials(config.FALLBACK_PROVIDER) else None,
        "session_logs": config.ACCEPT_SESSION_LOGS,
        "sign_in": bool(config.ACCESS_CODE),
    }


@app.get("/api/cases")
def cases() -> dict:
    out = []
    for case in list_cases():
        roles = [r for r in case["roles"] if _allowed(case["id"], r["id"])]
        if roles:
            out.append({**case, "roles": roles})
    return {"cases": out}


@app.get("/api/cases/{case_id}")
def case_for_role(case_id: str, role: str) -> dict:
    case, _ = _case_and_role(case_id, role)
    return role_view(case, role)


# -------------------------------------------------------------------- agents


@app.post("/api/gaps", response_model=list[Gap])
def gaps(req: GapsRequest) -> list[Gap]:
    case, role = _case_and_role(req.case_id, req.role_id)
    return agents.find_gaps(get_client(), case, role, req.notes, req.max_gaps, req.ignore)


@app.post("/api/supported", response_model=list[SupportedPassage])
def supported(req: GapsRequest) -> list[SupportedPassage]:
    """Passages of the notes the documents confirm (empty without a model)."""
    case, role = _case_and_role(req.case_id, req.role_id)
    return agents.find_supported(get_client(), case, role, req.notes)


@app.post("/api/chat/document", response_model=DocAnswer)
def chat_document(req: DocChatRequest) -> DocAnswer:
    case, role = _case_and_role(req.case_id, req.role_id)
    try:
        doc = case.document(req.doc_id, role.id)
    except KeyError as err:
        raise HTTPException(404, f"Document {req.doc_id} is not available to this role") from err
    return agents.doc_chat(get_client(), case, role, doc, req.question, req.notes, req.gap, req.history)


@app.post("/api/chat/case", response_model=CaseAnswer)
def chat_case(req: CaseChatRequest) -> CaseAnswer:
    case, role = _case_and_role(req.case_id, req.role_id)
    return agents.case_chat(get_client(), case, role, req.question, req.notes, req.history)


@app.post("/api/structure", response_model=StructuredView)
def structure(req: StructureRequest) -> StructuredView:
    case, role = _case_and_role(req.case_id, req.role_id)
    return agents.structure(get_client(), case, role, req.notes, req.insights)


@app.post("/api/worksheet", response_model=list[WorksheetNote])
def worksheet(req: WorksheetRequest) -> list[WorksheetNote]:
    """New entries for the negotiation worksheet from new material (empty without a model)."""
    case, role = _case_and_role(req.case_id, req.role_id)
    return agents.update_worksheet(get_client(), case, role, req.existing, req.material)


@app.post("/api/recheck", response_model=RecheckResult)
def recheck(req: RecheckRequest) -> RecheckResult:
    case, role = _case_and_role(req.case_id, req.role_id)
    return agents.recheck(get_client(), case, role, req.gap, req.revised_passage, req.notes)


# ------------------------------------------------------------- session logs


@app.post("/api/sessions")
async def save_session(request: Request) -> dict:
    """Store an exported session (notes, insights, event log). Opt-in for studies."""
    if not config.ACCEPT_SESSION_LOGS:
        raise HTTPException(403, "Session logging is disabled (set SPARRING_ACCEPT_SESSION_LOGS=1).")
    body = await request.body()
    if len(body) > 5_000_000:
        raise HTTPException(413, "Session too large")
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as err:
        raise HTTPException(400, "Body must be JSON") from err
    session_id = re.sub(r"[^A-Za-z0-9_-]", "", str(payload.get("session_id", "")))[:64] or "anon"
    config.SESSION_LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = config.SESSION_LOG_DIR / f"{int(time.time())}-{session_id}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1))
    return {"saved": path.name}


# -------------------------------------------------------------------- static


@app.get("/data/cases/{name}")
def corpus_file(name: str):
    """Only the case index is public; per-case files would bypass the role barrier."""
    if name != "index.json":
        raise HTTPException(404, "Use /api/cases/{case_id}?role=... instead")
    if config.ALLOWED_ROLES:  # a one-role study lists only its own case and role
        return cases()
    return FileResponse(config.CORPUS_DIR / "index.json")


class WebFiles(StaticFiles):
    """The browser app's files, minus the per-case corpus files.

    Those hold every role's documents, so serving them would bypass the role barrier. The
    check runs on the normalised path, so variants such as //data/cases/x.json or
    /data/cases/./x.json are refused too.
    """

    async def get_response(self, path: str, scope):
        rel = os.path.normpath(path).replace(os.sep, "/").lstrip("/")
        if rel.startswith("data/cases/") and rel != "data/cases/index.json":
            raise HTTPException(404, "Use /api/cases/{case_id}?role=... instead")
        return await super().get_response(path, scope)


if Path(config.WEB_DIR).is_dir():
    app.mount("/", WebFiles(directory=config.WEB_DIR, html=True), name="web")
