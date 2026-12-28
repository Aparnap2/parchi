"""Deterministic httpx.MockTransport tests for real Sarvam HTTP adapters.

Covers retry/backoff, auth fail-fast, timeouts, malformed JSON, strict schema
rejection, and async OCR polling failure/timeout states without live API calls.
"""

from __future__ import annotations

import json

import httpx
import pytest

from parchi.errors import (
    ProviderAuthError,
    ProviderInvalidOutputError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from parchi.providers.sarvam import (
    SarvamHttpClient,
    SarvamLanguageModelProvider,
    SarvamOcrProvider,
    SarvamSpeechToTextProvider,
)


def _client(
    handler: httpx.MockTransport, *, max_attempts: int = 3
) -> tuple[SarvamHttpClient, list[float]]:
    sleeps: list[float] = []
    client = SarvamHttpClient(
        api_key="test-key",
        base_url="https://mock.sarvam.local",
        timeout_seconds=1.0,
        max_attempts=max_attempts,
        initial_backoff_seconds=0.1,
        transport=handler,
        sleeper=sleeps.append,
    )
    return client, sleeps


@pytest.mark.contract
def test_llm_recovers_from_429_with_bounded_backoff() -> None:
    calls = 0

    def handle(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, json={"error": "rate limited"})
        content = json.dumps(
            {
                "items": [{"query": "piyaj", "quantity": 25, "unit": "kg", "raw_text": "25 kg"}],
                "language": "hi_en",
                "confidence": 0.95,
            }
        )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    client, sleeps = _client(httpx.MockTransport(handle))
    out = SarvamLanguageModelProvider(client).parse_intent(
        fixture_key="k", text="25 kg piyaj", language="hi_en"
    )
    assert calls == 2
    assert len(sleeps) == 1
    assert out.items[0].query == "piyaj"


@pytest.mark.contract
def test_auth_error_401_fails_fast_without_retry() -> None:
    calls = 0

    def handle(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401, json={"error": "bad key"})

    client, sleeps = _client(httpx.MockTransport(handle))
    with pytest.raises(ProviderAuthError):
        SarvamLanguageModelProvider(client).parse_intent(
            fixture_key="k", text="onion", language="en"
        )
    assert calls == 1
    assert sleeps == []


@pytest.mark.contract
def test_500_exhausts_max_three_attempts() -> None:
    calls = 0

    def handle(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500, json={"error": "boom"})

    client, sleeps = _client(httpx.MockTransport(handle))
    with pytest.raises(ProviderUnavailableError):
        client.request("POST", "/v2/chat/completions", json_body={})
    assert calls == 3
    assert len(sleeps) == 2


@pytest.mark.contract
def test_read_timeout_retries_then_raises_provider_timeout() -> None:
    calls = 0

    def handle(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("timed out")

    client, sleeps = _client(httpx.MockTransport(handle))
    with pytest.raises(ProviderTimeoutError):
        client.request("POST", "/v2/chat/completions", json_body={})
    assert calls == 3
    assert len(sleeps) == 2


@pytest.mark.contract
def test_malformed_json_raises_invalid_output() -> None:
    def handle(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="{not valid json")

    client, _ = _client(httpx.MockTransport(handle))
    with pytest.raises(ProviderInvalidOutputError):
        client.request("POST", "/v2/chat/completions", json_body={})


@pytest.mark.contract
def test_llm_rejects_extra_unexpected_schema_fields() -> None:
    def handle(_req: httpx.Request) -> httpx.Response:
        bad = json.dumps(
            {
                "items": [{"query": "onion", "raw_text": "onion", "invented_price_paise": 100}],
                "language": "en",
                "confidence": 0.9,
            }
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": bad}}]})

    client, _ = _client(httpx.MockTransport(handle))
    with pytest.raises(ProviderInvalidOutputError):
        SarvamLanguageModelProvider(client).parse_intent(
            fixture_key="k", text="onion", language="en"
        )


@pytest.mark.contract
def test_ocr_async_poll_fails_cleanly_on_failed_status() -> None:
    def handle(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/doc-ai/v1/job/extract":
            return httpx.Response(200, json={"job_id": "j1", "status": "queued"})
        if req.url.path == "/doc-ai/v1/job/j1/status":
            return httpx.Response(200, json={"job_id": "j1", "status": "failed", "error": "blur"})
        raise AssertionError(f"unexpected path {req.url.path}")

    client, _ = _client(httpx.MockTransport(handle))
    provider = SarvamOcrProvider(
        client, poll_interval_seconds=0.1, maximum_wait_seconds=1.0, sleeper=lambda _: None
    )
    with pytest.raises(ProviderUnavailableError):
        provider.extract_challan(
            fixture_key="k", document=b"%PDF-1.4", filename="c.pdf", content_type="application/pdf"
        )


@pytest.mark.contract
def test_ocr_async_poll_times_out_when_stuck_queued() -> None:
    def handle(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/doc-ai/v1/job/extract":
            return httpx.Response(200, json={"job_id": "j2", "status": "queued"})
        return httpx.Response(200, json={"job_id": "j2", "status": "queued"})

    client, _ = _client(httpx.MockTransport(handle))
    provider = SarvamOcrProvider(
        client, poll_interval_seconds=1.0, maximum_wait_seconds=2.0, sleeper=lambda _: None
    )
    with pytest.raises(ProviderTimeoutError):
        provider.extract_challan(
            fixture_key="k", document=b"%PDF-1.4", filename="c.pdf", content_type="application/pdf"
        )


@pytest.mark.contract
def test_ocr_async_poll_happy_path_normalizes_items() -> None:
    statuses = iter(["queued", "completed"])

    def handle(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/doc-ai/v1/job/extract":
            return httpx.Response(200, json={"job_id": "j3", "status": "queued"})
        if req.url.path == "/doc-ai/v1/job/j3/status":
            return httpx.Response(200, json={"job_id": "j3", "status": next(statuses)})
        return httpx.Response(
            200,
            json={
                "data": {
                    "items": [
                        {
                            "printed_item_description": "Onion",
                            "quantity": 25,
                            "unit": "kg",
                            "unit_rate": "800.00",
                            "confidence": {
                                "description": 0.98,
                                "quantity": 0.97,
                                "unit": 0.98,
                                "unit_rate": 0.95,
                            },
                        }
                    ]
                }
            },
        )

    client, _ = _client(httpx.MockTransport(handle))
    provider = SarvamOcrProvider(
        client, poll_interval_seconds=0.1, maximum_wait_seconds=5.0, sleeper=lambda _: None
    )
    out = provider.extract_challan(
        fixture_key="k", document=b"%PDF-1.4", filename="c.pdf", content_type="application/pdf"
    )
    assert out.job_status == "completed"
    assert out.normalized["items"][0]["quantity"] == 25


@pytest.mark.contract
def test_stt_rejects_empty_transcript() -> None:
    def handle(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"transcript": "   ", "language_code": "bn-IN"})

    client, _ = _client(httpx.MockTransport(handle))
    with pytest.raises(ProviderInvalidOutputError):
        SarvamSpeechToTextProvider(client).transcribe(
            fixture_key="k", audio=b"OggS", filename="v.ogg"
        )


@pytest.mark.contract
def test_llm_uses_json_object_mode_with_schema_in_prompt_and_tolerates_padding() -> None:
    captured: dict[str, object] = {}

    def handle(req: httpx.Request) -> httpx.Response:
        captured["path"] = req.url.path
        captured["body"] = json.loads(req.content.decode("utf-8"))
        content = json.dumps(
            {
                "items": [
                    {
                        "query": "piyaj",
                        "quantity": 25,
                        "unit": "kg",
                        "raw_text": "25 kg piyaj",
                        "pack_hint": None,
                        "category": None,
                    }
                ],
                "language": "hi_en",
                "confidence": 0.95,
                "revision_text": None,
            }
        )
        # Live Sarvam /v1 responses have been observed with trailing whitespace padding.
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content + "\n\n    \n\t"}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 40},
            },
        )

    client, _ = _client(httpx.MockTransport(handle))
    out = SarvamLanguageModelProvider(client).parse_intent(
        fixture_key="k", text="25 kg piyaj", language="hi_en"
    )
    assert out.items[0].query == "piyaj"
    assert out.items[0].quantity == 25
    assert captured["path"] == "/v1/chat/completions"
    body = captured["body"]
    assert isinstance(body, dict)
    assert body["response_format"] == {"type": "json_object"}
    assert body["model"] == "sarvam-105b"
    messages = body["messages"]
    assert isinstance(messages, list)
    assert messages[0]["role"] == "system"
    assert "JSON Schema" in messages[0]["content"]
    assert "query" in messages[0]["content"]


@pytest.mark.contract
def test_llm_parses_fenced_json_and_rejects_truncated_json() -> None:
    def fenced(_req: httpx.Request) -> httpx.Response:
        content = (
            "```json\n"
            + json.dumps(
                {
                    "items": [
                        {"query": "alu", "quantity": 10, "unit": "kg", "raw_text": "10 kg alu"}
                    ],
                    "language": "hi_en",
                    "confidence": 0.9,
                }
            )
            + "\n```"
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    client, _ = _client(httpx.MockTransport(fenced))
    out = SarvamLanguageModelProvider(client).parse_intent(
        fixture_key="k", text="10 kg alu", language="hi_en"
    )
    assert out.items[0].query == "alu"

    def truncated(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"items": [{"query": "alu"'}}]},
        )

    client2, _ = _client(httpx.MockTransport(truncated))
    with pytest.raises(ProviderInvalidOutputError):
        SarvamLanguageModelProvider(client2).parse_intent(
            fixture_key="k", text="10 kg alu", language="hi_en"
        )
