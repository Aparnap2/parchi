"""Pure deterministic landed-cost anomaly detection.

This module performs no I/O and makes no business mutations. It compares one
confirmed landed-cost observation against a trailing median for the same
SKU / canonical unit / outlet / vendor / tax basis context and returns an
explicit comparison explanation. It never changes prices, rejects invoices or
creates disputes.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

BASIS_POINTS = Decimal("10000")
SUSPICIOUS_LOW = "suspicious_low_cost"
PRICE_INCREASE = "price_increase"
PRICE_DECREASE = "price_decrease"
NORMAL = "normal"
INSUFFICIENT_DATA = "insufficient_data"
INCOMPATIBLE_BASIS = "incompatible_basis"
PACK_SIZE_MISMATCH = "pack_size_mismatch"
CANONICAL_UNIT_MISMATCH = "canonical_unit_mismatch"

ANOMALY_STATUSES: Final[tuple[str, ...]] = (
    NORMAL,
    PRICE_INCREASE,
    PRICE_DECREASE,
    SUSPICIOUS_LOW,
    INSUFFICIENT_DATA,
    INCOMPATIBLE_BASIS,
    PACK_SIZE_MISMATCH,
    CANONICAL_UNIT_MISMATCH,
)
REVIEW_REQUIRED_STATUSES: Final[frozenset[str]] = frozenset(
    {
        PRICE_INCREASE,
        PRICE_DECREASE,
        SUSPICIOUS_LOW,
        PACK_SIZE_MISMATCH,
        CANONICAL_UNIT_MISMATCH,
        INCOMPATIBLE_BASIS,
    }
)


@dataclass(frozen=True)
class AnomalyThresholds:
    percentage_threshold_bps: int = 2500
    minimum_observations: int = 3
    baseline_window: int = 12
    max_baseline_age_days: int = 90
    suspicious_low_fraction_bps: int = 2000
    absolute_threshold_paise: int | None = None


@dataclass(frozen=True)
class LandedCostObservationRecord:
    observation_id: str
    observed_on: date
    sku_id: str
    canonical_unit: str
    expected_canonical_unit: str
    outlet_id: str
    vendor_id: str
    pack_id: str
    pack_base_quantity: Decimal
    pack_base_unit: str
    gst_rate_bps: int
    itc_status: str
    price_basis: str
    landed_cost_per_unit_paise: int
    confirmed: bool = True
    source_ref: str = ""


@dataclass(frozen=True)
class AnomalyAssessment:
    status: str
    baseline_version: str
    current_landed_cost_per_unit_paise: int
    baseline_median_paise: int | None
    baseline_sample_count: int
    absolute_change_paise: int | None
    percentage_change_bps: int | None
    threshold_percentage_bps: int
    threshold_absolute_paise: int | None
    requires_review: bool
    explanation: str
    excluded_older_than_days: int = 0
    excluded_incompatible_basis: int = 0
    excluded_invalid_pack: int = 0


def _round_half_up(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _median(values: Sequence[int]) -> int:
    ordered = sorted(values)
    count = len(ordered)
    middle = count // 2
    if count % 2 == 1:
        return ordered[middle]
    return _round_half_up(Decimal(ordered[middle - 1] + ordered[middle]) / Decimal(2))


def _format_percent(bps: int) -> str:
    pct = (Decimal(bps) / Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{pct}%"


def _format_inr(paise: int) -> str:
    rupees = (Decimal(paise) / Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"₹{rupees}"


def detect_landed_cost_anomaly(
    *,
    current: LandedCostObservationRecord,
    history: Sequence[LandedCostObservationRecord],
    thresholds: AnomalyThresholds,
    baseline_version: str,
) -> AnomalyAssessment:
    """Compare ``current`` with compatible trailing history deterministically."""
    current_cost = current.landed_cost_per_unit_paise

    def result(
        status: str,
        explanation: str,
        *,
        median: int | None = None,
        sample_count: int = 0,
        delta: int | None = None,
        pct_bps: int | None = None,
        excluded_old: int = 0,
        excluded_basis: int = 0,
        excluded_pack: int = 0,
    ) -> AnomalyAssessment:
        return AnomalyAssessment(
            status=status,
            baseline_version=baseline_version,
            current_landed_cost_per_unit_paise=current_cost,
            baseline_median_paise=median,
            baseline_sample_count=sample_count,
            absolute_change_paise=delta,
            percentage_change_bps=pct_bps,
            threshold_percentage_bps=thresholds.percentage_threshold_bps,
            threshold_absolute_paise=thresholds.absolute_threshold_paise,
            requires_review=status in REVIEW_REQUIRED_STATUSES,
            explanation=explanation,
            excluded_older_than_days=excluded_old,
            excluded_incompatible_basis=excluded_basis,
            excluded_invalid_pack=excluded_pack,
        )

    if (
        current.canonical_unit != current.expected_canonical_unit
        or current.pack_base_unit != current.canonical_unit
    ):
        if current.pack_base_quantity <= 0:
            return result(
                PACK_SIZE_MISMATCH,
                (
                    f"Pack size mismatch: pack base quantity is "
                    f"{current.pack_base_quantity} for {current.canonical_unit}."
                ),
            )
        if current.canonical_unit != current.expected_canonical_unit:
            return result(
                CANONICAL_UNIT_MISMATCH,
                (
                    f"Canonical unit mismatch: observation is per {current.canonical_unit} "
                    f"but SKU canonical unit is {current.expected_canonical_unit}."
                ),
            )
        return result(
            PACK_SIZE_MISMATCH,
            (
                f"Pack size mismatch: pack base unit {current.pack_base_unit!r} does not "
                f"match canonical unit {current.canonical_unit!r}."
            ),
        )
    if current.pack_base_quantity <= 0:
        return result(
            PACK_SIZE_MISMATCH,
            f"Pack size mismatch: pack base quantity {current.pack_base_quantity} is not > 0.",
        )

    cutoff = current.observed_on - timedelta(days=thresholds.max_baseline_age_days)
    bare = [
        item
        for item in history
        if item.confirmed
        and item.observation_id != current.observation_id
        and item.sku_id == current.sku_id
        and item.outlet_id == current.outlet_id
        and item.vendor_id == current.vendor_id
        and item.observed_on < current.observed_on
    ]
    excluded_old = sum(
        1 for item in bare if thresholds.max_baseline_age_days > 0 and item.observed_on < cutoff
    )
    recent = [
        item
        for item in bare
        if not (thresholds.max_baseline_age_days > 0 and item.observed_on < cutoff)
    ]
    if not recent:
        suffix = (
            f" Excluded {excluded_old} stale observation(s) older than "
            f"{thresholds.max_baseline_age_days} days."
            if excluded_old
            else ""
        )
        return result(
            INSUFFICIENT_DATA,
            (
                f"Insufficient baseline: 0 prior confirmed observations for this "
                f"SKU/outlet/vendor context (minimum {thresholds.minimum_observations}). "
                f"No estimate was invented.{suffix}"
            ),
            excluded_old=excluded_old,
        )

    same_unit = [item for item in recent if item.canonical_unit == current.canonical_unit]
    if not same_unit:
        return result(
            CANONICAL_UNIT_MISMATCH,
            (
                f"Canonical unit mismatch: {len(recent)} historical observation(s) exist for "
                f"this SKU/outlet/vendor but none use canonical unit "
                f"{current.canonical_unit!r}."
            ),
            excluded_old=excluded_old,
        )

    valid_pack = [
        item
        for item in same_unit
        if item.pack_base_quantity > 0 and item.pack_base_unit == item.canonical_unit
    ]
    excluded_pack = len(same_unit) - len(valid_pack)
    if not valid_pack:
        return result(
            PACK_SIZE_MISMATCH,
            (
                f"Pack size mismatch: {len(same_unit)} historical observation(s) have invalid "
                "pack metadata and cannot form a baseline."
            ),
            excluded_old=excluded_old,
            excluded_pack=excluded_pack,
        )

    compatible = [
        item
        for item in valid_pack
        if item.gst_rate_bps == current.gst_rate_bps
        and item.itc_status == current.itc_status
        and item.price_basis == current.price_basis
    ]
    excluded_basis = len(valid_pack) - len(compatible)
    if not compatible:
        return result(
            INCOMPATIBLE_BASIS,
            (
                f"Incompatible basis: {len(valid_pack)} historical observation(s) exist for "
                f"this SKU/outlet/vendor but none match the current tax basis "
                f"(GST {current.gst_rate_bps} bps, ITC {current.itc_status}, "
                f"basis {current.price_basis}). No incompatible comparison was made."
            ),
            excluded_old=excluded_old,
            excluded_basis=excluded_basis,
        )

    compatible.sort(key=lambda item: (item.observed_on, item.observation_id))
    window = compatible[-max(1, thresholds.baseline_window) :]
    if len(window) < thresholds.minimum_observations:
        return result(
            INSUFFICIENT_DATA,
            (
                f"Insufficient baseline: {len(window)} compatible prior observation(s), "
                f"minimum {thresholds.minimum_observations} required. "
                f"Current {_format_inr(current_cost)} per {current.canonical_unit}. "
                "No estimate was invented."
            ),
            sample_count=len(window),
            excluded_old=excluded_old,
            excluded_basis=excluded_basis,
            excluded_pack=excluded_pack,
        )

    values = [item.landed_cost_per_unit_paise for item in window]
    median = _median(values)
    delta = current_cost - median
    if median <= 0:
        if current_cost <= 0:
            return result(
                SUSPICIOUS_LOW,
                (
                    f"Suspiciously low/zero landed cost: current {_format_inr(current_cost)} "
                    f"and trailing median {_format_inr(median)} per {current.canonical_unit}; "
                    "zero cost requires invoice/pack review. No price was changed automatically."
                ),
                median=median,
                sample_count=len(window),
                delta=delta,
                excluded_old=excluded_old,
                excluded_basis=excluded_basis,
                excluded_pack=excluded_pack,
            )
        return result(
            INCOMPATIBLE_BASIS,
            (
                f"Incompatible basis: trailing median landed cost is {_format_inr(median)} per "
                f"{current.canonical_unit}; percentage change is undefined."
            ),
            median=median,
            sample_count=len(window),
            delta=delta,
            excluded_old=excluded_old,
            excluded_basis=excluded_basis,
            excluded_pack=excluded_pack,
        )
    pct_bps = _round_half_up(Decimal(delta) * BASIS_POINTS / Decimal(median))
    comparison = (
        f"Current landed cost {_format_inr(current_cost)} per {current.canonical_unit} vs "
        f"trailing median {_format_inr(median)} per {current.canonical_unit} "
        f"({len(window)} observations: {', '.join(str(v) for v in values)} paise); "
        f"change {delta:+d} paise ({_format_percent(pct_bps)}); "
        f"basis GST {current.gst_rate_bps} bps / ITC {current.itc_status} / "
        f"{current.price_basis}; threshold {_format_percent(thresholds.percentage_threshold_bps)}"
        + (
            f" and {thresholds.absolute_threshold_paise} paise absolute"
            if thresholds.absolute_threshold_paise is not None
            else ""
        )
        + "."
    )

    if current_cost <= 0 or (
        current_cost * 10_000 < median * thresholds.suspicious_low_fraction_bps
    ):
        return result(
            SUSPICIOUS_LOW,
            (
                "Suspiciously low/zero landed cost: "
                + comparison
                + " Review the invoice/pack entry; no price was changed automatically."
            ),
            median=median,
            sample_count=len(window),
            delta=delta,
            pct_bps=pct_bps,
            excluded_old=excluded_old,
            excluded_basis=excluded_basis,
            excluded_pack=excluded_pack,
        )

    pct_triggered = abs(delta) * 10_000 >= median * thresholds.percentage_threshold_bps
    abs_triggered = (
        thresholds.absolute_threshold_paise is None
        or abs(delta) >= thresholds.absolute_threshold_paise
    )
    if delta != 0 and pct_triggered and abs_triggered:
        status = PRICE_INCREASE if delta > 0 else PRICE_DECREASE
        label = "Landed-cost increase" if delta > 0 else "Landed-cost decrease"
        return result(
            status,
            (f"{label}: {comparison} No price, invoice or dispute was changed automatically."),
            median=median,
            sample_count=len(window),
            delta=delta,
            pct_bps=pct_bps,
            excluded_old=excluded_old,
            excluded_basis=excluded_basis,
            excluded_pack=excluded_pack,
        )

    return result(
        NORMAL,
        "Within configured threshold: " + comparison,
        median=median,
        sample_count=len(window),
        delta=delta,
        pct_bps=pct_bps,
        excluded_old=excluded_old,
        excluded_basis=excluded_basis,
        excluded_pack=excluded_pack,
    )
