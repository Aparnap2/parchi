"""Opt-in real Sarvam LLM tests (never run in the default offline gate).

Enable with ``PARCHI_LIVE_LLM=1`` and a configured ``SARVAM_API_KEY``.
These tests make at most two real LLM requests: one direct strict-schema
extraction check and one Telegram workflow check with recorded OCR/STT.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from parchi.bot.orchestrator import UpdateHints, process_update
from parchi.config import PROJECT_ROOT, Settings, clear_settings_cache
from parchi.db.base import admin_session, create_db_engine
from parchi.db.bootstrap import prepare_test_database, truncate_all_tables
from parchi.db.models import LlmRequest, Organization
from parchi.providers.factory import ProviderBundle, build_providers, build_recorded_provider
from parchi.services.imports import seed_from_json_file
from parchi.services.outbox import RecordingMessageSender
from parchi.storage.local import LocalDocumentStorage

SEED_PATH = PROJECT_ROOT / "examples" / "seed.json"


def _live_enabled() -> bool:
    return os.environ.get("PARCHI_LIVE_LLM") == "1" and bool(Settings().sarvam_api_key)


pytestmark = [
    pytest.mark.live_llm,
    pytest.mark.skipif(
        not _live_enabled(),
        reason="Live Sarvam tests require PARCHI_LIVE_LLM=1 and SARVAM_API_KEY",
    ),
]


@pytest.mark.live_llm
def test_live_sarvam_llm_parse_intent_strict_schema() -> None:
    clear_settings_cache()
    settings = Settings()
    providers = build_providers(settings, mode="live")
    out = providers.llm.parse_intent(
        fixture_key="live-smoke",
        text="25 kg piyaj aur 5 kg paneer bhej do",
        language="hi_en",
    )
    assert out.items, "live LLM returned no indent items"
    quantities = {item.quantity for item in out.items}
    assert 25.0 in quantities and 5.0 in quantities
    queries = " ".join(item.query.lower() for item in out.items)
    assert any(token in queries for token in ("piyaj", "pyaz", "onion"))
    assert any(token in queries for token in ("paneer"))
    # Prompt requires quantity/unit in separate fields, not inside `query`.
    assert all(not any(ch.isdigit() for ch in item.query) for item in out.items)
    assert all((item.unit or "").lower() in {"kg", "kilogram"} for item in out.items)
    assert 0.0 <= out.confidence <= 1.0
    usage = out.usage
    assert usage is not None
    assert usage.provider == "sarvam"
    assert usage.model == settings.sarvam_llm_model
    assert usage.input_tokens > 0
    assert usage.output_tokens > 0


@pytest.mark.live_llm
@pytest.mark.integration
def test_live_sarvam_llm_telegram_indent_end_to_end(tmp_path: Path) -> None:
    clear_settings_cache()
    settings = Settings()
    prepare_test_database(settings.test_admin_database_url, settings.test_database_url)
    truncate_all_tables(settings.test_admin_database_url)
    admin_engine = create_db_engine(settings.test_admin_database_url)
    app_engine = create_db_engine(settings.test_database_url)
    try:
        with admin_session(admin_engine) as session:
            seed_from_json_file(session, SEED_PATH)
            org_id = session.execute(select(Organization)).scalar_one().id
        recorded = build_recorded_provider()
        live = build_providers(settings, mode="live")
        hybrid = ProviderBundle(
            mode="live_llm_recorded_ocr",
            llm=live.llm,
            ocr=recorded.ocr,
            stt=recorded.stt,
            live=True,
        )
        sender = RecordingMessageSender()
        storage = LocalDocumentStorage(tmp_path / "media")
        update: dict[str, Any] = {
            "update_id": 9001,
            "message": {
                "message_id": 9001,
                "from": {"id": 1002, "first_name": "Chef"},
                "chat": {"id": -1001000000001, "type": "supergroup"},
                "message_thread_id": 10,
                "text": "25 kg piyaj aur 5 kg paneer bhej do",
            },
        }
        result = process_update(
            app_engine,
            update,
            providers=hybrid,
            sender=sender,
            storage=storage,
            settings=settings,
            hints=UpdateHints(delivery_date=date(2026, 12, 27), itc_eligible=False),
            organization_id=org_id,
        )
        assert result.status == "processed", result.error
        joined = "\n".join(str(m.get("text", "")) for m in sender.messages)
        assert "OWNER APPROVAL REQUIRED" in joined
        buttons = [
            btn
            for msg in sender.messages
            for row in (msg.get("reply_markup") or {}).get("inline_keyboard", [])
            for btn in row
        ]
        assert any(btn.get("text") == "Approve" for btn in buttons)
        assert not any(
            str(btn.get("text", "")).lower().startswith("send")
            for btn in buttons
            if btn.get("callback_data")
        )
        with admin_session(admin_engine) as session:
            usage_rows = session.execute(select(LlmRequest)).scalars().all()
        assert usage_rows, "live LLM usage was not recorded"
        assert any(row.model == settings.sarvam_llm_model for row in usage_rows)
        assert sum(row.output_tokens for row in usage_rows) > 0
    finally:
        admin_engine.dispose()
        app_engine.dispose()
