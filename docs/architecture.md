# Architecture

`parchi` is a zero-dashboard, Telegram-only procurement and delivery-challan reconciliation desk.

## Subsystems
- **Telegram / Bot (`src/parchi/bot/`)**: parses Telegram updates (`events.py`), wires aiogram 3 (`app.py`), downloads media (`media.py`), and orchestrates idempotent workflows (`orchestrator.py`).
- **HTTP API (`src/parchi/api/app.py`)**: FastAPI app exposing `/health`, `/telegram/webhook`, `/api/v1/exports/monthly`, and internal `/api/v1/tools/*` endpoints matching frozen contracts under `contracts/`.
- **Domain Engine (`src/parchi/domain/`)**: pure Python integer paise, `Decimal` quantities, unit conversions, GST/ITC landed-cost math, and explicit PO state machine.
- **Deterministic Tools (`src/parchi/tools/`)**: strict Pydantic v2 contracts (`extra="forbid"`) for `resolve_sku_alias`, `get_vendor_offers`, `simulate_dish_margin`, `reconcile_challan`, and `draft_vendor_message`.
- **Services (`src/parchi/services/`)**: auth, audit, callbacks, idempotency, catalog, indents, intake, pricing, procurement, approvals, challans, exports, imports, and transactional outbox.
- **Providers (`src/parchi/providers/`)**: replaceable `LanguageModelProvider`, `OcrProvider`, and `SpeechToTextProvider` interfaces with `RecordedProvider` (offline) and `Sarvam*` HTTP adapters (env credentials only).
- **Persistence (`src/parchi/db/`, `migrations/`)**: PostgreSQL 16 + SQLAlchemy 2 + Alembic, with `ENABLE` + `FORCE ROW LEVEL SECURITY` on 31 tenant tables and non-owner runtime role `parchi_app`.

## Data Ownership & Authorization
- All tenant tables scope on `organization_id` via transaction-local `app.organization_id`.
- `resolve_actor` uses a `SECURITY DEFINER` function against numeric Telegram user IDs.
- Consequential actions (`approve_order`, `approve_credit_note`) require explicit owner role and single-use hashed callback tokens (`<= 64` bytes).

## Failure Behavior
- Missing recorded provider fixtures raise `ProviderUnavailableError` instead of fabricating output.
- Low-confidence or missing OCR lines stay `human_confirmed=False` until staff run `/correct <item> <qty> <unit>`.
- Duplicate Telegram updates return idempotent success with zero duplicate business effects.
