from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from parchi.domain.records import RateCardLineRecord, RateCardRecord
from parchi.tools.get_vendor_offers import get_vendor_offers
from parchi.tools.schemas import GetVendorOffersInput, OfferRequestItem

DELIVERY_DATE = date(2026, 12, 27)


def _observed(day: int) -> datetime:
    return datetime(2026, 12, day, 10, 0, tzinfo=UTC)


def _line(
    *,
    sku_id: str,
    pack_id: str,
    price: int,
    pack_label: str,
    pack_qty: Decimal,
    pack_unit: str,
    gst_bps: int = 0,
    inclusive: bool = False,
    itc: str = "ineligible",
    available: Decimal | None = None,
    valid_until: date | None = None,
) -> RateCardLineRecord:
    return RateCardLineRecord(
        sku_id=sku_id,
        pack_id=pack_id,
        unit_price_paise=price,
        gst_rate_bps=gst_bps,
        price_includes_tax=inclusive,
        itc_status=itc,
        available_quantity=available,
        valid_until=valid_until,
        pack_label=pack_label,
        pack_base_quantity=pack_qty,
        pack_base_unit=pack_unit,
    )


ONION = _line(
    sku_id="sku_onion",
    pack_id="pack_onion_1kg",
    price=3000,
    pack_label="1 kg",
    pack_qty=Decimal("1000"),
    pack_unit="g",
)
OIL_5L = _line(
    sku_id="sku_oil",
    pack_id="pack_oil_5l",
    price=71000,
    pack_label="5 L Jar",
    pack_qty=Decimal("5000"),
    pack_unit="ml",
    gst_bps=500,
    itc="ineligible",
)
OIL_15L = _line(
    sku_id="sku_oil",
    pack_id="pack_oil_15l",
    price=210000,
    pack_label="15 L Tin",
    pack_qty=Decimal("15000"),
    pack_unit="ml",
    gst_bps=500,
    itc="eligible",
)


def _cards() -> list[RateCardRecord]:
    sharma = RateCardRecord(
        id="card_sharma",
        vendor_id="vendor_sharma",
        vendor_name="Sharma Fresh",
        vendor_state_code="KA",
        outlet_id=None,
        effective_from=date(2026, 12, 20),
        effective_until=date(2027, 1, 31),
        observed_at=_observed(26),
        source="fixture",
        minimum_order_paise=50000,
        free_delivery_paise=100000,
        delivery_fee_paise=5000,
        lines=(ONION, OIL_5L),
    )
    city_oil = _line(
        sku_id="sku_oil",
        pack_id="pack_oil_5l",
        price=70000,
        pack_label="5 L Jar",
        pack_qty=Decimal("5000"),
        pack_unit="ml",
        gst_bps=500,
        itc="eligible",
    )
    city_onion = _line(
        sku_id="sku_onion",
        pack_id="pack_onion_1kg",
        price=2900,
        pack_label="1 kg",
        pack_qty=Decimal("1000"),
        pack_unit="g",
    )
    city = RateCardRecord(
        id="card_city",
        vendor_id="vendor_city",
        vendor_name="City Wholesale",
        vendor_state_code="MH",
        outlet_id="outlet_lakeview",
        effective_from=date(2026, 12, 1),
        effective_until=None,
        observed_at=_observed(1),  # older than 14 days -> stale
        source="fixture",
        minimum_order_paise=0,
        free_delivery_paise=0,
        delivery_fee_paise=0,
        lines=(city_onion, city_oil, OIL_15L),
    )
    return [sharma, city]


def test_ambiguous_pack_blocks_pricing(tax_registry, units_registry) -> None:
    request = GetVendorOffersInput(
        outlet_id="outlet_lakeview",
        delivery_date=DELIVERY_DATE,
        items=[OfferRequestItem(sku_id="sku_oil", requested_base_qty=5000, base_unit="ml")],
    )
    out = get_vendor_offers(
        request,
        _cards(),
        outlet_state_code="KA",
        tax_registry=tax_registry,
        units_registry=units_registry,
    )
    assert out.status == "needs_pack_resolution"
    assert out.offers == []
    assert any("pack_resolution_required:sku_oil" in w for w in out.warnings)


def test_complete_basket_comparison_and_stale_flag(tax_registry, units_registry) -> None:
    request = GetVendorOffersInput(
        outlet_id="outlet_lakeview",
        delivery_date=DELIVERY_DATE,
        items=[
            OfferRequestItem(
                sku_id="sku_onion",
                requested_base_qty=6000,
                base_unit="g",
                allowed_pack_ids=["pack_onion_1kg"],
            ),
            OfferRequestItem(
                sku_id="sku_oil",
                requested_base_qty=5000,
                base_unit="ml",
                allowed_pack_ids=["pack_oil_5l"],
            ),
        ],
    )
    out = get_vendor_offers(
        request,
        _cards(),
        outlet_state_code="KA",
        tax_registry=tax_registry,
        units_registry=units_registry,
    )
    assert out.status == "ok"
    assert len(out.offers) == 2
    city, sharma = out.offers[0], out.offers[1]
    assert city.vendor_id == "vendor_city"
    assert sharma.vendor_id == "vendor_sharma"
    assert sharma.is_stale is False
    assert city.is_stale is True
    assert sharma.covers_all_items is True
    assert city.covers_all_items is True
    assert sharma.basket.taxable_total_paise == 6 * 3000 + 71000
    assert sharma.basket.gst_total_paise == 3550
    assert sharma.basket.recoverable_tax_paise == 0
    assert sharma.basket.delivery_fee_paise == 5000  # below ₹1000 free-delivery threshold
    assert sharma.basket.gross_cash_cost_paise == 6 * 3000 + 71000 + 3550 + 5000
    assert sharma.basket.minimum_order_met is True
    city_basket = city.basket
    assert city_basket.taxable_total_paise == 6 * 2900 + 70000
    assert city_basket.gst_total_paise == 3500
    assert city_basket.recoverable_tax_paise == 3500
    assert city_basket.economic_landed_cost_paise == 6 * 2900 + 70000
    assert city_basket.delivery_fee_paise == 0
    # City is cheaper on economic landed cost and is ordered first.
    assert city.basket.economic_landed_cost_paise < sharma.basket.economic_landed_cost_paise
    assert city.lines[0].delivered_base_qty == 6000.0


def test_free_delivery_threshold_applies_after_pack_allocation(
    tax_registry, units_registry
) -> None:
    request = GetVendorOffersInput(
        outlet_id="outlet_lakeview",
        delivery_date=DELIVERY_DATE,
        items=[
            OfferRequestItem(
                sku_id="sku_oil",
                requested_base_qty=15000,
                base_unit="ml",
                allowed_pack_ids=["pack_oil_5l"],
            )
        ],
    )
    out = get_vendor_offers(
        request,
        _cards(),
        outlet_state_code="KA",
        tax_registry=tax_registry,
        units_registry=units_registry,
    )
    sharma = next(o for o in out.offers if o.vendor_id == "vendor_sharma")
    assert sharma.lines[0].pack_count == 3
    assert sharma.basket.delivery_fee_paise == 0  # 3 x 710 = 2130 >= 1000 threshold
    assert sharma.basket.taxable_total_paise == 213000


def test_unit_conversion_inside_offer_tool(tax_registry, units_registry) -> None:
    request = GetVendorOffersInput(
        outlet_id="outlet_lakeview",
        delivery_date=DELIVERY_DATE,
        items=[
            OfferRequestItem(
                sku_id="sku_onion",
                requested_base_qty=12,
                base_unit="kg",
                allowed_pack_ids=["pack_onion_1kg"],
            )
        ],
    )
    out = get_vendor_offers(
        request,
        _cards(),
        outlet_state_code="KA",
        tax_registry=tax_registry,
        units_registry=units_registry,
    )
    sharma = next(o for o in out.offers if o.vendor_id == "vendor_sharma")
    assert sharma.lines[0].pack_count == 12
    assert sharma.lines[0].delivered_base_qty == 12000.0


def test_insufficient_stock_not_shown_as_complete(tax_registry, units_registry) -> None:
    limited = RateCardRecord(
        id="card_limited",
        vendor_id="vendor_limited",
        vendor_name="Limited Stock",
        vendor_state_code="KA",
        outlet_id=None,
        effective_from=date(2026, 12, 20),
        effective_until=None,
        observed_at=_observed(26),
        source="fixture",
        minimum_order_paise=0,
        free_delivery_paise=0,
        delivery_fee_paise=0,
        lines=(
            _line(
                sku_id="sku_onion",
                pack_id="pack_onion_1kg",
                price=2500,
                pack_label="1 kg",
                pack_qty=Decimal("1000"),
                pack_unit="g",
                available=Decimal("5000"),
            ),
            OIL_5L,
        ),
    )
    request = GetVendorOffersInput(
        outlet_id="outlet_lakeview",
        delivery_date=DELIVERY_DATE,
        items=[
            OfferRequestItem(
                sku_id="sku_onion",
                requested_base_qty=12000,
                base_unit="g",
                allowed_pack_ids=["pack_onion_1kg"],
            ),
            OfferRequestItem(
                sku_id="sku_oil",
                requested_base_qty=5000,
                base_unit="ml",
                allowed_pack_ids=["pack_oil_5l"],
            ),
        ],
    )
    out = get_vendor_offers(
        request,
        [limited],
        outlet_state_code="KA",
        tax_registry=tax_registry,
        units_registry=units_registry,
    )
    assert out.status == "ok"
    offer = out.offers[0]
    assert offer.covers_all_items is False
    assert [line.sku_id for line in offer.lines] == ["sku_oil"]
    assert any("insufficient_stock" in w for w in out.warnings)


def test_expired_rate_is_not_used_and_marks_stale(tax_registry, units_registry) -> None:
    expired = _line(
        sku_id="sku_onion",
        pack_id="pack_onion_1kg",
        price=2800,
        pack_label="1 kg",
        pack_qty=Decimal("1000"),
        pack_unit="g",
        valid_until=date(2026, 12, 25),
    )
    card = RateCardRecord(
        id="card_expired",
        vendor_id="vendor_expired",
        vendor_name="Expired Rates",
        vendor_state_code="KA",
        outlet_id=None,
        effective_from=date(2026, 12, 1),
        effective_until=None,
        observed_at=_observed(26),
        source="fixture",
        minimum_order_paise=0,
        free_delivery_paise=0,
        delivery_fee_paise=0,
        lines=(expired,),
    )
    request = GetVendorOffersInput(
        outlet_id="outlet_lakeview",
        delivery_date=DELIVERY_DATE,
        items=[OfferRequestItem(sku_id="sku_onion", requested_base_qty=1000, base_unit="g")],
    )
    out = get_vendor_offers(
        request,
        [card],
        outlet_state_code="KA",
        tax_registry=tax_registry,
        units_registry=units_registry,
    )
    assert out.status == "no_offers"
    assert out.offers == []


def test_no_offers_for_unknown_sku(tax_registry, units_registry) -> None:
    request = GetVendorOffersInput(
        outlet_id="outlet_lakeview",
        delivery_date=DELIVERY_DATE,
        items=[OfferRequestItem(sku_id="sku_missing", requested_base_qty=1, base_unit="g")],
    )
    out = get_vendor_offers(
        request,
        _cards(),
        outlet_state_code="KA",
        tax_registry=tax_registry,
        units_registry=units_registry,
    )
    assert out.status == "no_offers"
    assert out.offers == []


def test_outlet_specific_rate_card_filter(tax_registry, units_registry) -> None:
    request = GetVendorOffersInput(
        outlet_id="outlet_other",
        delivery_date=DELIVERY_DATE,
        items=[
            OfferRequestItem(
                sku_id="sku_oil",
                requested_base_qty=5000,
                base_unit="ml",
                allowed_pack_ids=["pack_oil_5l"],
            )
        ],
    )
    out = get_vendor_offers(
        request,
        _cards(),
        outlet_state_code="KA",
        tax_registry=tax_registry,
        units_registry=units_registry,
    )
    assert {o.vendor_id for o in out.offers} == {"vendor_sharma"}
