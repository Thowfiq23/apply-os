"""Failover router across the zero-cost LLM providers.

The router owns the imperative HTTP shell: it resolves a task tier to an ordered
free-provider chain, enforces the 80/20 quota policy before each call, honors
retry headers, and escalates oversized prompts to the long-context tier. All
pure scoring/classification logic lives elsewhere.

Every provider is called through one injected/reused ``httpx.AsyncClient`` so raw
rate-limit headers are visible and ``respx`` can exercise the entire router
offline with zero sockets.
"""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Any, NamedTuple, TypeVar, cast

import httpx
import structlog
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
)

from apply_os.domain.models import ApplyErrorCode, LlmProvider, ModelTier, StrictModel
from apply_os.llm.quota_ledger import QuotaLedger, parse_rate_limit_headers

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from types import TracebackType
    from typing import Self

    from apply_os.config import Settings

__all__ = [
    "LLMRequest",
    "LLMResponse",
    "LLMRouter",
    "QuotaExhaustedError",
    "TaskTier",
    "strip_json_fences",
]

_GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
_TIER_1_MAX_INPUT_TOKENS = 4_000
_TIER_2_MAX_INPUT_TOKENS = 6_000
_MAX_INPUT_TOKENS = 100_000
_DEFAULT_COOLDOWN_SECONDS = 60
_RETRYABLE_STATUS_CODES = frozenset({429, 502, 503, 504})
_JSON_FENCE_PATTERN = re.compile(
    r"^\s*```(?:json)?\s*(?P<body>.*?)\s*```\s*$",
    re.DOTALL | re.IGNORECASE,
)

_T = TypeVar("_T", bound=BaseModel)


class TaskTier(StrEnum):
    TIER_1_FAST = "tier_1_fast"
    TIER_2_REASONING = "tier_2_reasoning"
    TIER_3_LONG_VISION = "tier_3_long_vision"


def _coerce_task_tier(value: object) -> object:
    if isinstance(value, TaskTier):
        return value
    if isinstance(value, str):
        return TaskTier(value)
    return value


_TaskTierValue = Annotated[TaskTier, BeforeValidator(_coerce_task_tier)]


class LLMRequest(StrictModel):
    """Strict request contract shared by every provider transport."""

    system_prompt: str
    user_prompt: str
    task_tier: _TaskTierValue
    is_critical: bool = False
    estimated_input_tokens: int = Field(default=0, ge=0, le=_MAX_INPUT_TOKENS)
    max_output_tokens: int = Field(default=1_024, ge=1)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    run_id: str | None = None
    job_id: str | None = None
    node: str | None = None


class LLMResponse(StrictModel):
    """Normalized provider response returned to graph nodes and API callers."""

    text: str
    provider: LlmProvider
    model: str
    model_tier: ModelTier
    tokens_in: int
    tokens_out: int
    latency_ms: float
    escalated_tier: bool


class QuotaExhaustedError(RuntimeError):
    """Raised only after every provider in the chain is skipped or fails."""

    error_code: ApplyErrorCode = ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED

    def __init__(
        self,
        *,
        earliest_reset_at: datetime | None = None,
        detail: str | None = None,
    ) -> None:
        self.earliest_reset_at = earliest_reset_at
        message = "All LLM providers are exhausted or unavailable"
        if detail:
            message = f"{message}: {detail}"
        super().__init__(message)


class _ProviderTarget(NamedTuple):
    provider: LlmProvider
    model: str
    model_tier: ModelTier
    url: str
    api_key: str
    transport: str


class _ProviderOutput(NamedTuple):
    text: str
    tokens_in: int
    tokens_out: int


class _OpenAIMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    content: str | None = None


class _OpenAIChoice(BaseModel):
    model_config = ConfigDict(extra="ignore")

    message: _OpenAIMessage


class _OpenAIUsage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    prompt_tokens: int = 0
    completion_tokens: int = 0


class _OpenAIChatResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    choices: list[_OpenAIChoice]
    usage: _OpenAIUsage = Field(default_factory=_OpenAIUsage)


class _GeminiPart(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str | None = None


class _GeminiContent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    parts: list[_GeminiPart] = Field(default_factory=list)


class _GeminiCandidate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    content: _GeminiContent


class _GeminiUsage(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    prompt_tokens: int = Field(default=0, alias="promptTokenCount")
    candidates_tokens: int = Field(default=0, alias="candidatesTokenCount")


class _GeminiResponse(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    candidates: list[_GeminiCandidate]
    usage: _GeminiUsage = Field(default_factory=_GeminiUsage, alias="usageMetadata")


def strip_json_fences(text: str) -> str:
    """Strip an optional markdown ```` ```json ```` fence from model output."""
    match = _JSON_FENCE_PATTERN.match(text)
    if match is None:
        return text.strip()
    return match.group("body").strip()


def _secret_value(value: SecretStr | None) -> str:
    if value is None:
        return ""
    return value.get_secret_value().strip()


def _provider_targets(settings: Settings, tier: TaskTier) -> tuple[_ProviderTarget, ...]:
    """Resolve the ordered provider fallback chain for a task tier."""
    gemini = _ProviderTarget(
        provider=LlmProvider.GEMINI,
        model=settings.gemini_model_flash,
        model_tier=ModelTier.VISION,
        url=f"{_GEMINI_BASE_URL}/{settings.gemini_model_flash}:generateContent",
        api_key=_secret_value(settings.gemini_api_key),
        transport="gemini",
    )
    openrouter = _ProviderTarget(
        provider=LlmProvider.OPENROUTER,
        model=settings.openrouter_model_free,
        model_tier=ModelTier.VISION,
        url=f"{settings.openrouter_base_url.rstrip('/')}/chat/completions",
        api_key=_secret_value(settings.openrouter_api_key),
        transport="openai",
    )
    groq_small = _ProviderTarget(
        provider=LlmProvider.GROQ,
        model=settings.groq_model_small,
        model_tier=ModelTier.SMALL,
        url=_GROQ_URL,
        api_key=_secret_value(settings.groq_api_key),
        transport="openai",
    )
    groq_large = _ProviderTarget(
        provider=LlmProvider.GROQ,
        model=settings.groq_model_large,
        model_tier=ModelTier.LARGE,
        url=_GROQ_URL,
        api_key=_secret_value(settings.groq_api_key),
        transport="openai",
    )
    nvidia_small = _ProviderTarget(
        provider=LlmProvider.NVIDIA,
        model=settings.nvidia_model_small,
        model_tier=ModelTier.SMALL,
        url=f"{settings.nvidia_base_url.rstrip('/')}/chat/completions",
        api_key=_secret_value(settings.nvidia_api_key),
        transport="openai",
    )
    nvidia_large = _ProviderTarget(
        provider=LlmProvider.NVIDIA,
        model=settings.nvidia_model_large,
        model_tier=ModelTier.LARGE,
        url=f"{settings.nvidia_base_url.rstrip('/')}/chat/completions",
        api_key=_secret_value(settings.nvidia_api_key),
        transport="openai",
    )

    chains: dict[TaskTier, tuple[_ProviderTarget, ...]] = {
        TaskTier.TIER_1_FAST: (groq_small, nvidia_small, gemini, openrouter),
        TaskTier.TIER_2_REASONING: (groq_large, nvidia_large, gemini, openrouter),
        TaskTier.TIER_3_LONG_VISION: (gemini, openrouter),
    }
    return chains[tier]


def _openai_body(target: _ProviderTarget, request: LLMRequest) -> dict[str, Any]:
    return {
        "model": target.model,
        "messages": [
            {"role": "system", "content": request.system_prompt},
            {"role": "user", "content": request.user_prompt},
        ],
        "temperature": request.temperature,
        "max_tokens": request.max_output_tokens,
        "stream": False,
    }


def _gemini_body(request: LLMRequest) -> dict[str, Any]:
    return {
        "systemInstruction": {"parts": [{"text": request.system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": request.user_prompt}]}],
        "generationConfig": {
            "temperature": request.temperature,
            "maxOutputTokens": request.max_output_tokens,
        },
    }


def _request_headers(target: _ProviderTarget) -> dict[str, str]:
    if target.transport == "gemini":
        return {
            "x-goog-api-key": target.api_key,
            "Content-Type": "application/json",
        }
    return {
        "Authorization": f"Bearer {target.api_key}",
        "Content-Type": "application/json",
    }


def _parse_provider_output(target: _ProviderTarget, payload: object) -> _ProviderOutput:
    if target.transport == "gemini":
        gemini_response = _GeminiResponse.model_validate(payload)
        if not gemini_response.candidates:
            raise ValueError("Gemini response contained no candidates")
        text = "".join(
            part.text for part in gemini_response.candidates[0].content.parts if part.text
        ).strip()
        tokens_in = gemini_response.usage.prompt_tokens
        tokens_out = gemini_response.usage.candidates_tokens
    else:
        openai_response = _OpenAIChatResponse.model_validate(payload)
        if not openai_response.choices:
            raise ValueError("chat completion contained no choices")
        text = (openai_response.choices[0].message.content or "").strip()
        tokens_in = openai_response.usage.prompt_tokens
        tokens_out = openai_response.usage.completion_tokens

    if not text:
        raise ValueError("provider returned empty text")
    return _ProviderOutput(
        text=text,
        tokens_in=max(0, tokens_in),
        tokens_out=max(0, tokens_out),
    )


def _cooldown_from_headers(headers: Mapping[str, str], now: datetime) -> datetime:
    update = parse_rate_limit_headers(headers, now)
    for candidate in (
        update.retry_after_at,
        update.tokens_reset_at,
        update.requests_reset_at,
    ):
        if candidate is not None and candidate > now:
            return candidate
    return now + timedelta(seconds=_DEFAULT_COOLDOWN_SECONDS)


class LLMRouter:
    """Ordered free-provider failover with quota-aware eligibility checks."""

    def __init__(
        self,
        settings: Settings,
        quota_ledger: QuotaLedger,
        http_client: httpx.AsyncClient | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._settings = settings
        self._quota = quota_ledger
        self._http_client = http_client
        self._owns_client = http_client is None
        self._clock = clock or (lambda: datetime.now(UTC))
        self._logger = structlog.get_logger(__name__)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the internally owned HTTP client; injected clients stay open."""
        if self._owns_client and self._http_client is not None:
            await self._http_client.aclose()
            self._http_client = None

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(
                timeout=httpx.Timeout(
                    connect=10.0,
                    read=30.0,
                    write=30.0,
                    pool=30.0,
                )
            )
        return self._http_client

    def _resolve_tier(self, request: LLMRequest) -> tuple[TaskTier, bool]:
        if request.estimated_input_tokens > _MAX_INPUT_TOKENS:
            raise ValueError(f"estimated_input_tokens exceeds {_MAX_INPUT_TOKENS} token limit")
        if request.task_tier is TaskTier.TIER_1_FAST:
            if request.estimated_input_tokens > _TIER_1_MAX_INPUT_TOKENS:
                return TaskTier.TIER_3_LONG_VISION, True
        elif request.task_tier is TaskTier.TIER_2_REASONING and (
            request.estimated_input_tokens > _TIER_2_MAX_INPUT_TOKENS
        ):
            return TaskTier.TIER_3_LONG_VISION, True
        return request.task_tier, False

    def _log_skip(
        self,
        request: LLMRequest,
        tier: TaskTier,
        target: _ProviderTarget,
        reason: str,
    ) -> None:
        self._logger.debug(
            "llm_provider_skipped",
            reason=reason,
            run_id=request.run_id,
            job_id=request.job_id,
            node=request.node,
            tier=tier.value,
            provider=target.provider.value,
            model=target.model,
        )

    async def complete(self, request: LLMRequest) -> LLMResponse:
        """Dispatch a text completion through the quota-aware fallback chain."""
        response, _parsed = await self._dispatch(request)
        return response

    async def complete_json(
        self,
        request: LLMRequest,
        response_model: type[_T],
    ) -> _T:
        """Dispatch and strictly validate a Pydantic structured response.

        Invalid JSON or schema mismatches fail over to the next provider.
        """

        def _parse(text: str) -> object:
            return response_model.model_validate_json(strip_json_fences(text))

        _response, parsed = await self._dispatch(request, parse=_parse)
        if parsed is None:
            raise RuntimeError("structured completion returned no parsed payload")
        return cast("_T", parsed)

    async def _dispatch(
        self,
        request: LLMRequest,
        *,
        parse: Callable[[str], object] | None = None,
    ) -> tuple[LLMResponse, object | None]:
        now = self._clock()
        effective_tier, escalated = self._resolve_tier(request)
        last_detail: str | None = None
        estimated_tokens = request.estimated_input_tokens + request.max_output_tokens

        for target in _provider_targets(self._settings, effective_tier):
            if not target.api_key:
                self._log_skip(request, effective_tier, target, "missing_api_key")
                continue

            if not await self._quota.can_spend(
                target.provider,
                target.model_tier,
                estimated_tokens,
                is_critical=request.is_critical,
                now=now,
            ):
                self._log_skip(request, effective_tier, target, "quota_reserve")
                continue

            started = time.perf_counter()
            try:
                raw = await self._client().post(
                    target.url,
                    headers=_request_headers(target),
                    json=(
                        _gemini_body(request)
                        if target.transport == "gemini"
                        else _openai_body(target, request)
                    ),
                )
            except httpx.TransportError as exc:
                await self._quota.mark_cooldown(
                    target.provider,
                    target.model_tier,
                    now=now,
                )
                last_detail = f"{target.provider.value}:{type(exc).__name__}"
                self._logger.warning(
                    "llm_provider_unreachable",
                    error_type=type(exc).__name__,
                    run_id=request.run_id,
                    job_id=request.job_id,
                    node=request.node,
                    tier=effective_tier.value,
                    provider=target.provider.value,
                    model=target.model,
                )
                continue

            headers = dict(raw.headers)
            if raw.status_code in _RETRYABLE_STATUS_CODES:
                await self._quota.mark_cooldown(
                    target.provider,
                    target.model_tier,
                    cooldown_until=_cooldown_from_headers(headers, now),
                    now=now,
                )
                last_detail = f"{target.provider.value}:HTTP{raw.status_code}"
                self._logger.warning(
                    "llm_provider_retryable_error",
                    status_code=raw.status_code,
                    run_id=request.run_id,
                    job_id=request.job_id,
                    node=request.node,
                    tier=effective_tier.value,
                    provider=target.provider.value,
                    model=target.model,
                )
                continue

            if raw.status_code >= 400:
                last_detail = f"{target.provider.value}:HTTP{raw.status_code}"
                self._logger.warning(
                    "llm_provider_http_error",
                    status_code=raw.status_code,
                    run_id=request.run_id,
                    job_id=request.job_id,
                    node=request.node,
                    tier=effective_tier.value,
                    provider=target.provider.value,
                    model=target.model,
                )
                continue

            try:
                output = _parse_provider_output(target, raw.json())
            except (ValidationError, ValueError) as exc:
                last_detail = f"{target.provider.value}:invalid_payload"
                self._logger.warning(
                    "llm_provider_invalid_payload",
                    error_type=type(exc).__name__,
                    run_id=request.run_id,
                    job_id=request.job_id,
                    node=request.node,
                    tier=effective_tier.value,
                    provider=target.provider.value,
                    model=target.model,
                )
                continue

            latency_ms = (time.perf_counter() - started) * 1_000.0
            await self._quota.record_usage(
                target.provider,
                target.model_tier,
                output.tokens_in + output.tokens_out,
                headers,
                now=now,
            )
            response = LLMResponse(
                text=output.text,
                provider=target.provider,
                model=target.model,
                model_tier=target.model_tier,
                tokens_in=output.tokens_in,
                tokens_out=output.tokens_out,
                latency_ms=latency_ms,
                escalated_tier=escalated,
            )

            parsed: object | None = None
            if parse is not None:
                try:
                    parsed = parse(output.text)
                except (ValidationError, ValueError) as exc:
                    last_detail = f"{target.provider.value}:invalid_json"
                    self._logger.warning(
                        "llm_json_validation_failed",
                        error_type=type(exc).__name__,
                        run_id=request.run_id,
                        job_id=request.job_id,
                        node=request.node,
                        tier=effective_tier.value,
                        provider=target.provider.value,
                        model=target.model,
                    )
                    continue

            self._logger.info(
                "llm_request_succeeded",
                run_id=request.run_id,
                job_id=request.job_id,
                node=request.node,
                tier=effective_tier.value,
                provider=target.provider.value,
                model=target.model,
                tokens_in=output.tokens_in,
                tokens_out=output.tokens_out,
                latency_ms=latency_ms,
            )
            return response, parsed

        earliest_reset_at = await self._quota.earliest_reset_at(now=now)
        raise QuotaExhaustedError(
            earliest_reset_at=earliest_reset_at,
            detail=last_detail,
        )
