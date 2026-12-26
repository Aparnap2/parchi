# Known Limitations & Unverified Claims

This document lists what is **not** proven yet so reviewers never mistake synthetic verification for live production readiness.

1. **No live restaurant pilot yet:** All workflow tests and 25-night replay results use synthetic data (`examples/seed.json`, `replay/fixtures/`). Real vendor rate sheets, handwritten challan photos, and actual kitchen slang are unmeasured.
2. **No live Telegram screenshots or screen recordings yet:** Real mobile/desktop Telegram walkthroughs under `docs/media/demo/` require a staging bot token and real Telegram group; we intentionally do **not** commit mocked screenshots as product evidence.
3. **Owner review time not measured:** `owner_review_status: "not_measured"`. Real human reviewers must be timed in a shadow-mode pilot.
4. **Live Sarvam API cost not configured:** `provider_pricing_configured: false`. Configure actual per-token/per-document/per-minute prices in `.env` before evaluating cost targets.
5. **Manual correction rate per 100 challan lines not yet tracked in live traffic:** Add and measure this metric during the shadow-mode pilot.
6. **`pgTAP` / `pg_prove` unavailable in local `postgres:16`:** RLS isolation, role attributes, `search_path`, privilege escalation, and append-only triggers are verified via `scripts/check_rls_schema.py` and `tests/db/test_rls_isolation.py` against real PostgreSQL 16 instead.
7. **Supply-chain hardening pending:** Pin GitHub Actions tags to immutable commit SHAs and add `pip-audit` to CI before production deployment.
8. **Docker Desktop screenshots omitted:** Evidence uses portable CLI/container commands reproducible on Linux, macOS, and Windows.
