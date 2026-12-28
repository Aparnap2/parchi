# GST and Landed Cost

- Money is represented exclusively in integer paise (`INR`); binary `float` is never used for monetary arithmetic.
- Rounding uses `ROUND_HALF_UP` at defined monetary boundaries.
- `unit_price_paise` is the quoted price per purchasing pack.
- When `price_includes_tax` is true, taxable value is backed out from the gross pack price and GST is the remainder so the cash total is preserved exactly.
- `configs/tax_profiles.yaml` maps each line's `itc_status` (`eligible`, `ineligible`, `partial`, `unknown`) to its recovery fraction in basis points (`10000`, `0`, `5000`, `0`).
- `restaurant_5_no_itc` denotes the restaurant's output GST category (`500` bps). Actual input ITC recoverability is governed by each rate-card line's `itc_status`; the replay suite `--itc-eligible false` flag forces all rate-card lines to `ineligible` unless a night fixture explicitly overrides it (e.g., `C13`).
- Unknown ITC is never silently treated as recoverable and always emits `itc_status_unknown_treated_as_non_recoverable`.
- Minimum-order and free-delivery thresholds are evaluated against taxable value; delivery fees are non-taxable cash costs.
- Dish food cost (`simulate_dish_margin`) excludes aggregator commissions; post-commission contribution is reported separately.
- Settlement classification (`purchase_settlements`) is persisted separately from purchase value, GST/ITC, and payment status. Vendor defaults (`vendors.default_settlement_channel`) can be overridden per purchase; `aggregator_payout_offset` is a settlement channel only and never treated as commission.
- Landed-cost observations store integer-paise `landed_cost_per_unit_paise = economic_landed_cost_paise / received_base_qty` per confirmed line, normalized to the SKU canonical base unit.
- Deterministic anomaly detection compares against the trailing median for the same SKU / canonical unit / outlet / vendor / GST rate / ITC status / price basis. Incompatible bases or pack/unit mismatches are reported explicitly, and `insufficient_data` never invents an estimate. Thresholds and SKU overrides are versioned in `configs/landed_cost_anomaly.yaml`; every evidence row stores the `baseline_version` digest and explanation.
