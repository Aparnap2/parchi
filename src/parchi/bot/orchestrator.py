"""Telegram update orchestration: idempotency, auth, topic routing, callbacks."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from parchi.bot.events import TelegramEvent, parse_telegram_update
from parchi.config import Settings, get_settings
from parchi.db.base import create_db_engine, org_session
from parchi.db.models import (
    Challan,
    ChallanReconciliation,
    Indent,
    Outlet,
    PurchaseOrder,
    TelegramTopic,
)
from parchi.domain.business_day import business_date_for
from parchi.domain.money import format_inr
from parchi.errors import ParchiError
from parchi.providers.factory import ProviderBundle, build_providers
from parchi.services import (
    approvals,
    challans,
    indents,
    intake,
    landed_cost,
    outbox,
    procurement,
    settlements,
)
from parchi.services.audit import enqueue_outbox
from parchi.services.auth import Actor, resolve_actor
from parchi.services.callbacks import (
    consume_callback_token,
    decode_callback_data,
    issue_callback_token,
)
from parchi.services.idempotency import (
    claim_telegram_update,
    mark_update_status,
)
from parchi.services.pricing import price_indent
from parchi.storage.local import DocumentStorage, default_storage

HELP_TEXT = (
    "parchi — Telegram procurement & delivery-challan desk\n\n"
    "/indent — start a closing indent for this outlet topic\n"
    "/revise <change> — revise the open indent or approved order\n"
    "/correct <item> <qty> <unit> — manually confirm/correct a challan line\n"
    "/settlement <channel> [payment_status] [note] — classify latest purchase settlement\n"
    "/anomalies — list unreviewed landed-cost anomalies for this outlet\n"
    "/review_anomaly [id_prefix] <note> — acknowledge a landed-cost anomaly\n"
    "/status — show the current indent, PO or reconciliation status\n"
    "/morning_challan — upload a challan photo or PDF\n"
    "/help — show this message\n\n"
    "Deterministic prices, GST, approvals and reconciliation. "
    "No automatic ordering, sending or disputes."
)

_CORRECT_RE = re.compile(r"(.+?)\s+(\d+(?:\.\d+)?)\s+([a-zA-Z0-9]+)")


@dataclass(frozen=True)
class UpdateHints:
    """Optional replay/test hints; never derived from untrusted model args."""

    text_fixture_key: str | None = None
    voice_fixture_key: str | None = None
    stt_text_fixture_key: str | None = None
    ocr_fixture_key: str | None = None
    delivery_date: date | None = None
    is_final_delivery: bool | None = None
    challan_reference: str | None = None
    invoice_reference: str | None = None
    filename: str = "challan.jpg"
    content_type: str = "image/jpeg"
    now: datetime | None = None
    itc_eligible: bool | None = None


@dataclass
class ProcessResult:
    accepted: bool
    status: str
    duplicate: bool = False
    error: str | None = None
    messages: list[dict[str, Any]] = field(default_factory=list)


MediaLoader = Callable[[TelegramEvent], bytes]


@dataclass
class _Context:
    session: Session
    actor: Actor
    event: TelegramEvent
    outlet: Outlet
    providers: ProviderBundle
    sender: outbox.MessageSender
    storage: DocumentStorage
    settings: Settings
    hints: UpdateHints
    media_loader: MediaLoader | None
    seq: int = 0

    def topic_thread(self) -> int | None:
        if self.event.message_thread_id is not None:
            return int(self.event.message_thread_id)
        return None

    def reply(
        self,
        text: str,
        *,
        keyboard: list[list[dict[str, Any]]] | None = None,
        key_suffix: str | None = None,
    ) -> None:
        self.seq += 1
        suffix = key_suffix or f"{self.event.update_id}:{self.seq}"
        enqueue_outbox(
            self.session,
            organization_id=self.actor.organization_id,
            idempotency_key=f"tg:{suffix}",
            telegram_chat_id=self.event.chat_id,
            message_thread_id=self.topic_thread(),
            payload={
                "text": text,
                "reply_markup": {"inline_keyboard": keyboard} if keyboard else None,
            },
        )


def _resolve_topic(session: Session, organization_id: uuid.UUID, event: TelegramEvent) -> Outlet:
    theme = event.message_thread_id
    if theme is not None:
        topic = session.execute(
            select(TelegramTopic).where(
                TelegramTopic.organization_id == organization_id,
                TelegramTopic.telegram_chat_id == event.chat_id,
                TelegramTopic.message_thread_id == int(theme),
            )
        ).scalar_one_or_none()
        if topic is not None:
            outlet = session.get(Outlet, topic.outlet_id)
            if outlet is not None:
                return outlet
    outlet = (
        session.execute(
            select(Outlet)
            .where(Outlet.organization_id == organization_id, Outlet.is_active.is_(True))
            .order_by(Outlet.name)
        )
        .scalars()
        .first()
    )
    if outlet is None:
        raise ParchiError("No active outlet configured for this organization")
    return outlet


def _business_date(ctx: _Context) -> date:
    if ctx.hints.delivery_date is not None:
        return ctx.hints.delivery_date
    now = ctx.hints.now or datetime.now(UTC)
    return business_date_for(
        now,
        timezone=ctx.outlet.timezone,
        cutoff=ctx.outlet.business_day_cutoff,
    )


def _open_indent(ctx: _Context) -> Indent | None:
    indent = indents.active_indent(
        ctx.session,
        organization_id=ctx.actor.organization_id,
        outlet_id=ctx.outlet.id,
        business_date=_business_date(ctx),
    )
    if indent is not None and indent.state not in {"PRICED", "CONVERTED"}:
        return indent
    return None


def _latest_deliverable_po(ctx: _Context) -> PurchaseOrder | None:
    return (
        ctx.session.execute(
            select(PurchaseOrder)
            .where(
                PurchaseOrder.organization_id == ctx.actor.organization_id,
                PurchaseOrder.outlet_id == ctx.outlet.id,
                PurchaseOrder.state.in_(
                    [
                        "APPROVED",
                        "RENDERED_FOR_COPY",
                        "MARKED_SHARED_EXTERNALLY",
                        "VENDOR_ACKNOWLEDGED",
                        "PARTIALLY_RECEIVED",
                    ]
                ),
            )
            .order_by(PurchaseOrder.created_at.desc())
        )
        .scalars()
        .first()
    )


def _pending_indent_lines(ctx: _Context, indent: Indent) -> list[Any]:
    return indents.list_indent_lines(ctx.session, indent.id)


def _text_fixture_key(ctx: _Context, text: str) -> str:
    if ctx.hints.text_fixture_key:
        return ctx.hints.text_fixture_key
    from parchi.tools.resolve_sku_alias import normalize_text

    return f"message:{normalize_text(text)}"


def _latest_challan_for_correction(ctx: _Context) -> Challan | None:
    """Return the latest challan eligible for manual correction in this outlet."""
    from parchi.db.models import Delivery

    return (
        ctx.session.execute(
            select(Challan)
            .join(Delivery, Delivery.id == Challan.delivery_id)
            .join(PurchaseOrder, PurchaseOrder.id == Delivery.purchase_order_id)
            .where(
                Challan.organization_id == ctx.actor.organization_id,
                PurchaseOrder.outlet_id == ctx.outlet.id,
                Challan.extraction_status.in_(["EXTRACTED", "NEEDS_CONFIRMATION", "CONFIRMED"]),
            )
            .order_by(Challan.created_at.desc())
        )
        .scalars()
        .first()
    )


def _post_reconciliation_follow_up(ctx: _Context, reconciliation: ChallanReconciliation) -> None:
    """Post summary plus only the action appropriate for the confirmed state."""
    ctx.reply(challans.format_reconciliation_summary(ctx.session, reconciliation))
    warnings = landed_cost.format_anomaly_warnings(ctx.session, reconciliation)
    if warnings:
        ctx.reply(warnings)
    if reconciliation.state == "DISCREPANCY" and reconciliation.owner_review_status == "PENDING":
        credit_token = challans.issue_credit_note_token(
            ctx.session,
            actor=ctx.actor,
            reconciliation_id=reconciliation.id,
        )
        ctx.reply(
            "OWNER REVIEW REQUIRED\n\n"
            "A discrepancy was confirmed. The owner must explicitly approve any "
            "short-supply credit-note DRAFT. No claim or credit note is issued or sent "
            "automatically.",
            keyboard=[
                [
                    {
                        "text": "Approve Credit-Note Draft",
                        "callback_data": credit_token.callback_data,
                    }
                ]
            ],
        )
    elif reconciliation.state == "NEEDS_CONFIRMATION":
        ctx.reply(
            "MANUAL CONFIRMATION REQUIRED\n\n"
            "One or more ordered items are unconfirmed or low-confidence. "
            "Use /correct <item> <qty> <unit> (for example, /correct coriander 0 bundle) "
            "to confirm actual received quantities. No shortage claim is drafted yet."
        )


def _handle_correct(ctx: _Context, rest: str) -> None:
    match = _CORRECT_RE.fullmatch(rest.strip())
    if match is None:
        ctx.reply("Usage: /correct <item> <qty> <unit>, e.g. /correct onion 25 kg")
        return
    item_query, qty_text, unit_text = match.groups()
    challan = _latest_challan_for_correction(ctx)
    if challan is None:
        ctx.reply("No extracted challan is waiting for manual correction in this outlet.")
        return
    result = challans.apply_manual_correction(
        ctx.session,
        actor=ctx.actor,
        challan_id=challan.id,
        query=item_query,
        quantity_text=qty_text,
        unit_text=unit_text,
    )
    _post_reconciliation_follow_up(ctx, result.reconciliation)


_ANOMALY_PREFIX_RE = re.compile(r"^[0-9a-fA-F-]{8,36}$")


def _latest_po_for_outlet(ctx: _Context) -> PurchaseOrder | None:
    return (
        ctx.session.execute(
            select(PurchaseOrder)
            .where(
                PurchaseOrder.organization_id == ctx.actor.organization_id,
                PurchaseOrder.outlet_id == ctx.outlet.id,
            )
            .order_by(PurchaseOrder.created_at.desc(), PurchaseOrder.id.desc())
        )
        .scalars()
        .first()
    )


def _handle_settlement(ctx: _Context, rest: str) -> None:
    po = _latest_po_for_outlet(ctx)
    if po is None:
        ctx.reply("No purchase order exists for this outlet yet.")
        return
    if not rest.strip():
        channel, source, payment_status, note = settlements.effective_settlement_summary(
            ctx.session, po
        )
        ctx.reply(
            "PURCHASE SETTLEMENT\n\n"
            f"PO: {po.po_number}\n"
            f"Settlement channel: {channel} ({source})\n"
            f"Payment status: {payment_status}\n"
            + (f"Note: {note}\n" if note else "")
            + "\nPurchase value and GST/ITC are unchanged by settlement classification."
        )
        return
    parts = rest.strip().split(maxsplit=2)
    channel = parts[0]
    override_payment: str | None = None
    override_note: str | None = None
    if len(parts) > 1:
        from parchi.domain.settlement import PAYMENT_STATUSES

        if parts[1].lower() in PAYMENT_STATUSES:
            override_payment = parts[1]
            if len(parts) > 2:
                override_note = parts[2]
        else:
            override_note = rest.strip()[len(parts[0]) :].strip()
    settlement = settlements.classify_purchase_settlement(
        ctx.session,
        actor=ctx.actor,
        purchase_order_id=po.id,
        settlement_channel=channel,
        payment_status=override_payment,
        note=override_note,
    )
    ctx.reply(
        "SETTLEMENT CLASSIFIED\n\n"
        f"PO: {po.po_number}\n"
        f"Settlement channel: {settlement.settlement_channel} "
        f"({settlement.classification_source})\n"
        f"Payment status: {settlement.payment_status}\n\n"
        "Purchase value, GST/ITC and reconciliation were not changed."
    )


def _handle_anomalies(ctx: _Context) -> None:
    rows = landed_cost.list_anomalies(
        ctx.session,
        actor=ctx.actor,
        outlet_id=ctx.outlet.id,
        only_unreviewed=True,
    )
    ctx.reply(landed_cost.format_anomalies_list(rows))


def _handle_review_anomaly(ctx: _Context, rest: str) -> None:
    text = rest.strip()
    if not text:
        ctx.reply("Usage: /review_anomaly [id_prefix] <note>")
        return
    parts = text.split(maxsplit=1)
    if _ANOMALY_PREFIX_RE.fullmatch(parts[0]) and len(parts) == 2:
        evidence = landed_cost.review_anomaly_by_prefix(
            ctx.session,
            actor=ctx.actor,
            outlet=ctx.outlet,
            prefix=parts[0].lower(),
            note=parts[1],
        )
    else:
        evidence = landed_cost.review_latest_anomaly(
            ctx.session,
            actor=ctx.actor,
            outlet=ctx.outlet,
            note=text,
        )
    ctx.reply(
        "LANDED-COST ANOMALY REVIEWED\n\n"
        f"Anomaly: {evidence.id}\n"
        f"Status: {evidence.anomaly_status}\n"
        f"Note: {evidence.review_note}\n\n"
        "No price, invoice, supplier claim or dispute was changed automatically."
    )


def _handle_command(ctx: _Context, text: str) -> None:
    parts = text.strip().split(maxsplit=1)
    command = parts[0].split("@")[0].lower()
    rest = parts[1].strip() if len(parts) > 1 else ""
    if command in {"/start", "/help"}:
        ctx.reply(HELP_TEXT)
        return
    if command == "/indent":
        indent = intake.start_or_get_indent(
            ctx.session,
            actor=ctx.actor,
            outlet=ctx.outlet,
            business_date=_business_date(ctx),
            chat_id=ctx.event.chat_id,
            thread_id=ctx.topic_thread(),
        )
        lines = _pending_indent_lines(ctx, indent)
        if lines:
            intake.emit_indent_draft(
                ctx.session,
                indent,
                lines,
                chat_id=ctx.event.chat_id,
                thread_id=ctx.topic_thread(),
            )
        return
    if command == "/status":
        _handle_status(ctx)
        return
    if command == "/morning_challan":
        ctx.reply(
            "MORNING CHALLAN\n\n"
            f"Outlet: {ctx.outlet.name}\n\n"
            "Send a clear photo or PDF of the vendor delivery challan. "
            "I will extract it for staff confirmation before any reconciliation. "
            "No vendor has been contacted."
        )
        return
    if command == "/correct":
        _handle_correct(ctx, rest)
        return
    if command == "/settlement":
        _handle_settlement(ctx, rest)
        return
    if command == "/anomalies":
        _handle_anomalies(ctx)
        return
    if command == "/review_anomaly":
        _handle_review_anomaly(ctx, rest)
        return
    if command == "/revise":
        if not rest:
            ctx.reply("Usage: /revise <change>, e.g. /revise Paneer 6 se 8 kg kar do")
            return
        open_indent = _open_indent(ctx)
        if open_indent is not None:
            outcome = intake.intake_text(
                ctx.session,
                actor=ctx.actor,
                indent=open_indent,
                text=rest,
                providers=ctx.providers,
                fixture_key=ctx.hints.text_fixture_key,
                mode="revise",
                chat_id=ctx.event.chat_id,
                thread_id=ctx.topic_thread(),
                settings=ctx.settings,
            )
            _ = outcome
            return
        po = _latest_deliverable_po(ctx)
        if po is None:
            ctx.reply("No open indent or approved purchase order to revise for this outlet.")
            return
        po, _indent, tokens = procurement.revise_order_from_text(
            ctx.session,
            actor=ctx.actor,
            po=po,
            text=rest,
            providers=ctx.providers,
            fixture_key=ctx.hints.text_fixture_key,
            delivery_date=po.delivery_date,
            itc_eligible=ctx.hints.itc_eligible,
            chat_id=ctx.event.chat_id,
            thread_id=ctx.topic_thread(),
            settings=ctx.settings,
        )
        ctx.reply(
            "REVISION SAVED — REAPPROVAL REQUIRED\n\n"
            f"PO: {po.po_number}\nNew version: {po.version}\n"
            "The earlier approval is void. Approve the new version before any vendor copy.",
            keyboard=[
                [
                    {
                        "text": "Approve New Version",
                        "callback_data": tokens.tokens["approve_order"].callback_data,
                    }
                ]
            ],
        )
        return
    ctx.reply("Unknown command. Send /help for the available commands.")


def _handle_status(ctx: _Context) -> None:
    lines = [f"STATUS — {ctx.outlet.name}", f"Business date: {_business_date(ctx).isoformat()}", ""]
    indent = _open_indent(ctx)
    if indent is not None:
        lines.append(
            f"Open indent: v{indent.current_version} [{indent.state}] "
            f"({len(_pending_indent_lines(ctx, indent))} lines)"
        )
    po = _latest_deliverable_po(ctx)
    if po is not None:
        channel, source, payment_status, _note = settlements.effective_settlement_summary(
            ctx.session, po
        )
        lines.append(
            f"Latest order: {po.po_number} v{po.version} [{po.state}] "
            f"{format_inr(po.gross_cash_paise)}"
        )
        lines.append(f"Settlement: {channel} ({source}), payment: {payment_status}")
    recons = (
        ctx.session.execute(
            select(ChallanReconciliation)
            .join(PurchaseOrder, PurchaseOrder.id == ChallanReconciliation.purchase_order_id)
            .where(
                ChallanReconciliation.organization_id == ctx.actor.organization_id,
                PurchaseOrder.outlet_id == ctx.outlet.id,
            )
            .order_by(ChallanReconciliation.confirmed_at.desc())
            .limit(3)
        )
        .scalars()
        .all()
    )
    for recon in recons:
        lines.append(
            f"Reconciliation v{recon.version}: {recon.state} "
            f"(owner review: {recon.owner_review_status})"
        )
    if len(lines) == 3:
        lines.append("Nothing OPEN yet. Use /indent or /morning_challan.")
    ctx.reply("\n".join(lines))


def _ensure_open_indent(ctx: _Context) -> Indent:
    indent = _open_indent(ctx)
    if indent is None:
        indent = intake.start_or_get_indent(
            ctx.session,
            actor=ctx.actor,
            outlet=ctx.outlet,
            business_date=_business_date(ctx),
            chat_id=ctx.event.chat_id,
            thread_id=ctx.topic_thread(),
        )
    return indent


def _maybe_price_after_intake(ctx: _Context, indent: Indent) -> None:
    """When all indent lines resolve, proceed to deterministic pricing.

    Ambiguous packs stay in NEEDS_CLARIFICATION and are never guessed.
    """
    if indent.state != "READY_FOR_PRICING":
        return
    pricing, _request = price_indent(
        ctx.session,
        indent=indent,
        outlet=ctx.outlet,
        delivery_date=_business_date(ctx),
        itc_eligible=ctx.hints.itc_eligible,
    )
    if pricing.status == "needs_pack_resolution":
        return
    if pricing.status != "ok":
        ctx.reply(
            "NO VALID VENDOR OFFER\n\n"
            "Configured vendor rate cards do not cover this basket for the delivery date. "
            "No availability has been invented and no order has been created."
        )
        return
    run = procurement.create_orders_from_pricing(
        ctx.session,
        actor=ctx.actor,
        indent=indent,
        outlet=ctx.outlet,
        delivery_date=_business_date(ctx),
        pricing=pricing,
        split=_split_for(ctx, indent, pricing),
        request=_request,
        itc_eligible=ctx.hints.itc_eligible,
        chat_id=ctx.event.chat_id,
        thread_id=ctx.topic_thread(),
        settings=ctx.settings,
    )
    if run.orders:
        ctx.reply(
            "OWNER APPROVAL REQUIRED\n\n"
            f"{len(run.orders)} purchase order(s) drafted for owner approval. "
            "Vendor copy buttons appear only after approval."
        )


def _split_for(ctx: _Context, indent: Indent, pricing: Any) -> Any:
    from parchi.services.pricing import price_split_basket

    return price_split_basket(
        ctx.session,
        indent=indent,
        outlet=ctx.outlet,
        delivery_date=_business_date(ctx),
        itc_eligible=ctx.hints.itc_eligible,
    )


def _handle_text(ctx: _Context, text: str) -> None:
    if text.startswith("/"):
        _handle_command(ctx, text)
        return
    indent = _ensure_open_indent(ctx)
    intake.intake_text(
        ctx.session,
        actor=ctx.actor,
        indent=indent,
        text=text,
        providers=ctx.providers,
        fixture_key=_text_fixture_key(ctx, text),
        mode="intake",
        chat_id=ctx.event.chat_id,
        thread_id=ctx.topic_thread(),
        settings=ctx.settings,
    )
    _maybe_price_after_intake(ctx, indent)


def _handle_voice(ctx: _Context) -> None:
    indent = _ensure_open_indent(ctx)
    if ctx.media_loader is None or ctx.event.file_id is None:
        ctx.reply("Voice download is not configured. Send the requirement as text instead.")
        return
    audio = ctx.media_loader(ctx.event)
    intake.intake_voice(
        ctx.session,
        actor=ctx.actor,
        indent=indent,
        audio=audio,
        filename=ctx.event.file_name or "voice.ogg",
        providers=ctx.providers,
        fixture_key=ctx.hints.voice_fixture_key or f"voice:{ctx.event.update_id}",
        text_fixture_key=ctx.hints.stt_text_fixture_key or ctx.hints.text_fixture_key,
        mode="intake",
        chat_id=ctx.event.chat_id,
        thread_id=ctx.topic_thread(),
        settings=ctx.settings,
    )
    _maybe_price_after_intake(ctx, indent)


def _handle_challan_upload(ctx: _Context) -> None:
    po = _latest_deliverable_po(ctx)
    if po is None:
        ctx.reply(
            "No approved purchase order is waiting for a delivery. "
            "Approve an order before uploading a challan."
        )
        return
    if ctx.media_loader is None or ctx.event.file_id is None:
        ctx.reply("Media download is not configured; upload the challan in the Telegram client.")
        return
    document = ctx.media_loader(ctx.event)
    content_type = ctx.event.content_type or ctx.hints.content_type
    filename = ctx.event.file_name or ctx.hints.filename
    is_final = (
        ctx.hints.is_final_delivery
        if ctx.hints.is_final_delivery is not None
        else po.state != "PARTIALLY_RECEIVED"
    )
    uploaded = challans.upload_challan(
        ctx.session,
        actor=ctx.actor,
        po_id=po.id,
        delivery_date=_business_date(ctx),
        is_final_delivery=is_final,
        challan_reference=ctx.hints.challan_reference or f"CH-{ctx.event.update_id}",
        invoice_reference=ctx.hints.invoice_reference,
        document=document,
        filename=filename,
        content_type=content_type,
        storage=ctx.storage,
    )
    ocr = challans.process_challan_ocr(
        ctx.session,
        actor=ctx.actor,
        challan_id=uploaded.challan.id,
        document=document,
        filename=filename,
        content_type=content_type,
        providers=ctx.providers,
        fixture_key=ctx.hints.ocr_fixture_key or f"challan:{ctx.event.update_id}",
        settings=ctx.settings,
    )
    ctx.reply(
        "CHALLAN UPLOADED — OCR EXTRACTED\n\n"
        f"PO: {po.po_number}\nChallan: {uploaded.challan.challan_reference}\n"
        f"OCR status: {ocr.challan.extraction_status}\n\n"
        "Nothing has been reconciled yet. Confirm extracted quantities as a human."
    )
    if ocr.challan.extraction_status == "EXTRACTED":
        token = issue_callback_token(
            ctx.session,
            organization_id=ctx.actor.organization_id,
            entity_id=uploaded.challan.id,
            entity_version=ocr.job.attempt_count,
            action="confirm_challan",
            allowed_role="store_helper",
            allowed_user_ids=[],
            expires_in_seconds=3600,
        )
        ctx.reply(
            "Confirm the extraction to run deterministic reconciliation. "
            "Unreadable or unconfirmed fields will not be treated as final.",
            keyboard=[[{"text": "Confirm Extraction", "callback_data": token.callback_data}]],
        )


def _handle_callback(ctx: _Context, data: str) -> None:
    if data.startswith("manual:"):
        _handle_manual_callback(ctx, data)
        return
    action, raw_token = decode_callback_data(data)
    if action == "approve_order":
        outcome, _ = approvals.approve_purchase_order(
            ctx.session,
            raw_token=raw_token,
            actor=ctx.actor,
            now=ctx.hints.now,
            chat_id=ctx.event.chat_id,
            thread_id=ctx.topic_thread(),
        )
        if outcome.already_processed:
            ctx.reply(f"PO {outcome.po.po_number} was already approved (idempotent replay).")
            return
        approvals.render_po_draft(
            ctx.session,
            po=outcome.po,
            actor=ctx.actor,
            chat_id=ctx.event.chat_id,
            thread_id=ctx.topic_thread(),
        )
        return
    if action == "reject_order":
        outcome = approvals.reject_purchase_order(
            ctx.session, raw_token=raw_token, actor=ctx.actor, now=ctx.hints.now
        )
        ctx.reply(
            f"PURCHASE ORDER REJECTED\n\nPO: {outcome.po.po_number}\n"
            + (
                "Already processed earlier."
                if outcome.already_processed
                else "No vendor was contacted."
            )
        )
        return
    if action == "swap_vendor":
        consume_callback_token(
            ctx.session, raw_token=raw_token, actor=ctx.actor, action="swap_vendor"
        )
        ctx.reply(
            "Vendor substitution requires the owner to pick another valid offer. "
            "Use /revise with the new requirement or choose a configured vendor through the "
            "procurement flow. Current approval remains unchanged."
        )
        return
    if action == "price_indent":
        token = consume_callback_token(
            ctx.session, raw_token=raw_token, actor=ctx.actor, action="price_indent"
        )
        indent = ctx.session.get(Indent, token.entity_id)
        if indent is None:
            raise ParchiError("Indent not found")
        if token.entity_version != indent.current_version:
            ctx.reply("This pricing button is stale; send /indent to view the current draft.")
            return
        procurement.compare_and_create_orders(
            ctx.session,
            actor=ctx.actor,
            indent=indent,
            outlet=ctx.outlet,
            delivery_date=_business_date(ctx),
            itc_eligible=ctx.hints.itc_eligible,
            chat_id=ctx.event.chat_id,
            thread_id=ctx.topic_thread(),
        )
        ctx.reply(
            "Pricing complete. Owner approval cards were posted; nothing was sent to a vendor."
        )
        return
    if action.startswith("select_pack:"):
        token = consume_callback_token(
            ctx.session, raw_token=raw_token, actor=ctx.actor, action=action
        )
        from parchi.db.models import IndentLine, SkuPack

        line = ctx.session.get(IndentLine, token.entity_id)
        if line is None:
            raise ParchiError("Indent line not found")
        indent = ctx.session.get(Indent, line.indent_id)
        if indent is None:
            raise ParchiError("Indent not found")
        if token.entity_version != indent.current_version:
            ctx.reply("This pack choice is stale; send /indent to refresh the clarification.")
            return
        index = int(action.split(":", 1)[1])
        candidates = line.candidates_json or []
        if index >= len(candidates):
            raise ParchiError("Candidate no longer exists")
        pack_id = uuid.UUID(str(candidates[index]["pack_id"]))
        pack = ctx.session.get(SkuPack, pack_id)
        if pack is None:
            raise ParchiError("Pack not found")
        _line, lines = indents.select_indent_pack(
            ctx.session,
            indent=indent,
            actor=ctx.actor,
            line_id=line.id,
            pack_id=pack.id,
        )
        intake.emit_indent_draft(
            ctx.session,
            indent,
            lines,
            chat_id=ctx.event.chat_id,
            thread_id=ctx.topic_thread(),
            prefix="PACK SELECTED",
        )
        _maybe_price_after_intake(ctx, indent)
        return
    if action == "confirm_challan":
        token = consume_callback_token(
            ctx.session, raw_token=raw_token, actor=ctx.actor, action="confirm_challan"
        )
        challan = ctx.session.get(Challan, token.entity_id)
        if challan is None:
            raise ParchiError("Challan not found")
        derived = challans.confirmed_derived_lines(ctx.session, challan.id)
        result = challans.confirm_and_reconcile(
            ctx.session,
            actor=ctx.actor,
            challan_id=challan.id,
            lines=derived,
        )
        _post_reconciliation_follow_up(ctx, result.reconciliation)
        return

    if action == "approve_credit_note":
        draft = challans.approve_credit_note_request(
            ctx.session, actor=ctx.actor, raw_token=raw_token
        )
        ctx.reply(
            draft.telegram_text or "",
            keyboard=[
                [
                    {
                        "text": "Copy Credit-Note Draft",
                        "copy_text": {"text": draft.copy_text_value or ""},
                    }
                ]
            ],
        )
        return
    ctx.reply(f"Unsupported callback action: {action}")


def _handle_manual_callback(ctx: _Context, data: str) -> None:
    if data == "manual:mark_shared_externally":
        po = (
            ctx.session.execute(
                select(PurchaseOrder)
                .where(
                    PurchaseOrder.organization_id == ctx.actor.organization_id,
                    PurchaseOrder.outlet_id == ctx.outlet.id,
                    PurchaseOrder.state == "RENDERED_FOR_COPY",
                )
                .order_by(PurchaseOrder.created_at.desc())
            )
            .scalars()
            .first()
        )
        if po is None:
            ctx.reply("No rendered purchase order draft is waiting to be marked shared.")
            return
        approvals.mark_shared_externally(ctx.session, po=po, actor=ctx.actor)
        ctx.reply(
            f"Marked {po.po_number} as shared externally (manual declaration). "
            "Delivery to the vendor is not verified by parchi.",
            keyboard=[
                [
                    {
                        "text": "Vendor Acknowledged",
                        "callback_data": "manual:vendor_acknowledged",
                    }
                ]
            ],
        )
        return
    if data == "manual:vendor_acknowledged":
        po = (
            ctx.session.execute(
                select(PurchaseOrder)
                .where(
                    PurchaseOrder.organization_id == ctx.actor.organization_id,
                    PurchaseOrder.outlet_id == ctx.outlet.id,
                    PurchaseOrder.state == "MARKED_SHARED_EXTERNALLY",
                )
                .order_by(PurchaseOrder.created_at.desc())
            )
            .scalars()
            .first()
        )
        if po is None:
            ctx.reply("No externally shared purchase order is waiting for acknowledgement.")
            return
        approvals.mark_vendor_acknowledged(ctx.session, po=po, actor=ctx.actor)
        ctx.reply(f"Vendor acknowledgement recorded for {po.po_number}.")
        return
    ctx.reply("Unknown manual action. No state was changed.")


def _send_error(sender: outbox.MessageSender, event: TelegramEvent, message: str) -> None:
    try:
        sender.send_message(
            chat_id=event.chat_id,
            text=f"Request could not be completed: {message}",
            message_thread_id=event.message_thread_id,
        )
    except Exception:
        return


def process_update(
    engine: Any,
    raw_update: dict[str, Any],
    *,
    providers: ProviderBundle | None = None,
    sender: outbox.MessageSender | None = None,
    storage: DocumentStorage | None = None,
    settings: Settings | None = None,
    media_loader: MediaLoader | None = None,
    hints: UpdateHints | None = None,
    organization_id: uuid.UUID | None = None,
) -> ProcessResult:
    """Process one Telegram update with at-most-once business effects."""
    cfg = settings or get_settings()
    bot_id = cfg.telegram_bot_id or 1
    raw_id = raw_update.get("update_id")
    if not isinstance(raw_id, int):
        return ProcessResult(accepted=False, status="ignored")
    claim = claim_telegram_update(engine, bot_id=bot_id, update_id=raw_id, payload=raw_update)
    if not claim.accepted or claim.update_id is None:
        return ProcessResult(accepted=True, status="processed", duplicate=True)
    event = parse_telegram_update(raw_update)
    if event is None:
        mark_update_status(engine, update_row_id=claim.update_id, status="ignored")
        return ProcessResult(accepted=True, status="ignored")
    try:
        actor = resolve_actor(engine, event.telegram_user_id, organization_id=organization_id)
    except ParchiError as exc:
        mark_update_status(engine, update_row_id=claim.update_id, status="rejected")
        return ProcessResult(accepted=True, status="rejected", error=exc.message)
    bundle = providers or build_providers(cfg)
    active_sender = sender or outbox.RecordingMessageSender()
    active_storage = storage or default_storage(cfg)
    active_hints = hints or UpdateHints()
    try:
        with org_session(engine, str(actor.organization_id)) as session:
            outlet = _resolve_topic(session, actor.organization_id, event)
            ctx = _Context(
                session=session,
                actor=actor,
                event=event,
                outlet=outlet,
                providers=bundle,
                sender=active_sender,
                storage=active_storage,
                settings=cfg,
                hints=active_hints,
                media_loader=media_loader,
            )
            if event.kind == "callback":
                _handle_callback(ctx, event.callback_data or "")
            elif event.media_kind in {"photo", "document"}:
                _handle_challan_upload(ctx)
            elif event.media_kind == "voice":
                _handle_voice(ctx)
            elif event.text:
                _handle_text(ctx, event.text)
            else:
                ctx.reply(HELP_TEXT)
        with org_session(engine, str(actor.organization_id)) as session:
            outbox.deliver_pending_outbox(session, active_sender, settings=cfg)
        mark_update_status(engine, update_row_id=claim.update_id, status="processed")
        return ProcessResult(accepted=True, status="processed")
    except ParchiError as exc:
        _send_error(active_sender, event, exc.message)
        mark_update_status(engine, update_row_id=claim.update_id, status="failed")
        return ProcessResult(accepted=True, status="failed", error=exc.message)


def engine_from_settings(settings: Settings | None = None) -> Any:
    cfg = settings or get_settings()
    return create_db_engine(cfg.database_url)
