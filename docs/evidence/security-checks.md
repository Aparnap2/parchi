# Security Checks Evidence

- **Scope:** Real PostgreSQL 16 forced RLS, least-privilege runtime role, HTTP-boundary RBAC, callback token locking, append-only audit log, webhook secret verification, upload caps, Semgrep CE custom rules, and scope drift guard.
- **Mode:** Offline (no live Telegram or Sarvam traffic).

## Verified Controls
| Control | Verification | Result |
| --- | --- | --- |
| Forced RLS on all tenant tables | `uv run python scripts/check_rls_schema.py` | 34 tenant tables `ENABLE+FORCE RLS` with policies (including Phase 1 settlement/anomaly tables) |
| Runtime role `parchi_app` | `tests/db/test_rls_isolation.py` | `NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE`, non-owner |
| Privilege escalation blocked | `tests/db/test_rls_isolation.py` | `SET ROLE postgres` denied as `parchi_app` |
| `SECURITY DEFINER` `search_path` | `tests/db/test_rls_isolation.py` | `parchi_resolve_telegram_actor` pins `search_path=public, pg_temp` |
| Append-only `audit_events` | `tests/db/test_rls_isolation.py` | `UPDATE` and `DELETE` rejected as `parchi_app` |
| HTTP-boundary authz (all 5 tool endpoints) | `tests/security/test_http_authz.py` | Unauth `401`, unknown user `403`, wrong role `403`, foreign org `404`, revoked `403`, valid owner `200` |
| Phase 1 settlement/review HTTP authz + strict validation | `tests/security/test_food_cost_http_authz.py` | `401` missing/bad key, `403` unknown/wrong-role/cross-tenant, `422` extra-field/bad-enum/prefix, accountant settlement + owner review success, repeated review `404` |
| Phase 1 forced RLS isolation | `tests/db/test_rls_isolation.py` | `purchase_settlements`, `landed_cost_observations`, `landed_cost_anomaly_evidence` ENABLE+FORCE RLS; cross-tenant read/write blocked |
| Webhook secret & size cap | `tests/security/test_security_boundaries.py`, `src/parchi/api/app.py` | `hmac.compare_digest` + `2 MiB` JSON cap (`413`) |
| Callback token safety | `src/parchi/services/callbacks.py` | SHA-256 hash, `FOR UPDATE` row lock, single-use, expiring, version-bound, `<=64` bytes |
| Static analysis | `uv run semgrep scan --config security/semgrep/parchi.yml --error src` | 0 findings across 60 files (6 rules) |
| Scope guard | `uv run python scripts/check_scope.py` | No WhatsApp API/`wa.me`/React/frontend files |

## Remaining Security Follow-Ups
- Run dependency vulnerability scanning (`pip-audit`) in CI.
- Pin GitHub Actions versions to immutable commit SHAs prior to production release.
- Perform a dedicated PII/secret audit on production structured logs before pilot traffic.
