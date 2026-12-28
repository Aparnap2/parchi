# Food-Cost Controls (Phase 1)

Phase 1 adds three deterministic, review-only controls on top of the existing procurement and challan workflow:

- **A — Purchase settlement classification**
- **C — Landed-cost anomaly detection**
- **F — Monthly SKU landed-cost drift export**

No control changes purchase value, GST/ITC, payment status, vendor prices, invoices, credit notes, or disputes automatically. There is still no dashboard, WhatsApp integration, or automatic external action.

## A. Settlement classification

Settlement is stored separately from purchase value in `purchase_settlements` (one row per purchase order). Vendor defaults live in `vendors.default_settlement_channel`.

| Field | Values |
| --- | --- |
| `settlement_channel` | `direct_bank`, `cash`, `upi`, `aggregator_payout_offset`, `vendor_credit`, `unknown` |
| `classification_source` | `vendor_default`, `per_purchase_override`, `default_unknown` |
| `payment_status` | `unpaid`, `partially_paid`, `paid`, `unknown` (independent of channel) |
| `override_note` | optional human note, max 500 characters |

- A newly confirmed purchase receives a default classification row evaluated inside reconciliation, but can be classified before confirmation too.
- A per-purchase override wins over the vendor default and is audited (`purchase_settlement_classified`).
- `aggregator_payout_offset` records the **settlement channel only** — it is never interpreted as a commission rate or expense.
- Purchase order totals, line rate, taxable value, GST rate, and ITC status are not mutated by classification. Settlement `payment_status` is updated independently of channel and purchase valuation.
- Permissions: `classify_purchase_settlement` (owner, accountant).

Telegram:

```text
/settlement
/settlement aggregator_payout_offset unpaid payout settled against aggregator dues
```

HTTP: `POST /api/v1/purchases/settlement` with strict `extra="forbid"` Pydantic request validation and `X-Internal-API-Key`.

## C. Deterministic landed-cost anomaly detection

Every confirmed reconciliation creates one `landed_cost_observations` row per reconciled line, normalized to the SKU base unit:

- `landed_cost_per_unit_paise = economic_landed_cost_paise / received_base_qty` using integer `ROUND_HALF_UP` money rules.
- Source reference has a unique `(organization_id, source_ref)` constraint so repeated confirmation cannot duplicate an observation.
- Only the **latest reconciliation version** for a delivery is considered history, current evidence, exports, and review lists.

Detection is a pure function (`src/parchi/domain/landed_cost_anomaly.py`) with no I/O and no mutations. It compares the new confirmed observation against a trailing median for the same:

`SKU + canonical unit + outlet + vendor + GST rate + ITC status + price basis`

Statuses:

| Status | Meaning | Review required |
| --- | --- | --- |
| `normal` | Within configured percentage and optional absolute thresholds | No |
| `price_increase` | Increase at/above threshold | Yes |
| `price_decrease` | Decrease at/above threshold | Yes |
| `suspicious_low_cost` | Cost below `suspicious_low_fraction_bps` of median | Yes |
| `insufficient_data` | Fewer than `minimum_observations` compatible buys; **no estimate invented** | No |
| `incompatible_basis` | No compatible tax/ITC/basis context | Yes |
| `pack_size_mismatch` | Invalid or incompatible historical pack metadata | Yes |
| `canonical_unit_mismatch` | Unit basis cannot be compared safely | Yes |

Evidence is persisted in `landed_cost_anomaly_evidence` with the comparison values, thresholds, explanation, `baseline_version`, and `review_status` (`NOT_REQUIRED`, `UNREVIEWED`, `REVIEWED`). Review-required detections also append an `audit_events` row (`landed_cost_anomaly_detected`).

Thresholds are versioned in `configs/landed_cost_anomaly.yaml` (`version: 1`):

- Default: 25% (`2500` bps), minimum 3 observations, trailing window 12, max age 90 days, suspicious-low below 20%, optional absolute threshold `null`.
- SKU overrides: `PANEER` (20%, 1000 paise absolute), `GHEE` (15%, 2000 paise absolute).
- `baseline_version` is a deterministic digest (`landed-cost-baseline-v1-<12 hex>`) over the thresholds, overrides, and version; stored on every anomaly evidence row (each evidence row references its observation).

Telegram review workflow:

```text
/anomalies
/review_anomaly a1b2c3d4 invoice checked with vendor; rate increase confirmed
/review_anomaly confirmed with vendor invoice
```

- `/anomalies` lists unreviewed anomalies for the current outlet only.
- `/review_anomaly [id_prefix] <note>` acknowledges one anomaly; a repeated review fails with a not-found error.
- Permissions: `review_landed_cost_anomaly` (owner, accountant).
- HTTP: `POST /api/v1/anomalies/review`.

## F. Monthly SKU landed-cost drift export

The monthly export pack gains a fifth job: `sku_landed_cost_drift_YYYY_MM.csv` (schema version `1.0`). See [docs/exports.md](exports.md) for exact columns and ordering.

- Current month = median of confirmed observations in the requested business month.
- Previous month = median in the immediately preceding calendar month for the same SKU/unit/outlet/vendor/tax-basis context.
- Missing values are empty cells; genuine zero cost is `0` (never conflated).
- Only latest reconciliation versions are included.
- Values are integer paise (`*_paise`), `percentage_change` has two decimals, and `current_source_refs` / `previous_source_refs` list stable source references.
- `baseline_version` identifies the threshold config used for the persisted anomaly verdict.
- The export requires `export_purchase_data` and an outlet within the actor's organization.

## Database changes (Alembic `0003_food_cost_controls`)

- `vendors.default_settlement_channel` (NOT NULL, default `unknown`, CHECK constraint).
- `purchase_settlements` — unique per purchase order, CHECK constraints for channel/source/payment status, FK to purchase orders and users.
- `landed_cost_observations` — unique `(organization_id, source_ref)`, positive quantity/rate checks, context index, FKs to outlet/vendor/SKU/pack/PO/line/reconciliation/challan/delivery.
- `landed_cost_anomaly_evidence` — unique per observation, status/review CHECK constraints, persisted thresholds/median/delta/explanation/baseline version, review actor/note/timestamp.
- All new tenant tables have `ENABLE` + `FORCE ROW LEVEL SECURITY` with org-scoped policies and the same least-privilege runtime role.
- Downgrade drops the three tables and the vendor column; run `alembic downgrade 0002` only on disposable data.

## Verification

- Unit: `tests/unit/test_settlement.py`, `tests/unit/test_landed_cost_anomaly.py`, `tests/unit/test_anomaly_config.py`.
- PostgreSQL integration/E2E: `tests/integration/test_food_cost_controls_pg.py`.
- HTTP auth/strict validation: `tests/security/test_food_cost_http_authz.py`.
- Forced RLS isolation: `tests/db/test_rls_isolation.py`.
- Replay: `replay/fixtures/clean/C15.json` and `replay/fixtures/exceptions/E07.json`, `E10.json` add Phase 1 scenarios while preserving 25 nights.
- Real LLM (opt-in): `tests/live/test_sarvam_live.py` via `make test-live-llm` with `SARVAM_API_KEY` (never part of default offline `make verify`).

## Non-goals / limitations

- No automatic price change, purchase rejection, vendor dispute, or credit note creation.
- No commission accounting from aggregator payout offsets.
- No dashboard or web UI; inspection happens via Telegram commands and exports.
- Real Sarvam LLM tests are opt-in and bounded; offline tests use synthetic recorded fixtures.
