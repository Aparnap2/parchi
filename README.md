# parchi

![parchi social preview](assets/social-preview-1280x640.png)

[![CI](https://github.com/Aparnap2/parchi/actions/workflows/ci.yml/badge.svg)](https://github.com/Aparnap2/parchi/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-F59E0B.svg)](LICENSE)

**parchi — Zero-dashboard Telegram procurement and delivery-challan desk for independent Indian restaurants and cloud kitchens.**

Independent kitchens run vendor orders through chats, calls, and handwritten slips. **parchi** brings **restaurant vendor order automation India** straight into your existing group via **Telegram procurement**—with no dashboard, no WhatsApp integration, and no vendor app. Kitchen staff send Hinglish or Banglish text, voice notes, and challan photos; **parchi** normalizes SKUs and packs, calculates exact **landed ingredient cost** across GST, ITC, freight, and minimum-order thresholds, enforces explicit owner approval, and runs deterministic **delivery-challan reconciliation**. This makes **Indian restaurant procurement** auditable, repeatable, and safe to self-host.

---

## 1. Why parchi exists

Small Indian restaurants and cloud kitchens juggle digital supply platforms alongside local mandi, dairy, and poultry suppliers. Quoted unit prices hide freight fees, free-delivery thresholds, pack-size mismatches, and non-recoverable GST. parchi closes the loop from kitchen demand to reconciled purchase evidence without forcing a dashboard or vendor portal.

## 2. How it works

1. Chef sends an indent in Telegram (text, Hinglish/Banglish, or voice note).
2. Sarvam adapter interprets intent behind strict Pydantic schemas; deterministic SKU/pack resolution asks for clarification on ambiguity.
3. Deterministic finance engine compares vendor landed costs (GST, ITC, MOQ, free delivery).
4. Owner explicitly approves the exact purchase-order version in Telegram.
5. parchi renders a copy-ready vendor order draft; staff share it outside parchi.
6. Store helper uploads the morning delivery challan photo/PDF.
7. Sarvam Vision OCR extracts lines; low-confidence or missing lines stay unconfirmed until staff verify or run `/correct <item> <qty> <unit>`.
8. Deterministic reconciliation flags shortages, excess, unit/pack mismatches, price variances, and GST mismatches.
9. Owner approves any short-supply credit-note **draft**; settlement channel is classified separately; deterministic landed-cost anomaly warnings require accountant/owner review with evidence; accountant exports POS/accounting packs plus the monthly SKU landed-cost drift CSV.

### Illustrative workflow concept (wireframe)
![parchi workflow concept wireframe — Telegram-only MVP](docs/media/wireframes/parchi-workflow-concept.png)

> *Illustrative UX concept wireframe — aligned to the Telegram-only MVP (`copy-ready` vendor text, no `wa.me` links, no guaranteed approval-time claim). Real offline captures appear in §4.1 below.*

## 3. Telegram workflow

Commands: `/start`, `/help`, `/indent`, `/revise <change>`, `/correct <item> <qty> <unit>`, `/status`, `/morning_challan`, `/settlement`, `/anomalies`, `/review_anomaly`. See [docs/commands.md](docs/commands.md).

All inline buttons use single-use, hashed, version-bound opaque callback tokens (`<= 64` bytes). No automatic vendor sending, ordering, payments, or disputes occur.

## 4. Architecture

```mermaid
flowchart LR
    U["Chef / Helper / Owner / Accountant"] <-->|Telegram updates & buttons| WH["FastAPI /telegram/webhook"]
    WH --> OR["bot/orchestrator.py (idempotent)"]
    OR --> SV["services/* (auth, callbacks, intake, procurement, approvals,\nchallans, settlements, landed-cost, exports, outbox)"]
    SV --> TM["tools/* (5 strict Pydantic contracts)"]
    TM --> DM["domain/* (paise, Decimal units, GST/ITC,\nsettlement, landed-cost anomaly, PO state)"]
    SV --> PR["Providers: Recorded / Sarvam / Mockoon"]
    SV --> PG["PostgreSQL 16 (34 tables, FORCE RLS, parchi_app)"]
    SV --> AU["audit_events (append-only trigger)"]
    SV --> OB["outbox_messages (retry + dead-letter)"]
```

### Agent inner working (LLM containment & deterministic tools)

```mermaid
flowchart TD
    IN["Untrusted Input\n(Hinglish / Banglish text, voice note, challan photo)"]
    IDEM["Idempotency Claim (UNIQUE bot_id + update_id)"]
    AUTH["Identity & RBAC (numeric Telegram ID -> role & org_id)"]
    STT["Saaras v4 STT (voice -> transcript)"]
    LLM["Sarvam-105B LLM (text -> intent JSON)"]
    OCR["Sarvam Vision OCR (photo/PDF -> items + confidence)"]
    VAL["Strict Pydantic v2 Gate (extra=forbid · no invented prices/SKUs)"]
    DET["Deterministic Python Tool Engine\n(resolve_sku_alias · get_vendor_offers · simulate_dish_margin\nreconcile_challan · draft_vendor_message)"]
    GATE{"Confidence >= 0.85 &\nPack Resolved?"}
    CLAR["Fail Closed: Clarification / /correct"]
    OWNER["Explicit Owner Token Approval\n(FOR UPDATE · version-bound · <=64B)"]
    PERSIST["PostgreSQL 16 (FORCE RLS) + Audit + Outbox"]
    OUT["Telegram Reply / Copy-Ready Draft\n(external_send_performed = false)"]

    IN --> IDEM --> AUTH
    AUTH -->|voice| STT --> LLM
    AUTH -->|text| LLM
    AUTH -->|photo / PDF| OCR
    LLM --> VAL
    OCR --> VAL
    VAL --> DET --> GATE
    GATE -->|No| CLAR --> DET
    GATE -->|Yes| OWNER --> PERSIST --> OUT
```

### End-to-end restaurant business logic flow

```mermaid
flowchart TD
    N1["1. Night Closing Indent\n(text / voice, regional slang)"]
    N2{"Pack explicit?\n(5 L vs 15 L)"}
    N3["NEEDS_CLARIFICATION\n(ask chef via inline button)"]
    C1["2. Landed-Cost Engine\n(GST 0/5/12/18%, ITC, MOQ, freight)"]
    C2["Unknown ITC -> non-recoverable + warning"]
    A1["3. Single Owner Approval Card\n(cash vs economic landed cost)"]
    A2["Material /revise after approval\n-> new version & void prior approval"]
    A3["Copy-ready vendor draft\n(staff shares outside parchi)"]
    M1["4. Morning Receiving\n(challan photo/PDF -> OCR)"]
    M2{"All PO lines present &\nconfidence >= 0.85?"}
    M3["Keep unconfirmed -> /correct <item> <qty> <unit>"]
    M4["Cumulative split-delivery reconciliation\n(partial != final shortage)"]
    D1{"Confirmed final variance?"}
    D2["5. Owner-approved credit-note DRAFT\n(never auto-issued)"]
    S1["6. Settlement classification +\ndeterministic landed-cost anomaly evidence"]
    S2["Review-only warnings; /anomalies → /review_anomaly\n(no auto price/claim/dispute change)"]
    D3["Monthly Exports (POS CSV · Accounting JSON\nVariance CSV · Audit JSONL · Drift CSV)"]

    N1 --> N2
    N2 -->|No| N3 --> N2
    N2 -->|Yes| C1 --> C2 --> A1 --> A3
    A3 -.revision.-> A2 --> A1
    A3 --> M1 --> M2
    M2 -->|No| M3 --> M4
    M2 -->|Yes| M4
    M4 --> D1
    M4 --> S1 --> S2 --> D3
    D1 -->|None| D3
    D1 -->|Variance| D2 --> D3
```

- **API / Webhook:** FastAPI (`src/parchi/api/app.py`) with `/health`, `/telegram/webhook`, `/api/v1/exports/monthly`, internal `/api/v1/tools/*`, `POST /api/v1/purchases/settlement`, and `POST /api/v1/anomalies/review`.
- **Bot & Orchestrator:** aiogram 3 wiring (`src/parchi/bot/app.py`) and idempotent update processor (`src/parchi/bot/orchestrator.py`).
- **Domain Engine:** pure Python integer paise + `Decimal` quantities, settlement enums, and deterministic landed-cost anomaly detection (`src/parchi/domain/`).
- **Persistence:** PostgreSQL 16 + SQLAlchemy 2 + Alembic, with `ENABLE` + `FORCE ROW LEVEL SECURITY` on all 34 tenant tables and least-privilege runtime role `parchi_app` (`NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE`).

## 4.1 Real Offline Evidence Captures

> **Honest labeling:** These screenshots are captured from real offline runs of `parchi` against PostgreSQL 16 (`parchi_app` forced RLS) and recorded Sarvam fixtures — **not** live Telegram mobile client screenshots or mockups. Live Telegram recordings require a staging bot token and test group (see [docs/media/demo/README.md](docs/media/demo/README.md)).

### Offline verification gates & 25-night replay (`parchi replay`)
![parchi CLI verification and 25-night replay output](docs/media/screenshots/cli/parchi-replay-terminal.png)

### Verbatim orchestrator outbox transcript (C01 closing indent → approval → E08 `/correct` → discrepancy)
![parchi verbatim orchestrator outbox transcript](docs/media/screenshots/cli/orchestrator-transcript.png)

### Real pytest evidence report (screenshot from an earlier commit; latest report in `docs/evidence/pytest-report.html`)
![parchi pytest HTML report screenshot](docs/media/screenshots/security/pytest-report.png)

### Live FastAPI OpenAPI / Swagger UI (`/docs`)
![parchi FastAPI OpenAPI Swagger UI](docs/media/screenshots/cli/fastapi-openapi-docs.png)

## 5. Deterministic financial engine

- Integer paise for INR; no binary floating point for money.
- Explicit unit conversion registry (`configs/units.yaml`) and pack-resolved units.
- Line-specific GST rates, inclusive/exclusive backing out, CGST/SGST/IGST splits, and ITC eligibility (`eligible`, `ineligible`, `partial`, `unknown`).
- `configs/tax_profiles.yaml` maps `itc_status` values to recoverability fractions; unknown ITC is never treated as recoverable and emits a warning.
- Dish food cost kept separate from post-commission contribution.
- **Settlement classification (Phase 1):** stored in `purchase_settlements` independently of purchase value, GST/ITC, and payment status. `aggregator_payout_offset` is a settlement fact, never commission.
- **Landed-cost anomaly detection (Phase 1):** pure deterministic trailing-median comparison per SKU/canonical unit/outlet/vendor/tax basis, versioned thresholds (`configs/landed_cost_anomaly.yaml`), persisted evidence/baseline version, and review-only warnings. It never changes prices, rejects invoices, or creates disputes.

## 6. Sarvam provider integration

Replaceable interfaces (`LanguageModelProvider`, `OcrProvider`, `SpeechToTextProvider`) wrap `sarvam-105b`, `sarvam-vision-v1`, and `saaras:v4`. Credentials come only from `.env` (`SARVAM_API_KEY`). Tests and `make verify` run offline using `mocks/recorded/fixtures.json`, Mockoon (`mocks/mockoon-environment.json`), and WireMock mappings (`mocks/wiremock/mappings/`).

**Opt-in real-LLM tests:** `make test-live-llm` sets `PARCHI_LIVE_LLM=1` and runs `tests/live/test_sarvam_live.py`, which makes at most two real Sarvam requests (direct intent extraction + Telegram indent workflow with recorded OCR/STT) and asserts strict schema, quantity/unit extraction, owner-approval gating, and recorded token usage. It is skipped unless `PARCHI_LIVE_LLM=1` and `SARVAM_API_KEY` are set, never runs inside `make verify`, and CI has a separate credential-gated `live-llm` job. Live mode calls `/v1/chat/completions` with `reasoning_effort=null`, `response_format={"type":"json_object"}`, and the JSON schema in the system prompt; `/v2/chat/completions` with `json_schema` returned incomplete/whitespace-padded live output, so mock mode keeps `/v2/chat/completions` for route parity while live mode uses the proven shape.

> **Honest note on mocks (what they prove — and don't):**
> - **Hand-authored, not captured from live traffic:** Despite the `mocks/recorded/` folder name, all current JSON fixtures, Mockoon routes, and WireMock mappings are synthetic and written manually — not recorded from live `api.sarvam.ai` responses. The opt-in live LLM tests exercise the real chat endpoint; OCR/STT live accuracy and response-shape capture remain unverified outside the live LLM path.
> - **Failure-mode coverage:** Adapter retry/error handling (`429 → 200` backoff recovery, `500` max-3 attempts, `401` fail-fast, read timeouts, malformed JSON, unexpected LLM schema fields, OCR `queued → failed` & stuck timeout, empty STT transcript) is covered offline via `tests/contracts/test_sarvam_adapters.py` (`httpx.MockTransport`), and Mockoon includes `429`, `500`, `401`, `malformed`, and `ocr-failed` scenarios. `make mocks` verifies exact Mockoon route parity + runs those adapter tests; CI does not yet boot Mockoon/WireMock containers.
> - **Not a proof of AI accuracy:** The 25-night replay validates `parchi`'s deterministic finance, state machine, RBAC, and forced RLS — it does **not** prove Vision OCR accuracy on handwritten mandi slips, Saaras v4 transcription quality, production latency, or cost. Live LLM tests cover two bounded intent-extraction flows only.

## 7. Local setup

```bash
cp .env.example .env
uv sync --extra dev
docker run -d --name parchi-pg-dev -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=parchi_test -p 127.0.0.1:55432:5432 postgres:16
uv run python scripts/prepare_test_db.py
uv run parchi replay --suite nights_25 --itc-eligible false
make verify
# Optional real-LLM check (uses SARVAM_API_KEY; at most 2 real calls):
PARCHI_LIVE_LLM=1 uv run pytest tests/live -m live_llm -q
```

Optional Mockoon mock server:

```bash
docker run --rm -p 127.0.0.1:3100:3100 -v "$PWD/mocks/mockoon-environment.json:/data/env.json:ro" mockoon/cli:9.11.0 --data /data/env.json --port 3100
```

## 8. 25-night benchmark

Reproducible offline command:

```bash
parchi replay --suite nights_25 --itc-eligible false
```

Fixtures: `replay/fixtures/clean/C01..C15.json` (15 clean nights) and `replay/fixtures/exceptions/E01..E10.json` (10 exception nights, 43 injected fault assertions including Phase 1 settlement, landed-cost anomaly, review, and drift checks).

| Metric | Target | Status (offline synthetic replay, PostgreSQL 16 + RLS) |
| --- | --- | --- |
| Landed-cost accuracy (1,000 SplitMix64 cases vs independent Decimal oracle) | 100% (<= ₹0.01) | 1,000 / 1,000 passed (measured offline, commit `8424ef6`) |
| Exception recall (`detected / total_injected_exceptions`) | >= 95% (critical 100%) | 43 / 43 (`1.000`), critical 31 / 31 (synthetic replay) |
| Precision (`TP / (TP + FP)`) | — | `1.000` (TP=43, FP=0, FN=0) |
| False-alarm rate (`FP / clean_observations`) | <= 3% | 0 / 26 (`0.0000`) — clean assertion observations, not live line-items |
| Owner review time (real humans) | Median <= 90s | Pending first reproducible run (`owner_review_status: "not_measured"`) |
| Sarvam LLM cost/night (configured pricing) | Median <= ₹2 | Pending first reproducible run (`provider_pricing_configured: false`) |

> **Scope caveat:** Results above are from an offline synthetic replay (`Python 3.12`, PostgreSQL 16 with `parchi_app` forced RLS, recorded Sarvam fixtures). They do **not** represent live restaurant pilot accuracy, real human review time, or live Sarvam API cost.

## 9. Security and approval model

- Allowlisted Telegram numeric user IDs + organization memberships + RBAC permissions.
- Single-use, version-bound, hashed callback tokens (`<= 64` bytes).
- Webhook secret verification via `hmac.compare_digest` (Telegram `setWebhook` requires `1–256` chars matching `[A-Za-z0-9_-]`) plus `2 MiB` webhook JSON cap.
- CSV exports neutralize formula injection (`=`, `+`, `-`, `@`, `\t`, `\r`) while preserving legitimate negative numeric values.
- `/status` scopes `ChallanReconciliation` rows to the current outlet (`PurchaseOrder.outlet_id`).
- `/health` returns HTTP `503` (`status="degraded"`) when PostgreSQL is unreachable.
- Append-only `audit_events` table enforced by PostgreSQL trigger.
- Forced RLS on 34 tenant tables; non-owner runtime role `parchi_app`.
- Semgrep CE custom rules (`security/semgrep/parchi.yml`) and product-scope drift gate (`scripts/check_scope.py`).

## 10. Export formats

Generated via `parchi export` or `POST /api/v1/exports/monthly`:
- POS purchase import CSV (schema `1.1`, includes settlement columns)
- Accounting purchase JSON (schema `1.1`, includes settlement object)
- Challan variance CSV (`1.0`)
- Audit events JSONL (`1.0`)
- SKU landed-cost drift CSV (`sku_landed_cost_drift_YYYY_MM.csv`, schema `1.0`) — see [docs/exports.md](docs/exports.md)

Purchase orders are never exported as invoices, and credit-note drafts are never labeled issued.

## 11. Deployment

See `Dockerfile`, `docker-compose.yml`, and `docs/deployment.md`. Run `parchi migrate`, `parchi serve`, and `parchi worker` behind HTTPS with `TELEGRAM_WEBHOOK_SECRET` (`[A-Za-z0-9_-]`, `1–256` chars), `DATABASE_URL` (`parchi_app`), and `SARVAM_API_KEY` supplied via environment secrets.

```bash
# Run one durable worker pass (outbox drain + stale PENDING_OWNER_APPROVAL expiry)
parchi worker --once

# Or run continuously (PostgreSQL only — no Redis/Celery/Temporal required)
parchi worker --poll-seconds 5
```

## 12. License

MIT License — see [LICENSE](LICENSE).

## 13. Research, Evidence & Diagrams

### Research & rationale
> **India restaurant procurement research** — An 18-page industry report examining procurement leakage, hybrid vendor relationships, informal purchasing units, GST/ITC treatment, and challan reconciliation. It explains the operational problem `parchi` is designed to address (not a customer case study).
>
> [Read the research report](docs/research/india-restaurant-procurement-leakage-report.pdf) · [Research summary & disclaimer](docs/research/README.md)

### Reviewer evidence package
- [Verification summary](docs/evidence/verification.md) · [Pytest HTML report](docs/evidence/pytest-report.html)
- [25-night replay report (Markdown)](docs/evidence/replay-report.md) · [JSON](docs/evidence/replay-report.json)
- [Security checks](docs/evidence/security-checks.md) · [Migration check](docs/evidence/migration-check.md)
- [Backup & restore drill](docs/evidence/backup-restore.md) · [Mockoon / Sarvam mock evidence](docs/evidence/provider-mock-tests.md)
- [Known limitations](docs/evidence/known-limitations.md) · [Demo capture plan](docs/media/demo/README.md)
- [Food-cost controls guide](docs/food-cost-controls.md) · [Command reference](docs/commands.md) · [Export schemas](docs/exports.md) · [Synthetic examples](docs/examples/README.md)
- [Live LLM test evidence](docs/evidence/live-llm-tests.md) · [Phase 1 ADR](docs/decisions/0002-food-cost-controls.md)

### Editable Mermaid architecture diagrams
- [System architecture](docs/architecture/system-architecture.mmd) · [Agent inner working](docs/architecture/agent-inner-working.mmd) · [Business logic flow](docs/architecture/business-logic-flow.mmd)
- [Closing indent sequence](docs/architecture/indent-sequence.mmd) · [Challan reconciliation sequence](docs/architecture/challan-sequence.mmd) · [Approval state machine](docs/architecture/approval-state-machine.mmd)
- [Data model / ERD](docs/architecture/data-model.mmd) · [Security boundaries](docs/architecture/security-boundaries.mmd)
- [Outbox lifecycle](docs/architecture/outbox-lifecycle.mmd) · [Provider adapters](docs/architecture/provider-adapters.mmd)

## 14. Contribution guide

All changes must pass `make verify` (Ruff, mypy strict, scope check, traceability check, OpenAPI/tool schema drift check, Semgrep CE, security tests, RLS schema gate, pytest unit/integration/contract/db tests, Mockoon validation, and the 25-night offline replay suite). See [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md), [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), [CHANGELOG.md](CHANGELOG.md), and [SUPPORT.md](SUPPORT.md).
