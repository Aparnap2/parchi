"""Normalized provider contracts shared by Sarvam, Mockoon and recorded modes."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

Language = Literal["en", "hi_en", "bn_en", "mixed"]


@dataclass(frozen=True)
class ProviderUsage:
    provider: str
    operation: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    status: str = "success"
    audio_seconds: float = 0.0
    documents: int = 0
    provider_job_id: str | None = None


@dataclass(frozen=True)
class ParsedIntentItem:
    query: str
    quantity: float | None
    unit: str | None
    raw_text: str
    pack_hint: str | None = None
    category: str | None = None


@dataclass(frozen=True)
class IntentParseResult:
    items: tuple[ParsedIntentItem, ...]
    language: str
    revision_text: str | None = None
    usage: ProviderUsage | None = None
    confidence: float = 1.0
    machine_generated: bool = True


@dataclass(frozen=True)
class TranscriptResult:
    text: str
    language: str
    confidence: float
    usage: ProviderUsage
    machine_generated: bool = True


@dataclass(frozen=True)
class OcrExtractionResult:
    normalized: dict[str, Any]
    usage: ProviderUsage
    job_status: str = "completed"
    raw_provider_job_id: str | None = None


@dataclass(frozen=True)
class RecordedFixture:
    intent: dict[str, Any] = field(default_factory=dict)
    ocr: dict[str, Any] | None = None
    stt: dict[str, Any] | None = None
    usage: dict[str, Any] = field(default_factory=dict)


class LanguageModelProvider(Protocol):
    name: str

    def parse_intent(
        self,
        *,
        fixture_key: str,
        text: str,
        language: str,
        revision: bool = False,
    ) -> IntentParseResult: ...


class SpeechToTextProvider(Protocol):
    name: str

    def transcribe(
        self, *, fixture_key: str, audio: bytes, filename: str, language: str = "mixed"
    ) -> TranscriptResult: ...


class OcrProvider(Protocol):
    name: str

    def extract_challan(
        self, *, fixture_key: str, document: bytes, filename: str, content_type: str
    ) -> OcrExtractionResult: ...


def now_utc() -> datetime:
    return datetime.now(UTC)
