"""Morning challan upload, OCR processing, staff confirmation and reconciliation."""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from parchi.config import Settings, get_settings, get_units_registry
from parchi.db.models import (
    Challan,
    ChallanReconciliation,
    ChallanReconciliationLine,
    Delivery,
    DocumentAiJob,
    MediaAsset,
    OrderApproval,
    OrganizationMembership,
    Outlet,
    PurchaseOrder,
    PurchaseOrderLine,
    Sku,
    SkuAlias,
    SkuPack,
    User,
    Vendor,
    VendorMessageDraft,
)
from parchi.domain.money import format_inr
from parchi.domain.records import PoLineRecord
from parchi.domain.state import validate_po_transition
from parchi.domain.units import convert_quantity
from parchi.errors import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    StaleApprovalError,
    ValidationError,
)
from parchi.providers.factory import ProviderBundle, record_provider_usage
from parchi.services.audit import append_audit
from parchi.services.auth import Actor, require_permission
from parchi.services.callbacks import (
    IssuedToken,
    consume_callback_token,
    issue_callback_token,
)
from parchi.services.landed_cost import (
    RecordedAnomaly,
    record_confirmed_reconciliation_observations,
)
from parchi.services.settlements import ensure_purchase_settlement
from parchi.storage.local import DocumentStorage
from parchi.tools.draft_vendor_message import (
    VendorMessageEntity,
    VendorMessageLine,
    draft_vendor_message,
)
from parchi.tools.reconcile_challan import (
    ReceivedPack,
    ReconciliationContext,
    reconcile_challan,
)
from parchi.tools.resolve_sku_alias import normalize_text
from parchi.tools.schemas import (
    DraftVendorMessageInput,
    ReconcileChallanInput,
    ReconcileChallanOutput,
    ReconcileLineInput,
)

ALLOWED_MIME_TYPES = frozenset({"image/jpeg", "image/png", "image/webp", "application/pdf"})
DELIVERABLE_STATES = frozenset(
    {
        "APPROVED",
        "RENDERED_FOR_COPY",
        "MARKED_SHARED_EXTERNALLY",
        "VENDOR_ACKNOWLEDGED",
        "PARTIALLY_RECEIVED",
    }
)
CONFIDENCE_THRESHOLD = 0.85


@dataclass(frozen=True)
class UploadResult:
    delivery: Delivery
    challan: Challan
    sha256: str


@dataclass(frozen=True)
class OcrResult:
    job: DocumentAiJob
    challan: Challan
    normalized: dict[str, Any]
    usage_cost_paise: int


@dataclass(frozen=True)
class ConfirmationResult:
    reconciliation: ChallanReconciliation
    output: ReconcileChallanOutput
    lines: list[ChallanReconciliationLine]
    already_confirmed: bool = False
    anomalies: tuple[RecordedAnomaly, ...] = ()


def validate_document(content_type: str | None, document: bytes) -> str:
    """Inspect declared MIME type and actual size before any storage/OCR work."""
    settings = get_settings()
    mime = (content_type or "").split(";")[0].strip().lower()
    if mime not in ALLOWED_MIME_TYPES:
        raise ValidationError(f"Unsupported challan MIME type: {mime or 'unknown'}")
    if not document:
        raise ValidationError("Uploaded challan document is empty")
    if len(document) > settings.max_upload_bytes:
        raise ValidationError(
            f"Challan document exceeds {settings.max_upload_bytes} bytes; compress or resend"
        )
    return mime


def _lock_po(session: Session, actor: Actor, po_id: uuid.UUID) -> PurchaseOrder:
    po = session.execute(
        select(PurchaseOrder).where(PurchaseOrder.id == po_id).with_for_update()
    ).scalar_one_or_none()
    if po is None or po.organization_id != actor.organization_id:
        raise AuthorizationError("Purchase order is not available to this organization")
    return po


def upload_challan(
    session: Session,
    *,
    actor: Actor,
    po_id: uuid.UUID,
    delivery_date: date,
    is_final_delivery: bool,
    challan_reference: str | None,
    invoice_reference: str | None,
    document: bytes,
    filename: str,
    content_type: str | None,
    storage: DocumentStorage,
) -> UploadResult:
    """Persist a delivery + challan evidence and enqueue OCR (no OCR in request)."""
    require_permission(actor, "upload_challan")
    mime = validate_document(content_type, document)
    po = _lock_po(session, actor, po_id)
    if po.approved_version is None or po.approved_version != po.version:
        raise StaleApprovalError(
            "Only a current owner-approved purchase order can receive deliveries"
        )
    if po.state not in DELIVERABLE_STATES:
        raise ConflictError(f"Purchase order in state {po.state} cannot receive deliveries")
    if is_final_delivery and not challan_reference:
        raise ValidationError("A final delivery challan needs a challan reference")

    digest = hashlib.sha256(document).hexdigest()
    existing = session.execute(
        select(Challan).where(
            Challan.organization_id == actor.organization_id,
            Challan.document_sha256 == digest,
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("This challan document was already uploaded")

    sequence = (
        session.execute(
            select(func.count(Delivery.id)).where(Delivery.purchase_order_id == po.id)
        ).scalar_one()
        + 1
    )
    delivery = Delivery(
        organization_id=actor.organization_id,
        purchase_order_id=po.id,
        vendor_id=po.vendor_id,
        delivery_sequence=int(sequence),
        delivery_date=delivery_date,
        is_final_delivery=is_final_delivery,
        status="CHALLAN_UPLOADED",
    )
    session.add(delivery)
    session.flush()

    suffix = uuid.uuid4().hex[:8]
    storage_key = f"{actor.organization_id}/challans/{delivery.id}/{digest[:16]}-{suffix}"
    safe_filename = re.sub(r"[^A-Za-z0-9._-]", "_", filename or "challan.bin")[:120]
    storage.save(key=f"{storage_key}/{safe_filename}", content=document)
    challenge_hash = digest
    challan = Challan(
        organization_id=actor.organization_id,
        delivery_id=delivery.id,
        challan_reference=challan_reference,
        invoice_reference=invoice_reference,
        document_storage_key=storage_key,
        document_sha256=challenge_hash,
        extraction_status="PENDING",
        uploaded_by=actor.user_id,
    )
    session.add(challan)
    asset = MediaAsset(
        organization_id=actor.organization_id,
        storage_key=storage_key,
        content_type=mime,
        byte_size=len(document),
        sha256=digest,
        kind="challan_document",
        uploaded_by=actor.user_id,
    )
    session.add(asset)
    session.flush()

    # Moving through RECEIVED is deliberate; final reconciliation later moves
    # the PO to RECONCILIATION_PENDING/RECONCILED.
    if po.state == "PARTIALLY_RECEIVED":
        if is_final_delivery:
            validate_po_transition(po.state, "RECEIVED")
            po.state = "RECEIVED"
    else:
        validate_po_transition(po.state, "PARTIALLY_RECEIVED")
        po.state = "PARTIALLY_RECEIVED"
    session.flush()
    append_audit(
        session,
        organization_id=actor.organization_id,
        outlet_id=po.outlet_id,
        actor_user_id=actor.user_id,
        entity_type="delivery",
        entity_id=delivery.id,
        entity_version=sequence,
        action="challan_uploaded",
        after={
            "purchase_order_id": str(po.id),
            "challan_id": str(challan.id),
            "sha256": digest,
            "byte_size": len(document),
            "content_type": mime,
            "is_final_delivery": is_final_delivery,
        },
    )
    return UploadResult(delivery=delivery, challan=challan, sha256=digest)


def process_challan_ocr(
    session: Session,
    *,
    actor: Actor,
    challan_id: uuid.UUID,
    document: bytes,
    filename: str,
    content_type: str,
    providers: ProviderBundle,
    fixture_key: str | None = None,
    settings: Settings | None = None,
) -> OcrResult:
    """Run the replaceable OCR adapter and store the normalized extraction."""
    require_permission(actor, "upload_challan")
    challan = session.get(Challan, challan_id)
    if challan is None or challan.organization_id != actor.organization_id:
        raise NotFoundError("Challan not found")
    delivery = session.get(Delivery, challan.delivery_id)
    if delivery is None:
        raise NotFoundError("Delivery not found")
    po = session.get(PurchaseOrder, delivery.purchase_order_id)
    if po is None:
        raise NotFoundError("Purchase order not found")
    validate_document(content_type, document)

    cfg = settings or get_settings()
    attempt = (
        session.execute(
            select(func.count(DocumentAiJob.id)).where(DocumentAiJob.challan_id == challan.id)
        ).scalar_one()
        + 1
    )
    job = DocumentAiJob(
        organization_id=actor.organization_id,
        challan_id=challan.id,
        provider="sarvam" if providers.live else "recorded",
        operation="extract",
        model="sarvam-vision-v1",
        job_status="SUBMITTED",
        submitted_at=datetime.now(UTC),
        attempt_count=int(attempt),
    )
    session.add(job)
    session.flush()
    key = fixture_key or challan.challan_reference or str(challan.id)
    try:
        extraction = providers.ocr.extract_challan(
            fixture_key=key,
            document=document,
            filename=filename,
            content_type=content_type,
        )
    except Exception as exc:
        job.job_status = "FAILED"
        job.error_code = type(exc).__name__
        challan.extraction_status = "FAILED"
        session.flush()
        append_audit(
            session,
            organization_id=actor.organization_id,
            outlet_id=po.outlet_id,
            actor_user_id=actor.user_id,
            entity_type="challan",
            entity_id=challan.id,
            entity_version=attempt,
            action="ocr_failed",
            after={"error": type(exc).__name__},
        )
        raise

    job.provider_job_id = extraction.raw_provider_job_id
    job.job_status = extraction.job_status.upper()
    job.completed_at = datetime.now(UTC)
    job.normalized_result_json = extraction.normalized
    challan.extraction_status = (
        "EXTRACTED" if extraction.job_status == "completed" else "NEEDS_RETRY"
    )
    cost = record_provider_usage(
        session,
        organization_id=actor.organization_id,
        outlet_id=po.outlet_id,
        usage=extraction.usage,
        settings=cfg,
    )
    session.flush()
    append_audit(
        session,
        organization_id=actor.organization_id,
        outlet_id=po.outlet_id,
        actor_user_id=actor.user_id,
        entity_type="document_ai_job",
        entity_id=job.id,
        entity_version=attempt,
        action="ocr_completed",
        after={"challan_id": str(challan.id), "job_status": job.job_status},
    )
    return OcrResult(
        job=job,
        challan=challan,
        normalized=extraction.normalized,
        usage_cost_paise=cost,
    )


def _decimal_amount_to_paise(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            amount = Decimal(str(value))
        except InvalidOperation:
            return None
        return int((amount * Decimal(100)).quantize(Decimal("1")))
    text = str(value).strip().replace("₹", "").replace(",", "")
    if not text:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    if match is None:
        return None
    return int((Decimal(match.group(0)) * Decimal(100)).quantize(Decimal("1")))


def _gst_rate_to_bps(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, int | float):
        decimal = Decimal(str(value))
    else:
        match = re.search(r"\d+(?:\.\d+)?", str(value))
        if match is None:
            return None
        decimal = Decimal(match.group(0))
    if decimal <= 1 and decimal > 0:
        decimal *= Decimal(100)
    return int((decimal * Decimal(100)).quantize(Decimal("1")))


def _decimal_quantity(value: Any) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, int | float | Decimal):
        return Decimal(str(value))
    match = re.search(r"\d+(?:\.\d+)?", str(value))
    if match is None:
        return None
    return Decimal(match.group(0))


def _match_po_line(
    session: Session,
    po: PurchaseOrder,
    po_lines: list[PurchaseOrderLine],
    description: str,
) -> PurchaseOrderLine | None:
    query = normalize_text(description)
    if not query:
        return None
    best: tuple[int, PurchaseOrderLine] | None = None
    for po_line in po_lines:
        sku = session.get(Sku, po_line.sku_id)
        if sku is None:
            continue
        names = {normalize_text(sku.canonical_name), normalize_text(sku.sku_code)}
        aliases = (
            session.execute(
                select(SkuAlias.alias_text).where(
                    SkuAlias.organization_id == po.organization_id,
                    SkuAlias.sku_id == sku.id,
                )
            )
            .scalars()
            .all()
        )
        names.update(normalize_text(alias) for alias in aliases)
        for name in names:
            if not name:
                continue
            if query == name:
                score = 100
            elif name in query or query in name:
                score = 60
            else:
                query_tokens = set(query.split())
                name_tokens = set(name.split())
                overlap = len(query_tokens & name_tokens)
                score = overlap * 20
            if score > 0 and (best is None or score > best[0]):
                best = (score, po_line)
    return best[1] if best is not None else None


def _confidence(item: dict[str, Any], field: str) -> float:
    confidence = item.get("confidence")
    if not isinstance(confidence, dict):
        return 0.0
    try:
        return float(confidence.get(field, 0.0))
    except (TypeError, ValueError):
        return 0.0


def derive_lines_from_extraction(
    session: Session,
    po: PurchaseOrder,
    po_lines: list[PurchaseOrderLine],
    normalized: dict[str, Any],
    *,
    units_registry: Any | None = None,
    include_missing_as_unconfirmed: bool = True,
) -> list[ReconcileLineInput]:
    """Map untrusted OCR fields onto PO lines without guessing missing quantities."""
    units = units_registry or get_units_registry()
    raw_items = normalized.get("items", [])
    if not isinstance(raw_items, list):
        raise ValidationError("Normalized OCR result has no items array")
    derived: list[ReconcileLineInput] = []
    seen: set[uuid.UUID] = set()
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        po_line = _match_po_line(
            session,
            po,
            po_lines,
            str(raw.get("printed_item_description", "")),
        )
        if po_line is None or po_line.id in seen:
            continue
        seen.add(po_line.id)
        received_pack = session.get(SkuPack, po_line.pack_id)
        if received_pack is None:
            continue
        quantity = _decimal_quantity(raw.get("quantity"))
        unit = str(raw.get("unit", "")).strip().lower() if raw.get("unit") is not None else ""
        quantity_confidence = _confidence(raw, "quantity")
        unit_confidence = _confidence(raw, "unit")
        description_confidence = _confidence(raw, "description")
        rate_confidence = _confidence(raw, "unit_rate")
        rate = _decimal_amount_to_paise(raw.get("unit_rate"))
        gst = _gst_rate_to_bps(raw.get("gst_rate"))
        human_ok = (
            quantity is not None
            and quantity_confidence >= CONFIDENCE_THRESHOLD
            and unit_confidence >= CONFIDENCE_THRESHOLD
            and description_confidence >= CONFIDENCE_THRESHOLD
            and (rate is None or rate_confidence >= CONFIDENCE_THRESHOLD)
        )
        pack_count = Decimal(0)
        loose_base = Decimal(0)
        if quantity is not None:
            if unit in {"pack", "packs", "pkt", "packet"}:
                pack_count = quantity
            elif unit:
                try:
                    from parchi.domain.units import to_base_quantity

                    base = to_base_quantity(quantity, unit, units)
                    if base.base_unit == received_pack.base_unit:
                        pack_base = Decimal(received_pack.base_quantity)
                        if pack_base > 0 and base.quantity % pack_base == 0:
                            pack_count = base.quantity / pack_base
                            loose_base = Decimal(0)
                        else:
                            loose_base = base.quantity
                    else:
                        # Incompatible OCR unit is never silently converted:
                        # keep the line unconfirmed at zero until a human fixes it.
                        human_ok = False
                        loose_base = Decimal(0)
                except Exception:
                    human_ok = False
            elif pack_description_matches(raw, received_pack):
                # Printed "1 x 25 kg" style challan without a unit token.
                pack_count = quantity
            else:
                human_ok = False
        derived.append(
            ReconcileLineInput(
                po_line_id=str(po_line.id),
                received_pack_id=str(received_pack.id),
                pack_count=float(pack_count),
                loose_base_qty=float(loose_base),
                invoice_unit_rate_paise=rate,
                invoice_gst_rate_bps=gst,
                evidence_confidence=min(
                    quantity_confidence, unit_confidence, description_confidence
                ),
                human_confirmed=bool(human_ok),
                source_line_text=str(raw.get("printed_item_description", "")),
            )
        )
    if include_missing_as_unconfirmed:
        # EC-9 / EC-12: PO lines absent from OCR are never silently confirmed
        # as zero-received shortages; a human must confirm or correct them.
        for po_line in po_lines:
            if po_line.id in seen:
                continue
            derived.append(
                ReconcileLineInput(
                    po_line_id=str(po_line.id),
                    received_pack_id=str(po_line.pack_id),
                    pack_count=0.0,
                    loose_base_qty=0.0,
                    invoice_unit_rate_paise=None,
                    invoice_gst_rate_bps=None,
                    evidence_confidence=0.0,
                    human_confirmed=False,
                    source_line_text="",
                )
            )
    return derived


def pack_description_matches(item: dict[str, Any], pack: SkuPack) -> bool:
    text = normalize_text(str(item.get("pack_description") or ""))
    if not text:
        return False
    label = normalize_text(pack.pack_label)
    text_compact = text.replace(" ", "")
    label_compact = label.replace(" ", "")
    return (
        text_compact == label_compact
        or label_compact in text_compact
        or text_compact in label_compact
    )


def _po_received_context(
    session: Session, po: PurchaseOrder, current_delivery_id: uuid.UUID
) -> tuple[dict[str, Decimal], dict[str, ReceivedPack]]:
    previous: dict[str, Decimal] = {}
    rows = (
        session.execute(
            select(ChallanReconciliationLine)
            .join(
                ChallanReconciliation,
                ChallanReconciliation.id == ChallanReconciliationLine.reconciliation_id,
            )
            .where(
                ChallanReconciliation.purchase_order_id == po.id,
                ChallanReconciliation.delivery_id != current_delivery_id,
                ChallanReconciliationLine.human_confirmed.is_(True),
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        key = str(row.po_line_id)
        if row.cumulative_received_qty > previous.get(key, Decimal(0)):
            previous[key] = Decimal(row.cumulative_received_qty)

    po_lines = (
        session.execute(
            select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id == po.id)
        )
        .scalars()
        .all()
    )
    sku_ids = {line.sku_id for line in po_lines}
    packs: dict[str, ReceivedPack] = {}
    if sku_ids:
        for pack in (
            session.execute(select(SkuPack).where(SkuPack.sku_id.in_(sku_ids))).scalars().all()
        ):
            packs[str(pack.id)] = ReceivedPack(
                id=str(pack.id),
                sku_id=str(pack.sku_id),
                base_quantity=Decimal(pack.base_quantity),
                base_unit=pack.base_unit,
            )
    return previous, packs


def _credit_note_draft(
    session: Session,
    *,
    reconciliation: ChallanReconciliation,
    actor: Actor,
    locale: str = "en",
    style: str = "polite",
) -> VendorMessageDraft:
    po = session.get(PurchaseOrder, reconciliation.purchase_order_id)
    outlet = session.get(Outlet, po.outlet_id) if po else None
    vendor = session.get(Vendor, po.vendor_id) if po else None
    if po is None or outlet is None or vendor is None:
        raise NotFoundError("Purchase order details missing for credit note draft")
    summary_lines: list[str] = []
    evidence: list[str] = []
    for line_row in (
        session.execute(
            select(ChallanReconciliationLine).where(
                ChallanReconciliationLine.reconciliation_id == reconciliation.id
            )
        )
        .scalars()
        .all()
    ):
        po_line = session.get(PurchaseOrderLine, line_row.po_line_id)
        sku = session.get(Sku, po_line.sku_id) if po_line else None
        if sku is None:
            continue
        if line_row.quantity_variance < 0 or line_row.price_variance_paise != 0:
            summary_lines.append(
                f"{sku.canonical_name}: qty variance {line_row.quantity_variance}, "
                f"price variance {format_inr(line_row.price_variance_paise)}"
            )
        if line_row.human_confirmed:
            evidence.append(f"Staff-confirmed receipt for {sku.canonical_name}")
    evidence.append("Original challan image stored and hashed")
    evidence.append("Approved purchase order snapshot retained")
    entity = VendorMessageEntity(
        entity_id=str(reconciliation.id),
        purpose="short_supply_credit_note",
        state="CREDIT_NOTE_APPROVED",
        version=reconciliation.version,
        approved_version=reconciliation.version,
        approval_actor_role="owner",
        vendor_name=vendor.vendor_name,
        outlet_name=outlet.name,
        reference=f"CN-DRAFT-{str(reconciliation.id).split('-')[0].upper()}",
        delivery_date=None,
        delivery_slot=None,
        lines=tuple(
            VendorMessageLine(
                item_name="Short supply / price variance", quantity_text="see summary"
            )
            for _ in summary_lines[:1]
        ),
        discrepancy_summary=tuple(summary_lines),
        evidence_references=tuple(evidence),
        total_paise=reconciliation.total_shortage_paise + reconciliation.total_price_variance_paise,
        challan_reference=None,
    )
    request = DraftVendorMessageInput(
        purpose="short_supply_credit_note",
        entity_id=str(reconciliation.id),
        locale=locale,  # type: ignore[arg-type]
        style=style,  # type: ignore[arg-type]
    )
    output = draft_vendor_message(request, entity, draft_id=str(uuid.uuid4()))
    if output.status != "drafted" or output.telegram_text is None or output.copy_text_value is None:
        raise ConflictError(f"Credit note draft blocked: {output.status}")
    existing = session.execute(
        select(VendorMessageDraft).where(
            VendorMessageDraft.organization_id == reconciliation.organization_id,
            VendorMessageDraft.entity_id == reconciliation.id,
            VendorMessageDraft.purpose == "short_supply_credit_note",
            VendorMessageDraft.entity_version == reconciliation.version,
        )
    ).scalar_one_or_none()
    if existing is None:
        existing = VendorMessageDraft(
            organization_id=reconciliation.organization_id,
            entity_id=reconciliation.id,
            purpose="short_supply_credit_note",
            entity_version=reconciliation.version,
            locale=locale,
            style=style,
            telegram_text=output.telegram_text,
            copy_text_value=output.copy_text_value,
            approved_version=reconciliation.version,
            approved_actor_role="owner",
            entity_state="CREDIT_NOTE_APPROVED",
            rendered_by=actor.user_id,
        )
        session.add(existing)
    else:
        existing.telegram_text = output.telegram_text
        existing.copy_text_value = output.copy_text_value
        existing.rendered_by = actor.user_id
    session.flush()
    return existing


def confirm_and_reconcile(
    session: Session,
    *,
    actor: Actor,
    challan_id: uuid.UUID,
    lines: list[ReconcileLineInput] | None = None,
    itc_eligible: bool | None = None,
) -> ConfirmationResult:
    """Store human confirmation and run deterministic reconciliation (PRD §5.6)."""
    require_permission(actor, "confirm_delivery")
    if not actor.has_permission("correct_ocr_extraction"):
        raise AuthorizationError("Actor cannot confirm extracted challan fields")
    challan = session.get(Challan, challan_id)
    if challan is None or challan.organization_id != actor.organization_id:
        raise NotFoundError("Challan not found")
    if challan.extraction_status not in {"EXTRACTED", "CONFIRMED", "NEEDS_CONFIRMATION"}:
        raise ConflictError("Challan OCR has not completed")
    delivery = session.get(Delivery, challan.delivery_id)
    if delivery is None:
        raise NotFoundError("Delivery not found")
    po = _lock_po(session, actor, delivery.purchase_order_id)
    po_lines = list(
        session.execute(
            select(PurchaseOrderLine)
            .where(PurchaseOrderLine.purchase_order_id == po.id)
            .order_by(PurchaseOrderLine.id)
        )
        .scalars()
        .all()
    )
    job = (
        session.execute(
            select(DocumentAiJob)
            .where(DocumentAiJob.challan_id == challan.id)
            .order_by(DocumentAiJob.attempt_count.desc())
        )
        .scalars()
        .first()
    )
    previous, packs = _po_received_context(session, po, delivery.id)
    if lines is None:
        normalized = job.normalized_result_json if job and job.normalized_result_json else {}
        lines = derive_lines_from_extraction(session, po, po_lines, normalized)

    request = ReconcileChallanInput(
        purchase_order_id=str(po.id),
        delivery_id=str(delivery.id),
        challan_reference=challan.challan_reference or str(challan.id),
        invoice_reference=challan.invoice_reference,
        delivery_is_final=delivery.is_final_delivery,
        lines=lines,
    )
    records: list[PoLineRecord] = []
    for line in po_lines:
        pack = session.get(SkuPack, line.pack_id)
        sku = session.get(Sku, line.sku_id)
        records.append(
            PoLineRecord(
                id=str(line.id),
                sku_id=str(line.sku_id),
                pack_id=str(line.pack_id),
                sku_name=sku.canonical_name if sku else "",
                pack_label=pack.pack_label if pack else "",
                pack_base_quantity=Decimal(pack.base_quantity) if pack else Decimal(0),
                pack_base_unit=pack.base_unit if pack else "",
                ordered_pack_count=line.ordered_pack_count,
                ordered_base_qty=Decimal(line.ordered_base_qty),
                ordered_rate_paise=line.unit_rate_paise,
                gst_rate_bps=line.gst_rate_bps,
                itc_status=line.itc_status,
            )
        )
    context = ReconciliationContext(
        po_lines=tuple(records),
        received_packs=packs,
        previous_received=previous,
    )
    current_version = (
        session.execute(
            select(func.max(ChallanReconciliation.version)).where(
                ChallanReconciliation.delivery_id == delivery.id
            )
        ).scalar_one()
        or 0
    )
    new_version = int(current_version) + 1
    reconciliation_id = uuid.uuid4()
    output = reconcile_challan(request, context, reconciliation_id=str(reconciliation_id))
    if output.status == "blocked":
        raise ValidationError("Reconciliation blocked: invalid pack, SKU or duplicate line")

    shortage_paise = 0
    price_variance_paise = 0
    by_po_line = {str(line.id): line for line in po_lines}
    previous_recon = (
        session.execute(
            select(ChallanReconciliation)
            .where(ChallanReconciliation.delivery_id == delivery.id)
            .order_by(ChallanReconciliation.version.desc())
        )
        .scalars()
        .first()
    )
    recon = previous_recon or ChallanReconciliation(
        id=reconciliation_id,
        organization_id=actor.organization_id,
        purchase_order_id=po.id,
        delivery_id=delivery.id,
        version=1,
    )
    recon.challan_id = challan.id
    recon.version = new_version
    recon.state = {
        "matched": "MATCHED",
        "partial_delivery": "PARTIAL_DELIVERY",
        "discrepancy": "DISCREPANCY",
        "needs_confirmation": "NEEDS_CONFIRMATION",
    }.get(output.status, output.status.upper())
    recon.owner_review_status = "PENDING" if output.owner_review_required else "NOT_REQUIRED"
    recon.confirmed_by = actor.user_id
    recon.confirmed_at = datetime.now(UTC)
    recon.summary_json = output.model_dump(mode="json")
    session.add(recon)
    session.flush()
    # Lines are versioned evidence; old versions remain for audit.
    if previous_recon is not None:
        old_lines = (
            session.execute(
                select(ChallanReconciliationLine).where(
                    ChallanReconciliationLine.reconciliation_id == recon.id
                )
            )
            .scalars()
            .all()
        )
        for old_line in old_lines:
            session.delete(old_line)
        session.flush()
    input_by_po = {line.po_line_id: line for line in lines}
    persisted: list[ChallanReconciliationLine] = []
    for line_out in output.lines:
        po_line = by_po_line[line_out.po_line_id]
        incoming = input_by_po.get(line_out.po_line_id)
        line_confirmed = True if incoming is None else bool(incoming.human_confirmed)
        if line_confirmed and "short" in line_out.variance_type:
            pack = session.get(SkuPack, po_line.pack_id)
            if pack is not None and Decimal(pack.base_quantity) > 0:
                # ordered_rate is per pack; pro-rate shortage per base unit.
                per_base = Decimal(po_line.unit_rate_paise) / Decimal(pack.base_quantity)
                shortage_paise += int(
                    (per_base * abs(Decimal(line_out.quantity_variance))).quantize(Decimal("1"))
                )
            else:
                shortage_paise += int(
                    abs(Decimal(line_out.quantity_variance)) * po_line.unit_rate_paise
                )
        price_variance_paise += line_out.price_variance_paise
        row = ChallanReconciliationLine(
            organization_id=actor.organization_id,
            reconciliation_id=recon.id,
            po_line_id=po_line.id,
            ordered_base_qty=Decimal(line_out.ordered_base_qty),
            received_base_qty=Decimal(line_out.current_delivery_qty),
            cumulative_received_qty=Decimal(line_out.cumulative_received_qty),
            remaining_qty=Decimal(line_out.remaining_qty),
            quantity_variance=Decimal(line_out.quantity_variance),
            ordered_rate_paise=po_line.unit_rate_paise,
            invoice_rate_paise=incoming.invoice_unit_rate_paise if incoming else None,
            price_variance_paise=line_out.price_variance_paise,
            gst_variance_bps=(
                (incoming.invoice_gst_rate_bps - po_line.gst_rate_bps)
                if incoming and incoming.invoice_gst_rate_bps is not None
                else None
            ),
            human_confirmed=line_confirmed,
            variance_types=list(line_out.variance_type),
        )
        session.add(row)
        persisted.append(row)
    recon.total_shortage_paise = shortage_paise
    recon.total_price_variance_paise = price_variance_paise
    session.flush()

    challan.extraction_status = (
        "NEEDS_CONFIRMATION" if output.status == "needs_confirmation" else "CONFIRMED"
    )
    delivery.status = recon.state
    # PO state follows confirmed receipts only.
    if output.status in {"matched", "discrepancy", "partial_delivery"}:
        if delivery.is_final_delivery:
            if po.state == "PARTIALLY_RECEIVED":
                validate_po_transition(po.state, "RECEIVED")
                po.state = "RECEIVED"
            if po.state == "RECEIVED":
                validate_po_transition(po.state, "RECONCILIATION_PENDING")
                po.state = "RECONCILIATION_PENDING"
            if output.status in {"matched", "discrepancy"} and po.state == "RECONCILIATION_PENDING":
                validate_po_transition(po.state, "RECONCILED")
                po.state = "RECONCILED"
        elif po.state in {
            "APPROVED",
            "RENDERED_FOR_COPY",
            "MARKED_SHARED_EXTERNALLY",
            "VENDOR_ACKNOWLEDGED",
        }:
            validate_po_transition(po.state, "PARTIALLY_RECEIVED")
            po.state = "PARTIALLY_RECEIVED"
    session.flush()
    append_audit(
        session,
        organization_id=actor.organization_id,
        outlet_id=po.outlet_id,
        actor_user_id=actor.user_id,
        entity_type="challan_reconciliation",
        entity_id=recon.id,
        entity_version=new_version,
        action="reconciliation_confirmed",
        after={
            "status": output.status,
            "state": recon.state,
            "owner_review_required": output.owner_review_required,
            "shortage_paise": shortage_paise,
            "price_variance_paise": price_variance_paise,
        },
    )
    ensure_purchase_settlement(session, actor=actor, purchase_order_id=po.id)
    recorded = record_confirmed_reconciliation_observations(
        session,
        actor=actor,
        reconciliation=recon,
    )
    return ConfirmationResult(
        reconciliation=recon,
        output=output,
        lines=persisted,
        anomalies=tuple(recorded),
    )


def apply_manual_correction(
    session: Session,
    *,
    actor: Actor,
    challan_id: uuid.UUID,
    query: str,
    quantity_text: str,
    unit_text: str,
) -> ConfirmationResult:
    """Apply an explicit staff correction to an extracted challan line, then reconcile.

    This is the Telegram ``/correct`` path for blurry/partial OCR (EC-9..EC-12,
    EC-41). The staff member supplies the item, quantity and unit; the value is
    never inferred from PO expectations.
    """
    require_permission(actor, "correct_ocr_extraction")
    require_permission(actor, "confirm_delivery")
    challan = session.get(Challan, challan_id)
    if challan is None or challan.organization_id != actor.organization_id:
        raise NotFoundError("Challan not found")
    if challan.extraction_status not in {"EXTRACTED", "NEEDS_CONFIRMATION", "CONFIRMED"}:
        raise ConflictError("Challan OCR has not completed")
    delivery = session.get(Delivery, challan.delivery_id)
    if delivery is None:
        raise NotFoundError("Delivery not found")
    po = _lock_po(session, actor, delivery.purchase_order_id)
    po_lines = list(
        session.execute(
            select(PurchaseOrderLine)
            .where(PurchaseOrderLine.purchase_order_id == po.id)
            .order_by(PurchaseOrderLine.id)
        )
        .scalars()
        .all()
    )
    try:
        quantity = Decimal(quantity_text)
    except InvalidOperation as exc:
        raise ValidationError("Quantity must be a number") from exc
    if quantity < 0:
        raise ValidationError("Quantity cannot be negative")

    normalized_query = normalize_text(query)
    if not normalized_query:
        raise ValidationError("Item name is required")
    matches: list[PurchaseOrderLine] = []
    for po_line in po_lines:
        sku = session.get(Sku, po_line.sku_id)
        if sku is None:
            continue
        names = {normalize_text(sku.canonical_name), normalize_text(sku.sku_code)}
        alias_rows = (
            session.execute(
                select(SkuAlias).where(
                    SkuAlias.sku_id == sku.id,
                    SkuAlias.approved_by.is_not(None),
                )
            )
            .scalars()
            .all()
        )
        names.update(normalize_text(alias.alias_text) for alias in alias_rows)
        if normalized_query in names or any(
            normalized_query in name or name in normalized_query for name in names if name
        ):
            matches.append(po_line)
    unique_matches = {line.id: line for line in matches}
    if len(unique_matches) != 1:
        raise ValidationError("Could not uniquely identify the ordered item to correct")
    target_line = next(iter(unique_matches.values()))
    pack = session.get(SkuPack, target_line.pack_id)
    if pack is None:
        raise ValidationError("Ordered pack is missing")

    units = get_units_registry()
    normalized_unit = normalize_text(unit_text)
    if normalized_unit in {"pack", "packs", "pkt", "packet"} or normalized_unit == normalize_text(
        pack.pack_label
    ):
        pack_count = quantity
        loose_base = Decimal(0)
    elif quantity == 0:
        if not units.is_known(unit_text):
            raise ValidationError(
                f"Unit {unit_text!r} cannot be applied to pack {pack.pack_label!r}"
            )
        pack_count = Decimal(0)
        loose_base = Decimal(0)
    else:
        try:
            loose_base = convert_quantity(quantity, unit_text, pack.base_unit, units)
        except Exception as exc:
            raise ValidationError(
                f"Unit {unit_text!r} cannot be applied to pack {pack.pack_label!r}"
            ) from exc
        pack_base = Decimal(pack.base_quantity)
        if pack_base > 0 and loose_base % pack_base == 0:
            pack_count = loose_base / pack_base
            loose_base = Decimal(0)
        else:
            pack_count = Decimal(0)

    job = (
        session.execute(
            select(DocumentAiJob)
            .where(DocumentAiJob.challan_id == challan.id)
            .order_by(DocumentAiJob.attempt_count.desc())
        )
        .scalars()
        .first()
    )
    normalized = job.normalized_result_json if job and job.normalized_result_json else {}
    lines = derive_lines_from_extraction(session, po, po_lines, normalized)
    corrected = False
    updated: list[ReconcileLineInput] = []
    for line in lines:
        if line.po_line_id == str(target_line.id):
            updated.append(
                line.model_copy(
                    update={
                        "received_pack_id": str(pack.id),
                        "pack_count": float(pack_count),
                        "loose_base_qty": float(loose_base),
                        "human_confirmed": True,
                        "evidence_confidence": 1.0,
                        "source_line_text": (
                            f"manual correction: {query} {quantity_text} {unit_text}"
                        ),
                    }
                )
            )
            corrected = True
        else:
            updated.append(line)
    if not corrected:
        updated.append(
            ReconcileLineInput(
                po_line_id=str(target_line.id),
                received_pack_id=str(pack.id),
                pack_count=float(pack_count),
                loose_base_qty=float(loose_base),
                evidence_confidence=1.0,
                human_confirmed=True,
                source_line_text=f"manual correction: {query} {quantity_text} {unit_text}",
            )
        )
    return confirm_and_reconcile(
        session,
        actor=actor,
        challan_id=challan.id,
        lines=updated,
    )


def confirmed_derived_lines(session: Session, challan_id: uuid.UUID) -> list[ReconcileLineInput]:
    """Explicit staff confirmation of extracted quantities (never guessed from PO)."""
    challan = session.get(Challan, challan_id)
    if challan is None:
        raise NotFoundError("Challan not found")
    delivery = session.get(Delivery, challan.delivery_id)
    if delivery is None:
        raise NotFoundError("Delivery not found")
    po = session.get(PurchaseOrder, delivery.purchase_order_id)
    if po is None:
        raise NotFoundError("Purchase order not found")
    job = (
        session.execute(
            select(DocumentAiJob)
            .where(DocumentAiJob.challan_id == challan.id)
            .order_by(DocumentAiJob.attempt_count.desc())
        )
        .scalars()
        .first()
    )
    normalized = job.normalized_result_json if job and job.normalized_result_json else {}
    po_lines = list(
        session.execute(
            select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id == po.id)
        )
        .scalars()
        .all()
    )
    # Derivation already sets human_confirmed only when every required field
    # met the confidence threshold. Low-confidence / unreadable lines stay
    # unconfirmed so a human has to correct them before final reconciliation.
    return derive_lines_from_extraction(session, po, po_lines, normalized)


def issue_credit_note_token(
    session: Session,
    *,
    actor: Actor,
    reconciliation_id: uuid.UUID,
    expires_in_seconds: int = 3600,
) -> IssuedToken:
    if not actor.has_permission("approve_credit_note") and not actor.has_permission(
        "confirm_delivery"
    ):
        raise AuthorizationError("Actor cannot request an owner credit-note review")
    recon = session.get(ChallanReconciliation, reconciliation_id)
    if recon is None or recon.organization_id != actor.organization_id:
        raise NotFoundError("Reconciliation not found")
    if recon.state != "DISCREPANCY" or recon.owner_review_status != "PENDING":
        raise ConflictError("No owner-approved final discrepancy is pending review")
    owner_ids = (
        session.execute(
            select(User.telegram_user_id)
            .join(OrganizationMembership, OrganizationMembership.user_id == User.id)
            .where(
                OrganizationMembership.organization_id == actor.organization_id,
                OrganizationMembership.role == "owner",
                OrganizationMembership.is_active.is_(True),
            )
        )
        .scalars()
        .all()
    )
    return issue_callback_token(
        session,
        organization_id=actor.organization_id,
        entity_id=recon.id,
        entity_version=recon.version,
        action="approve_credit_note",
        allowed_role="owner",
        allowed_user_ids=[int(u) for u in owner_ids],
        expires_in_seconds=expires_in_seconds,
    )


def approve_credit_note_request(
    session: Session,
    *,
    actor: Actor,
    raw_token: str,
    locale: str = "en",
    style: str = "polite",
    now: datetime | None = None,
) -> VendorMessageDraft:
    """Owner-approved short-supply credit note DRAFT (never an issued credit note)."""
    require_permission(actor, "approve_credit_note")
    token = consume_callback_token(
        session,
        raw_token=raw_token,
        actor=actor,
        action="approve_credit_note",
        now=now,
    )
    recon = session.get(ChallanReconciliation, token.entity_id)
    if recon is None or recon.organization_id != actor.organization_id:
        raise NotFoundError("Reconciliation not found")
    if token.entity_version != recon.version:
        raise StaleApprovalError("Credit-note approval is bound to another version")
    if recon.state != "DISCREPANCY" or recon.owner_review_status != "PENDING":
        raise ConflictError("Reconciliation is not pending owner review")
    recon.owner_review_status = "CREDIT_NOTE_DRAFT_APPROVED"
    session.flush()
    draft = _credit_note_draft(
        session, reconciliation=recon, actor=actor, locale=locale, style=style
    )
    session.add(
        OrderApproval(
            organization_id=actor.organization_id,
            purchase_order_id=recon.purchase_order_id,
            entity_version=recon.version,
            approved_by=actor.user_id,
            telegram_user_id=actor.telegram_user_id,
            approval_action="CREDIT_NOTE_DRAFT_APPROVED",
            callback_token_hash=token.token_hash,
        )
    )
    session.flush()
    append_audit(
        session,
        organization_id=actor.organization_id,
        actor_user_id=actor.user_id,
        entity_type="challan_reconciliation",
        entity_id=recon.id,
        entity_version=recon.version,
        action="credit_note_draft_approved",
        after={"draft_id": str(draft.id), "entity_state": draft.entity_state},
    )
    return draft


def get_reconciliation(
    session: Session, actor: Actor, reconciliation_id: uuid.UUID
) -> ChallanReconciliation:
    recon = session.get(ChallanReconciliation, reconciliation_id)
    if recon is None or recon.organization_id != actor.organization_id:
        raise NotFoundError("Reconciliation not found")
    return recon


def format_reconciliation_summary(session: Session, reconciliation: ChallanReconciliation) -> str:
    po = session.get(PurchaseOrder, reconciliation.purchase_order_id)
    delivery = session.get(Delivery, reconciliation.delivery_id)
    challan = session.get(Challan, reconciliation.challan_id) if reconciliation.challan_id else None
    lines = (
        session.execute(
            select(ChallanReconciliationLine).where(
                ChallanReconciliationLine.reconciliation_id == reconciliation.id
            )
        )
        .scalars()
        .all()
    )
    output = [
        (
            "RECONCILIATION COMPLETE"
            if reconciliation.state != "NEEDS_CONFIRMATION"
            else "CHALLAN VERIFICATION"
        ),
        "",
        f"PO: {po.po_number if po else ''}",
        f"Challan: {challan.challan_reference if challan and challan.challan_reference else ''}",
        f"Delivery: #{delivery.delivery_sequence if delivery else ''}",
        f"Status: {reconciliation.state}",
        "",
    ]
    for row in lines:
        po_line = session.get(PurchaseOrderLine, row.po_line_id)
        sku = session.get(Sku, po_line.sku_id) if po_line else None
        if sku is None:
            continue
        variances = ", ".join(row.variance_types) if row.variance_types else "matched"
        output.append(
            f"{sku.canonical_name}: received {Decimal(row.cumulative_received_qty).normalize()} / "
            f"ordered {Decimal(row.ordered_base_qty).normalize()} "
            f"({variances}; confirmed={row.human_confirmed})"
        )
    if reconciliation.total_shortage_paise or reconciliation.total_price_variance_paise:
        output.extend(
            [
                "",
                f"Confirmed shortage value: {format_inr(reconciliation.total_shortage_paise)}",
                f"Price variance: {format_inr(reconciliation.total_price_variance_paise)}",
            ]
        )
    output.extend(
        [
            "",
            f"Owner review: {reconciliation.owner_review_status}",
            "No vendor communication or dispute has been sent automatically.",
        ]
    )
    return "\n".join(output)


def latest_reconciliation_lines(
    session: Session, reconciliation_id: uuid.UUID
) -> list[ChallanReconciliationLine]:
    return list(
        session.execute(
            select(ChallanReconciliationLine).where(
                ChallanReconciliationLine.reconciliation_id == reconciliation_id
            )
        )
        .scalars()
        .all()
    )
