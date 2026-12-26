# IMPLEMENTATION_PLAN.md
_Last updated: 2026-12-26 by coding agent_

## Goal
Deliver the MVP of **parchi** — a zero-dashboard Telegram procurement and delivery-challan reconciliation desk for independent Indian restaurants and cloud kitchens — as specified by `PRD.md` and `AGENT_INSTRUCTIONS.md`.

## Ground Rules (from PRD + AGENT_INSTRUCTIONS)
- Interface: Telegram only. No web dashboard, no React, no WhatsApp, no vendor app.
- Deterministic finance: integer paise, Decimal quantities, GST/ITC/landed-cost/reconciliation in Python code, never by LLM.
- Human authorization: owner approval bound to exact PO version; no automatic orders/disputes/credit notes.
- Provider abstraction: Sarvam LLM (`sarvam-105b`), Sarvam Vision Document AI (`sarvam-vision-v1`), Saaras v4 STT behind replaceable adapters. Credentials only from `.env` (`SARVAM_API_KEY`), never committed.
- Persistence: PostgreSQL 16 with SQLAlchemy 2 + Alembic, transactional outbox, audit events, RLS on organization-owned tables.
- Tests: pytest, Hypothesis, real PostgreSQL, Schemathesis, pgTAP-style RLS SQL tests, Semgrep rules, 25-night synthetic replay.
- Single gate: `make verify` (no external network / production credentials).
- Local infrastructure uses existing Docker images (`postgres:16`) — no new image pulls required.
- License: MIT (per AGENT_INSTRUCTIONS §14 and the pre-build checklist, overriding PRD's Apache-2.0 mention).
- Telegram integration uses aiogram 3 (preferred stack + checklist).
- Branding assets: receipt-slip logo (32×32 legible), social preview 1280×640, palette #18181B / #F59E0B / #FAF9F6.

## Status
- Total tasks: 16
- Completed: 16
- Remaining: 0

## Task Breakdown (todos)

### Task 1: Repo scaffold, docs, license, plan — ✅ Verified
### Task 2: Project packaging + configuration — ✅ Verified
### Task 3: Deterministic finance engine — ✅ Verified
### Task 4: Tool contracts 1–2 (`resolve_sku_alias`, `get_vendor_offers`) — ✅ Verified
### Task 5: Tool contracts 3–5 (`simulate_dish_margin`, `reconcile_challan`, `draft_vendor_message`) — ✅ Verified
### Task 6: PostgreSQL schema, Alembic migration, RLS, roles — ✅ Verified
### Task 7: Persistence services (audit, idempotency, callbacks, outbox, usage) — ✅ Verified
### Task 8: Seed/import CLI + examples — ✅ Verified
### Task 9: Sarvam provider adapters + mocks — ✅ Verified
### Task 10: Workflow orchestration services — ✅ Verified
### Task 11: FastAPI app + OpenAPI contract + Schemathesis config — ✅ Verified
### Task 12: Telegram handlers/keyboards + topic routing — ✅ Verified
### Task 13: Exports (POS CSV, accounting JSON, variance CSV, audit JSONL) — ✅ Verified
### Task 14: 25-night synthetic replay harness — ✅ Verified
### Task 15: Security gates + tests — ✅ Verified
### Task 16: Documentation, CI workflow, final release verification — ✅ Verified

## Known Risks / Gotchas
- `postgres:16` Docker image has no `pgtap` extension; RLS SQL tests should run via pgTAP when available and also through an equivalent psql TAP runner against real PG (documented gap if extension unavailable).
- No local `pg_prove`/`semgrep`/`st` binaries installed initially — install via `uv` dev dependencies where possible; `make verify` must fail loudly if a required gate cannot run.
- Mockoon env JSON format is strict (`routes`, `rootChildren`, `lastMigration=33`).
- RLS: superusers and table owners bypass RLS; tests must connect/SET ROLE as `parchi_app` (NOSUPERUSER, NOBYPASSRLS).
- Keep `.env` out of git; use `.env.example` only.
- Only recorded/mock provider responses in tests and replay; optional live mode is manual only.
