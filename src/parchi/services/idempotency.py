"""Telegram webhook idempotency ledger (PRD §6.2, UNIQUE(bot_id, update_id))."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Engine, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from parchi.db.models import TelegramUpdate


def payload_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class UpdateClaim:
    accepted: bool
    update_id: uuid.UUID | None
    duplicate: bool


def claim_telegram_update(
    engine: Engine, *, bot_id: int, update_id: int, payload: dict[str, Any]
) -> UpdateClaim:
    """Insert the update id once; duplicates return without side effects."""
    digest = payload_hash(payload)
    stmt = (
        pg_insert(TelegramUpdate)
        .values(
            id=uuid.uuid4(),
            bot_id=bot_id,
            update_id=update_id,
            payload_hash=digest,
            processing_status="received",
        )
        .on_conflict_do_nothing(index_elements=["bot_id", "update_id"])
        .returning(TelegramUpdate.id)
    )
    with engine.begin() as connection:
        row = connection.execute(stmt).scalar_one_or_none()
    if row is None:
        return UpdateClaim(accepted=False, update_id=None, duplicate=True)
    return UpdateClaim(accepted=True, update_id=row, duplicate=False)


def finish_telegram_update(
    session: Session, *, update_row_id: uuid.UUID, status: str = "processed"
) -> None:
    row = session.get(TelegramUpdate, update_row_id)
    if row is not None:
        row.processing_status = status
        session.flush()


def mark_update_status(engine: Engine, *, update_row_id: uuid.UUID, status: str) -> None:
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE telegram_updates SET processing_status = :status WHERE id = :id"),
            {"status": status, "id": update_row_id},
        )
        if status == "processed":
            connection.execute(
                text("UPDATE telegram_updates SET processed_at = now() WHERE id = :id"),
                {"id": update_row_id},
            )
