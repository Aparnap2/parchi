# Security

- **Authentication & Authorization**: allowlisted numeric Telegram user IDs, active organization memberships, and RBAC permission checks (`configs/roles.yaml`). Display names and usernames are never used for auth.
- **Tenant Isolation**: PostgreSQL `ENABLE` + `FORCE ROW LEVEL SECURITY` on all 34 tenant tables; non-owner runtime role `parchi_app` (`NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE`). Verified by `scripts/check_rls_schema.py` and `tests/db/test_rls_isolation.py`.
- **Callback Protection**: single-use, hashed, version-bound opaque callback tokens (`v1|<action>|<token>`, `<= 64` bytes).
- **Webhook & API Protection**: `X-Telegram-Bot-Api-Secret-Token` and `X-Internal-API-Key` verified with `hmac.compare_digest`.
- **Food-cost controls**: `classify_purchase_settlement` and `review_landed_cost_anomaly` require owner/accountant roles, outlet/org scoping, strict `extra="forbid"` HTTP request models, idempotent/single-use review semantics, and append-only audit events.
- **Append-Only Audit**: `audit_events` blocks `UPDATE`/`DELETE` via trigger and revoked grants.
- **Static & Scope Gates**: Semgrep CE rules (`security/semgrep/parchi.yml`) and product-scope check (`scripts/check_scope.py`).
- **Known Gap**: `pgTAP` / `pg_prove` extension is not preinstalled in the local `postgres:16` image; RLS invariants are enforced via `scripts/check_rls_schema.py` and `tests/db/test_rls_isolation.py` against real PostgreSQL 16.
