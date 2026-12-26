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
- Completed: 0
- Remaining: 16

## Task Breakdown (todos)

### Task 1: Repo scaffold, docs, license, plan — ✅ DONE
- **Scope:** `.gitignore`, `LICENSE`, `README.md` skeleton, `IMPLEMENTATION_PLAN.md`, repo layout.
- **Acceptance criteria:** Repo initialised, docs present, secrets ignored, initial commit pushed.
- **Test phase:** none (docs/config).

### Task 2: Project packaging + configuration — ⏳ TODO
- **Scope:** `pyproject.toml`, `configs/*.yaml`, settings loader (pydantic-settings), structured JSON logging, `.env.example`, Dockerfile, docker-compose.yml, Makefile.
- **Acceptance criteria:** `uv sync` installs; `parchi --help` works; config loads env + yaml.

### Task 3: Deterministic finance engine — ⏳ TODO
- **Scope:** money (paise/Decimal rounding), units/pack conversion, tax + ITC + landed cost, minimum-order/free-delivery/basket math.
- **Acceptance criteria:** unit tests incl. Hypothesis property tests; 1000-case landed-cost matrix harness passing; no floats for money.

### Task 4: Tool contracts 1–2 (`resolve_sku_alias`, `get_vendor_offers`) — ⏳ TODO
- **Scope:** versioned Pydantic input/output schemas matching PRD §5.3/§5.4; alias resolution; pack ambiguity; vendor basket offers.
- **Acceptance criteria:** contract tests for schemas + golden examples; ambiguous pack never auto-selected; no invented offers.

### Task 5: Tool contracts 3–5 (`simulate_dish_margin`, `reconcile_challan`, `draft_vendor_message`) — ⏳ TODO
- **Scope:** schemas + pure deterministic implementations; cumulative split deliveries; price/GST variance separation; copy-ready drafts.
- **Acceptance criteria:** golden tests for each; unconfirmed quantities never final; unapproved entities blocked.

### Task 6: PostgreSQL schema, Alembic migration, RLS, roles — ⏳ TODO
- **Scope:** all PRD §7 tables, constraints, indexes; migration with RLS enable+force policies and non-owner `parchi_app` role; schema-wide RLS gate script.
- **Acceptance criteria:** migration applies to real PostgreSQL 16; app role has no BYPASSRLS; RLS check passes/fails correctly.

### Task 7: Persistence services (audit, idempotency, callbacks, outbox, usage) — ⏳ TODO
- **Scope:** org-scoped sessions, audit event writer, telegram update dedupe, single-use hashed callback tokens, outbox enqueue, LLM usage records.
- **Acceptance criteria:** integration tests on real PostgreSQL incl. duplicate webhook/callback replay.

### Task 8: Seed/import CLI + examples — ⏳ TODO
- **Scope:** `examples/*.csv|json`, CSV/JSON importers for SKU catalog, packs, aliases, vendors, rate cards, restaurant/outlet config; `parchi seed/import` commands.
- **Acceptance criteria:** deterministic imports with validation + tests; synthetic-only data.

### Task 9: Sarvam provider adapters + mocks — ⏳ TODO
- **Scope:** `OCRProvider`, `LanguageModelProvider`, `SpeechToTextProvider`; Sarvam HTTP implementations using env config; retries/timeouts/error normalization; recorded/replay provider; Mockoon env JSON; WireMock mappings/examples.
- **Acceptance criteria:** offline tests only; live client not used in tests; usage/cost logging; no fabrication on failure.

### Task 10: Workflow orchestration services — ⏳ TODO
- **Scope:** indent intake/revisions, pricing, version-bound owner approval, vendor drafts, challan OCR job lifecycle, staff confirmation, reconciliation, credit-note approval; PO state machine; midnight rollover/business dates.
- **Acceptance criteria:** integration tests on real PostgreSQL cover all transitions and authorization failures.

### Task 11: FastAPI app + OpenAPI contract + Schemathesis config — ⏳ TODO
- **Scope:** health, Telegram webhook, tool/workflow endpoints, exports endpoints; committed `contracts/openapi.json`; drift check script; Schemathesis run config.
- **Acceptance criteria:** OpenAPI drift clean; contract fuzz tests pass; webhook secret validated; unauthorized rejected.

### Task 12: Telegram handlers/keyboards + topic routing — ⏳ TODO
- **Scope:** `/indent`, `/revise`, `/status`, `/morning_challan`; inline keyboards with opaque callback tokens; topic→outlet/workflow mapping; outbox sender worker.
- **Acceptance criteria:** handler tests with mock Telegram client; callback data ≤64 bytes; replay-safe.

### Task 13: Exports (POS CSV, accounting JSON, variance CSV, audit JSONL) — ⏳ TODO
- **Scope:** versioned export schemas, configurable POS mappings, export jobs; CLI + API.
- **Acceptance criteria:** golden export tests; PO≠invoice invariant; credit-note draft never labeled issued.

### Task 14: 25-night synthetic replay harness — ⏳ TODO
- **Scope:** 15 clean + 10 exception fixtures, ≥40 injected exceptions, golden outputs, replay runner, benchmark report + release gates, `parchi replay`.
- **Acceptance criteria:** full replay runs offline against real PostgreSQL; report generated; determinism check.

### Task 15: Security gates + tests — ⏳ TODO
- **Scope:** Semgrep CE custom rules, security tests (authz, replay, injection, file limits), RLS pgTAP SQL tests, `make verify` wiring.
- **Acceptance criteria:** `make verify` executes all gates and exits non-zero on failure.

### Task 16: Documentation, CI workflow, final release verification — ⏳ TODO
- **Scope:** README final, docs/*.md, ADRs, GitHub Actions CI, clean-clone setup check, push final commits.
- **Acceptance criteria:** docs cover all PRD requirements; CI workflow matches local gates; repo state pushed.

## Known Risks / Gotchas
- `postgres:16` Docker image has no `pgtap` extension; RLS SQL tests should run via pgTAP when available and also through an equivalent psql TAP runner against real PG (documented gap if extension unavailable).
- No local `pg_prove`/`semgrep`/`st` binaries installed initially — install via `uv` dev dependencies where possible; `make verify` must fail loudly if a required gate cannot run.
- Mockoon env JSON format is strict (`routes`, `rootChildren`, `lastMigration=33`).
- RLS: superusers and table owners bypass RLS; tests must connect/SET ROLE as `parchi_app` (NOSUPERUSER, NOBYPASSRLS).
- Keep `.env` out of git; use `.env.example` only.
- Only recorded/mock provider responses in tests and replay; optional live mode is manual only.
