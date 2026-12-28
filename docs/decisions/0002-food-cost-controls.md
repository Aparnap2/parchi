# ADR 0002: Review-only food-cost controls in Phase 1

- **Status:** Accepted
- **Date:** 2026-12-28

## Context
Independent kitchens need leakage controls (settlement classification, landed-cost anomaly detection, monthly drift evidence) without weakening the deterministic finance model, adding dashboards, or enabling automatic vendor disputes.

## Decision
1. **A + C + F first:** Implement settlement classification, deterministic landed-cost anomaly detection, and monthly drift CSV as Phase 1; defer further phases.
2. **Separate settlement entity:** Settlement channel source/payment status live in `purchase_settlements`, independent of PO totals, GST, ITC, and reconciliation. Vendor defaults are stored on `vendors.default_settlement_channel`. `aggregator_payout_offset` is not commission accounting.
3. **Pure domain detector + persisted evidence:** Anomaly logic is a pure deterministic function over canonical-unit observations; thresholds and SKU overrides live in versioned `configs/landed_cost_anomaly.yaml`; `baseline_version` is persisted with anomaly evidence rows (each evidence row references its observation). Detection runs at reconciliation confirmation and never mutates prices/invoices/disputes.
4. **Latest reconciliation version only:** Observations, history, `/anomalies`, review, and drift export ignore superseded reconciliation versions.
5. **Least-privilege RBAC:** New permissions `classify_purchase_settlement` and `review_landed_cost_anomaly` are granted to owner and accountant only.
6. **Explicit export schema evolution:** POS and accounting exports bump to `1.1` for settlement columns; drift CSV is new schema `1.0`; schema versions are exported in `EXPORT_SCHEMA_VERSIONS`.
7. **Real-LLM testing is opt-in additive:** Default `make verify` remains offline/deterministic. Live Sarvam tests are marked `live_llm`, gated by `PARCHI_LIVE_LLM=1` + `SARVAM_API_KEY`, and run in a credential-gated CI job. The live adapter uses `/v1/chat/completions` with `reasoning_effort=null`, `response_format={"type":"json_object"}`, and the JSON schema in the system prompt because `/v2/chat/completions` live returned incomplete/whitespace-padded output.

## Consequences
- Migration `0003_food_cost_controls` adds 3 tenant tables (forced RLS) and 1 vendor column, with downgrade.
- Replay grows from 40 to 43 injected faults / 24 to 26 clean observations while keeping exactly 25 nights and all gate thresholds.
- Live Sarvam API usage is limited to an opt-in test suite with at most two real LLM requests per run; CI skips cleanly when the secret is absent.
