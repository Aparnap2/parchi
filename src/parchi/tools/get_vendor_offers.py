"""Tool 2: deterministic vendor basket comparison (PRD §5.4)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from parchi.config import TaxRegistry, UnitsRegistry, get_tax_registry, get_units_registry
from parchi.domain.money import MoneyError
from parchi.domain.records import RateCardLineRecord, RateCardRecord
from parchi.domain.tax import LandedCostLine, compute_basket_cost, compute_line_landed_cost
from parchi.domain.units import convert_quantity, required_pack_count
from parchi.errors import ValidationError
from parchi.tools.schemas import (
    GetVendorOffersInput,
    GetVendorOffersOutput,
    OfferBasket,
    OfferLine,
    VendorOffer,
)

DEFAULT_STALE_AFTER_DAYS = 14


@dataclass(frozen=True)
class _ChosenLine:
    source: RateCardLineRecord
    pack_count: int
    delivered_base_qty: Decimal
    cost: LandedCostLine


def _line_candidate(
    item_base_qty: Decimal,
    item_unit: str,
    line: RateCardLineRecord,
    *,
    tax_registry: TaxRegistry,
    units_registry: UnitsRegistry,
    inter_state: bool,
) -> tuple[_ChosenLine | None, str | None]:
    """Allocate a pack to a requested quantity; return (chosen, warning)."""
    try:
        requested = convert_quantity(item_base_qty, item_unit, line.pack_base_unit, units_registry)
    except ValidationError as exc:
        return None, f"unit_mismatch:{line.pack_id}:{exc}"
    if requested <= 0:
        return None, "invalid_requested_quantity"
    if line.pack_base_quantity <= 0:
        return None, f"invalid_pack_definition:{line.pack_id}"
    pack_count = required_pack_count(requested, line.pack_base_quantity)
    delivered = line.pack_base_quantity * pack_count
    if line.available_quantity is not None and line.available_quantity < delivered:
        return None, f"insufficient_stock:{line.pack_id}"
    cost = compute_line_landed_cost(
        unit_price_paise=line.unit_price_paise,
        pack_count=pack_count,
        gst_rate_bps=line.gst_rate_bps,
        price_includes_tax=line.price_includes_tax,
        itc_status=line.itc_status,
        tax_registry=tax_registry,
        inter_state=inter_state,
    )
    return (
        _ChosenLine(
            source=line,
            pack_count=pack_count,
            delivered_base_qty=delivered,
            cost=cost,
        ),
        None,
    )


def get_vendor_offers(
    request: GetVendorOffersInput,
    rate_cards: Sequence[RateCardRecord],
    *,
    outlet_state_code: str | None = None,
    tax_registry: TaxRegistry | None = None,
    units_registry: UnitsRegistry | None = None,
    stale_after_days: int = DEFAULT_STALE_AFTER_DAYS,
) -> GetVendorOffersOutput:
    """Compute complete deterministic vendor baskets and landed costs."""
    tax = tax_registry or get_tax_registry()
    units = units_registry or get_units_registry()
    warnings: list[str] = []
    resolution_blocked = False

    # Applicable rate cards for the outlet and delivery date.
    applicable_cards: list[RateCardRecord] = []
    for card in rate_cards:
        if card.outlet_id is not None and card.outlet_id != request.outlet_id:
            continue
        if card.effective_from > request.delivery_date:
            continue
        if card.effective_until is not None and card.effective_until < request.delivery_date:
            continue
        applicable_cards.append(card)

    # Detect unresolved pack ambiguity per requested item using the line catalogue.
    for item in request.items:
        if item.allowed_pack_ids:
            continue
        matching_packs: set[str] = set()
        for card in applicable_cards:
            for line in card.lines:
                if line.sku_id == item.sku_id and (
                    line.valid_until is None or line.valid_until >= request.delivery_date
                ):
                    matching_packs.add(line.pack_id)
        if len(matching_packs) > 1:
            resolution_blocked = True
            warnings.append(
                f"pack_resolution_required:{item.sku_id}:{'|'.join(sorted(matching_packs))}"
            )

    if resolution_blocked:
        return GetVendorOffersOutput(status="needs_pack_resolution", offers=[], warnings=warnings)

    offers: list[VendorOffer] = []
    for card in applicable_cards:
        inter_state = bool(
            card.vendor_state_code
            and outlet_state_code
            and card.vendor_state_code != outlet_state_code
        )
        offer_lines: list[OfferLine] = []
        landed_lines: list[LandedCostLine] = []
        covered_items = 0
        card_warnings: list[str] = []
        is_stale = False
        observed_age_days = (request.delivery_date - card.observed_at.date()).days
        if observed_age_days > stale_after_days or observed_age_days < -1:
            is_stale = True
            card_warnings.append(f"stale_rate_card:{card.vendor_id}")

        for item in request.items:
            item_base_qty = Decimal(str(item.requested_base_qty))
            try:
                # Convert the item's declared base unit to the canonical unit
                # used by the pack definitions (e.g. kg -> g if caller sent kg).
                canonical_qty_unit = units.canonical_unit_for(item.base_unit)
                normalized_item_qty = convert_quantity(
                    item_base_qty, item.base_unit, canonical_qty_unit, units
                )
            except ValidationError as exc:
                warnings.append(f"invalid_unit:{item.sku_id}:{exc}")
                card_warnings.append(f"invalid_unit:{item.sku_id}")
                continue

            candidates: list[RateCardLineRecord] = []
            for line in card.lines:
                if line.sku_id != item.sku_id:
                    continue
                if line.valid_until is not None and line.valid_until < request.delivery_date:
                    is_stale = True
                    card_warnings.append(f"expired_rate:{card.vendor_id}:{line.pack_id}")
                    continue
                if item.allowed_pack_ids and line.pack_id not in item.allowed_pack_ids:
                    continue
                canonical_line_unit = units.canonical_unit_for(line.pack_base_unit)
                if canonical_line_unit != canonical_qty_unit:
                    card_warnings.append(f"unit_mismatch:{item.sku_id}:{line.pack_id}")
                    continue
                candidates.append(line)

            chosen_options: list[_ChosenLine] = []
            for line in candidates:
                try:
                    chosen, warning = _line_candidate(
                        normalized_item_qty,
                        canonical_qty_unit,
                        line,
                        tax_registry=tax,
                        units_registry=units,
                        inter_state=inter_state,
                    )
                except (ValidationError, MoneyError):
                    chosen = None
                    warning = f"invalid_line:{line.pack_id}"
                if warning:
                    card_warnings.append(warning)
                if chosen is not None:
                    chosen_options.append(chosen)

            if not chosen_options:
                continue
            # Deterministic pack choice among explicitly allowed packs: lowest
            # landed cost, then smaller overbuy, then pack id.
            chosen_options.sort(
                key=lambda c: (
                    c.cost.economic_landed_cost_paise,
                    c.delivered_base_qty - normalized_item_qty,
                    c.source.pack_id,
                )
            )
            chosen = chosen_options[0]
            covered_items += 1
            landed_lines.append(chosen.cost)
            offer_lines.append(
                OfferLine(
                    sku_id=item.sku_id,
                    pack_id=chosen.source.pack_id,
                    pack_count=chosen.pack_count,
                    delivered_base_qty=float(chosen.delivered_base_qty),
                    unit_price_paise=chosen.source.unit_price_paise,
                    taxable_value_paise=chosen.cost.taxable_value_paise,
                    gst_rate_bps=chosen.source.gst_rate_bps,
                    itc_status=chosen.source.itc_status,  # type: ignore[arg-type]
                )
            )

        if not offer_lines:
            continue
        basket = compute_basket_cost(
            landed_lines,
            minimum_order_paise=card.minimum_order_paise,
            free_delivery_paise=card.free_delivery_paise,
            delivery_fee_paise=card.delivery_fee_paise,
        )
        covers_all = covered_items == len(request.items)
        for warning in card_warnings:
            warnings.append(warning)
        for warning in basket.warnings:
            warnings.append(warning)
        offers.append(
            VendorOffer(
                vendor_id=card.vendor_id,
                vendor_name=card.vendor_name,
                is_stale=is_stale,
                price_observed_at=card.observed_at,
                covers_all_items=covers_all,
                lines=offer_lines,
                basket=OfferBasket(
                    taxable_total_paise=basket.taxable_total_paise,
                    gst_total_paise=basket.gst_total_paise,
                    recoverable_tax_paise=basket.recoverable_tax_paise,
                    gross_cash_cost_paise=basket.gross_cash_cost_paise,
                    economic_landed_cost_paise=basket.economic_landed_cost_paise,
                    delivery_fee_paise=basket.delivery_fee_paise,
                    minimum_order_met=basket.minimum_order_met,
                    minimum_order_shortfall_paise=basket.minimum_order_shortfall_paise,
                ),
            )
        )

    offers.sort(
        key=lambda offer: (
            not offer.covers_all_items,
            offer.basket.economic_landed_cost_paise,
            offer.basket.gross_cash_cost_paise,
            offer.vendor_name,
            offer.vendor_id,
        )
    )
    unique_warnings = list(dict.fromkeys(warnings))
    if not offers:
        return GetVendorOffersOutput(status="no_offers", offers=[], warnings=unique_warnings)
    return GetVendorOffersOutput(status="ok", offers=offers, warnings=unique_warnings)
