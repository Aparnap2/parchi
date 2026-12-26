# ADR 0001: Telegram-only MVP, MIT license, and aiogram 3

- **Status:** Accepted
- **Date:** 2026-12-26

## Decision
1. **Telegram-only interface:** No web dashboard, React frontend, WhatsApp API, `wa.me` links, or vendor portal. Copy-ready drafts are shared manually outside parchi.
2. **MIT License:** Adopted per `AGENT_INSTRUCTIONS.md` §14 and the pre-build checklist, superseding the Apache-2.0 mention in `PRD.md`.
3. **aiogram 3 + FastAPI webhook:** `aiogram>=3.15,<4` powers optional polling wiring (`src/parchi/bot/app.py`), while FastAPI serves `/telegram/webhook`, `/health`, `/api/v1/exports/monthly`, and internal `/api/v1/tools/*` endpoints. Both delegate to `parchi.bot.orchestrator.process_update`.
4. **Offline-first verification:** `make verify` uses recorded provider fixtures, Mockoon/WireMock contract files, and real PostgreSQL 16 with forced RLS—never live credentials.
