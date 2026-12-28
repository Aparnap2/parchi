# Changelog

All notable changes to `parchi` are documented here. Format follows Keep a Changelog and Semantic Versioning.

## [Unreleased] - Phase 1 food-cost controls (2026-12-28)

### Added
- Purchase settlement classification: vendor default channel, per-purchase override, independent payment status, Telegram `/settlement`, HTTP `POST /api/v1/purchases/settlement`, and audit events.
- Deterministic landed-cost anomaly detection: canonical-unit observations, versioned thresholds in `configs/landed_cost_anomaly.yaml`, persisted evidence with `baseline_version`, review-only statuses, and Telegram `/anomalies` / `/review_anomaly`.
- Monthly SKU landed-cost drift CSV (`sku_landed_cost_drift_YYYY_MM.csv`, schema `1.0`) as the fifth job in the monthly export pack.
- Opt-in real Sarvam LLM tests via `make test-live-llm` (at most two real requests), a credential-gated CI `live-llm` job, and the `/v1/chat/completions` JSON-object live adapter mode.

### Changed
- POS and accounting exports bump to schema `1.1` with settlement columns/object.
- Alembic `0003_food_cost_controls` adds `purchase_settlements`, `landed_cost_observations`, `landed_cost_anomaly_evidence`, and `vendors.default_settlement_channel`; forced RLS on 34 tenant tables.

### Testing
- Offline `make verify` remains deterministic; replay grows to 43 injected faults (43 detected), 31/31 critical, 26 clean observations, 0 false alarms, with exactly 25 nights preserved.

## [0.1.0] - 2026-12-26 (Unreleased MVP on `feat/mvp`)
### Added
- Deterministic INR/paise, unit/pack conversion, GST/ITC, landed-cost, and dish-margin engine.
- Five strict Pydantic v2 tool contracts with committed JSON Schema snapshots (`additionalProperties: false`).
- PostgreSQL 16 schema + Alembic migrations (`0001`–`0003`) with `ENABLE+FORCE RLS` on 34 tenant tables and least-privilege `parchi_app` role.
- Telegram-only orchestrator, `/correct` manual confirmation flow, aiogram 3 wiring, and FastAPI webhook/export/tool endpoints.
- Sarvam adapters (`sarvam-105b`, `sarvam-vision-v1`, `saaras:v4`), offline recorded provider, aligned Mockoon 9.11 & WireMock fixtures.
- 25-night synthetic replay harness (`C01`–`C15` clean, `E01`–`E10` exception nights, 43 injected faults, 1,000-case landed-cost oracle).
- Evidence package (`docs/evidence/`), editable Mermaid architecture diagrams (`docs/architecture/`), industry research report (`docs/research/`), and 3D layered SVG branding (`assets/`).
- `make verify`, Semgrep CE custom rules, traceability gate, scope guard, CODEOWNERS, and GitHub Actions CI workflow.

### Fixed
- Unconfirmed/missing OCR items no longer silently become final shortages (EC-9 / EC-12).
- Loose-unit price variance pro-rating when `pack_count == 0`.
- Post-copy PO revisions properly transition back to `PENDING_OWNER_APPROVAL` and void prior approvals.
- `get_vendor_offers` propagates `itc_status_unknown` warnings into offer warnings.
- Added `2 MiB` webhook payload guard and explicit per-endpoint RBAC permission checks on internal tool endpoints.
