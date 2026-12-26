"""Audit events and transactional outbox writes (PRD §6, §7)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from parchi.db.models import AuditEvent, OutboxMessage


def append_audit(
    session: Session,
    *,
    organization_id: uuid.UUID,
    entity_type: str,
    entity_id: uuid.UUID,
    action: str,
    actor_user_id: uuid.UUID | None = None,
    actor_type: str = "user",
    outlet_id: uuid.UUID | None = None,
    entity_version: int | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    reason: str | None = None,
    telegram_update_id: int | None = None,
) -> AuditEvent:
    """Append an immutable audit event inside the caller's transaction."""
    event = AuditEvent(
        organization_id=organization_id,
        outlet_id=outlet_id,
        actor_user_id=actor_user_id,
        actor_type=actor_type,
        entity_type=entity_type,
        entity_id=entity_id,
        entity_version=entity_version,
        action=action,
        before_json=before,
        after_json=after,
        reason=reason,
        telegram_update_id=telegram_update_id,
    )
    session.add(event)
    session.flush()
    return event


def enqueue_outbox(
    session: Session,
    *,
    organization_id: uuid.UUID,
    idempotency_key: str,
    telegram_chat_id: int,
    payload: dict[str, Any],
    message_thread_id: int | None = None,
) -> OutboxMessage:
    """Insert an outbox row once per idempotency key (EC-7)."""
    stmt = (
        pg_insert(OutboxMessage)
        .values(
            id=uuid.uuid4(),
            organization_id=organization_id,
            idempotency_key=idempotency_key,
            telegram_chat_id=telegram_chat_id,
            message_thread_id=message_thread_id,
            payload_json=payload,
            delivery_status="PENDING",
            retry_count=0,
        )
        .on_conflict_do_nothing(index_elements=["idempotency_key"])
        .returning(OutboxMessage.id)
    )
    inserted = session.execute(stmt).scalar_one_or_none()
    if inserted is not None:
        return session.get(OutboxMessage, inserted)  # type: ignore[return-value]
    existing = session.execute(
        select(OutboxMessage).where(OutboxMessage.idempotency_key == idempotency_key)
    ).scalar_one()
    return existing
