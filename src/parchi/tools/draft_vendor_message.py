"""Tool 5: deterministic copy-ready vendor message drafts (PRD §5.7).

The draft never communicates externally. It is rendered only from an approved,
version-bound snapshot and always states that manual external action is
pending and no vendor acknowledgement exists.
"""

from __future__ import annotations

from dataclasses import dataclass

from parchi.domain.money import format_inr
from parchi.tools.schemas import DraftVendorMessageInput, DraftVendorMessageOutput

PO_APPROVED_STATE = "APPROVED"
CREDIT_NOTE_APPROVED_STATE = "CREDIT_NOTE_APPROVED"
MAX_COPY_TEXT_LENGTH = 256


@dataclass(frozen=True)
class VendorMessageLine:
    item_name: str
    quantity_text: str
    rate_text: str | None = None
    amount_text: str | None = None


@dataclass(frozen=True)
class VendorMessageEntity:
    entity_id: str
    purpose: str
    state: str
    version: int
    approved_version: int | None
    approval_actor_role: str | None
    vendor_name: str
    outlet_name: str
    reference: str
    delivery_date: str | None
    delivery_slot: str | None
    lines: tuple[VendorMessageLine, ...]
    discrepancy_summary: tuple[str, ...] = ()
    evidence_references: tuple[str, ...] = ()
    total_paise: int | None = None
    challan_reference: str | None = None


def _copy_value(full_text: str, reference: str) -> str:
    if len(full_text) <= MAX_COPY_TEXT_LENGTH:
        return full_text
    return reference[:MAX_COPY_TEXT_LENGTH]


def _render_purchase_order(
    entity: VendorMessageEntity,
    *,
    locale: str,
    style: str,
) -> str:
    labels = {
        "en": {
            "title": "VENDOR ORDER DRAFT",
            "vendor": "Vendor",
            "outlet": "Outlet",
            "delivery": "Delivery required",
            "order": "Order",
            "reference": "Reference",
            "total": "Total payable",
            "closing": "Please confirm availability, final quantity and delivery timing.",
            "status": "STATUS:\nOwner approved.\nExternal communication not yet confirmed.",
            "greeting": f"Hello {entity.vendor_name},",
            "thanks": "Thank you.",
        },
        "hi_en": {
            "title": "VENDOR ORDER DRAFT",
            "vendor": "Vendor",
            "outlet": "Outlet",
            "delivery": "Delivery required",
            "order": "Order",
            "reference": "Reference",
            "total": "Total payable",
            "closing": (
                "Kripya availability, final quantity aur delivery timing confirm kar dijiye."
            ),
            "status": "STATUS:\nOwner approved.\nExternal communication not yet confirmed.",
            "greeting": f"Namaste {entity.vendor_name} ji,",
            "thanks": "Dhanyavaad.",
        },
        "bn_en": {
            "title": "VENDOR ORDER DRAFT",
            "vendor": "Vendor",
            "outlet": "Outlet",
            "delivery": "Delivery required",
            "order": "Order",
            "reference": "Reference",
            "total": "Total payable",
            "closing": "Ektu availability, final quantity ar delivery timing confirm korben.",
            "status": "STATUS:\nOwner approved.\nExternal communication not yet confirmed.",
            "greeting": f"Namaskar {entity.vendor_name},",
            "thanks": "Dhonnobaad.",
        },
    }[locale]
    lines = [labels["title"], ""]
    if style == "polite":
        lines.extend([labels["greeting"], ""])
    lines.extend(
        [
            f"{labels['vendor']}: {entity.vendor_name}",
            f"{labels['outlet']}: {entity.outlet_name}",
        ]
    )
    delivery = entity.delivery_date or "TBC"
    if entity.delivery_slot:
        delivery = f"{delivery} | {entity.delivery_slot}"
    lines.extend([f"{labels['delivery']}: {delivery}", "", f"{labels['order']}:", ""])
    for index, line in enumerate(entity.lines, start=1):
        detail = f" - {line.quantity_text}"
        if line.rate_text:
            detail += f" @ {line.rate_text}"
        if line.amount_text:
            detail += f" = {line.amount_text}"
        lines.append(f"{index}. {line.item_name}{detail}")
    lines.extend(["", f"{labels['reference']}: {entity.reference}"])
    if entity.total_paise is not None:
        lines.append(f"{labels['total']}: {format_inr(entity.total_paise)}")
    lines.extend(["", labels["closing"]])
    if style == "polite":
        lines.append(labels["thanks"])
    lines.extend(["", labels["status"]])
    return "\n".join(lines).strip()


def _render_credit_note(
    entity: VendorMessageEntity,
    *,
    locale: str,
    style: str,
) -> str:
    labels = {
        "en": {
            "title": "SHORT-SUPPLY CLAIM DRAFT (NOT AN ISSUED CREDIT NOTE)",
            "vendor": "Vendor",
            "outlet": "Outlet",
            "reference": "PO reference",
            "challan": "Challan reference",
            "findings": "Confirmed discrepancies",
            "evidence": "Evidence",
            "total": "Claim value",
            "closing": "Please review these findings and advise on a credit note.",
            "status": (
                "STATUS:\nOwner approved draft.\nNo dispute has been submitted.\n"
                "External communication not yet confirmed."
            ),
            "greeting": f"Hello {entity.vendor_name},",
            "thanks": "Thank you.",
        },
        "hi_en": {
            "title": "SHORT-SUPPLY CLAIM DRAFT (NOT AN ISSUED CREDIT NOTE)",
            "vendor": "Vendor",
            "outlet": "Outlet",
            "reference": "PO reference",
            "challan": "Challan reference",
            "findings": "Confirmed discrepancies",
            "evidence": "Evidence",
            "total": "Claim value",
            "closing": "Kripya in findings ko review karke credit note par apna jawab dijiye.",
            "status": (
                "STATUS:\nOwner approved draft.\nNo dispute has been submitted.\n"
                "External communication not yet confirmed."
            ),
            "greeting": f"Namaste {entity.vendor_name} ji,",
            "thanks": "Dhanyavaad.",
        },
        "bn_en": {
            "title": "SHORT-SUPPLY CLAIM DRAFT (NOT AN ISSUED CREDIT NOTE)",
            "vendor": "Vendor",
            "outlet": "Outlet",
            "reference": "PO reference",
            "challan": "Challan reference",
            "findings": "Confirmed discrepancies",
            "evidence": "Evidence",
            "total": "Claim value",
            "closing": "Ektu findings gulo dekhe credit note niye janaben.",
            "status": (
                "STATUS:\nOwner approved draft.\nNo dispute has been submitted.\n"
                "External communication not yet confirmed."
            ),
            "greeting": f"Namaskar {entity.vendor_name},",
            "thanks": "Dhonnobaad.",
        },
    }[locale]
    lines = [labels["title"], ""]
    if style == "polite":
        lines.extend([labels["greeting"], ""])
    lines.extend(
        [
            f"{labels['vendor']}: {entity.vendor_name}",
            f"{labels['outlet']}: {entity.outlet_name}",
            f"{labels['reference']}: {entity.reference}",
        ]
    )
    if entity.challan_reference:
        lines.append(f"{labels['challan']}: {entity.challan_reference}")
    lines.extend(["", f"{labels['findings']}:"])
    if entity.discrepancy_summary:
        for finding in entity.discrepancy_summary:
            lines.append(f"- {finding}")
    else:
        for line in entity.lines:
            lines.append(f"- {line.item_name}: {line.quantity_text}")
    if entity.evidence_references:
        lines.extend(["", f"{labels['evidence']}:"])
        for evidence in entity.evidence_references:
            lines.append(f"- {evidence}")
    if entity.total_paise is not None:
        lines.extend(["", f"{labels['total']}: {format_inr(entity.total_paise)}"])
    lines.extend(["", labels["closing"]])
    if style == "polite":
        lines.append(labels["thanks"])
    lines.extend(["", labels["status"]])
    return "\n".join(lines).strip()


def draft_vendor_message(
    request: DraftVendorMessageInput,
    entity: VendorMessageEntity | None,
    *,
    draft_id: str | None = None,
) -> DraftVendorMessageOutput:
    """Render a copy-ready draft only from an owner-approved, current version."""
    if (
        entity is None
        or entity.entity_id != request.entity_id
        or entity.purpose != request.purpose
    ):
        return DraftVendorMessageOutput(
            status="invalid_entity",
            telegram_text=None,
            copy_text_value=None,
            approved_version=None,
            draft_id=None,
        )

    if entity.approved_version is None:
        return DraftVendorMessageOutput(
            status="blocked_not_approved",
            telegram_text=None,
            copy_text_value=None,
            approved_version=None,
            draft_id=None,
        )
    if entity.version != entity.approved_version:
        return DraftVendorMessageOutput(
            status="stale_approval",
            telegram_text=None,
            copy_text_value=None,
            approved_version=entity.approved_version,
            draft_id=None,
        )
    if entity.approval_actor_role != "owner":
        return DraftVendorMessageOutput(
            status="blocked_not_approved",
            telegram_text=None,
            copy_text_value=None,
            approved_version=entity.approved_version,
            draft_id=None,
        )

    if request.purpose == "purchase_order":
        if entity.state != PO_APPROVED_STATE:
            return DraftVendorMessageOutput(
                status="blocked_not_approved",
                telegram_text=None,
                copy_text_value=None,
                approved_version=entity.approved_version,
                draft_id=None,
            )
        text = _render_purchase_order(entity, locale=request.locale, style=request.style)
    else:
        if entity.state != CREDIT_NOTE_APPROVED_STATE:
            return DraftVendorMessageOutput(
                status="blocked_not_approved",
                telegram_text=None,
                copy_text_value=None,
                approved_version=entity.approved_version,
                draft_id=None,
            )
        text = _render_credit_note(entity, locale=request.locale, style=request.style)

    return DraftVendorMessageOutput(
        status="drafted",
        telegram_text=text,
        copy_text_value=_copy_value(text, entity.reference),
        approved_version=entity.approved_version,
        draft_id=draft_id,
    )
