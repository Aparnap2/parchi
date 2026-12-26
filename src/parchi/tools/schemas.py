"""Typed, versioned tool contracts (PRD §5).

Every object forbids additional properties so model/tool payloads that drift
from the frozen contracts are rejected before execution. Wire quantity fields
are JSON numbers; they are converted to Decimal immediately at the boundary.
Monetary fields are integer paise.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CONTRACT_VERSION = "1.0"

Language = Literal["en", "hi_en", "bn_en", "mixed"]
ItcStatus = Literal["eligible", "ineligible", "partial", "unknown"]
BaseUnit = Literal["g", "kg", "ml", "l", "each", "bundle", "dozen", "pack"]
PackItcStatus = Literal["eligible", "ineligible", "partial", "unknown"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------------------------------------------------------------------------
# Tool 1: resolve_sku_alias
# ---------------------------------------------------------------------------


class RequestedQuantity(StrictModel):
    value: float = Field(gt=0)
    unit: BaseUnit


class ResolveSkuAliasInput(StrictModel):
    query_text: str = Field(min_length=1, max_length=240)
    language: Language
    expected_category: str | None = None
    requested_quantity: RequestedQuantity | None = None
    pack_hint: str | None = None


class SkuCandidate(StrictModel):
    sku_id: str
    pack_id: str
    display_name: str
    pack_label: str
    match_score: float = Field(ge=0, le=1)
    reason: str | None = None


class SelectedSkuPack(StrictModel):
    sku_id: str
    pack_id: str
    display_name: str
    base_unit: str


class ResolveSkuAliasOutput(StrictModel):
    status: Literal["resolved", "ambiguous_sku", "ambiguous_pack", "not_found", "invalid_quantity"]
    selected: SelectedSkuPack | None
    candidates: list[SkuCandidate]
    clarification_question: str | None


# ---------------------------------------------------------------------------
# Tool 2: get_vendor_offers
# ---------------------------------------------------------------------------


class OfferRequestItem(StrictModel):
    sku_id: str
    requested_base_qty: float = Field(gt=0)
    base_unit: str
    allowed_pack_ids: list[str] | None = None


class GetVendorOffersInput(StrictModel):
    outlet_id: str
    delivery_date: date
    delivery_slot: str | None = None
    basket_mode: Literal["same_vendor", "allow_split"] = "same_vendor"
    items: list[OfferRequestItem] = Field(min_length=1)


class OfferLine(StrictModel):
    sku_id: str
    pack_id: str
    pack_count: int = Field(ge=1)
    delivered_base_qty: float
    unit_price_paise: int = Field(ge=0)
    taxable_value_paise: int
    gst_rate_bps: int
    itc_status: PackItcStatus


class OfferBasket(StrictModel):
    taxable_total_paise: int
    gst_total_paise: int
    recoverable_tax_paise: int
    gross_cash_cost_paise: int
    economic_landed_cost_paise: int
    delivery_fee_paise: int
    minimum_order_met: bool
    minimum_order_shortfall_paise: int = Field(ge=0)


class VendorOffer(StrictModel):
    vendor_id: str
    vendor_name: str
    is_stale: bool
    price_observed_at: datetime | None = None
    covers_all_items: bool
    lines: list[OfferLine]
    basket: OfferBasket


class GetVendorOffersOutput(StrictModel):
    status: Literal["ok", "needs_pack_resolution", "no_offers"]
    offers: list[VendorOffer]
    warnings: list[str]


# ---------------------------------------------------------------------------
# Tool 3: simulate_dish_margin
# ---------------------------------------------------------------------------


class DishIngredientInput(StrictModel):
    sku_id: str
    quantity_per_portion: float = Field(gt=0)
    unit: str


class SimulateDishMarginInput(StrictModel):
    dish_name: str
    menu_price_paise: int = Field(ge=0)
    menu_price_includes_tax: bool
    output_tax_rate_bps: int = Field(default=0, ge=0)
    discount_paise: int = Field(default=0, ge=0)
    ingredients: list[DishIngredientInput] = Field(min_length=1)
    food_cost_target_pct: float | None = Field(default=None, ge=0, le=100)


class DishMarginBreakdownLine(StrictModel):
    sku_id: str
    quantity_per_portion: float
    unit_cost_paise: int
    ingredient_cost_paise: int


class SimulateDishMarginOutput(StrictModel):
    status: Literal["ok", "missing_cost", "invalid_unit"]
    dish_name: str
    ingredient_cost_paise: int | None
    net_selling_price_paise: int | None
    food_cost_pct: float | None
    ingredient_gross_profit_paise: int | None
    breakdown: list[DishMarginBreakdownLine]


# ---------------------------------------------------------------------------
# Tool 4: reconcile_challan
# ---------------------------------------------------------------------------


VarianceType = Literal[
    "short", "excess", "price_mismatch", "gst_mismatch", "unit_mismatch", "unconfirmed"
]


class ReconcileLineInput(StrictModel):
    po_line_id: str
    received_pack_id: str
    pack_count: float = Field(ge=0)
    loose_base_qty: float = Field(default=0, ge=0)
    invoice_unit_rate_paise: int | None = Field(default=None, ge=0)
    invoice_gst_rate_bps: int | None = Field(default=None, ge=0)
    evidence_confidence: float = Field(ge=0, le=1)
    human_confirmed: bool
    source_line_text: str | None = None


class ReconcileChallanInput(StrictModel):
    purchase_order_id: str
    delivery_id: str
    challan_reference: str
    invoice_reference: str | None = None
    delivery_is_final: bool
    lines: list[ReconcileLineInput]


class ReconcileLineOutput(StrictModel):
    po_line_id: str
    ordered_base_qty: float
    current_delivery_qty: float
    cumulative_received_qty: float
    remaining_qty: float
    quantity_variance: float
    price_variance_paise: int
    variance_type: list[VarianceType]


class ReconcileChallanOutput(StrictModel):
    status: Literal["matched", "discrepancy", "partial_delivery", "needs_confirmation", "blocked"]
    reconciliation_id: str
    lines: list[ReconcileLineOutput]
    owner_review_required: bool
    can_propose_credit_note_request: bool


# ---------------------------------------------------------------------------
# Tool 5: draft_vendor_message
# ---------------------------------------------------------------------------


class DraftVendorMessageInput(StrictModel):
    purpose: Literal["purchase_order", "short_supply_credit_note"]
    entity_id: str
    locale: Literal["en", "hi_en", "bn_en"]
    style: Literal["concise", "polite"]


class DraftVendorMessageOutput(StrictModel):
    status: Literal["drafted", "blocked_not_approved", "stale_approval", "invalid_entity"]
    telegram_text: str | None
    copy_text_value: str | None = Field(default=None, max_length=256)
    requires_manual_external_action: Literal[True] = True
    external_send_performed: Literal[False] = False
    approved_version: int | None
    draft_id: str | None


TOOL_CONTRACTS: dict[str, tuple[type[BaseModel], type[BaseModel]]] = {
    "resolve_sku_alias": (ResolveSkuAliasInput, ResolveSkuAliasOutput),
    "get_vendor_offers": (GetVendorOffersInput, GetVendorOffersOutput),
    "simulate_dish_margin": (SimulateDishMarginInput, SimulateDishMarginOutput),
    "reconcile_challan": (ReconcileChallanInput, ReconcileChallanOutput),
    "draft_vendor_message": (DraftVendorMessageInput, DraftVendorMessageOutput),
}
