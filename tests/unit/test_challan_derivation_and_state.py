"""Regression tests for bugs uncovered during end-to-end replay verification."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from parchi.domain.records import PackRecord, RateCardLineRecord, RateCardRecord
from parchi.domain.state import (
    PO_MARKED_SHARED_EXTERNALLY,
    PO_PENDING_OWNER_APPROVAL,
    PO_RENDERED_FOR_COPY,
    PO_VENDOR_ACKNOWLEDGED,
    validate_po_transition,
)
from parchi.domain.units import to_base_quantity
from parchi.tools.get_vendor_offers import get_vendor_offers
from parchi.tools.schemas import GetVendorOffersInput, OfferRequestItem


@pytest.mark.unit
def test_twenty_five_kg_converts_to_25000_grams(units_registry) -> None:
    base = to_base_quantity(Decimal("25"), "kg", units_registry)
    assert base.base_unit == "g"
    assert base.quantity == Decimal("25000")


@pytest.mark.unit
@pytest.mark.parametrize(
    "prior_state",
    [PO_RENDERED_FOR_COPY, PO_MARKED_SHARED_EXTERNALLY, PO_VENDOR_ACKNOWLEDGED],
)
def test_post_copy_revision_transitions_back_to_pending_owner_approval(prior_state: str) -> None:
    validate_po_transition(prior_state, PO_PENDING_OWNER_APPROVAL)


@pytest.mark.unit
def test_get_vendor_offers_propagates_unknown_itc_warning(units_registry, tax_registry) -> None:
    _ = PackRecord
    card = RateCardRecord(
        id="rc1",
        vendor_id="v1",
        vendor_name="Test Vendor",
        vendor_state_code="KA",
        outlet_id=None,
        effective_from=date(2026, 12, 1),
        effective_until=None,
        observed_at=datetime(2026, 12, 20, 8, 0, tzinfo=UTC),
        source="test",
        minimum_order_paise=0,
        free_delivery_paise=0,
        delivery_fee_paise=0,
        lines=(
            RateCardLineRecord(
                sku_id="s1",
                pack_id="p1",
                unit_price_paise=10000,
                gst_rate_bps=500,
                price_includes_tax=False,
                itc_status="unknown",
                available_quantity=None,
                valid_until=None,
                pack_label="1 kg",
                pack_base_quantity=Decimal("1000"),
                pack_base_unit="g",
            ),
        ),
    )
    req = GetVendorOffersInput(
        outlet_id="o1",
        delivery_date=date(2026, 12, 27),
        items=[
            OfferRequestItem(
                sku_id="s1",
                requested_base_qty=1000,
                base_unit="g",
                allowed_pack_ids=["p1"],
            )
        ],
    )
    out = get_vendor_offers(
        req,
        [card],
        outlet_state_code="KA",
        tax_registry=tax_registry,
        units_registry=units_registry,
    )
    assert out.status == "ok"
    assert any("itc_status_unknown" in w for w in out.warnings)
