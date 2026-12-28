"""Provider construction and usage cost accounting."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from parchi.config import Settings, get_settings, resolve_path
from parchi.db.models import LlmRequest
from parchi.errors import ProviderAuthError, ProviderUnavailableError
from parchi.providers.base import (
    LanguageModelProvider,
    OcrProvider,
    ProviderUsage,
    RecordedFixture,
    SpeechToTextProvider,
)
from parchi.providers.recorded import RecordedProvider
from parchi.providers.sarvam import (
    SarvamHttpClient,
    SarvamLanguageModelProvider,
    SarvamOcrProvider,
    SarvamSpeechToTextProvider,
)


@dataclass(frozen=True)
class ProviderBundle:
    mode: str
    llm: LanguageModelProvider
    ocr: OcrProvider
    stt: SpeechToTextProvider
    live: bool = False


def load_recorded_fixtures(path: Path | None = None) -> dict[str, RecordedFixture]:
    settings = get_settings()
    fixture_path = path or (resolve_path(settings.recorded_provider_dir) / "fixtures.json")
    if not fixture_path.exists():
        raise ProviderUnavailableError(f"Recorded provider fixture file missing: {fixture_path}")
    raw = json.loads(fixture_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ProviderUnavailableError("Recorded provider fixture file must be a JSON object")
    fixtures: dict[str, RecordedFixture] = {}
    for key, payload in raw.items():
        if not isinstance(payload, dict):
            continue
        fixtures[str(key)] = RecordedFixture(
            intent=payload.get("intent", {}) if isinstance(payload.get("intent"), dict) else {},
            ocr=payload.get("ocr") if isinstance(payload.get("ocr"), dict) else None,
            stt=payload.get("stt") if isinstance(payload.get("stt"), dict) else None,
            usage=payload.get("usage", {}) if isinstance(payload.get("usage"), dict) else {},
        )
    return fixtures


class _UnavailableProvider:
    """Placeholder in recorded mode when a fixture lacks OCR/STT."""

    name = "unavailable"

    def _raise(self) -> Any:
        raise ProviderUnavailableError("Provider response not recorded")

    def transcribe(self, **kwargs: Any) -> Any:
        return self._raise()

    def extract_challan(self, **kwargs: Any) -> Any:
        return self._raise()

    def parse_intent(self, **kwargs: Any) -> Any:
        return self._raise()


def build_recorded_provider(fixtures_path: Path | None = None) -> ProviderBundle:
    provider = RecordedProvider(load_recorded_fixtures(fixtures_path))
    return ProviderBundle(mode="recorded", llm=provider, ocr=provider, stt=provider, live=False)


def build_providers(settings: Settings | None = None, *, mode: str | None = None) -> ProviderBundle:
    cfg = settings or get_settings()
    selected_mode = (mode or cfg.provider_mode or "recorded").lower()
    if selected_mode == "recorded":
        return build_recorded_provider()
    if not cfg.sarvam_api_key:
        raise ProviderAuthError(
            "SARVAM_API_KEY must be configured in .env for live/mockoon provider mode"
        )
    base_url = cfg.mockoon_base_url if selected_mode == "mockoon" else cfg.sarvam_base_url
    client = SarvamHttpClient(
        api_key=cfg.sarvam_api_key,
        base_url=base_url,
        timeout_seconds=60.0,
        max_attempts=3,
    )
    llm_endpoint = "/v2/chat/completions" if selected_mode == "mockoon" else cfg.sarvam_llm_endpoint
    return ProviderBundle(
        mode=selected_mode,
        llm=SarvamLanguageModelProvider(
            client,
            endpoint=llm_endpoint,
            model=cfg.sarvam_llm_model,
        ),
        ocr=SarvamOcrProvider(client),
        stt=SarvamSpeechToTextProvider(client),
        live=True,
    )


def provider_pricing(settings: Settings) -> dict[str, int]:
    return {
        "llm_input_per_1k_tokens": settings.sarvam_llm_input_paise_per_1k_tokens,
        "llm_output_per_1k_tokens": settings.sarvam_llm_output_paise_per_1k_tokens,
        "ocr_extract_per_document": settings.sarvam_ocr_extract_paise_per_document,
        "ocr_parse_per_document": settings.sarvam_ocr_parse_paise_per_document,
        "speech_to_text_per_minute": settings.sarvam_stt_paise_per_minute,
    }


def _round_paise(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def estimate_cost_paise(usage: ProviderUsage, settings: Settings) -> int:
    pricing = provider_pricing(settings)
    if usage.operation == "chat_completion":
        return _round_paise(
            Decimal(usage.input_tokens)
            * Decimal(pricing["llm_input_per_1k_tokens"])
            / Decimal(1000)
            + Decimal(usage.output_tokens)
            * Decimal(pricing["llm_output_per_1k_tokens"])
            / Decimal(1000)
        )
    if usage.operation == "extract":
        return pricing["ocr_extract_per_document"] * max(usage.documents, 1)
    if usage.operation == "parse":
        return pricing["ocr_parse_per_document"] * max(usage.documents, 1)
    if usage.operation == "speech_to_text":
        return _round_paise(
            Decimal(str(usage.audio_seconds))
            / Decimal(60)
            * Decimal(pricing["speech_to_text_per_minute"])
        )
    return 0


def record_provider_usage(
    session: Session,
    *,
    organization_id: uuid.UUID,
    outlet_id: uuid.UUID | None,
    usage: ProviderUsage,
    settings: Settings | None = None,
    status_override: str | None = None,
) -> int:
    cfg = settings or get_settings()
    cost = estimate_cost_paise(usage, cfg)
    row = LlmRequest(
        organization_id=organization_id,
        outlet_id=outlet_id,
        provider=usage.provider,
        operation=usage.operation,
        model=usage.model,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        latency_ms=usage.latency_ms,
        estimated_cost_paise=cost,
        status=status_override or usage.status,
    )
    session.add(row)
    return cost
