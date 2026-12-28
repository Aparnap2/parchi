# Contributing to parchi

Thank you for helping keep `parchi` deterministic, secure, and useful for independent Indian kitchens.

## Workflow
1. Read [PRD.md](PRD.md), [AGENT_INSTRUCTIONS.md](AGENT_INSTRUCTIONS.md), and [ENGINEERING_GUARDRAILS.md](ENGINEERING_GUARDRAILS.md).
2. Create a feature branch from `main`.
3. Keep commits atomic using Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`, `refactor:`). Never commit on red.
4. Do not add dashboards, React frontends, WhatsApp integrations, `wa.me` links, or automatic ordering/sending/disputes.
5. Update schemas/contracts with `uv run python scripts/export_openapi.py` when changing API or tool models.
6. Run `make verify` (must exit `0`) before opening a PR. Real Sarvam LLM checks are optional via `make test-live-llm` (requires `PARCHI_LIVE_LLM=1` and `SARVAM_API_KEY`).

## Pull Request Checklist
- `make verify` passes locally against real PostgreSQL 16.
- No secrets, tokens, or real restaurant/vendor PII committed.
- Financial changes include deterministic tests + updated Oracle justification.
- State-machine, authorization, or schema changes explicitly noted for `@Aparnap2` review.
