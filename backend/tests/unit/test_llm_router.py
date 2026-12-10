"""Offline unit tests for the multi-provider LLM router.

``respx`` intercepts every HTTP call, so this suite never opens a socket and
never needs a real provider key. The quota ledger always uses the in-memory
store with an injected clock.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr, ValidationError
from structlog.testing import capture_logs

from apply_os.config import Settings
from apply_os.domain.models import ApplyErrorCode, LlmProvider, ModelTier, StrictModel
from apply_os.llm.quota_ledger import InMemoryQuotaStore, QuotaBucketState, QuotaLedger
from apply_os.llm.router import (
    LLMRequest,
    LLMRouter,
    QuotaExhaustedError,
    TaskTier,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
NVIDIA_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent"
)
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"


class SummaryAnswer(StrictModel):
    summary: str
    score: float


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "groq_api_key": SecretStr("gsk_unit_test"),
        "nvidia_api_key": SecretStr("nvapi-unit-test"),
        "gemini_api_key": SecretStr("AIza-unit-test"),
        "openrouter_api_key": SecretStr("sk-or-v1-unit-test"),
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _bucket(
    provider: LlmProvider,
    model_tier: ModelTier,
    *,
    budget: int = 200_000,
    used: int = 0,
) -> QuotaBucketState:
    return QuotaBucketState(
        provider=provider,
        model_tier=model_tier,
        daily_budget_tokens=budget,
        tokens_used_today=used,
        requests_used_today=0,
        cooldown_until=None,
        resets_at=NOW + timedelta(hours=12),
        updated_at=NOW,
    )


def _default_buckets() -> list[QuotaBucketState]:
    return [
        _bucket(LlmProvider.GROQ, ModelTier.SMALL),
        _bucket(LlmProvider.GROQ, ModelTier.LARGE),
        _bucket(LlmProvider.NVIDIA, ModelTier.SMALL),
        _bucket(LlmProvider.NVIDIA, ModelTier.LARGE),
        _bucket(LlmProvider.GEMINI, ModelTier.VISION),
        _bucket(LlmProvider.OPENROUTER, ModelTier.VISION),
    ]


def _ledger(
    settings: Settings,
    *buckets: QuotaBucketState,
) -> tuple[InMemoryQuotaStore, QuotaLedger]:
    store = InMemoryQuotaStore(buckets or _default_buckets())
    return store, QuotaLedger(store, settings, clock=lambda: NOW)


def _request(
    *,
    tier: TaskTier = TaskTier.TIER_1_FAST,
    estimated_input_tokens: int = 100,
    max_output_tokens: int = 50,
    is_critical: bool = False,
) -> LLMRequest:
    return LLMRequest(
        system_prompt="You are a strict assistant.",
        user_prompt="Draft a concise backend answer.",
        task_tier=tier,
        is_critical=is_critical,
        estimated_input_tokens=estimated_input_tokens,
        max_output_tokens=max_output_tokens,
        temperature=0.2,
        run_id="run-1",
        job_id="job-1",
        node="qa_writer",
    )


def _openai_payload(
    text: str = "backend answer",
    *,
    tokens_in: int = 10,
    tokens_out: int = 5,
) -> dict[str, Any]:
    return {
        "id": "chatcmpl-unit",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": tokens_in, "completion_tokens": tokens_out},
    }


def _gemini_payload(
    text: str = "gemini answer",
    *,
    tokens_in: int = 11,
    tokens_out: int = 7,
) -> dict[str, Any]:
    return {
        "candidates": [{"content": {"parts": [{"text": text}]}}],
        "usageMetadata": {
            "promptTokenCount": tokens_in,
            "candidatesTokenCount": tokens_out,
        },
    }


@pytest.mark.unit
@respx.mock
async def test_tier1_routes_to_groq_with_openai_chat_payload() -> None:
    settings = _settings()
    store, ledger = _ledger(settings)
    route = respx.post(GROQ_URL).mock(
        return_value=httpx.Response(200, json=_openai_payload("backend answer"))
    )

    async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
        response = await router.complete(_request())

    assert response.text == "backend answer"
    assert response.provider is LlmProvider.GROQ
    assert response.model == settings.groq_model_small
    assert response.model_tier is ModelTier.SMALL
    assert response.tokens_in == 10
    assert response.tokens_out == 5
    assert response.latency_ms >= 0.0
    assert response.escalated_tier is False

    sent = route.calls[0].request
    body = json.loads(sent.content)
    assert body["model"] == settings.groq_model_small
    assert body["messages"] == [
        {"role": "system", "content": "You are a strict assistant."},
        {"role": "user", "content": "Draft a concise backend answer."},
    ]
    assert body["max_tokens"] == 50
    assert body["temperature"] == pytest.approx(0.2)
    assert sent.headers["authorization"] == "Bearer gsk_unit_test"

    bucket = await store.get(LlmProvider.GROQ, ModelTier.SMALL)
    assert bucket is not None
    assert bucket.tokens_used_today == 15
    assert bucket.requests_used_today == 1


@pytest.mark.unit
@respx.mock
async def test_tier2_routes_to_groq_large() -> None:
    settings = _settings()
    _store, ledger = _ledger(settings)
    route = respx.post(GROQ_URL).mock(
        return_value=httpx.Response(200, json=_openai_payload("large answer"))
    )

    async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
        response = await router.complete(_request(tier=TaskTier.TIER_2_REASONING))

    assert response.provider is LlmProvider.GROQ
    assert response.model == settings.groq_model_large
    assert response.model_tier is ModelTier.LARGE
    assert json.loads(route.calls[0].request.content)["model"] == settings.groq_model_large


@pytest.mark.unit
@respx.mock
async def test_429_marks_groq_cooldown_and_fails_over_to_nvidia() -> None:
    settings = _settings()
    store, ledger = _ledger(settings)
    groq_route = respx.post(GROQ_URL).mock(
        return_value=httpx.Response(429, headers={"retry-after": "30"}, json={"error": "rate"})
    )
    nvidia_route = respx.post(NVIDIA_URL).mock(
        return_value=httpx.Response(200, json=_openai_payload("nvidia answer"))
    )

    async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
        response = await router.complete(_request())

    assert groq_route.called is True
    assert nvidia_route.called is True
    assert response.provider is LlmProvider.NVIDIA
    assert response.text == "nvidia answer"
    bucket = await store.get(LlmProvider.GROQ, ModelTier.SMALL)
    assert bucket is not None
    assert bucket.cooldown_until == NOW + timedelta(seconds=30)


@pytest.mark.unit
@respx.mock
async def test_timeout_marks_default_cooldown_and_fails_over() -> None:
    settings = _settings()
    store, ledger = _ledger(settings)
    respx.post(GROQ_URL).mock(side_effect=httpx.ConnectTimeout("timed out"))
    respx.post(NVIDIA_URL).mock(
        return_value=httpx.Response(200, json=_openai_payload("nvidia answer"))
    )

    async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
        response = await router.complete(_request())

    assert response.provider is LlmProvider.NVIDIA
    bucket = await store.get(LlmProvider.GROQ, ModelTier.SMALL)
    assert bucket is not None
    assert bucket.cooldown_until == NOW + timedelta(seconds=60)


@pytest.mark.unit
@respx.mock
async def test_503_honors_groq_reset_header_before_failing_over() -> None:
    settings = _settings()
    store, ledger = _ledger(settings)
    respx.post(GROQ_URL).mock(
        return_value=httpx.Response(
            503,
            headers={"x-ratelimit-reset-tokens": "1m30s"},
            json={"error": "unavailable"},
        )
    )
    respx.post(NVIDIA_URL).mock(
        return_value=httpx.Response(200, json=_openai_payload("nvidia answer"))
    )

    async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
        response = await router.complete(_request())

    assert response.provider is LlmProvider.NVIDIA
    bucket = await store.get(LlmProvider.GROQ, ModelTier.SMALL)
    assert bucket is not None
    assert bucket.cooldown_until == NOW + timedelta(seconds=90)


@pytest.mark.unit
@respx.mock
async def test_tier3_routes_to_gemini_rest_transport() -> None:
    settings = _settings()
    _store, ledger = _ledger(settings)
    route = respx.post(GEMINI_URL).mock(
        return_value=httpx.Response(200, json=_gemini_payload("gemini answer"))
    )

    async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
        response = await router.complete(_request(tier=TaskTier.TIER_3_LONG_VISION))

    assert response.provider is LlmProvider.GEMINI
    assert response.model == settings.gemini_model_flash
    assert response.model_tier is ModelTier.VISION
    assert response.text == "gemini answer"
    assert response.tokens_in == 11
    assert response.tokens_out == 7

    sent = route.calls[0].request
    assert sent.headers["x-goog-api-key"] == "AIza-unit-test"
    body = json.loads(sent.content)
    assert body["systemInstruction"] == {"parts": [{"text": "You are a strict assistant."}]}
    assert body["contents"] == [
        {"role": "user", "parts": [{"text": "Draft a concise backend answer."}]}
    ]
    assert body["generationConfig"]["temperature"] == pytest.approx(0.2)
    assert body["generationConfig"]["maxOutputTokens"] == 50


@pytest.mark.unit
@respx.mock
async def test_gemini_503_fails_over_to_openrouter() -> None:
    settings = _settings()
    _store, ledger = _ledger(settings)
    respx.post(GEMINI_URL).mock(return_value=httpx.Response(503, json={"error": "unavailable"}))
    openrouter_route = respx.post(OPENROUTER_URL).mock(
        return_value=httpx.Response(200, json=_openai_payload("openrouter answer"))
    )

    async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
        response = await router.complete(_request(tier=TaskTier.TIER_3_LONG_VISION))

    assert response.provider is LlmProvider.OPENROUTER
    assert response.text == "openrouter answer"
    sent = openrouter_route.calls[0].request
    assert sent.headers["authorization"] == "Bearer sk-or-v1-unit-test"
    assert json.loads(sent.content)["model"] == settings.openrouter_model_free


@pytest.mark.unit
@respx.mock
@pytest.mark.parametrize(
    ("tier", "estimated_tokens"),
    [
        (TaskTier.TIER_1_FAST, 4_001),
        (TaskTier.TIER_2_REASONING, 6_001),
    ],
)
async def test_oversized_prompts_escalate_to_tier3(
    tier: TaskTier,
    estimated_tokens: int,
) -> None:
    settings = _settings()
    _store, ledger = _ledger(settings)
    groq_route = respx.post(GROQ_URL).mock(
        return_value=httpx.Response(200, json=_openai_payload("should not be used"))
    )
    gemini_route = respx.post(GEMINI_URL).mock(
        return_value=httpx.Response(200, json=_gemini_payload("escalated answer"))
    )

    async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
        response = await router.complete(
            _request(tier=tier, estimated_input_tokens=estimated_tokens)
        )

    assert response.provider is LlmProvider.GEMINI
    assert response.text == "escalated answer"
    assert response.escalated_tier is True
    assert response.model_tier is ModelTier.VISION
    assert groq_route.called is False
    assert gemini_route.called is True


@pytest.mark.unit
@respx.mock
async def test_prompt_at_tier1_threshold_is_not_escalated() -> None:
    settings = _settings()
    _store, ledger = _ledger(settings)
    respx.post(GROQ_URL).mock(
        return_value=httpx.Response(200, json=_openai_payload("normal answer"))
    )

    async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
        response = await router.complete(_request(estimated_input_tokens=4_000))

    assert response.provider is LlmProvider.GROQ
    assert response.escalated_tier is False


@pytest.mark.unit
def test_request_rejects_more_than_one_hundred_thousand_input_tokens() -> None:
    with pytest.raises(ValidationError):
        _request(tier=TaskTier.TIER_3_LONG_VISION, estimated_input_tokens=100_001)


@pytest.mark.unit
@respx.mock
async def test_missing_api_keys_are_skipped() -> None:
    settings = _settings(
        groq_api_key=SecretStr(""),
        gemini_api_key=SecretStr(""),
        openrouter_api_key=SecretStr(""),
    )
    _store, ledger = _ledger(settings)
    nvidia_route = respx.post(NVIDIA_URL).mock(
        return_value=httpx.Response(200, json=_openai_payload("nvidia answer"))
    )

    async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
        response = await router.complete(_request())

    assert response.provider is LlmProvider.NVIDIA
    assert nvidia_route.called is True


@pytest.mark.unit
@respx.mock
async def test_reserve_ceiling_skips_groq_and_fails_over_to_nvidia() -> None:
    settings = _settings()
    _store, ledger = _ledger(
        settings,
        _bucket(LlmProvider.GROQ, ModelTier.SMALL, budget=1000, used=750),
        _bucket(LlmProvider.NVIDIA, ModelTier.SMALL, budget=1000, used=0),
        _bucket(LlmProvider.GEMINI, ModelTier.VISION),
        _bucket(LlmProvider.OPENROUTER, ModelTier.VISION),
    )
    groq_route = respx.post(GROQ_URL).mock(
        return_value=httpx.Response(200, json=_openai_payload("should not be used"))
    )
    nvidia_route = respx.post(NVIDIA_URL).mock(
        return_value=httpx.Response(200, json=_openai_payload("nvidia answer"))
    )

    async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
        response = await router.complete(_request())

    assert response.provider is LlmProvider.NVIDIA
    assert groq_route.called is False
    assert nvidia_route.called is True


@pytest.mark.unit
@respx.mock
async def test_critical_lane_can_spend_inside_reserve() -> None:
    settings = _settings()
    _store, ledger = _ledger(
        settings,
        _bucket(LlmProvider.GROQ, ModelTier.SMALL, budget=1000, used=900),
        _bucket(LlmProvider.NVIDIA, ModelTier.SMALL),
        _bucket(LlmProvider.GEMINI, ModelTier.VISION),
        _bucket(LlmProvider.OPENROUTER, ModelTier.VISION),
    )
    groq_route = respx.post(GROQ_URL).mock(
        return_value=httpx.Response(200, json=_openai_payload("critical answer"))
    )

    async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
        response = await router.complete(
            _request(estimated_input_tokens=20, max_output_tokens=20, is_critical=True)
        )

    assert response.provider is LlmProvider.GROQ
    assert groq_route.called is True


@pytest.mark.unit
@respx.mock
async def test_all_providers_blocked_raises_quota_exhausted() -> None:
    settings = _settings()
    _store, ledger = _ledger(
        settings,
        *[
            _bucket(bucket.provider, bucket.model_tier, budget=1000, used=1000)
            for bucket in _default_buckets()
        ],
    )

    async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
        with pytest.raises(QuotaExhaustedError) as exc_info:
            await router.complete(_request())

    error = exc_info.value
    assert error.error_code is ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED
    assert error.earliest_reset_at == NOW + timedelta(hours=12)


@pytest.mark.unit
@respx.mock
async def test_no_configured_providers_raises_quota_exhausted_without_reset() -> None:
    settings = _settings(
        groq_api_key=SecretStr(""),
        nvidia_api_key=SecretStr(""),
        gemini_api_key=SecretStr(""),
        openrouter_api_key=SecretStr(""),
    )
    _store, ledger = _ledger(settings)

    async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
        with pytest.raises(QuotaExhaustedError) as exc_info:
            await router.complete(_request())

    assert exc_info.value.earliest_reset_at is None


@pytest.mark.unit
@respx.mock
async def test_complete_json_strips_markdown_fences_and_validates_strictly() -> None:
    settings = _settings()
    _store, ledger = _ledger(settings)
    fenced = '```json\n{"summary": "grounded", "score": 0.91}\n```'
    respx.post(GROQ_URL).mock(return_value=httpx.Response(200, json=_openai_payload(fenced)))

    async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
        parsed = await router.complete_json(_request(), SummaryAnswer)

    assert parsed == SummaryAnswer(summary="grounded", score=0.91)


@pytest.mark.unit
@respx.mock
async def test_complete_json_fails_over_on_malformed_json() -> None:
    settings = _settings()
    _store, ledger = _ledger(settings)
    respx.post(GROQ_URL).mock(
        return_value=httpx.Response(200, json=_openai_payload("```json\n{not valid}\n```"))
    )
    respx.post(NVIDIA_URL).mock(
        return_value=httpx.Response(
            200,
            json=_openai_payload('{"summary": "recovered", "score": 0.5}'),
        )
    )

    async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
        parsed = await router.complete_json(_request(), SummaryAnswer)

    assert parsed == SummaryAnswer(summary="recovered", score=0.5)


@pytest.mark.unit
@respx.mock
async def test_complete_json_fails_over_on_schema_mismatch() -> None:
    settings = _settings()
    _store, ledger = _ledger(settings)
    respx.post(GROQ_URL).mock(
        return_value=httpx.Response(
            200,
            json=_openai_payload('{"summary": "ok", "score": 0.5, "extra": true}'),
        )
    )
    respx.post(NVIDIA_URL).mock(
        return_value=httpx.Response(
            200,
            json=_openai_payload('{"summary": "strict", "score": 0.7}'),
        )
    )

    async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
        parsed = await router.complete_json(_request(), SummaryAnswer)

    assert parsed == SummaryAnswer(summary="strict", score=0.7)


@pytest.mark.unit
@respx.mock
async def test_success_event_contains_standard_fields_and_never_api_keys() -> None:
    settings = _settings()
    _store, ledger = _ledger(settings)
    respx.post(GROQ_URL).mock(return_value=httpx.Response(200, json=_openai_payload()))

    with capture_logs() as logs:
        async with LLMRouter(settings, ledger, clock=lambda: NOW) as router:
            await router.complete(_request())

    events = [entry for entry in logs if entry.get("event") == "llm_request_succeeded"]
    assert len(events) == 1
    event = events[0]
    assert event["run_id"] == "run-1"
    assert event["job_id"] == "job-1"
    assert event["node"] == "qa_writer"
    assert event["tier"] == TaskTier.TIER_1_FAST.value
    assert event["provider"] == LlmProvider.GROQ.value
    assert event["tokens_in"] == 10
    assert event["tokens_out"] == 5
    assert event["latency_ms"] >= 0.0
    assert "gsk_unit_test" not in repr(logs)


@pytest.mark.unit
def test_task_tier_values_are_canonical() -> None:
    assert [tier.value for tier in TaskTier] == [
        "tier_1_fast",
        "tier_2_reasoning",
        "tier_3_long_vision",
    ]
