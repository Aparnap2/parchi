"""Hashed, single-use, expiring callback tokens (PRD §4.5, FR-31..32)."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from parchi.config import get_settings
from parchi.db.models import CallbackToken
from parchi.errors import AuthorizationError, ConflictError, StaleApprovalError
from parchi.services.auth import Actor

CALLBACK_VERSION = "v1"
TOKEN_BYTES = 16  # 22 url-safe chars -> callback payload well under 64 bytes


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def encode_callback_data(action: str, raw_token: str) -> str:
    """Build Telegram callback_data and enforce the 64-byte limit."""
    data = f"{CALLBACK_VERSION}|{action}|{raw_token}"
    encoded = data.encode("utf-8")
    limit = get_settings().telegram_callback_max_bytes
    if len(encoded) > limit or limit > 64:
        raise ConflictError(f"callback_data exceeds {min(limit, 64)} bytes")
    return data


def decode_callback_data(data: str) -> tuple[str, str]:
    parts = data.split("|")
    if len(parts) != 3 or parts[0] != CALLBACK_VERSION:
        raise ConflictError("Invalid callback data")
    return parts[1], parts[2]


@dataclass(frozen=True)
class IssuedToken:
    raw_token: str
    token_id: uuid.UUID
    callback_data: str


def issue_callback_token(
    session: Session,
    *,
    organization_id: uuid.UUID,
    entity_id: uuid.UUID,
    entity_version: int | None,
    action: str,
    allowed_role: str,
    allowed_user_ids: list[int] | None = None,
    expires_in_seconds: int = 3600,
    now: datetime | None = None,
) -> IssuedToken:
    raw = secrets.token_urlsafe(TOKEN_BYTES)
    issued_at = now or datetime.now(UTC)
    token = CallbackToken(
        organization_id=organization_id,
        token_hash=hash_token(raw),
        entity_id=entity_id,
        entity_version=entity_version,
        action=action,
        allowed_role=allowed_role,
        allowed_user_ids=allowed_user_ids or [],
        expires_at=issued_at + timedelta(seconds=expires_in_seconds),
    )
    session.add(token)
    session.flush()
    return IssuedToken(
        raw_token=raw,
        token_id=token.id,
        callback_data=encode_callback_data(action, raw),
    )


def lock_callback_token(session: Session, raw_token: str) -> CallbackToken | None:
    return session.execute(
        select(CallbackToken)
        .where(CallbackToken.token_hash == hash_token(raw_token))
        .with_for_update()
    ).scalar_one_or_none()


def validate_callback_token(
    token: CallbackToken,
    *,
    actor: Actor,
    action: str,
    now: datetime | None = None,
) -> None:
    moment = now or datetime.now(UTC)
    if token.action != action:
        raise AuthorizationError("Callback action mismatch")
    if token.organization_id != actor.organization_id:
        raise AuthorizationError("Callback organization mismatch")
    if token.consumed_at is not None:
        raise ConflictError("Callback token already consumed")
    if token.expires_at <= moment:
        raise StaleApprovalError("Callback token expired")
    if actor.role != token.allowed_role and actor.role != "owner":
        raise AuthorizationError("Actor role is not allowed for this callback")
    # When explicit user IDs are recorded, only those users (or an owner, if
    # one of the explicitly allowed IDs) may consume the token.
    if token.allowed_user_ids and actor.telegram_user_id not in token.allowed_user_ids:
        raise AuthorizationError("Actor is not an explicitly allowed approver")


def consume_callback_token(
    session: Session,
    *,
    raw_token: str,
    actor: Actor,
    action: str,
    entity_version: int | None = None,
    now: datetime | None = None,
) -> CallbackToken:
    """Atomically validate and consume a token inside the business transaction.

    Callers must run the state transition in the same transaction: if the
    transition fails the consumption rolls back too (EC-8).
    """
    token = lock_callback_token(session, raw_token)
    if token is None:
        raise AuthorizationError("Unknown callback token")
    validate_callback_token(token, actor=actor, action=action, now=now)
    if entity_version is not None and token.entity_version != entity_version:
        raise StaleApprovalError("Callback token is bound to a different entity version")
    token.consumed_at = now or datetime.now(UTC)
    token.consumed_by_user_id = actor.user_id
    session.flush()
    return token
