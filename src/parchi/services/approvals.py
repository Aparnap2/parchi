"""Version-bound owner approvals, vendor drafts and manual communication flags."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from parchi.db.models import (
    OrderApproval,
    OrganizationMembership,
    Outlet,
    PurchaseOrder,
    User,
    Vendor,
    VendorMessageDraft,
)
from parchi.domain.money import format_inr
from parchi.domain.state import validate_po_transition
from parchi.errors import (
    ApprovalRequiredError,
    AuthorizationError,
    ConflictError,
    NotFoundError,
    StaleApprovalError,
)
from parchi.services.audit import append_audit, enqueue_outbox
from parchi.services.auth import Actor, require_permission
from parchi.services.callbacks import (
    IssuedToken,
    consume_callback_token,
    issue_callback_token,
    lock_callback_token,
)
from parchi.services.pricing import (
    PricingResult,
    approved_snapshot,
    get_latest_offer,
    revise_po_from_offer,
    save_po_snapshot,
)
from parchi.tools.draft_vendor_message import (
    VendorMessageEntity,
    VendorMessageLine,
    draft_vendor_message,
)
from parchi.tools.schemas import DraftVendorMessageInput, DraftVendorMessageOutput, VendorOffer

DRAFT_PURPOSE: Literal["purchase_order"] = "purchase_order"


@dataclass
class ApprovalTokenSet:
    tokens: dict[str, IssuedToken] = field(default_factory=dict)
    outbox_key: str | None = None


@dataclass
class ApprovalOutcome:
    po: PurchaseOrder
    approval_action: str
    already_processed: bool
    state: str
    approved_version: int | None


def _owner_telegram_ids(session: Session, organization_id: uuid.UUID) -> list[int]:
    rows = (
        session.execute(
            select(User.telegram_user_id)
            .join(OrganizationMembership, OrganizationMembership.user_id == User.id)
            .where(
                OrganizationMembership.organization_id == organization_id,
                OrganizationMembership.role == "owner",
                OrganizationMembership.is_active.is_(True),
            )
            .order_by(User.telegram_user_id)
        )
        .scalars()
        .all()
    )
    return [int(value) for value in rows]


def approval_message_text(session: Session, po: PurchaseOrder) -> str:
    outlet = session.get(Outlet, po.outlet_id)
    line_count = len(po_snapshot_lines(session, po))
    return "\n".join(
        [
            "PURCHASE APPROVAL",
            "",
            f"Outlet: {outlet.name if outlet else ''}",
            f"Delivery date: {po.delivery_date.strftime('%d-%b-%Y')}",
            f"PO: {po.po_number}",
            f"Version: {po.version}",
            "",
            f"Total cash payable: {format_inr(po.gross_cash_paise)}",
            f"Economic landed cost: {format_inr(po.economic_cost_paise)}",
            "",
            f"Lines: {line_count}",
            "",
            "No vendor communication has occurred.",
            "Choose an action.",
        ]
    )


def po_snapshot_lines(session: Session, po: PurchaseOrder) -> list[Any]:
    snapshot = approved_snapshot(session, po, po.version)
    if snapshot is None:
        return []
    return list(snapshot.get("lines", []))


def issue_approval_tokens(
    session: Session,
    *,
    po: PurchaseOrder,
    now: datetime | None = None,
    chat_id: int | None = None,
    thread_id: int | None = None,
    expires_in_seconds: int = 3600,
) -> ApprovalTokenSet:
    """Create version-bound single-use tokens for an owner approval message."""
    owner_ids = _owner_telegram_ids(session, po.organization_id)
    moment = now or datetime.now(UTC)
    result = ApprovalTokenSet()
    for action in ("approve_order", "reject_order", "swap_vendor"):
        result.tokens[action] = issue_callback_token(
            session,
            organization_id=po.organization_id,
            entity_id=po.id,
            entity_version=po.version,
            action=action,
            allowed_role="owner",
            allowed_user_ids=owner_ids,
            expires_in_seconds=expires_in_seconds,
            now=moment,
        )
    result.outbox_key = f"po:{po.id}:approval:v{po.version}"
    if chat_id is not None:
        keyboard = [
            [
                {
                    "text": "Approve",
                    "callback_data": result.tokens["approve_order"].callback_data,
                },
                {
                    "text": "Reject",
                    "callback_data": result.tokens["reject_order"].callback_data,
                },
            ],
            [
                {
                    "text": "Swap Vendor (owner)",
                    "callback_data": result.tokens["swap_vendor"].callback_data,
                }
            ],
        ]
        enqueue_outbox(
            session,
            organization_id=po.organization_id,
            idempotency_key=result.outbox_key,
            telegram_chat_id=chat_id,
            message_thread_id=thread_id,
            payload={
                "text": approval_message_text(session, po),
                "reply_markup": {"inline_keyboard": keyboard},
            },
        )
    return result


def _idempotent_consumed_result(
    session: Session, token: Any, actor: Actor, expected_action: str
) -> ApprovalOutcome | None:
    """A repeated callback returns the prior result instead of repeating it."""
    if token is None or token.consumed_at is None:
        return None
    approval = session.execute(
        select(OrderApproval).where(
            OrderApproval.purchase_order_id == token.entity_id,
            OrderApproval.entity_version == token.entity_version,
            OrderApproval.approval_action == expected_action,
        )
    ).scalar_one_or_none()
    po = session.get(PurchaseOrder, token.entity_id)
    if approval is None or po is None:
        raise ConflictError("Callback token already consumed")
    if token.organization_id != actor.organization_id:
        raise AuthorizationError("Callback organization mismatch")
    return ApprovalOutcome(
        po=po,
        approval_action=approval.approval_action,
        already_processed=True,
        state=po.state,
        approved_version=po.approved_version,
    )


def _lock_po(session: Session, po_id: uuid.UUID) -> PurchaseOrder:
    po = session.execute(
        select(PurchaseOrder).where(PurchaseOrder.id == po_id).with_for_update()
    ).scalar_one_or_none()
    if po is None:
        raise NotFoundError("Purchase order not found")
    return po


def approve_purchase_order(
    session: Session,
    *,
    raw_token: str,
    actor: Actor,
    now: datetime | None = None,
    chat_id: int | None = None,
    thread_id: int | None = None,
) -> tuple[ApprovalOutcome, ApprovalTokenSet | None]:
    """Owner approves the exact current PO version atomically and idempotently."""
    token = lock_callback_token(session, raw_token)
    if token is None:
        raise AuthorizationError("Unknown callback token")
    previous = _idempotent_consumed_result(session, token, actor, "APPROVED")
    if previous is not None:
        return previous, None
    require_permission(actor, "approve_po")
    moment = now or datetime.now(UTC)
    consume_callback_token(
        session, raw_token=raw_token, actor=actor, action="approve_order", now=moment
    )
    po = _lock_po(session, token.entity_id)
    if po.organization_id != actor.organization_id:
        raise AuthorizationError("Purchase order belongs to another organization")
    if token.entity_version != po.version:
        raise StaleApprovalError(
            f"Approval was bound to version {token.entity_version}, current version is {po.version}"
        )
    if po.state != "PENDING_OWNER_APPROVAL":
        raise StaleApprovalError(f"PO is not pending approval (state {po.state})")
    validate_po_transition(po.state, "APPROVED")
    before = {"state": po.state, "approved_version": po.approved_version}
    po.state = "APPROVED"
    po.approved_version = po.version
    po.approved_by = actor.user_id
    po.approved_at = moment
    session.add(
        OrderApproval(
            organization_id=po.organization_id,
            purchase_order_id=po.id,
            entity_version=po.version,
            approved_by=actor.user_id,
            telegram_user_id=actor.telegram_user_id,
            approval_action="APPROVED",
            approved_at=moment,
            callback_token_hash=token.token_hash,
        )
    )
    session.flush()
    append_audit(
        session,
        organization_id=po.organization_id,
        outlet_id=po.outlet_id,
        actor_user_id=actor.user_id,
        entity_type="purchase_order",
        entity_id=po.id,
        entity_version=po.version,
        action="po_approved",
        before=before,
        after={"state": po.state, "approved_version": po.approved_version},
    )
    if chat_id is not None:
        enqueue_outbox(
            session,
            organization_id=po.organization_id,
            idempotency_key=f"po:{po.id}:approved:v{po.version}",
            telegram_chat_id=chat_id,
            message_thread_id=thread_id,
            payload={
                "text": (
                    f"PURCHASE ORDER APPROVED\n\nPO: {po.po_number}\nVersion: {po.version}\n"
                    f"Total cash payable: {format_inr(po.gross_cash_paise)}\n\n"
                    "No vendor communication has occurred. Render the vendor draft to copy it."
                )
            },
        )
    return (
        ApprovalOutcome(
            po=po,
            approval_action="APPROVED",
            already_processed=False,
            state=po.state,
            approved_version=po.approved_version,
        ),
        None,
    )


def reject_purchase_order(
    session: Session, *, raw_token: str, actor: Actor, now: datetime | None = None
) -> ApprovalOutcome:
    token = lock_callback_token(session, raw_token)
    if token is None:
        raise AuthorizationError("Unknown callback token")
    previous = _idempotent_consumed_result(session, token, actor, "REJECTED")
    if previous is not None:
        return previous
    require_permission(actor, "approve_po")
    moment = now or datetime.now(UTC)
    consume_callback_token(
        session, raw_token=raw_token, actor=actor, action="reject_order", now=moment
    )
    po = _lock_po(session, token.entity_id)
    if token.entity_version != po.version:
        raise StaleApprovalError("Rejection token is bound to an outdated PO version")
    validate_po_transition(po.state, "REJECTED")
    po.state = "REJECTED"
    session.add(
        OrderApproval(
            organization_id=po.organization_id,
            purchase_order_id=po.id,
            entity_version=po.version,
            approved_by=actor.user_id,
            telegram_user_id=actor.telegram_user_id,
            approval_action="REJECTED",
            approved_at=moment,
            callback_token_hash=token.token_hash,
        )
    )
    session.flush()
    append_audit(
        session,
        organization_id=po.organization_id,
        outlet_id=po.outlet_id,
        actor_user_id=actor.user_id,
        entity_type="purchase_order",
        entity_id=po.id,
        entity_version=po.version,
        action="po_rejected",
        after={"state": po.state},
    )
    return ApprovalOutcome(
        po=po,
        approval_action="REJECTED",
        already_processed=False,
        state=po.state,
        approved_version=po.approved_version,
    )


def select_swap_vendor(
    session: Session,
    *,
    po: PurchaseOrder,
    actor: Actor,
    offers: PricingResult,
    vendor_id: str,
    now: datetime | None = None,
) -> tuple[PurchaseOrder, ApprovalTokenSet]:
    """Owner-initiated vendor substitution creates a new pending version."""
    require_permission(actor, "approve_po")
    offer: VendorOffer | None = get_latest_offer(offers, vendor_id)
    if offer is None:
        raise ConflictError("Substitute vendor does not cover the basket")
    revise_po_from_offer(session, actor=actor, po=po, offer=offer, reason="vendor_substitution")
    append_audit(
        session,
        organization_id=po.organization_id,
        outlet_id=po.outlet_id,
        actor_user_id=actor.user_id,
        entity_type="purchase_order",
        entity_id=po.id,
        entity_version=po.version,
        action="vendor_substitution_selected",
        after={"vendor_id": vendor_id},
    )
    tokens = issue_approval_tokens(session, po=po, now=now)
    return po, tokens


def _format_qty(base_qty: Decimal, unit: str) -> str:
    value = Decimal(base_qty)
    if unit == "g" and value >= 1000:
        return f"{(value / Decimal(1000)).normalize()} kg"
    if unit == "g":
        return f"{value.normalize()} g"
    if unit == "ml" and value >= 1000:
        return f"{(value / Decimal(1000)).normalize()} L"
    if unit == "ml":
        return f"{value.normalize()} ml"
    return f"{value.normalize()} {unit}"


def _draft_entity(
    session: Session, po: PurchaseOrder, snapshot: dict[str, Any]
) -> VendorMessageEntity:
    vendor = snapshot.get("vendor", {})
    outlet = snapshot.get("outlet", {})
    lines: list[VendorMessageLine] = []
    for line in snapshot.get("lines", []):
        unit = (
            "g"
            if str(line["pack_label"]).lower().endswith("g")
            or "kg" in str(line["pack_label"]).lower()
            else ("ml" if "l" in str(line["pack_label"]).lower() else "each")
        )
        # Quantity text keeps the purchasing pack explicit for the vendor.
        qty_text = f"{line['ordered_pack_count']} x {line['pack_label']}"
        lines.append(
            VendorMessageLine(
                item_name=str(line["sku_name"]),
                quantity_text=qty_text,
                rate_text=f"{format_inr(int(line['unit_rate_paise']))}/{line['pack_label']}",
                amount_text=format_inr(int(line["line_total_paise"])),
            )
        )
        _ = unit
    return VendorMessageEntity(
        entity_id=str(po.id),
        purpose=DRAFT_PURPOSE,
        state="APPROVED",
        version=po.version,
        approved_version=po.approved_version,
        approval_actor_role="owner" if po.approved_by is not None else None,
        vendor_name=str(vendor.get("name", "")),
        outlet_name=str(outlet.get("name", "")),
        reference=po.po_number,
        delivery_date=po.delivery_date.strftime("%d-%b-%Y"),
        delivery_slot=po.delivery_slot,
        lines=tuple(lines),
        total_paise=po.gross_cash_paise,
    )


def render_po_draft(
    session: Session,
    *,
    po: PurchaseOrder,
    actor: Actor,
    locale: str = "en",
    style: str = "concise",
    chat_id: int | None = None,
    thread_id: int | None = None,
) -> tuple[VendorMessageDraft, DraftVendorMessageOutput]:
    """Render copy-ready vendor draft from the exact owner-approved snapshot."""
    require_permission(actor, "view_offers")
    if po.approved_version is None:
        raise ApprovalRequiredError("Purchase order has no owner approval")
    if po.approved_version != po.version or po.state not in {"APPROVED", "RENDERED_FOR_COPY"}:
        raise StaleApprovalError(
            "Only the current owner-approved PO version can produce a vendor draft"
        )
    snapshot = approved_snapshot(session, po, po.approved_version)
    if snapshot is None:
        raise NotFoundError("Approved PO snapshot is missing")
    request = DraftVendorMessageInput(
        purpose=DRAFT_PURPOSE,
        entity_id=str(po.id),
        locale=locale,  # type: ignore[arg-type]
        style=style,  # type: ignore[arg-type]
    )
    entity = _draft_entity(session, po, snapshot)
    draft_id = str(uuid.uuid4())
    output = draft_vendor_message(request, entity, draft_id=draft_id)
    if output.status != "drafted" or output.telegram_text is None or output.copy_text_value is None:
        raise ConflictError(f"Vendor draft blocked: {output.status}")
    existing = session.execute(
        select(VendorMessageDraft).where(
            VendorMessageDraft.organization_id == po.organization_id,
            VendorMessageDraft.entity_id == po.id,
            VendorMessageDraft.purpose == DRAFT_PURPOSE,
            VendorMessageDraft.entity_version == po.version,
        )
    ).scalar_one_or_none()
    if existing is None:
        existing = VendorMessageDraft(
            organization_id=po.organization_id,
            entity_id=po.id,
            purpose=DRAFT_PURPOSE,
            entity_version=po.version,
            locale=locale,
            style=style,
            telegram_text=output.telegram_text,
            copy_text_value=output.copy_text_value,
            approved_version=po.approved_version,
            approved_actor_role="owner",
            entity_state="APPROVED",
            rendered_by=actor.user_id,
        )
        session.add(existing)
    else:
        existing.locale = locale
        existing.style = style
        existing.telegram_text = output.telegram_text
        existing.copy_text_value = output.copy_text_value
        existing.rendered_by = actor.user_id
    session.flush()
    if po.state == "APPROVED":
        validate_po_transition(po.state, "RENDERED_FOR_COPY")
        po.state = "RENDERED_FOR_COPY"
        append_audit(
            session,
            organization_id=po.organization_id,
            outlet_id=po.outlet_id,
            actor_user_id=actor.user_id,
            entity_type="purchase_order",
            entity_id=po.id,
            entity_version=po.version,
            action="po_draft_rendered",
            after={"draft_id": draft_id, "state": po.state, "locale": locale},
        )
    if chat_id is not None:
        enqueue_outbox(
            session,
            organization_id=po.organization_id,
            idempotency_key=f"po:{po.id}:draft:v{po.version}:{locale}:{style}",
            telegram_chat_id=chat_id,
            message_thread_id=thread_id,
            payload={
                "text": output.telegram_text,
                "reply_markup": {
                    "inline_keyboard": [
                        [
                            {
                                "text": "Copy PO Number",
                                "copy_text": {"text": output.copy_text_value},
                            }
                        ],
                        [
                            {
                                "text": "Mark Shared Externally",
                                "callback_data": "manual:mark_shared_externally",
                            }
                        ],
                    ]
                },
            },
        )
    return existing, output


def mark_shared_externally(
    session: Session, *, po: PurchaseOrder, actor: Actor, reason: str | None = None
) -> PurchaseOrder:
    require_permission(actor, "mark_shared_externally")
    validate_po_transition(po.state, "MARKED_SHARED_EXTERNALLY")
    po.state = "MARKED_SHARED_EXTERNALLY"
    session.flush()
    append_audit(
        session,
        organization_id=po.organization_id,
        outlet_id=po.outlet_id,
        actor_user_id=actor.user_id,
        entity_type="purchase_order",
        entity_id=po.id,
        entity_version=po.version,
        action="po_marked_shared_externally",
        after={
            "state": po.state,
            "communication_status": "manual_declaration_not_verified_delivery",
        },
        reason=reason,
    )
    return po


def mark_vendor_acknowledged(
    session: Session, *, po: PurchaseOrder, actor: Actor, reason: str | None = None
) -> PurchaseOrder:
    require_permission(actor, "vendor_acknowledged")
    validate_po_transition(po.state, "VENDOR_ACKNOWLEDGED")
    po.state = "VENDOR_ACKNOWLEDGED"
    session.flush()
    append_audit(
        session,
        organization_id=po.organization_id,
        outlet_id=po.outlet_id,
        actor_user_id=actor.user_id,
        entity_type="purchase_order",
        entity_id=po.id,
        entity_version=po.version,
        action="vendor_acknowledged_manual",
        after={"state": po.state},
        reason=reason,
    )
    return po


def expire_approval_messages(
    session: Session, *, po: PurchaseOrder, actor: Actor | None = None
) -> None:
    """Record expiry (tokens expire naturally; this audits the state)."""
    if po.state != "PENDING_OWNER_APPROVAL":
        raise ConflictError("Only pending approvals can expire")
    validate_po_transition(po.state, "EXPIRED")
    po.state = "EXPIRED"
    session.flush()
    append_audit(
        session,
        organization_id=po.organization_id,
        outlet_id=po.outlet_id,
        actor_user_id=actor.user_id if actor else None,
        actor_type="system" if actor is None else "user",
        entity_type="purchase_order",
        entity_id=po.id,
        entity_version=po.version,
        action="po_approval_expired",
        after={"state": po.state},
    )


def approval_token_expiry(now: datetime | None = None, seconds: int = 3600) -> datetime:
    return (now or datetime.now(UTC)) + timedelta(seconds=seconds)


def _outlet_for_po(session: Session, po: PurchaseOrder) -> Outlet | None:
    return session.get(Outlet, po.outlet_id)


def _vendor_for_po(session: Session, po: PurchaseOrder) -> Vendor | None:
    return session.get(Vendor, po.vendor_id)


def ensure_snapshot(session: Session, po: PurchaseOrder, actor: Actor | None, reason: str) -> None:
    if approved_snapshot(session, po, po.version) is None:
        save_po_snapshot(session, po, actor=actor, reason=reason)
