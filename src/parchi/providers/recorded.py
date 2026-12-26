"""Recorded provider mode: deterministic offline fixtures for tests and replay.

Recorded responses are synthetic fixtures in the repository. No network call
is ever made in this mode, and missing fixtures raise loudly instead of
fabricating an answer.
"""

from __future__ import annotations

from parchi.errors import ProviderInvalidOutputError, ProviderUnavailableError
from parchi.providers.base import (
    IntentParseResult,
    LanguageModelProvider,
    OcrExtractionResult,
    OcrProvider,
    ParsedIntentItem,
    ProviderUsage,
    RecordedFixture,
    SpeechToTextProvider,
    TranscriptResult,
)


class RecordedProvider(LanguageModelProvider, OcrProvider, SpeechToTextProvider):
    provider_name = "sarvam"

    def __init__(self, fixtures: dict[str, RecordedFixture]) -> None:
        self._fixtures = fixtures
        self.name = "recorded"

    def _fixture(self, key: str) -> RecordedFixture:
        fixture = self._fixtures.get(key)
        if fixture is None:
            raise ProviderUnavailableError(f"No recorded provider fixture for key {key!r}")
        return fixture

    def parse_intent(
        self, *, fixture_key: str, text: str, language: str, revision: bool = False
    ) -> IntentParseResult:
        fixture = self._fixture(fixture_key)
        intent = fixture.intent
        if not intent and not revision:
            raise ProviderInvalidOutputError(f"Recorded intent missing for {fixture_key!r}")
        raw_items = intent.get("items", [])
        if not isinstance(raw_items, list):
            raise ProviderInvalidOutputError("Recorded intent items must be a list")
        items: list[ParsedIntentItem] = []
        for raw in raw_items:
            if not isinstance(raw, dict) or "query" not in raw:
                raise ProviderInvalidOutputError("Malformed recorded intent item")
            items.append(
                ParsedIntentItem(
                    query=str(raw["query"]),
                    quantity=float(raw["quantity"]) if raw.get("quantity") is not None else None,
                    unit=str(raw["unit"]) if raw.get("unit") is not None else None,
                    raw_text=str(raw.get("raw_text", raw["query"])),
                    pack_hint=str(raw["pack_hint"]) if raw.get("pack_hint") else None,
                    category=str(raw["category"]) if raw.get("category") else None,
                )
            )
        usage_payload = intent.get("usage") or fixture.usage.get("llm", {})
        usage = ProviderUsage(
            provider=self.provider_name,
            operation="chat_completion",
            model=str(intent.get("model", "sarvam-105b")),
            input_tokens=int(usage_payload.get("input_tokens", 0)),
            output_tokens=int(usage_payload.get("output_tokens", 0)),
            latency_ms=int(usage_payload.get("latency_ms", 0)),
            status="success",
        )
        return IntentParseResult(
            items=tuple(items),
            language=str(intent.get("language", language)),
            revision_text=intent.get("revision_text"),
            usage=usage,
            confidence=float(intent.get("confidence", 1.0)),
            machine_generated=True,
        )

    def transcribe(
        self, *, fixture_key: str, audio: bytes, filename: str, language: str = "mixed"
    ) -> TranscriptResult:
        fixture = self._fixture(fixture_key)
        stt = fixture.stt
        if not stt:
            raise ProviderUnavailableError(f"No recorded STT fixture for {fixture_key!r}")
        if stt.get("status", "success") != "success":
            raise ProviderUnavailableError("Recorded STT failure")
        usage_payload = stt.get("usage") or fixture.usage.get("stt", {})
        usage = ProviderUsage(
            provider=self.provider_name,
            operation="speech_to_text",
            model=str(stt.get("model", "saaras:v4")),
            audio_seconds=float(usage_payload.get("audio_seconds", 0.0)),
            latency_ms=int(usage_payload.get("latency_ms", 0)),
            status="success",
        )
        return TranscriptResult(
            text=str(stt.get("text", "")),
            language=str(stt.get("language", language)),
            confidence=float(stt.get("confidence", 1.0)),
            usage=usage,
        )

    def extract_challan(
        self, *, fixture_key: str, document: bytes, filename: str, content_type: str
    ) -> OcrExtractionResult:
        fixture = self._fixture(fixture_key)
        ocr = fixture.ocr
        if not ocr:
            raise ProviderUnavailableError(f"No recorded OCR fixture for {fixture_key!r}")
        status = str(ocr.get("job_status", "completed"))
        usage_payload = ocr.get("usage") or fixture.usage.get("ocr", {})
        usage = ProviderUsage(
            provider=self.provider_name,
            operation=str(ocr.get("operation", "extract")),
            model=str(ocr.get("model", "sarvam-vision-v1")),
            latency_ms=int(usage_payload.get("latency_ms", 0)),
            status="success" if status == "completed" else "failed",
            documents=1,
            provider_job_id=str(ocr.get("provider_job_id", f"rec-{fixture_key}")),
        )
        if status != "completed":
            return OcrExtractionResult(
                normalized={},
                usage=usage,
                job_status=status,
                raw_provider_job_id=usage.provider_job_id,
            )
        normalized = ocr.get("normalized")
        if not isinstance(normalized, dict):
            raise ProviderInvalidOutputError("Recorded OCR normalized payload missing")
        return OcrExtractionResult(
            normalized=normalized,
            usage=usage,
            job_status=status,
            raw_provider_job_id=usage.provider_job_id,
        )
