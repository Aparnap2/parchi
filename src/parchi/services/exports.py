"""Canonical accounting, POS, variance and audit exports (PRD §7.4, FR-73..77)."""

from __future__ import annotations

import csv
import io
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from parchi.config import get_settings, resolve_path
from parchi.db.models import (
    AuditEvent,
    Challan,
    ChallanReconciliation,
    ChallanReconciliationLine,
    Delivery,
    ExportJob,
    Outlet,
    PurchaseOrder,
    PurchaseOrderLine,
    Sku,
    SkuPack,
    Vendor,
)
from parchi.errors import AuthorizationError, NotFoundError, ValidationError
from parchi.services.auth import Actor, require_permission

POS_HEADERS = [
    "DocumentDate",
    "DocumentType",
    "OutletCode",
    "SupplierName",
    "SupplierGSTIN",
    "InvoiceNo",
    "InvoiceDate",
    "POReference",
    "ChallanReference",
    "ItemCode",
    "ItemName",
    "HSNCode",
    "Quantity",
    "Unit",
    "PackLabel",
    "Rate",
    "TaxableValue",
    "CGSTRate",
    "CGSTAmount",
    "SGSTRate",
    "SGSTAmount",
    "IGSTRate",
    "IGSTAmount",
    "TotalAmount",
    "ITCStatus",
    "RecoverableTaxAmount",
    "Currency",
]
VARIANCE_HEADERS = [
    "Outlet",
    "Vendor",
    "POReference",
    "ChallanReference",
    "DeliverySequence",
    "SKUCode",
    "ItemName",
    "OrderedQuantity",
    "CumulativeReceivedQuantity",
    "RemainingQuantity",
    "VarianceQuantity",
    "OrderedRate",
    "InvoiceRate",
    "PriceVariance",
    "VarianceType",
    "ConfirmationStatus",
    "OwnerReviewStatus",
]
ACCOUNTING_SCHEMA_VERSION = "1.0"


@dataclass(frozen=True)
class ExportPayload:
    filename: str
    content: str
    content_type: str
    row_count: int


_CSV_DANGEROUS_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe(value: Any) -> Any:
    """Neutralize OWASP CSV formula injection on untrusted text cells."""
    if not isinstance(value, str):
        return value
    if not value:
        return value
    if value[0] in _CSV_DANGEROUS_PREFIXES:
        # Preserve legitimate negative numbers (e.g. "-2.50" quantity/price variance).
        if value[0] == "-":
            try:
                Decimal(value)
                return value
            except ArithmeticError:
                pass
        return f"'{value}"
    return value


def _inr(paise: int) -> str:
    value = (Decimal(paise) / Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{value:.2f}"


def _qty(value: Decimal) -> str:
    return (
        f"{Decimal(value).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP):f}".rstrip(
            "0"
        ).rstrip(".")
        or "0"
    )


def load_export_profile(profile_id: str = "default") -> dict[str, Any]:
    settings = get_settings()
    path = resolve_path(settings.configs_dir) / "export_profiles" / f"{profile_id}.yaml"
    if not path.exists():
        raise ValidationError(f"Unknown export profile: {profile_id!r}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("columns"), list):
        raise ValidationError("Export profile must define ordered columns")
    return raw


def _round_paise(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _split_gst(taxable_paise: int, gst_bps: int, *, interstate: bool) -> tuple[int, int, int]:
    total_gst = _round_paise(Decimal(taxable_paise) * Decimal(gst_bps) / Decimal(10000))
    if interstate:
        return 0, 0, total_gst
    cgst = total_gst // 2
    sgst = total_gst - cgst
    return cgst, sgst, 0


def _recoverable_tax(gst_paise: int, itc_status: str) -> int:
    if itc_status == "eligible":
        return gst_paise
    if itc_status == "partial":
        return _round_paise(Decimal(gst_paise) * Decimal("0.5"))
    # Unknown ITC is never treated as recoverable (FR-47).
    return 0


@dataclass(frozen=True)
class ConfirmedExportFact:
    delivery_date: date
    outlet: Outlet
    vendor: Vendor
    po: PurchaseOrder
    po_line: PurchaseOrderLine
    pack: SkuPack | None
    sku: Sku
    delivery: Delivery
    challan: Challan
    recon: ChallanReconciliation
    recon_line: ChallanReconciliationLine
    received_pack: SkuPack | None


def _latest_reconciliations(
    session: Session, organization_id: uuid.UUID, period_start: date, period_end: date
) -> list[ChallanReconciliation]:
    recons = (
        session.execute(
            select(ChallanReconciliation)
            .join(Delivery, Delivery.id == ChallanReconciliation.delivery_id)
            .where(
                ChallanReconciliation.organization_id == organization_id,
                Delivery.delivery_date >= period_start,
                Delivery.delivery_date <= period_end,
            )
            .order_by(
                Delivery.delivery_date, Delivery.delivery_sequence, ChallanReconciliation.version
            )
        )
        .scalars()
        .all()
    )
    latest: dict[uuid.UUID, ChallanReconciliation] = {}
    for recon in recons:
        latest[recon.delivery_id] = recon
    return list(latest.values())


def _confirmed_facts(
    session: Session,
    *,
    organization_id: uuid.UUID,
    period_start: date,
    period_end: date,
    outlet_id: uuid.UUID | None = None,
) -> list[ConfirmedExportFact]:
    facts: list[ConfirmedExportFact] = []
    for recon in _latest_reconciliations(session, organization_id, period_start, period_end):
        delivery = session.get(Delivery, recon.delivery_id)
        if delivery is None:
            continue
        po = session.get(PurchaseOrder, recon.purchase_order_id)
        outlet = session.get(Outlet, po.outlet_id) if po else None
        vendor = session.get(Vendor, po.vendor_id) if po else None
        challan = session.get(Challan, recon.challan_id) if recon.challan_id else None
        if po is None or outlet is None or vendor is None or challan is None:
            continue
        if outlet_id is not None and outlet.id != outlet_id:
            continue
        if recon.state == "NEEDS_CONFIRMATION":
            continue
        for line in (
            session.execute(
                select(ChallanReconciliationLine)
                .where(ChallanReconciliationLine.reconciliation_id == recon.id)
                .order_by(ChallanReconciliationLine.po_line_id)
            )
            .scalars()
            .all()
        ):
            if not line.human_confirmed:
                continue
            po_line = session.get(PurchaseOrderLine, line.po_line_id)
            if po_line is None:
                continue
            pack = session.get(SkuPack, po_line.pack_id)
            sku = session.get(Sku, po_line.sku_id)
            if sku is None:
                continue
            facts.append(
                ConfirmedExportFact(
                    delivery_date=delivery.delivery_date,
                    outlet=outlet,
                    vendor=vendor,
                    po=po,
                    po_line=po_line,
                    pack=pack,
                    sku=sku,
                    delivery=delivery,
                    challan=challan,
                    recon=recon,
                    recon_line=line,
                    received_pack=pack,
                )
            )
    facts.sort(key=lambda f: (f.delivery_date, f.outlet.name, f.vendor.vendor_name, f.sku.sku_code))
    return facts


def export_pos_purchase_import_csv(
    session: Session,
    *,
    actor: Actor,
    outlet_id: uuid.UUID,
    period_start: date,
    period_end: date,
    profile_id: str = "default",
) -> ExportPayload:
    """Export A: confirmed purchase-invoice facts mapped to configurable POS columns."""
    require_permission(actor, "export_purchase_data")
    profile = load_export_profile(profile_id)
    columns = profile["columns"]
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow([column["header"] for column in columns])
    rows = 0
    for fact in _confirmed_facts(
        session,
        organization_id=actor.organization_id,
        period_start=period_start,
        period_end=period_end,
        outlet_id=outlet_id,
    ):
        # Only actual invoice facts enter invoice exports. A delivery without
        # an invoice reference is not silently relabelled as an invoice.
        if not fact.challan.invoice_reference:
            continue
        line = fact.recon_line
        pack_base = Decimal(fact.pack.base_quantity) if fact.pack else Decimal(1)
        rate_paise = (
            line.invoice_rate_paise
            if line.invoice_rate_paise is not None
            else line.ordered_rate_paise
        )
        received_base = Decimal(line.received_base_qty)
        taxable_paise = _round_paise(Decimal(rate_paise) * received_base / pack_base)
        gst_bps = fact.po_line.gst_rate_bps + (line.gst_variance_bps or 0)
        interstate = (
            fact.vendor.state_code
            and fact.outlet.state_code
            and (fact.vendor.state_code != fact.outlet.state_code)
        )
        cgst, sgst, igst = _split_gst(taxable_paise, gst_bps, interstate=bool(interstate))
        total = taxable_paise + cgst + sgst + igst
        total_gst = cgst + sgst + igst
        recoverable = _recoverable_tax(total_gst, fact.po_line.itc_status)
        row = {
            "document_date": fact.delivery.delivery_date.isoformat(),
            "document_type": "purchase_invoice",
            "outlet_code": (fact.outlet.gstin or fact.outlet.name.upper().replace(" ", "_"))[:32],
            "supplier_name": fact.vendor.vendor_name,
            "supplier_gstin": fact.vendor.gstin or "",
            "invoice_number": fact.challan.invoice_reference,
            "invoice_date": fact.delivery.delivery_date.isoformat(),
            "po_reference": fact.po.po_number,
            "challan_reference": fact.challan.challan_reference or "",
            "item_code": fact.sku.sku_code,
            "item_name": fact.sku.canonical_name,
            "hsn_code": fact.sku.hsn_code or "",
            "quantity": _qty(received_base),
            "unit": fact.pack.base_unit if fact.pack else fact.sku.base_unit,
            "pack_label": fact.pack.pack_label if fact.pack else "",
            "rate": _inr(rate_paise),
            "taxable_value": _inr(taxable_paise),
            "cgst_rate": f"{Decimal(gst_bps) / 200:.2f}",
            "cgst_amount": _inr(cgst),
            "sgst_rate": f"{Decimal(gst_bps) / 200:.2f}",
            "sgst_amount": _inr(sgst),
            "igst_rate": f"{Decimal(gst_bps) / 100:.2f}",
            "igst_amount": _inr(igst),
            "total_amount": _inr(total),
            "itc_status": fact.po_line.itc_status,
            "recoverable_tax_amount": _inr(recoverable),
            "currency": fact.po.currency,
        }
        writer.writerow([_csv_safe(row.get(str(column["field"]), "")) for column in columns])
        rows += 1
    return ExportPayload(
        filename=f"pos_purchase_import_{period_start.isoformat()}_{period_end.isoformat()}.csv",
        content=output.getvalue(),
        content_type="text/csv; charset=utf-8",
        row_count=rows,
    )


def export_accounting_purchase_json(
    session: Session,
    *,
    actor: Actor,
    outlet_id: uuid.UUID,
    period_start: date,
    period_end: date,
) -> ExportPayload:
    """Export B: versioned accounting JSON with confirmed invoice facts only."""
    require_permission(actor, "export_purchase_data")
    facts = [
        fact
        for fact in _confirmed_facts(
            session,
            organization_id=actor.organization_id,
            period_start=period_start,
            period_end=period_end,
            outlet_id=outlet_id,
        )
        if fact.challan.invoice_reference
    ]
    documents: list[dict[str, Any]] = []
    by_delivery: dict[uuid.UUID, list[ConfirmedExportFact]] = {}
    for fact in facts:
        by_delivery.setdefault(fact.delivery.id, []).append(fact)
    for group in by_delivery.values():
        first = group[0]
        lines_payload: list[dict[str, Any]] = []
        total_taxable = 0
        total_gst = 0
        total_gross = 0
        total_economic = 0
        for fact in group:
            line = fact.recon_line
            pack_base = Decimal(fact.pack.base_quantity) if fact.pack else Decimal(1)
            rate_paise = (
                line.invoice_rate_paise
                if line.invoice_rate_paise is not None
                else line.ordered_rate_paise
            )
            received_base = Decimal(line.received_base_qty)
            taxable = _round_paise(Decimal(rate_paise) * received_base / pack_base)
            gst_bps = fact.po_line.gst_rate_bps + (line.gst_variance_bps or 0)
            interstate = bool(
                fact.vendor.state_code
                and fact.outlet.state_code
                and fact.vendor.state_code != fact.outlet.state_code
            )
            cgst, sgst, igst = _split_gst(taxable, gst_bps, interstate=interstate)
            gst_total = cgst + sgst + igst
            gross = taxable + gst_total
            recoverable = _recoverable_tax(gst_total, fact.po_line.itc_status)
            economic = gross - recoverable
            total_taxable += taxable
            total_gst += gst_total
            total_gross += gross
            total_economic += economic
            lines_payload.append(
                {
                    "po_line_id": str(fact.po_line.id),
                    "sku_id": str(fact.sku.id),
                    "sku_code": fact.sku.sku_code,
                    "name": fact.sku.canonical_name,
                    "quantity": float(received_base),
                    "unit": fact.pack.base_unit if fact.pack else fact.sku.base_unit,
                    "taxable_value_paise": taxable,
                    "cgst_paise": cgst,
                    "sgst_paise": sgst,
                    "igst_paise": igst,
                    "itc_status": fact.po_line.itc_status,
                    "recoverable_tax_paise": recoverable,
                    "invoice_rate_paise": line.invoice_rate_paise,
                    "ordered_rate_paise": line.ordered_rate_paise,
                }
            )
        documents.append(
            {
                "schema_version": ACCOUNTING_SCHEMA_VERSION,
                "document_type": "purchase_invoice",
                "currency": "INR",
                "organization_id": str(actor.organization_id),
                "outlet_id": str(first.outlet.id),
                "business_date": first.delivery.delivery_date.isoformat(),
                "supplier": {
                    "vendor_id": str(first.vendor.id),
                    "name": first.vendor.vendor_name,
                    "gstin": first.vendor.gstin,
                    "state_code": first.vendor.state_code,
                },
                "purchase_order": {
                    "id": str(first.po.id),
                    "po_number": first.po.po_number,
                    "version": first.po.version,
                    "approved_version": first.po.approved_version,
                    "approved_by": str(first.po.approved_by) if first.po.approved_by else None,
                    "approved_at": (
                        first.po.approved_at.isoformat() if first.po.approved_at else None
                    ),
                },
                "invoice": {
                    "invoice_number": first.challan.invoice_reference,
                    "invoice_date": first.delivery.delivery_date.isoformat(),
                    "challan_reference": first.challan.challan_reference,
                    "delivery_sequence": first.delivery.delivery_sequence,
                },
                "lines": lines_payload,
                "totals": {
                    "taxable_value_paise": total_taxable,
                    "gst_total_paise": total_gst,
                    "gross_cash_cost_paise": total_gross,
                    "economic_landed_cost_paise": total_economic,
                },
                "reconciliation": {
                    "status": first.recon.state.lower(),
                    "reconciliation_id": str(first.recon.id),
                    "version": first.recon.version,
                    "shortage_value_paise": first.recon.total_shortage_paise,
                    "price_variance_paise": first.recon.total_price_variance_paise,
                    "owner_review_status": first.recon.owner_review_status,
                },
            }
        )
    payload = {
        "schema_version": ACCOUNTING_SCHEMA_VERSION,
        "export_type": "accounting_purchase",
        "generated_from": "confirmed_delivery_reconciliations",
        "purchase_orders_are_not_invoices": True,
        "documents": documents,
    }
    return ExportPayload(
        filename=f"accounting_purchase_{period_start.isoformat()}_{period_end.isoformat()}.json",
        content=json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        content_type="application/json; charset=utf-8",
        row_count=len(documents),
    )


def export_challan_variance_csv(
    session: Session,
    *,
    actor: Actor,
    outlet_id: uuid.UUID | None,
    period_start: date,
    period_end: date,
) -> ExportPayload:
    """Export C: variance view including unconfirmed lines, clearly labelled."""
    require_permission(actor, "export_purchase_data")
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(VARIANCE_HEADERS)
    rows = 0
    for recon in _latest_reconciliations(session, actor.organization_id, period_start, period_end):
        delivery = session.get(Delivery, recon.delivery_id)
        po = session.get(PurchaseOrder, recon.purchase_order_id)
        outlet = session.get(Outlet, po.outlet_id) if po else None
        vendor = session.get(Vendor, po.vendor_id) if po else None
        challan = session.get(Challan, recon.challan_id) if recon.challan_id else None
        if delivery is None or po is None or outlet is None or vendor is None:
            continue
        if outlet_id is not None and outlet.id != outlet_id:
            continue
        for line in (
            session.execute(
                select(ChallanReconciliationLine)
                .where(ChallanReconciliationLine.reconciliation_id == recon.id)
                .order_by(ChallanReconciliationLine.po_line_id)
            )
            .scalars()
            .all()
        ):
            po_line = session.get(PurchaseOrderLine, line.po_line_id)
            sku = session.get(Sku, po_line.sku_id) if po_line else None
            if sku is None:
                continue
            writer.writerow(
                [
                    _csv_safe(cell)
                    for cell in (
                        outlet.name,
                        vendor.vendor_name,
                        po.po_number,
                        challan.challan_reference if challan and challan.challan_reference else "",
                        delivery.delivery_sequence,
                        sku.sku_code,
                        sku.canonical_name,
                        _qty(Decimal(line.ordered_base_qty)),
                        _qty(Decimal(line.cumulative_received_qty)),
                        _qty(Decimal(line.remaining_qty)),
                        _qty(Decimal(line.quantity_variance)),
                        _inr(line.ordered_rate_paise),
                        _inr(line.invoice_rate_paise)
                        if line.invoice_rate_paise is not None
                        else "",
                        _inr(line.price_variance_paise),
                        "|".join(line.variance_types),
                        "CONFIRMED" if line.human_confirmed else "UNCONFIRMED",
                        recon.owner_review_status,
                    )
                ]
            )
            rows += 1
    return ExportPayload(
        filename=f"challan_variance_{period_start.isoformat()}_{period_end.isoformat()}.csv",
        content=output.getvalue(),
        content_type="text/csv; charset=utf-8",
        row_count=rows,
    )


def export_audit_events_jsonl(
    session: Session,
    *,
    actor: Actor,
    period_start: date,
    period_end: date,
) -> ExportPayload:
    """Export D: append-only audit trail as independent JSON lines."""
    require_permission(actor, "export_purchase_data")
    start = datetime(period_start.year, period_start.month, period_start.day, tzinfo=UTC)
    end = datetime(period_end.year, period_end.month, period_end.day, 23, 59, 59, tzinfo=UTC)
    events = (
        session.execute(
            select(AuditEvent)
            .where(
                AuditEvent.organization_id == actor.organization_id,
                AuditEvent.created_at >= start,
                AuditEvent.created_at <= end,
            )
            .order_by(AuditEvent.created_at, AuditEvent.id)
        )
        .scalars()
        .all()
    )
    lines: list[str] = []
    for event in events:
        lines.append(
            json.dumps(
                {
                    "event_id": str(event.id),
                    "organization_id": str(event.organization_id),
                    "actor_user_id": str(event.actor_user_id) if event.actor_user_id else None,
                    "action": event.action.upper(),
                    "entity_type": event.entity_type,
                    "entity_id": str(event.entity_id),
                    "entity_version": event.entity_version,
                    "timestamp": event.created_at.isoformat(),
                    "telegram_update_id": event.telegram_update_id,
                    "details": {
                        "before": event.before_json,
                        "after": event.after_json,
                        "reason": event.reason,
                    },
                },
                sort_keys=True,
                ensure_ascii=False,
            )
        )
    return ExportPayload(
        filename=f"audit_events_{period_start.isoformat()}_{period_end.isoformat()}.jsonl",
        content="\n".join(lines) + ("\n" if lines else ""),
        content_type="application/x-ndjson; charset=utf-8",
        row_count=len(lines),
    )


def export_monthly_pack(
    session: Session,
    *,
    actor: Actor,
    outlet_id: uuid.UUID,
    period_start: date,
    period_end: date,
    output_dir: Path,
) -> list[ExportJob]:
    """Generate all four exports and persist export job metadata."""
    require_permission(actor, "export_purchase_data")
    outlet = session.get(Outlet, outlet_id)
    if outlet is None or outlet.organization_id != actor.organization_id:
        raise AuthorizationError("Outlet is not available to this organization")
    output_dir.mkdir(parents=True, exist_ok=True)
    payloads: list[tuple[str, ExportPayload]] = [
        (
            "pos_purchase_import",
            export_pos_purchase_import_csv(
                session,
                actor=actor,
                outlet_id=outlet_id,
                period_start=period_start,
                period_end=period_end,
            ),
        ),
        (
            "accounting_purchase",
            export_accounting_purchase_json(
                session,
                actor=actor,
                outlet_id=outlet_id,
                period_start=period_start,
                period_end=period_end,
            ),
        ),
        (
            "challan_variance",
            export_challan_variance_csv(
                session,
                actor=actor,
                outlet_id=outlet_id,
                period_start=period_start,
                period_end=period_end,
            ),
        ),
        (
            "audit_events",
            export_audit_events_jsonl(
                session,
                actor=actor,
                period_start=period_start,
                period_end=period_end,
            ),
        ),
    ]
    jobs: list[ExportJob] = []
    for export_type, payload in payloads:
        path = output_dir / payload.filename
        path.write_text(payload.content, encoding="utf-8")
        job = ExportJob(
            organization_id=actor.organization_id,
            outlet_id=outlet_id,
            export_type=export_type,
            period_start=period_start,
            period_end=period_end,
            status="COMPLETED",
            storage_key=str(path),
            row_count=payload.row_count,
            requested_by=actor.user_id,
            payload_meta={
                "filename": payload.filename,
                "content_type": payload.content_type,
                "schema_version": ACCOUNTING_SCHEMA_VERSION,
                "profile": "default" if export_type == "pos_purchase_import" else None,
            },
        )
        session.add(job)
        jobs.append(job)
    session.flush()
    return jobs


def find_export_job(session: Session, actor: Actor, job_id: uuid.UUID) -> ExportJob:
    job = session.get(ExportJob, job_id)
    if job is None or job.organization_id != actor.organization_id:
        raise NotFoundError("Export job not found")
    return job
