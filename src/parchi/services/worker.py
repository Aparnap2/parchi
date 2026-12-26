"""Minimal PostgreSQL-backed durable worker (outbox drain + stale-PO expiry).

No Redis, Celery, or Temporal required. Runs under the least-privilege
``parchi_app`` runtime role with forced RLS per organization.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, select

from parchi.config import Settings, get_settings
from parchi.db.base import org_session
from parchi.db.models import CallbackToken, PurchaseOrder
from parchi.domain.state import validate_po_transition
from parchi.services.audit import append_audit
from parchi.services.outbox import MessageSender, deliver_pending_outbox

DEFAULT_STALE_PO_SECONDS = 24 * 3600


@dataclass(frozen=True)
class WorkerTickStats:
    outbox_sent: int
    outbox_retried: int
    outbox_dead_lettered: int
    expired_pos: int


def expire_stale_pending_pos(
    engine: Engine,
    organization_id: uuid.UUID,
    *,
    now: datetime | None = None,
    stale_after_seconds: int = DEFAULT_STALE_PO_SECONDS,
) -> int:
    """Expire ``PENDING_OWNER_APPROVAL`` POs past cutoff with no active approval token."""
    moment = now or datetime.now(UTC)
    cutoff = moment - timedelta(seconds=stale_after_seconds)
    expired = 0
    with org_session(engine, str(organization_id)) as session:
        candidates = (
            session.execute(
                select(PurchaseOrder)
                .where(
                    PurchaseOrder.organization_id == organization_id,
                    PurchaseOrder.state == "PENDING_OWNER_APPROVAL",
                    PurchaseOrder.created_at <= cutoff,
                )
                .with_for_update(skip_locked=True)
            )
            .scalars()
            .all()
        )
        for po in candidates:
            active_token = (
                session.execute(
                    select(CallbackToken.id).where(
                        CallbackToken.organization_id == organization_id,
                        CallbackToken.entity_id == po.id,
                        CallbackToken.action == "approve_order",
                        CallbackToken.consumed_at.is_(None),
                        CallbackToken.expires_at > moment,
                    )
                )
                .scalars()
                .first()
            )
            if active_token is not None:
                continue
            validate_po_transition(po.state, "EXPIRED")
            previous = po.state
            po.state = "EXPIRED"
            session.flush()
            append_audit(
                session,
                organization_id=organization_id,
                outlet_id=po.outlet_id,
                entity_type="purchase_order",
                entity_id=po.id,
                entity_version=po.version,
                action="po_expired_by_worker",
                before={"state": previous},
                after={"state": po.state},
            )
            expired += 1
    return expired


def run_worker_tick(
    app_engine: Engine,
    *,
    organization_ids: list[uuid.UUID],
    sender: MessageSender,
    settings: Settings | None = None,
    now: datetime | None = None,
    stale_after_seconds: int = DEFAULT_STALE_PO_SECONDS,
) -> WorkerTickStats:
    """Execute one durable worker pass over the given organizations."""
    cfg = settings or get_settings()
    sent = retried = dead = expired = 0
    for org_id in organization_ids:
        with org_session(app_engine, str(org_id)) as session:
            stats = deliver_pending_outbox(session, sender, settings=cfg)
            sent += stats.sent
            retried += stats.retried
            dead += stats.dead_lettered
        expired += expire_stale_pending_pos(
            app_engine,
            org_id,
            now=now,
            stale_after_seconds=stale_after_seconds,
        )
    return WorkerTickStats(
        outbox_sent=sent,
        outbox_retried=retried,
        outbox_dead_lettered=dead,
        expired_pos=expired,
    )


def run_worker_loop(
    app_engine: Engine,
    *,
    organization_ids: list[uuid.UUID],
    sender: MessageSender,
    settings: Settings | None = None,
    poll_seconds: float = 5.0,
    once: bool = False,
) -> WorkerTickStats:
    """Run continuously (or once with ``once=True``)."""
    cfg = settings or get_settings()
    while True:
        stats = run_worker_tick(
            app_engine,
            organization_ids=organization_ids,
            sender=sender,
            settings=cfg,
        )
        if once:
            return stats
        time.sleep(max(0.5, poll_seconds))
