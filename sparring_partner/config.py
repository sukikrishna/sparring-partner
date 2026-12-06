"""Runtime configuration, read from environment variables (and an optional .env)."""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """Load KEY=VALUE lines from <repo>/.env. Exported variables always win."""
    env_path = REPO_ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip("'\"")
        if key and value and key not in os.environ:
            os.environ[key] = value


_load_dotenv()


def _path(name: str, default: Path) -> Path:
    value = os.environ.get(name)
    return Path(value).expanduser().resolve() if value else default


# --- Paths --------------------------------------------------------------------

#: Case manifests (checked in): one folder per case with a manifest.toml.
MANIFEST_DIR = _path("SPARRING_MANIFEST_DIR", REPO_ROOT / "cases")
#: Raw case material (docx/pdf), never committed.
RAW_DIR = _path("SPARRING_RAW_DIR", REPO_ROOT / "cases_raw")
#: Built corpus JSON, served to the browser as static files.
CORPUS_DIR = _path("SPARRING_CORPUS_DIR", REPO_ROOT / "web" / "data" / "cases")
#: Frontend root.
WEB_DIR = _path("SPARRING_WEB_DIR", REPO_ROOT / "web")
#: Where session logs posted by the browser are stored (opt-in, see API).
SESSION_LOG_DIR = _path("SPARRING_SESSION_LOG_DIR", REPO_ROOT / "sessions")

# --- LLM ----------------------------------------------------------------------

#: "auto" uses Claude when credentials are present, "anthropic" requires them,
#: "offline" never calls a model (retrieval-only answers).
LLM_MODE = os.environ.get("SPARRING_LLM_MODE", "auto").lower()

#: Where the model is served:
#:  - "huit": Harvard's AWS Bedrock gateway (HUIT AI Services), authenticated with
#:    the portal app's API key (HUIT_API_KEY) in an x-api-key header;
#:  - "anthropic": the Claude API;
#:  - "bedrock": Amazon Bedrock directly, with a Bedrock API key.
#: "auto" picks HUIT when its key is set, then Bedrock when only a Bedrock key is
#: set, otherwise the Claude API.
HUIT_KEY_VARS = ("HUIT_API_KEY",)
BEDROCK_KEY_VARS = ("AWS_BEARER_TOKEN_BEDROCK", "ANTHROPIC_AWS_API_KEY")
ANTHROPIC_KEY_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
PROVIDERS = ("huit", "anthropic", "bedrock")

HUIT_BASE_URL = os.environ.get("HUIT_BASE_URL", "https://apis.huit.harvard.edu/ais-bedrock-llm/v2")


def _has(names: tuple[str, ...]) -> bool:
    return any(os.environ.get(n) for n in names)


def _provider() -> str:
    value = os.environ.get("SPARRING_PROVIDER", "auto").lower()
    if value not in ("auto", *PROVIDERS):
        raise ValueError(f"SPARRING_PROVIDER must be auto, huit, anthropic or bedrock (got {value!r})")
    if value != "auto":
        return value
    if _has(HUIT_KEY_VARS):
        return "huit"
    return "bedrock" if _has(BEDROCK_KEY_VARS) and not _has(ANTHROPIC_KEY_VARS) else "anthropic"


def has_credentials(provider: str) -> bool:
    if provider == "huit":
        return _has(HUIT_KEY_VARS)
    if provider == "bedrock":
        return _has(BEDROCK_KEY_VARS)
    # Profiles from `ant auth login` live in ~/.config/anthropic; the SDK picks them up itself.
    return _has(ANTHROPIC_KEY_VARS) or os.path.isdir(os.path.expanduser("~/.config/anthropic"))


def _fallback_provider(primary: str) -> str | None:
    """The backup used when the primary provider fails (outage, budget cap, rejected key).

    "auto": the Claude API, when the primary is something else and a Claude API key is set.
    """
    value = os.environ.get("SPARRING_FALLBACK_PROVIDER", "auto").lower()
    if value in ("none", "off", ""):
        return None
    if value != "auto":
        if value not in PROVIDERS:
            raise ValueError(f"SPARRING_FALLBACK_PROVIDER must be auto, none, huit, anthropic or bedrock (got {value!r})")
        return value if value != primary else None
    return "anthropic" if primary != "anthropic" and _has(ANTHROPIC_KEY_VARS) else None


PROVIDER = _provider()
FALLBACK_PROVIDER = _fallback_provider(PROVIDER)
#: AWS region for Bedrock (Claude models must be enabled in it).
AWS_REGION = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1"


def model_for(provider: str) -> str:
    """The model id for a provider. Each provider names models differently.

    HUIT uses Bedrock cross-region inference profiles; the "us." prefix keeps processing in
    US regions. SPARRING_MODEL keeps its old meaning: the Claude API model (and Bedrock's, when
    Bedrock is the main provider).
    """
    if provider == "huit":
        return os.environ.get("SPARRING_HUIT_MODEL", "us.anthropic.claude-sonnet-5-5")
    if provider == "bedrock":
        return os.environ.get("SPARRING_BEDROCK_MODEL") or (
            os.environ.get("SPARRING_MODEL") if PROVIDER == "bedrock" else None) or "anthropic.claude-sonnet-5-5"
    return os.environ.get("SPARRING_MODEL", "claude-sonnet-5-5")


DEFAULT_MODEL = model_for(PROVIDER)

#: Per-task reasoning effort. Chat turns are latency-sensitive; gap finding
#: and structuring read the whole case and benefit from more reasoning.
#: ("model" is the main provider's; each client uses its own provider's model.)
TASKS: dict[str, dict[str, str]] = {
    "gaps": {"model": DEFAULT_MODEL, "effort": os.environ.get("SPARRING_EFFORT_GAPS", "high")},
    "doc_chat": {"model": DEFAULT_MODEL, "effort": os.environ.get("SPARRING_EFFORT_CHAT", "low")},
    "case_chat": {"model": DEFAULT_MODEL, "effort": os.environ.get("SPARRING_EFFORT_CHAT", "low")},
    "structure": {"model": DEFAULT_MODEL, "effort": os.environ.get("SPARRING_EFFORT_STRUCTURE", "medium")},
    "recheck": {"model": DEFAULT_MODEL, "effort": "low"},
    "support": {"model": DEFAULT_MODEL, "effort": os.environ.get("SPARRING_EFFORT_SUPPORT", "medium")},
    "worksheet": {"model": DEFAULT_MODEL, "effort": os.environ.get("SPARRING_EFFORT_WORKSHEET", "low")},
}

MAX_TOKENS = int(os.environ.get("SPARRING_MAX_TOKENS", "16000"))

#: Seconds before one model request is abandoned. With a backup provider neither side
#: retries (the backup is the retry), so a slow or failing gateway still leaves time to
#: answer within the hosting platform's limit (300 s on Vercel).
REQUEST_TIMEOUT = float(os.environ.get("SPARRING_REQUEST_TIMEOUT", "150"))
#: The backup's timeout. With no retries on either side, the worst case (main provider times
#: out, then the backup is slow) stays under 300 s.
BACKUP_TIMEOUT = float(os.environ.get("SPARRING_BACKUP_TIMEOUT", "130"))

#: Server-side refusal fallback ("default" or "off"). Only the Claude API offers it.
FALLBACKS = os.environ.get("SPARRING_FALLBACKS", "default").lower()

# --- Retrieval ----------------------------------------------------------------

CASE_CHAT_K = int(os.environ.get("SPARRING_CASE_CHAT_K", "12"))

# --- Server -------------------------------------------------------------------

#: Accept session logs posted by the browser (for user studies). Off by default.
ACCEPT_SESSION_LOGS = os.environ.get("SPARRING_ACCEPT_SESSION_LOGS", "0") == "1"

# --- Access ---------------------------------------------------------------------

#: A shared access code. When set, every page and API call needs a signed-in browser
#: (see /login.html); when unset, the app is open (local development).
ACCESS_CODE = os.environ.get("SPARRING_ACCESS_CODE", "").strip()  # a pasted newline must not lock everyone out
#: Key that signs the sign-in cookie. Defaults to one derived from the access code, so
#: changing the code signs everyone out.
AUTH_SECRET = os.environ.get("SPARRING_AUTH_SECRET", "")
#: How long a sign-in lasts.
SESSION_HOURS = float(os.environ.get("SPARRING_SESSION_HOURS", "72"))
#: Restrict the server to these "case:role" pairs (comma-separated), e.g. "alpha-camp:fwb" for a
#: study where everyone plays one role: no request, however it is written, can then read another
#: role's documents. Empty = every case and role.
ALLOWED_ROLES = {s.strip() for s in os.environ.get("SPARRING_ALLOWED_ROLES", "").split(",") if s.strip()}
