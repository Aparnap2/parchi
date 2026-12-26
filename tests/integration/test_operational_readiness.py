"""Operational-readiness tests for failure modes before a live pilot."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text

from parchi.bot.orchestrator import UpdateHints, process_update
from parchi.config import PROJECT_ROOT, Settings
from parchi.db.base import admin_session, create_db_engine, org_session
from parchi.db.bootstrap import prepare_test_database, truncate_all_tables
from parchi.db.models import Challan, Organization, OutboxMessage, PurchaseOrder
from parchi.errors import AuthorizationError, ProviderUnavailableError
from parchi.providers.base import OcrExtractionResult
from parchi.providers.factory import ProviderBundle, build_recorded_provider
from parchi.services.audit import enqueue_outbox
from parchi.services.auth import resolve_actor
from parchi.services.imports import seed_from_json_file
from parchi.services.outbox import (
    MAX_OUTBOX_ATTEMPTS,
    RecordingMessageSender,
    deliver_pending_outbox,
)
from parchi.storage.local import LocalDocumentStorage

SEED_PATH = PROJECT_ROOT / "examples" / "seed.json"
FIXTURES_PATH = PROJECT_ROOT / "mocks" / "recorded" / "fixtures.json"
PDF_BYTES = b"%PDF-1.4\n%ops test challan\n%%EOF\n"


class _FailingOcrProvider:
    name = "failing_ocr"

    def extract_challan(
        self, *, fixture_key: str, document: bytes, filename: str, content_type: str
    ) -> OcrExtractionResult:
        raise ProviderUnavailableError("Simulated OCR outage")


class _FailingSender:
    def send_message(
        self,
        *,
        chat_id: int,
        text: str,
        message_thread_id: int | None = None,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raise RuntimeError("Simulated Telegram outage")


@pytest.fixture(scope="module")
def pg_settings() -> Settings:
    settings = Settings()
    prepare_test_database(settings.test_admin_database_url, settings.test_database_url)
    return settings


@pytest.fixture()
def env(pg_settings: Settings, tmp_path: Path) -> Iterator[dict[str, Any]]:
    truncate_all_tables(pg_settings.test_admin_database_url)
    adm = create_db_engine(pg_settings.test_admin_database_url)
    app = create_db_engine(pg_settings.test_database_url)
    try:
        with admin_session(adm) as session:
            seed_from_json_file(session, SEED_PATH)
            org_id = session.execute(select(Organization)).scalar_one().id
        yield {
            "settings": pg_settings,
            "adm": adm,
            "app": app,
            "org_id": org_id,
            "providers": build_recorded_provider(FIXTURES_PATH),
            "storage": LocalDocumentStorage(tmp_path / "media"),
        }
    finally:
        adm.dispose()
        app.dispose()


def _msg(uid: int, user_id: int, body: str) -> dict[str, Any]:
    return {
        "update_id": uid,
        "message": {
            "message_id": uid,
            "from": {"id": user_id, "first_name": "Ops"},
            "chat": {"id": -1001000000001, "type": "supergroup"},
            "message_thread_id": 10,
            "text": body,
        },
    }


def _approve_btn(sender: RecordingMessageSender) -> str:
    for msg in reversed(sender.messages):
        for row in (msg.get("reply_markup") or {}).get("inline_keyboard", []):
            for btn in row:
                if btn.get("text") == "Approve" and btn.get("callback_data"):
                    return str(btn["callback_data"])
    raise AssertionError("Approve button missing")


@pytest.mark.integration
def test_ocr_outage_leaves_po_and_challan_recoverable(env: dict[str, Any]) -> None:
    app = env["app"]
    org_id = env["org_id"]
    providers: ProviderBundle = env["providers"]
    storage = env["storage"]
    cfg = env["settings"]
    sender = RecordingMessageSender()
    hints = UpdateHints(
        text_fixture_key="c01_veg_indent",
        delivery_date=date(2026, 12, 27),
        itc_eligible=False,
    )
    process_update(
        app,
        _msg(1, 1002, "25 kg piyaj, 10 kg alu, 4 bundle dhaniya"),
        providers=providers,
        sender=sender,
        storage=storage,
        settings=cfg,
        hints=hints,
        organization_id=org_id,
    )
    btn = _approve_btn(sender)
    process_update(
        app,
        {
            "update_id": 2,
            "callback_query": {
                "id": "cb2",
                "from": {"id": 1001, "first_name": "Owner"},
                "data": btn,
                "message": {
                    "message_id": 2,
                    "chat": {"id": -1001000000001, "type": "supergroup"},
                    "message_thread_id": 10,
                },
            },
        },
        providers=providers,
        sender=sender,
        storage=storage,
        settings=cfg,
        hints=hints,
        organization_id=org_id,
    )
    outage_bundle = ProviderBundle(
        mode="recorded",
        llm=providers.llm,
        ocr=_FailingOcrProvider(),  # type: ignore[arg-type]
        stt=providers.stt,
        live=False,
    )
    res = process_update(
        app,
        {
            "update_id": 3,
            "message": {
                "message_id": 3,
                "from": {"id": 1003, "first_name": "Store"},
                "chat": {"id": -1001000000001, "type": "supergroup"},
                "message_thread_id": 10,
                "document": {
                    "file_id": "doc_outage",
                    "file_name": "challan.pdf",
                    "mime_type": "application/pdf",
                },
            },
        },
        providers=outage_bundle,
        sender=sender,
        storage=storage,
        settings=cfg,
        media_loader=lambda _ev: PDF_BYTES,
        hints=UpdateHints(delivery_date=date(2026, 12, 27), is_final_delivery=True),
        organization_id=org_id,
    )
    assert res.status == "failed"
    with org_session(app, str(org_id)) as session:
        po = session.execute(select(PurchaseOrder)).scalar_one()
        assert po.state == "RENDERED_FOR_COPY"
        assert session.execute(select(Challan)).scalars().all() == []


@pytest.mark.integration
def test_revoked_user_is_rejected_immediately(env: dict[str, Any]) -> None:
    with admin_session(env["adm"]) as session:
        session.execute(
            text(
                "UPDATE organization_memberships SET is_active = false "
                "WHERE user_id = (SELECT id FROM users WHERE telegram_user_id = 1001)"
            )
        )
    with pytest.raises(AuthorizationError):
        resolve_actor(env["app"], 1001, organization_id=env["org_id"])


@pytest.mark.integration
def test_outbox_retries_and_dead_letters_after_max_attempts(env: dict[str, Any]) -> None:
    org_id = env["org_id"]
    with org_session(env["app"], str(org_id)) as session:
        enqueue_outbox(
            session,
            organization_id=org_id,
            idempotency_key="ops:outage:1",
            telegram_chat_id=-1001000000001,
            message_thread_id=10,
            payload={"text": "test outage retry"},
        )
    failing = _FailingSender()
    for _ in range(MAX_OUTBOX_ATTEMPTS):
        with org_session(env["app"], str(org_id)) as session:
            deliver_pending_outbox(session, failing, settings=env["settings"])
    with org_session(env["app"], str(org_id)) as session:
        msg = session.execute(
            select(OutboxMessage).where(OutboxMessage.idempotency_key == "ops:outage:1")
        ).scalar_one()
        assert msg.delivery_status == "DEAD_LETTER"
        assert msg.retry_count == MAX_OUTBOX_ATTEMPTS
