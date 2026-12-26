"""Transactional outbox delivery worker for Telegram messages."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from parchi.config import Settings, get_settings
from parchi.db.models import OutboxMessage
from parchi.errors import ProviderUnavailableError
from parchi.services.audit import append_audit

MAX_OUTBOX_ATTEMPTS = 3


class MessageSender(Protocol):
    def send_message(
        self,
        *,
        chat_id: int,
        text: str,
        message_thread_id: int | None = None,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]: ...


class RecordingMessageSender:
    """Offline sender used by tests/replay; records messages, never sends."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    def send_message(
        self,
        *,
        chat_id: int,
        text: str,
        message_thread_id: int | None = None,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        record = {
            "chat_id": chat_id,
            "text": text,
            "message_thread_id": message_thread_id,
            "reply_markup": reply_markup,
        }
        self.messages.append(record)
        return {"ok": True, "result": {"message_id": len(self.messages)}}


class TelegramHttpSender:
    """Minimal Telegram Bot API sender (live mode only)."""

    def __init__(
        self,
        *,
        bot_token: str,
        base_url: str = "https://api.telegram.org",
        timeout_seconds: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not bot_token:
            raise ProviderUnavailableError("TELEGRAM_BOT_TOKEN is not configured")
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=f"{self.base_url}/bot{bot_token}",
            timeout=timeout_seconds,
            transport=transport,
        )

    def send_message(
        self,
        *,
        chat_id: int,
        text: str,
        message_thread_id: int | None = None,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if message_thread_id is not None:
            payload["message_thread_id"] = message_thread_id
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        try:
            response = self._client.post("/sendMessage", json=payload)
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError(f"Telegram sendMessage failed: {exc}") from exc
        if response.status_code != 200:
            raise ProviderUnavailableError(f"Telegram sendMessage returned {response.status_code}")
        return dict(response.json())


@dataclass(frozen=True)
class OutboxDeliveryStats:
    sent: int
    retried: int
    dead_lettered: int


def deliver_pending_outbox(
    session: Session,
    sender: MessageSender,
    *,
    limit: int = 50,
    settings: Settings | None = None,
) -> OutboxDeliveryStats:
    """Deliver pending rows at most once per idempotency key."""
    _ = settings or get_settings()
    rows = (
        session.execute(
            select(OutboxMessage)
            .where(OutboxMessage.delivery_status.in_(["PENDING", "FAILED"]))
            .where(OutboxMessage.retry_count < MAX_OUTBOX_ATTEMPTS)
            .order_by(OutboxMessage.created_at, OutboxMessage.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        .scalars()
        .all()
    )
    sent = retried = dead = 0
    for row in rows:
        payload = row.payload_json
        try:
            sender.send_message(
                chat_id=int(row.telegram_chat_id),
                text=str(payload.get("text", "")),
                message_thread_id=row.message_thread_id,
                reply_markup=payload.get("reply_markup"),
            )
        except Exception as exc:
            row.retry_count += 1
            if row.retry_count >= MAX_OUTBOX_ATTEMPTS:
                row.delivery_status = "DEAD_LETTER"
                dead += 1
            else:
                row.delivery_status = "FAILED"
                retried += 1
            append_audit(
                session,
                organization_id=row.organization_id,
                entity_type="outbox_message",
                entity_id=row.id,
                entity_version=row.retry_count,
                action="outbox_delivery_failed",
                after={"error": type(exc).__name__, "retry_count": row.retry_count},
            )
        else:
            row.delivery_status = "SENT"
            sent += 1
        session.flush()
    return OutboxDeliveryStats(sent=sent, retried=retried, dead_lettered=dead)


def default_sender(settings: Settings | None = None) -> MessageSender:
    cfg = settings or get_settings()
    if cfg.telegram_bot_token:
        return TelegramHttpSender(
            bot_token=cfg.telegram_bot_token, base_url=cfg.telegram_api_base_url
        )
    return RecordingMessageSender()
