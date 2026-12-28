"""Landed-cost observations, deterministic anomaly detection and review state."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from parchi.config import get_anomaly_config, get_tax_registry
from parchi.db.models import (
    Challan,
    ChallanReconciliation,
    ChallanReconciliationLine,
    Delivery,
    LandedCostAnomalyEvidence,
    LandedCostObservation,
    Outlet,
    PurchaseOrder,
    PurchaseOrderLine,
    Sku,
    SkuPack,
    Vendor,
)
from parchi.domain.landed_cost_anomaly import (
    AnomalyAssessment,
    AnomalyThresholds,
    LandedCostObservationRecord,
    detect_landed_cost_anomaly,
)
from parchi.domain.money import format_inr
from parchi.domain.tax import compute_line_landed_cost, landed_unit_cost_paise
from parchi.errors import AuthorizationError, ConflictError, NotFoundError, ValidationError
from parchi.services.audit import append_audit
from parchi.services.auth import Actor, require_permission
from parchi.services.settlements import ensure_purchase_settlement

PRICE_BASIS_INVOICE_TAX_EXCLUSIVE = "invoice_tax_exclusive"


@dataclass(frozen=True)
class RecordedAnomaly:
    observation: LandedCostObservation
    evidence: LandedCostAnomalyEvidence
    assessment: AnomalyAssessment


def _round_paise(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _to_record(
    row: LandedCostObservation, *, expected_canonical_unit: str
) -> LandedCostObservationRecord:
    return LandedCostObservationRecord(
        observation_id=str(row.id),
        observed_on=row.observed_on,
        sku_id=str(row.sku_id),
        canonical_unit=row.canonical_unit,
        expected_canonical_unit=expected_canonical_unit,
        outlet_id=str(row.outlet_id),
        vendor_id=str(row.vendor_id),
        pack_id=str(row.pack_id),
        pack_base_quantity=Decimal(row.pack_base_quantity),
        pack_base_unit=row.pack_base_unit,
        gst_rate_bps=row.gst_rate_bps,
        itc_status=row.itc_status,
        price_basis=row.price_basis,
        landed_cost_per_unit_paise=row.landed_cost_per_unit_paise,
        confirmed=True,
        source_ref=row.source_ref,
    )


def _assessment_payload(assessment: AnomalyAssessment) -> dict[str, Any]:
    data = asdict(assessment)
    return {key: str(value) if isinstance(value, date) else value for key, value in data.items()}


def record_confirmed_reconciliation_observations(
    session: Session,
    *,
    actor: Actor,
    reconciliation: ChallanReconciliation,
) -> list[RecordedAnomaly]:
    """Persist confirmed line observations and anomaly evidence for one reconciliation.

    This runs inside the reconciliation transaction. It never changes prices,
    rejects deliveries, or creates disputes/credit notes automatically.
    """
    delivery = session.get(Delivery, reconciliation.delivery_id)
    po = session.get(PurchaseOrder, reconciliation.purchase_order_id)
    if delivery is None or po is None:
        return []
    outlet = session.get(Outlet, po.outlet_id)
    vendor = session.get(Vendor, po.vendor_id)
    challan = session.get(Challan, reconciliation.challan_id) if reconciliation.challan_id else None
    if outlet is None or vendor is None:
        return []
    ensure_purchase_settlement(session, actor=actor, purchase_order_id=po.id)

    config = get_anomaly_config()
    tax_registry = get_tax_registry()
    recorded: list[RecordedAnomaly] = []
    lines = (
        session.execute(
            select(ChallanReconciliationLine).where(
                ChallanReconciliationLine.reconciliation_id == reconciliation.id
            )
        )
        .scalars()
        .all()
    )
    for line in lines:
        if not line.human_confirmed:
            continue
        received_base = Decimal(line.received_base_qty)
        if received_base <= 0:
            continue
        po_line = session.get(PurchaseOrderLine, line.po_line_id)
        if po_line is None:
            continue
        sku = session.get(Sku, po_line.sku_id)
        pack = session.get(SkuPack, po_line.pack_id)
        if sku is None or pack is None:
            continue
        pack_base_quantity = Decimal(pack.base_quantity)
        if pack_base_quantity <= 0:
            continue
        source_ref = f"recon:{reconciliation.id}:v{reconciliation.version}:line:{po_line.id}"
        existing = session.execute(
            select(LandedCostObservation).where(
                LandedCostObservation.organization_id == actor.organization_id,
                LandedCostObservation.source_ref == source_ref,
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing_evidence = session.execute(
                select(LandedCostAnomalyEvidence).where(
                    LandedCostAnomalyEvidence.observation_id == existing.id
                )
            ).scalar_one_or_none()
            if existing_evidence is not None:
                recorded.append(
                    RecordedAnomaly(
                        observation=existing,
                        evidence=existing_evidence,
                        assessment=_assessment_from_evidence(existing_evidence),
                    )
                )
            continue

        rate_paise = (
            line.invoice_rate_paise
            if line.invoice_rate_paise is not None
            else line.ordered_rate_paise
        )
        taxable_paise = _round_paise(Decimal(rate_paise) * received_base / pack_base_quantity)
        gst_bps = po_line.gst_rate_bps + (line.gst_variance_bps or 0)
        if gst_bps < 0:
            gst_bps = 0
        line_cost = compute_line_landed_cost(
            unit_price_paise=taxable_paise,
            pack_count=1,
            gst_rate_bps=gst_bps,
            price_includes_tax=False,
            itc_status=po_line.itc_status,
            tax_registry=tax_registry,
        )
        unit_cost = landed_unit_cost_paise(line_cost.economic_landed_cost_paise, received_base)
        observation = LandedCostObservation(
            organization_id=actor.organization_id,
            outlet_id=outlet.id,
            vendor_id=vendor.id,
            sku_id=sku.id,
            pack_id=pack.id,
            purchase_order_id=po.id,
            po_line_id=po_line.id,
            reconciliation_id=reconciliation.id,
            reconciliation_version=reconciliation.version,
            challan_id=challan.id if challan else None,
            delivery_id=delivery.id,
            observed_on=delivery.delivery_date,
            canonical_unit=sku.base_unit,
            pack_base_quantity=pack_base_quantity,
            pack_base_unit=pack.base_unit,
            received_base_qty=received_base,
            invoice_rate_paise=rate_paise,
            taxable_value_paise=taxable_paise,
            gst_rate_bps=gst_bps,
            itc_status=po_line.itc_status,
            price_basis=PRICE_BASIS_INVOICE_TAX_EXCLUSIVE,
            gst_paise=line_cost.gst_paise,
            recoverable_tax_paise=line_cost.recoverable_tax_paise,
            economic_landed_cost_paise=line_cost.economic_landed_cost_paise,
            landed_cost_per_unit_paise=unit_cost,
            source_ref=source_ref,
        )
        session.add(observation)
        session.flush()

        latest_version = (
            select(func.max(ChallanReconciliation.version))
            .where(
                ChallanReconciliation.organization_id == actor.organization_id,
                ChallanReconciliation.delivery_id == LandedCostObservation.delivery_id,
            )
            .correlate(LandedCostObservation)
            .scalar_subquery()
        )
        history_rows = (
            session.execute(
                select(LandedCostObservation)
                .where(
                    LandedCostObservation.organization_id == actor.organization_id,
                    LandedCostObservation.sku_id == sku.id,
                    LandedCostObservation.outlet_id == outlet.id,
                    LandedCostObservation.vendor_id == vendor.id,
                    LandedCostObservation.observed_on < delivery.delivery_date,
                    LandedCostObservation.id != observation.id,
                    LandedCostObservation.reconciliation_version == latest_version,
                )
                .order_by(LandedCostObservation.observed_on, LandedCostObservation.created_at)
            )
            .scalars()
            .all()
        )
        thresholds: AnomalyThresholds = config.thresholds_for(sku.sku_code)
        current_record = _to_record(observation, expected_canonical_unit=sku.base_unit)
        history_records = [
            _to_record(row, expected_canonical_unit=sku.base_unit) for row in history_rows
        ]
        assessment = detect_landed_cost_anomaly(
            current=current_record,
            history=history_records,
            thresholds=thresholds,
            baseline_version=config.baseline_version,
        )
        evidence = LandedCostAnomalyEvidence(
            organization_id=actor.organization_id,
            observation_id=observation.id,
            outlet_id=outlet.id,
            vendor_id=vendor.id,
            sku_id=sku.id,
            baseline_version=assessment.baseline_version,
            anomaly_status=assessment.status,
            review_status="UNREVIEWED" if assessment.requires_review else "NOT_REQUIRED",
            current_landed_cost_per_unit_paise=assessment.current_landed_cost_per_unit_paise,
            baseline_median_paise=assessment.baseline_median_paise,
            baseline_sample_count=assessment.baseline_sample_count,
            absolute_change_paise=assessment.absolute_change_paise,
            percentage_change_bps=assessment.percentage_change_bps,
            threshold_percentage_bps=assessment.threshold_percentage_bps,
            threshold_absolute_paise=assessment.threshold_absolute_paise,
            explanation=assessment.explanation,
            evidence_json={
                **_assessment_payload(assessment),
                "observation": {
                    "observation_id": str(observation.id),
                    "source_ref": observation.source_ref,
                    "observed_on": observation.observed_on.isoformat(),
                    "sku_id": str(sku.id),
                    "sku_code": sku.sku_code,
                    "canonical_unit": observation.canonical_unit,
                    "pack_id": str(pack.id),
                    "pack_label": pack.pack_label,
                    "pack_base_quantity": str(pack_base_quantity),
                    "received_base_qty": str(received_base),
                    "invoice_rate_paise": rate_paise,
                    "gst_rate_bps": gst_bps,
                    "itc_status": observation.itc_status,
                    "price_basis": observation.price_basis,
                    "landed_cost_per_unit_paise": unit_cost,
                },
                "context": {
                    "outlet_id": str(outlet.id),
                    "vendor_id": str(vendor.id),
                    "purchase_order_id": str(po.id),
                    "delivery_id": str(delivery.id),
                    "reconciliation_id": str(reconciliation.id),
                    "reconciliation_version": reconciliation.version,
                    "history_considered": len(history_rows),
                },
            },
        )
        session.add(evidence)
        session.flush()
        if assessment.requires_review:
            append_audit(
                session,
                organization_id=actor.organization_id,
                outlet_id=outlet.id,
                actor_user_id=actor.user_id,
                entity_type="landed_cost_anomaly",
                entity_id=evidence.id,
                entity_version=1,
                action="landed_cost_anomaly_detected",
                after={
                    "observation_id": str(observation.id),
                    "sku_code": sku.sku_code,
                    "vendor_id": str(vendor.id),
                    "anomaly_status": assessment.status,
                    "current_landed_cost_per_unit_paise": (
                        assessment.current_landed_cost_per_unit_paise
                    ),
                    "baseline_median_paise": assessment.baseline_median_paise,
                    "baseline_sample_count": assessment.baseline_sample_count,
                    "baseline_version": assessment.baseline_version,
                    "review_status": evidence.review_status,
                },
                reason=assessment.explanation,
            )
        recorded.append(
            RecordedAnomaly(
                observation=observation,
                evidence=evidence,
                assessment=assessment,
            )
        )
    return recorded


def _assessment_from_evidence(evidence: LandedCostAnomalyEvidence) -> AnomalyAssessment:
    payload = dict(evidence.evidence_json or {})
    return AnomalyAssessment(
        status=evidence.anomaly_status,
        baseline_version=evidence.baseline_version,
        current_landed_cost_per_unit_paise=evidence.current_landed_cost_per_unit_paise,
        baseline_median_paise=evidence.baseline_median_paise,
        baseline_sample_count=evidence.baseline_sample_count,
        absolute_change_paise=evidence.absolute_change_paise,
        percentage_change_bps=evidence.percentage_change_bps,
        threshold_percentage_bps=evidence.threshold_percentage_bps,
        threshold_absolute_paise=evidence.threshold_absolute_paise,
        requires_review=evidence.review_status != "NOT_REQUIRED"
        or evidence.anomaly_status
        in {
            "price_increase",
            "price_decrease",
            "suspicious_low_cost",
            "pack_size_mismatch",
            "canonical_unit_mismatch",
            "incompatible_basis",
        },
        explanation=evidence.explanation,
        excluded_older_than_days=int(payload.get("excluded_older_than_days", 0)),
        excluded_incompatible_basis=int(payload.get("excluded_incompatible_basis", 0)),
        excluded_invalid_pack=int(payload.get("excluded_invalid_pack", 0)),
    )


def _latest_reconciliation_version_expr() -> Any:
    return (
        select(func.max(ChallanReconciliation.version))
        .where(
            ChallanReconciliation.organization_id == LandedCostObservation.organization_id,
            ChallanReconciliation.delivery_id == LandedCostObservation.delivery_id,
        )
        .correlate(LandedCostObservation)
        .scalar_subquery()
    )


def list_anomalies(
    session: Session,
    *,
    actor: Actor,
    outlet_id: uuid.UUID,
    only_unreviewed: bool = True,
) -> list[tuple[LandedCostAnomalyEvidence, LandedCostObservation, Sku, Vendor, Outlet]]:
    require_permission(actor, "review_landed_cost_anomaly")
    outlet = session.get(Outlet, outlet_id)
    if outlet is None or outlet.organization_id != actor.organization_id:
        raise AuthorizationError("Outlet is not available to this organization")
    stmt = (
        select(
            LandedCostAnomalyEvidence,
            LandedCostObservation,
            Sku,
            Vendor,
            Outlet,
        )
        .join(
            LandedCostObservation,
            LandedCostObservation.id == LandedCostAnomalyEvidence.observation_id,
        )
        .join(Sku, Sku.id == LandedCostAnomalyEvidence.sku_id)
        .join(Vendor, Vendor.id == LandedCostAnomalyEvidence.vendor_id)
        .join(Outlet, Outlet.id == LandedCostAnomalyEvidence.outlet_id)
        .where(
            LandedCostAnomalyEvidence.organization_id == actor.organization_id,
            LandedCostAnomalyEvidence.outlet_id == outlet_id,
            LandedCostAnomalyEvidence.review_status != "NOT_REQUIRED",
            LandedCostObservation.reconciliation_version == _latest_reconciliation_version_expr(),
        )
        .order_by(LandedCostAnomalyEvidence.created_at.desc())
    )
    if only_unreviewed:
        stmt = stmt.where(LandedCostAnomalyEvidence.review_status == "UNREVIEWED")
    return [tuple(row) for row in session.execute(stmt).all()]  # type: ignore[misc]


def format_anomaly_warnings(session: Session, reconciliation: ChallanReconciliation) -> str | None:
    rows = session.execute(
        select(LandedCostAnomalyEvidence, LandedCostObservation, Sku, Vendor)
        .join(
            LandedCostObservation,
            LandedCostObservation.id == LandedCostAnomalyEvidence.observation_id,
        )
        .join(Sku, Sku.id == LandedCostAnomalyEvidence.sku_id)
        .join(Vendor, Vendor.id == LandedCostAnomalyEvidence.vendor_id)
        .where(
            LandedCostObservation.reconciliation_id == reconciliation.id,
            LandedCostObservation.reconciliation_version == reconciliation.version,
            LandedCostAnomalyEvidence.review_status == "UNREVIEWED",
        )
        .order_by(LandedCostAnomalyEvidence.created_at, LandedCostAnomalyEvidence.id)
    ).all()
    if not rows:
        return None
    lines = [
        "LANDED-COST ANOMALY WARNINGS (review only; no price, invoice or dispute changed)",
        "",
    ]
    for evidence, _observation, sku, vendor in rows:
        lines.append(
            f"- {sku.sku_code} ({sku.canonical_name}) from {vendor.vendor_name}: "
            f"{evidence.anomaly_status} — {evidence.explanation}"
        )
    lines.append("")
    lines.append("Use /anomalies and /review_anomaly <note> after checking the invoice.")
    return "\n".join(lines)


def format_anomalies_list(
    rows: list[tuple[LandedCostAnomalyEvidence, LandedCostObservation, Sku, Vendor, Outlet]],
) -> str:
    if not rows:
        return "No unreviewed landed-cost anomalies for this outlet."
    lines = ["LANDED-COST ANOMALIES", ""]
    for evidence, observation, sku, vendor, _outlet in rows:
        current = format_inr(evidence.current_landed_cost_per_unit_paise)
        median = (
            format_inr(evidence.baseline_median_paise)
            if evidence.baseline_median_paise is not None
            else "n/a"
        )
        lines.append(
            f"- {str(evidence.id)[:8]} | {observation.observed_on.isoformat()} | "
            f"{sku.sku_code} {vendor.vendor_name} | {evidence.anomaly_status} | "
            f"current {current}/{observation.canonical_unit} vs median {median} "
            f"({evidence.baseline_sample_count} obs) | {evidence.review_status}"
        )
        lines.append(f"  {evidence.explanation}")
    lines.append("")
    lines.append("Use /review_anomaly <note> to acknowledge the latest unreviewed anomaly.")
    return "\n".join(lines)


def review_latest_anomaly(
    session: Session,
    *,
    actor: Actor,
    outlet: Outlet,
    note: str,
) -> LandedCostAnomalyEvidence:
    require_permission(actor, "review_landed_cost_anomaly")
    cleaned = note.strip()
    if not cleaned:
        raise ValidationError("A review note is required")
    if len(cleaned) > 500:
        raise ValidationError("Review note must be 500 characters or fewer")
    evidence = (
        session.execute(
            select(LandedCostAnomalyEvidence)
            .join(
                LandedCostObservation,
                LandedCostObservation.id == LandedCostAnomalyEvidence.observation_id,
            )
            .where(
                LandedCostAnomalyEvidence.organization_id == actor.organization_id,
                LandedCostAnomalyEvidence.outlet_id == outlet.id,
                LandedCostAnomalyEvidence.review_status == "UNREVIEWED",
                LandedCostObservation.reconciliation_version
                == _latest_reconciliation_version_expr(),
            )
            .order_by(
                LandedCostAnomalyEvidence.created_at.desc(),
                LandedCostAnomalyEvidence.id.desc(),
            )
            .limit(1)
            .with_for_update(of=LandedCostAnomalyEvidence)
        )
        .scalars()
        .first()
    )
    return _mark_reviewed(
        session, actor=actor, evidence=evidence, outlet_id=outlet.id, note=cleaned
    )


def review_anomaly_by_prefix(
    session: Session,
    *,
    actor: Actor,
    outlet: Outlet,
    prefix: str,
    note: str,
) -> LandedCostAnomalyEvidence:
    require_permission(actor, "review_landed_cost_anomaly")
    cleaned = note.strip()
    if not cleaned:
        raise ValidationError("A review note is required")
    if len(cleaned) > 500:
        raise ValidationError("Review note must be 500 characters or fewer")
    rows = (
        session.execute(
            select(LandedCostAnomalyEvidence)
            .join(
                LandedCostObservation,
                LandedCostObservation.id == LandedCostAnomalyEvidence.observation_id,
            )
            .where(
                LandedCostAnomalyEvidence.organization_id == actor.organization_id,
                LandedCostAnomalyEvidence.outlet_id == outlet.id,
                LandedCostAnomalyEvidence.review_status == "UNREVIEWED",
                LandedCostObservation.reconciliation_version
                == _latest_reconciliation_version_expr(),
            )
        )
        .scalars()
        .all()
    )
    matches = [row for row in rows if str(row.id).startswith(prefix)]
    if len(matches) != 1:
        raise NotFoundError("Select one anomaly by its unique id prefix")
    evidence = session.execute(
        select(LandedCostAnomalyEvidence)
        .where(LandedCostAnomalyEvidence.id == matches[0].id)
        .with_for_update()
    ).scalar_one()
    return _mark_reviewed(
        session, actor=actor, evidence=evidence, outlet_id=outlet.id, note=cleaned
    )


def _mark_reviewed(
    session: Session,
    *,
    actor: Actor,
    evidence: LandedCostAnomalyEvidence | None,
    outlet_id: uuid.UUID,
    note: str,
) -> LandedCostAnomalyEvidence:
    if evidence is None:
        raise NotFoundError("No unreviewed landed-cost anomaly found for this outlet")
    if evidence.review_status != "UNREVIEWED":
        raise ConflictError("Anomaly is already reviewed or does not require review")
    before = {
        "review_status": evidence.review_status,
        "review_note": evidence.review_note,
    }
    evidence.review_status = "REVIEWED"
    evidence.reviewed_by = actor.user_id
    evidence.reviewed_at = datetime.now(UTC)
    evidence.review_note = note
    session.flush()
    append_audit(
        session,
        organization_id=actor.organization_id,
        outlet_id=outlet_id,
        actor_user_id=actor.user_id,
        entity_type="landed_cost_anomaly",
        entity_id=evidence.id,
        entity_version=1,
        action="landed_cost_anomaly_reviewed",
        before=before,
        after={
            "review_status": evidence.review_status,
            "review_note": evidence.review_note,
            "anomaly_status": evidence.anomaly_status,
        },
        reason=note,
    )
    return evidence


def outlet_for_anomaly_session(session: Session, actor: Actor, outlet_id: uuid.UUID) -> Outlet:
    outlet = session.get(Outlet, outlet_id)
    if outlet is None or outlet.organization_id != actor.organization_id:
        raise AuthorizationError("Outlet is not available to this organization")
    return outlet
