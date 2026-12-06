"""LLM access. Agents depend on the small ``LLMClient`` protocol only.

``ClaudeClient`` calls the Messages API (Harvard's HUIT Bedrock gateway, the
Claude API or Amazon Bedrock) with structured outputs. ``FallbackClient`` tries
a backup provider when the main one is unavailable.
``StubLLMClient`` serves canned objects for tests. ``get_client()`` returns
``None`` when no model is configured, and every agent then falls back to a
retrieval-only answer.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Callable, Protocol, TypeVar

from pydantic import BaseModel

from . import config

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    """Raised when a model call fails in a way the user should see.

    ``unavailable`` marks failures of the service rather than of the request (unreachable,
    rejected key, budget or rate limit, server error, unknown model): another provider may
    well succeed. A refusal or a malformed answer is not retried elsewhere.
    """

    def __init__(self, message: str, *, unavailable: bool = False) -> None:
        super().__init__(message)
        self.unavailable = unavailable


class LLMClient(Protocol):
    def parse(
        self,
        *,
        task: str,
        system: str,
        messages: list[dict],
        output_format: type[T],
    ) -> T: ...


def cached_block(text: str) -> dict:
    """A text content block marked for prompt caching (for long, stable context)."""
    return {"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}


class ClaudeClient:
    """Structured calls through ``client.beta.messages.parse``.

    - Adaptive thinking; effort is set per task in ``config.TASKS``.
    - The system prompt is sent as a cached block; agents mark long document
      context with ``cached_block`` so repeated chat turns reuse the cache.
    - Server-side refusal fallback is on by default (``SPARRING_FALLBACKS``);
      if the API rejects it, it is dropped for the rest of the process.
    """

    FALLBACK_BETA = "server-side-fallback-2026-07-01"
    SERVICES = {"huit": "the HUIT Bedrock gateway", "bedrock": "Amazon Bedrock", "anthropic": "the Claude API"}

    @property
    def service(self) -> str:
        return self.SERVICES[self.provider]

    def __init__(self, provider: str | None = None, *, max_retries: int = 2, timeout: float | None = None) -> None:
        import anthropic  # imported lazily: optional dependency

        self._anthropic = anthropic
        self.provider = provider or config.PROVIDER
        self.model = config.model_for(self.provider)
        common = {"timeout": timeout or config.REQUEST_TIMEOUT, "max_retries": max_retries}
        if self.provider == "huit":
            self._client = _huit_client(anthropic, **common)
        elif self.provider == "bedrock":
            # Bedrock's Messages-API endpoint, authenticated with a Bedrock API
            # key (AWS_BEARER_TOKEN_BEDROCK).
            self._client = anthropic.AnthropicBedrockMantle(aws_region=config.AWS_REGION, **common)
        else:
            self._client = anthropic.Anthropic(**common)
        # The server-side refusal fallback is a Claude API feature.
        self._fallbacks = self.provider == "anthropic" and config.FALLBACKS == "default"

    def _kwargs(self, task: str, system: str, messages: list[dict]) -> dict[str, Any]:
        spec = config.TASKS.get(task, {"effort": "medium"})
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": config.MAX_TOKENS,
            "system": [cached_block(system)],
            "messages": messages,
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": spec["effort"]},
        }
        if self._fallbacks:
            kwargs["betas"] = [self.FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        return kwargs

    def parse(self, *, task: str, system: str, messages: list[dict], output_format: type[T]) -> T:
        anthropic = self._anthropic
        kwargs = self._kwargs(task, system, messages)
        try:
            try:
                response = self._client.beta.messages.parse(output_format=output_format, **kwargs)
            except anthropic.BadRequestError as err:
                if self._fallbacks and "fallback" in str(err).lower():
                    log.warning("refusal fallbacks rejected by the API; continuing without them")
                    self._fallbacks = False
                    kwargs.pop("betas", None)
                    kwargs.pop("fallbacks", None)
                    response = self._client.beta.messages.parse(output_format=output_format, **kwargs)
                else:
                    raise
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as err:
            raise LLMError(f"{self.service} credentials were rejected.", unavailable=True) from err
        except anthropic.NotFoundError as err:
            raise LLMError(f"Model not found: {kwargs['model']}", unavailable=True) from err
        except anthropic.RateLimitError as err:
            # On the HUIT gateway a 429 also means the app's monthly budget is used up.
            raise LLMError(f"Rate or budget limit reached on {self.service}; try again shortly.", unavailable=True) from err
        except anthropic.APIStatusError as err:
            # 400 is the request's fault; 5xx (and anything odd) is the service's.
            raise LLMError(f"{self.service} error ({err.status_code}).", unavailable=err.status_code != 400) from err
        except anthropic.APIConnectionError as err:  # includes timeouts
            raise LLMError(f"Could not reach {self.service}.", unavailable=True) from err
        except ImportError as err:  # e.g. Bedrock request signing without boto3
            raise LLMError(f"{self.service} needs an API key (see .env.example).", unavailable=True) from err

        if response.stop_reason == "refusal":
            raise LLMError("The model declined this request.")
        if response.stop_reason == "max_tokens":
            raise LLMError("The model ran out of output tokens; try a shorter input.")
        parsed = response.parsed_output
        if parsed is None:
            raise LLMError("The model returned no structured output.")
        return parsed


def _huit_client(anthropic: Any, **kwargs: Any) -> Any:
    """Harvard's AWS Bedrock gateway (HUIT AI Services).

    It takes Bedrock's own request paths (/model/{id}/invoke), which the SDK's Bedrock client
    builds, but authenticates with the portal app's API key in an ``x-api-key`` header instead
    of AWS request signing. The portal's "secret" is not used.
    """
    key = next(os.environ[k] for k in config.HUIT_KEY_VARS if os.environ.get(k))

    class HuitBedrock(anthropic.AnthropicBedrock):
        def _prepare_request(self, request: Any) -> None:  # replaces AWS signing
            request.headers.pop("Authorization", None)
            request.headers["x-api-key"] = key

    # `api_key` only stops the SDK from looking for AWS credentials; it is never sent.
    return HuitBedrock(base_url=config.HUIT_BASE_URL, aws_region=config.AWS_REGION, api_key="unused", **kwargs)


class FallbackClient:
    """The main provider, and a backup for when it is unavailable (outage, budget cap,
    rejected key). Each request tries the main provider first."""

    def __init__(self, primary: LLMClient, backup: LLMClient) -> None:
        self.primary, self.backup = primary, backup

    def parse(self, *, task: str, system: str, messages: list[dict], output_format: type[T]) -> T:
        try:
            return self.primary.parse(task=task, system=system, messages=messages, output_format=output_format)
        except LLMError as err:
            if not err.unavailable:
                raise
            log.warning("%s; trying the backup provider", err)
            return self.backup.parse(task=task, system=system, messages=messages, output_format=output_format)


class StubLLMClient:
    """Deterministic client for tests. Register a factory per output type."""

    def __init__(self, factories: dict[type, Callable[[dict], BaseModel]] | None = None) -> None:
        self.factories = factories or {}
        self.calls: list[dict] = []

    def parse(self, *, task: str, system: str, messages: list[dict], output_format: type[T]) -> T:
        call = {"task": task, "system": system, "messages": messages}
        self.calls.append(call)
        factory = self.factories.get(output_format)
        if factory is None:
            raise LLMError(f"StubLLMClient has no factory for {output_format.__name__}")
        return factory(call)  # type: ignore[return-value]


_client: LLMClient | None = None
_resolved = False


def get_client() -> LLMClient | None:
    """The process-wide client, or None in offline mode."""
    global _client, _resolved
    if _resolved:
        return _client
    _resolved = True
    mode = config.LLM_MODE
    if mode == "offline":
        _client = None
    elif mode == "anthropic" or (mode == "auto" and config.has_credentials(config.PROVIDER)):
        try:
            backup = config.FALLBACK_PROVIDER
            if backup and config.has_credentials(backup):
                # The backup is the retry: the main provider fails over at once.
                _client = FallbackClient(
                    ClaudeClient(config.PROVIDER, max_retries=0),
                    ClaudeClient(backup, max_retries=0, timeout=config.BACKUP_TIMEOUT),
                )
            else:
                _client = ClaudeClient()
        except ImportError:
            log.warning("anthropic package not installed; running offline (pip install 'sparring-partner[llm]')")
            _client = None
    else:
        _client = None
    return _client


def set_client(client: LLMClient | None) -> None:
    """Override the process-wide client (tests, notebooks)."""
    global _client, _resolved
    _client, _resolved = client, True
