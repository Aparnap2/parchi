# Architecture

`parchi` is a zero-dashboard, Telegram-only procurement and delivery-challan reconciliation desk.

## Subsystems
- **Telegram / Bot (`src/parchi/bot/`)**: parses Telegram updates (`events.py`), wires aiogram 3 (`app.py`), downloads media (`media.py`), and orchestrates idempotent workflows (`orchestrator.py`).
- **HTTP API (`src/parchi/api/app.py`)**: FastAPI app exposing `/health`, `/telegram/webhook`, `/api/v1/exports/monthly`, internal `/api/v1/tools/*`, `POST /api/v1/purchases/settlement`, and `POST /api/v1/anomalies/review`.
- **Domain Engine (`src/parchi/domain/`)**: pure Python integer paise, `Decimal` quantities, unit conversions, GST/ITC landed-cost math, settlement classification enums, deterministic landed-cost anomaly detection, and explicit PO state machine.
- **Deterministic Tools (`src/parchi/tools/`)**: strict Pydantic v2 contracts (`extra="forbid"`) for `resolve_sku_alias`, `get_vendor_offers`, `simulate_dish_margin`, `reconcile_challan`, and `draft_vendor_message`.
- **Services (`src/parchi/services/`)**: auth, audit, callbacks, idempotency, catalog, indents, intake, pricing, procurement, approvals, challans, settlements, landed-cost observation/anomaly review, exports, imports, and transactional outbox.
- **Providers (`src/parchi/providers/`)**: replaceable `LanguageModelProvider`, `OcrProvider`, and `SpeechToTextProvider` interfaces with `RecordedProvider` (offline) and `Sarvam*` HTTP adapters (env credentials only).
- **Persistence (`src/parchi/db/`, `migrations/`)**: PostgreSQL 16 + SQLAlchemy 2 + Alembic, with `ENABLE` + `FORCE ROW LEVEL SECURITY` on 34 tenant tables and non-owner runtime role `parchi_app`.

## Data Ownership & Authorization
- All tenant tables scope on `organization_id` via transaction-local `app.organization_id`.
- `resolve_actor` uses a `SECURITY DEFINER` function against numeric Telegram user IDs.
- Consequential actions (`approve_order`, `approve_credit_note`) require explicit owner role and single-use hashed callback tokens (`<= 64` bytes).
- Food-cost controls are review-only: `classify_purchase_settlement` and `review_landed_cost_anomaly` are granted to owner/accountant, scoped by outlet/org RLS, and never mutate purchase values, GST/ITC, invoices, or disputes.
- Live Sarvam LLM tests are opt-in (`PARCHI_LIVE_LLM=1` + `SARVAM_API_KEY`) and separate from the offline default gate.

## Failure Behavior
- Missing recorded provider fixtures raise `ProviderUnavailableError` instead of fabricating output.
- Low-confidence or missing OCR lines stay `human_confirmed=False` until staff run `/correct <item> <qty> <unit>`.
- Duplicate Telegram updates return idempotent success with zero duplicate business effects.
