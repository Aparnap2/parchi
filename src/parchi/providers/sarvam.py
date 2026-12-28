"""Sarvam HTTP adapters (LLM chat, Document AI, Saaras speech-to-text).

Only used in live / mockoon mode. Tests and replay use ``RecordedProvider``.
Every request is bounded (timeout + at most 3 attempts) and failures are
normalized to typed ``ProviderError`` subclasses (PRD §3.4).
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ConfigDict, Field

from parchi.errors import (
    ProviderAuthError,
    ProviderError,
    ProviderInvalidOutputError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from parchi.providers.base import (
    IntentParseResult,
    OcrExtractionResult,
    ParsedIntentItem,
    ProviderUsage,
    TranscriptResult,
)

T = TypeVar("T", bound=BaseModel)

RETRY_STATUS_CODES = {429, 500, 502, 503, 504}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IntentItemPayload(_Strict):
    query: str = Field(min_length=1)
    quantity: float | None = Field(default=None, gt=0)
    unit: str | None = None
    raw_text: str = ""
    pack_hint: str | None = None
    category: str | None = None


class IntentPayload(_Strict):
    items: list[IntentItemPayload]
    language: str = "mixed"
    revision_text: str | None = None
    confidence: float = Field(default=1.0, ge=0, le=1)


SYSTEM_PROMPT = """You extract restaurant purchase-indent lines from messy kitchen text.
Return JSON only matching the provided schema. Never compute prices, GST, totals or approvals.
For each line, put only the item name or kitchen slang (for example "piyaj", "alu") in
`query`; put any numeric quantity and unit in the separate `quantity` and `unit` fields.
When the text states a quantity and unit, set `pack_hint` to that same quantity and unit
(for example "25 kg"); otherwise set `pack_hint` to null.
If an item or quantity is unclear, omit the quantity rather than guessing."""

INTENT_RESPONSE_SCHEMA: dict[str, Any] = {
    "name": "indent_extraction",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["items", "language", "confidence"],
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["query", "raw_text"],
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Item name or kitchen slang only, without quantity/unit",
                        },
                        "quantity": {"type": ["number", "null"]},
                        "unit": {"type": ["string", "null"]},
                        "raw_text": {"type": "string"},
                        "pack_hint": {"type": ["string", "null"]},
                        "category": {"type": ["string", "null"]},
                    },
                },
            },
            "language": {"type": "string"},
            "revision_text": {"type": ["string", "null"]},
            "confidence": {"type": "number"},
        },
    },
}


INTENT_SYSTEM_PROMPT = (
    SYSTEM_PROMPT
    + "\nRespond with a single JSON object (no markdown/prose) matching this JSON Schema exactly:\n"
    + json.dumps(INTENT_RESPONSE_SCHEMA["schema"], separators=(",", ":"), sort_keys=True)
)


def _extract_json_object(content: object) -> object:
    """Parse JSON content from a chat completion, tolerating whitespace/fences."""
    if not isinstance(content, str):
        raise ValueError("assistant content is not a string")
    text = content.strip()
    if text.startswith("```"):
        lines = [line for line in text.splitlines() if not line.strip().startswith("```")]
        text = "\n".join(lines).strip()
    try:
        return json.loads(text)
    except ValueError:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start : end + 1])
        raise


class SarvamHttpClient:
    """Small retrying JSON/HTTP client for Sarvam endpoints."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://api.sarvam.ai",
        timeout_seconds: float = 60.0,
        max_attempts: int = 3,
        initial_backoff_seconds: float = 0.5,
        maximum_backoff_seconds: float = 5.0,
        transport: httpx.BaseTransport | None = None,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key:
            raise ProviderAuthError("SARVAM_API_KEY is not configured")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_attempts = max(1, min(max_attempts, 3))
        self.initial_backoff_seconds = initial_backoff_seconds
        self.maximum_backoff_seconds = maximum_backoff_seconds
        self.sleeper = sleeper
        self._transport = transport

    def _client(self) -> httpx.Client:
        headers = {"api-subscription-key": self.api_key, "Accept": "application/json"}
        return httpx.Client(
            base_url=self.base_url,
            headers=headers,
            timeout=self.timeout_seconds,
            transport=self._transport,
        )

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        files: list[tuple[str, tuple[str, bytes, str]]] | None = None,
    ) -> dict[str, Any]:
        last_error: ProviderError | None = None
        backoff = self.initial_backoff_seconds
        with self._client() as client:
            for attempt in range(1, self.max_attempts + 1):
                try:
                    response = client.request(method, path, json=json_body, data=data, files=files)
                except httpx.TimeoutException as exc:
                    last_error = ProviderTimeoutError(f"Sarvam request timed out: {exc}")
                except httpx.HTTPError as exc:
                    last_error = ProviderUnavailableError(f"Sarvam transport error: {exc}")
                else:
                    if response.status_code in {401, 403}:
                        raise ProviderAuthError(
                            f"Sarvam authentication failed ({response.status_code})"
                        )
                    if response.status_code not in RETRY_STATUS_CODES:
                        if response.status_code >= 400:
                            raise ProviderError(f"Sarvam rejected request ({response.status_code})")
                        try:
                            payload = response.json()
                        except ValueError as exc:
                            raise ProviderInvalidOutputError(
                                "Sarvam returned non-JSON response"
                            ) from exc
                        if not isinstance(payload, dict):
                            raise ProviderInvalidOutputError(
                                "Sarvam response must be a JSON object"
                            )
                        return payload
                    last_error = ProviderUnavailableError(
                        f"Sarvam returned retryable status {response.status_code}"
                    )
                if attempt < self.max_attempts:
                    self.sleeper(min(backoff, self.maximum_backoff_seconds))
                    backoff *= 2
        raise last_error or ProviderUnavailableError("Sarvam request failed")


class SarvamLanguageModelProvider:
    name = "sarvam"

    def __init__(
        self,
        client: SarvamHttpClient,
        *,
        endpoint: str = "/v1/chat/completions",
        model: str = "sarvam-105b",
        temperature: float = 0.1,
        max_tokens: int = 4096,
        reasoning_effort: str | None = None,
    ) -> None:
        self.client = client
        self.endpoint = endpoint
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.reasoning_effort = reasoning_effort

    def parse_intent(
        self, *, fixture_key: str, text: str, language: str, revision: bool = False
    ) -> IntentParseResult:
        start = time.monotonic()
        payload = self.client.request(
            "POST",
            self.endpoint,
            json_body={
                "model": self.model,
                "temperature": self.temperature,
                "max_tokens": self.max_tokens,
                "reasoning_effort": self.reasoning_effort,
                "messages": [
                    {"role": "system", "content": INTENT_SYSTEM_PROMPT},
                    {"role": "user", "content": f"Language hint: {language}\n{text}"},
                ],
                "response_format": {"type": "json_object"},
            },
        )
        latency_ms = int((time.monotonic() - start) * 1000)
        try:
            content = payload["choices"][0]["message"]["content"]
            parsed = IntentPayload.model_validate(_extract_json_object(content))
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ProviderInvalidOutputError(
                "Sarvam intent response did not match the JSON schema"
            ) from exc
        usage = payload.get("usage", {})
        if not isinstance(usage, dict):
            usage = {}
        return IntentParseResult(
            items=tuple(
                ParsedIntentItem(
                    query=item.query,
                    quantity=item.quantity,
                    unit=item.unit,
                    raw_text=item.raw_text or item.query,
                    pack_hint=item.pack_hint,
                    category=item.category,
                )
                for item in parsed.items
            ),
            language=parsed.language,
            revision_text=parsed.revision_text,
            confidence=parsed.confidence,
            usage=ProviderUsage(
                provider="sarvam",
                operation="chat_completion",
                model=self.model,
                input_tokens=int(usage.get("prompt_tokens", 0)),
                output_tokens=int(usage.get("completion_tokens", 0)),
                latency_ms=latency_ms,
            ),
        )


class SarvamOcrProvider:
    name = "sarvam"

    def __init__(
        self,
        client: SarvamHttpClient,
        *,
        model: str = "sarvam-vision-v1",
        poll_interval_seconds: float = 3.0,
        maximum_wait_seconds: float = 180.0,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self.client = client
        self.model = model
        self.poll_interval_seconds = poll_interval_seconds
        self.maximum_wait_seconds = maximum_wait_seconds
        self.sleeper = sleeper

    def extract_challan(
        self, *, fixture_key: str, document: bytes, filename: str, content_type: str
    ) -> OcrExtractionResult:
        start = time.monotonic()
        submitted = self.client.request(
            "POST",
            "/doc-ai/v1/job/extract",
            data={"model": self.model},
            files=[("file", (filename, document, content_type))],
        )
        job_id = submitted.get("job_id") or submitted.get("id")
        if not isinstance(job_id, str) or not job_id:
            raise ProviderInvalidOutputError("Sarvam OCR submission returned no job id")
        waited = 0.0
        status_payload: dict[str, Any] = {}
        while waited <= self.maximum_wait_seconds:
            status_payload = self.client.request("GET", f"/doc-ai/v1/job/{job_id}/status")
            status = str(status_payload.get("status", "")).lower()
            if status in {"completed", "succeeded", "success"}:
                break
            if status in {"failed", "error", "cancelled"}:
                raise ProviderUnavailableError(
                    f"Sarvam OCR job failed: {status_payload.get('error') or status}"
                )
            self.sleeper(self.poll_interval_seconds)
            waited += self.poll_interval_seconds
        else:
            raise ProviderTimeoutError("Sarvam OCR job did not complete within the wait budget")
        results = self.client.request("GET", f"/doc-ai/v1/job/{job_id}/results")
        normalized = _normalize_ocr_payload(results)
        latency_ms = int((time.monotonic() - start) * 1000)
        return OcrExtractionResult(
            normalized=normalized,
            job_status="completed",
            raw_provider_job_id=job_id,
            usage=ProviderUsage(
                provider="sarvam",
                operation="extract",
                model=self.model,
                latency_ms=latency_ms,
                documents=1,
                provider_job_id=job_id,
            ),
        )


def _normalize_ocr_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize provider result to the app extraction contract (PRD §3.2)."""
    data = payload.get("data")
    source: dict[str, Any] = data if isinstance(data, dict) else payload
    items = source.get("items")
    if not isinstance(items, list):
        raise ProviderInvalidOutputError("Sarvam OCR result has no items array")
    normalized_items: list[dict[str, Any]] = []
    for raw in items:
        if not isinstance(raw, dict):
            raise ProviderInvalidOutputError("Sarvam OCR item must be an object")
        confidence_raw = raw.get("confidence", {})
        confidence = confidence_raw if isinstance(confidence_raw, dict) else {}
        normalized_items.append(
            {
                "printed_item_description": str(
                    raw.get("printed_item_description", raw.get("description", ""))
                ),
                "quantity": raw.get("quantity"),
                "unit": raw.get("unit"),
                "pack_description": raw.get("pack_description"),
                "unit_rate": raw.get("unit_rate"),
                "line_amount": raw.get("line_amount"),
                "gst_rate": raw.get("gst_rate"),
                "confidence": {
                    "description": float(confidence.get("description", 0.0)),
                    "quantity": float(confidence.get("quantity", 0.0)),
                    "unit": float(confidence.get("unit", 0.0)),
                    "unit_rate": float(confidence.get("unit_rate", 0.0)),
                },
                "source_evidence": raw.get("source_evidence")
                if isinstance(raw.get("source_evidence"), dict)
                else {},
            }
        )
    return {
        "document_type": str(source.get("document_type", "vendor_challan")),
        "vendor_name": source.get("vendor_name"),
        "challan_number": source.get("challan_number"),
        "invoice_number": source.get("invoice_number"),
        "document_date": source.get("document_date"),
        "items": normalized_items,
    }


class SarvamSpeechToTextProvider:
    name = "sarvam"

    def __init__(
        self,
        client: SarvamHttpClient,
        *,
        endpoint: str = "/speech-to-text",
        model: str = "saaras:v4",
        mode: str = "codemix",
    ) -> None:
        self.client = client
        self.endpoint = endpoint
        self.model = model
        self.mode = mode

    def transcribe(
        self, *, fixture_key: str, audio: bytes, filename: str, language: str = "mixed"
    ) -> TranscriptResult:
        start = time.monotonic()
        payload = self.client.request(
            "POST",
            self.endpoint,
            data={"model": self.model, "mode": self.mode},
            files=[("file", (filename, audio, "audio/ogg"))],
        )
        transcript = payload.get("transcript")
        if not isinstance(transcript, str) or not transcript.strip():
            raise ProviderInvalidOutputError("Sarvam STT returned no transcript")
        latency_ms = int((time.monotonic() - start) * 1000)
        return TranscriptResult(
            text=transcript,
            language=str(payload.get("language_code", language)),
            confidence=float(payload.get("confidence", 0.0)),
            usage=ProviderUsage(
                provider="sarvam",
                operation="speech_to_text",
                model=self.model,
                latency_ms=latency_ms,
                audio_seconds=float(payload.get("audio_seconds", 0.0)),
            ),
            machine_generated=True,
        )
