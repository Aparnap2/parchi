from __future__ import annotations

from parchi.tools.draft_vendor_message import (
    PO_APPROVED_STATE,
    VendorMessageEntity,
    VendorMessageLine,
    draft_vendor_message,
)
from parchi.tools.schemas import DraftVendorMessageInput

LINES = (
    VendorMessageLine(
        item_name="Onion", quantity_text="12 kg", rate_text="₹30/kg", amount_text="₹360"
    ),
    VendorMessageLine(
        item_name="Paneer", quantity_text="8 kg", rate_text="₹260/kg", amount_text="₹2,080"
    ),
)


def _entity(**overrides: object) -> VendorMessageEntity:
    data: dict[str, object] = {
        "entity_id": "po_001",
        "purpose": "purchase_order",
        "state": PO_APPROVED_STATE,
        "version": 4,
        "approved_version": 4,
        "approval_actor_role": "owner",
        "vendor_name": "Sharma Fresh",
        "outlet_name": "Lakeview Kitchen",
        "reference": "LK-20261227-001",
        "delivery_date": "27-Dec-2026",
        "delivery_slot": "06:00 AM - 08:00 AM",
        "lines": LINES,
        "total_paise": 352000,
    }
    data.update(overrides)
    return VendorMessageEntity(**data)  # type: ignore[arg-type]


def _request(**overrides: object) -> DraftVendorMessageInput:
    data: dict[str, object] = {
        "purpose": "purchase_order",
        "entity_id": "po_001",
        "locale": "en",
        "style": "concise",
    }
    data.update(overrides)
    return DraftVendorMessageInput(**data)  # type: ignore[arg-type]


def test_approved_po_generates_copy_ready_draft() -> None:
    out = draft_vendor_message(_request(), _entity(), draft_id="draft_001")
    assert out.status == "drafted"
    assert out.telegram_text is not None
    assert "VENDOR ORDER DRAFT" in out.telegram_text
    assert "Sharma Fresh" in out.telegram_text
    assert "Lakeview Kitchen" in out.telegram_text
    assert "1. Onion - 12 kg @ ₹30/kg = ₹360" in out.telegram_text
    assert "Reference: LK-20261227-001" in out.telegram_text
    assert "Total payable: ₹3,520" in out.telegram_text
    assert "Owner approved." in out.telegram_text
    assert "External communication not yet confirmed." in out.telegram_text
    assert out.external_send_performed is False
    assert out.requires_manual_external_action is True
    assert out.approved_version == 4
    assert out.draft_id == "draft_001"
    assert out.copy_text_value is not None
    assert len(out.copy_text_value) <= 256


def test_long_draft_uses_reference_for_copy_button() -> None:
    long_lines = tuple(
        VendorMessageLine(item_name=f"Item number {i} long description", quantity_text="10 kg")
        for i in range(1, 20)
    )
    out = draft_vendor_message(_request(), _entity(lines=long_lines))
    assert out.status == "drafted"
    assert out.telegram_text is not None
    assert len(out.telegram_text) > 256
    assert out.copy_text_value == "LK-20261227-001"


def test_stale_version_blocks_draft() -> None:
    out = draft_vendor_message(_request(), _entity(version=5, approved_version=4))
    assert out.status == "stale_approval"
    assert out.telegram_text is None
    assert out.draft_id is None


def test_unapproved_entity_blocked() -> None:
    out = draft_vendor_message(
        _request(), _entity(approved_version=None, state="PENDING_OWNER_APPROVAL")
    )
    assert out.status == "blocked_not_approved"


def test_non_owner_approval_blocked() -> None:
    out = draft_vendor_message(_request(), _entity(approval_actor_role="head_chef"))
    assert out.status == "blocked_not_approved"


def test_wrong_state_blocked() -> None:
    out = draft_vendor_message(_request(), _entity(state="PENDING_OWNER_APPROVAL"))
    assert out.status == "blocked_not_approved"


def test_invalid_entity_or_mismatch() -> None:
    out_none = draft_vendor_message(_request(), None)
    assert out_none.status == "invalid_entity"
    out_mismatch = draft_vendor_message(_request(entity_id="po_other"), _entity())
    assert out_mismatch.status == "invalid_entity"
    out_purpose = draft_vendor_message(_request(purpose="short_supply_credit_note"), _entity())
    assert out_purpose.status == "invalid_entity"


def test_credit_note_draft_requires_owner_approved_reconciliation() -> None:
    pending = _entity(
        purpose="short_supply_credit_note",
        state="DISCREPANCY_OPEN",
        challan_reference="SF-1288",
        discrepancy_summary=("Onion short by 2 kg (value ₹60)",),
        evidence_references=("Original challan image", "Staff-confirmed quantity"),
    )
    blocked = draft_vendor_message(
        _request(purpose="short_supply_credit_note"), pending, draft_id="draft_002"
    )
    assert blocked.status == "blocked_not_approved"

    approved = _entity(
        purpose="short_supply_credit_note",
        state="CREDIT_NOTE_APPROVED",
        challan_reference="SF-1288",
        discrepancy_summary=("Onion short by 2 kg (value ₹60)",),
        evidence_references=("Original challan image", "Staff-confirmed quantity"),
        total_paise=6000,
    )
    out = draft_vendor_message(
        _request(purpose="short_supply_credit_note", locale="hi_en", style="polite"),
        approved,
        draft_id="draft_002",
    )
    assert out.status == "drafted"
    assert out.telegram_text is not None
    assert "NOT AN ISSUED CREDIT NOTE" in out.telegram_text
    assert "No dispute has been submitted." in out.telegram_text
    assert "Onion short by 2 kg" in out.telegram_text
    assert "Namaste Sharma Fresh ji," in out.telegram_text
    assert out.draft_id == "draft_002"


def test_locales_and_styles_render() -> None:
    for locale in ("en", "hi_en", "bn_en"):
        for style in ("concise", "polite"):
            out = draft_vendor_message(
                _request(locale=locale, style=style), _entity(), draft_id="d1"
            )
            assert out.status == "drafted"
            assert out.telegram_text and "SHARMA" not in out.telegram_text
            assert "Sharma Fresh" in out.telegram_text
