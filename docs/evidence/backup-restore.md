# PostgreSQL Backup & Restore Drill Evidence

- **Database:** PostgreSQL 16 (`parchi-pg-dev`)
- **Mode:** Offline full logical dump (`pg_dump -Fc`) and restore (`pg_restore --no-owner --exit-on-error`) into a separate empty database (`parchi_restore_check`).

## Commands Executed
```bash
docker exec parchi-pg-dev psql -U postgres -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE parchi_restore_check;"
docker exec parchi-pg-dev pg_dump -U postgres -d parchi_test -Fc -f /tmp/parchi_test.dump
docker exec parchi-pg-dev pg_restore -U postgres -d parchi_restore_check --no-owner --exit-on-error /tmp/parchi_test.dump
docker exec parchi-pg-dev psql -U parchi_app -d parchi_restore_check -tAc "SELECT count(*) FROM outlets;"
```

## Parity Check Results
| Metric | Source (`parchi_test`) | Restored (`parchi_restore_check`) | Match |
| --- | ---: | ---: | --- |
| `tables` | 35 | 35 | YES |
| `rls_forced` | 34 | 34 | YES |
| `policies` | 34 | 34 | YES |
| `orgs` | 1 | 1 | YES |
| `skus` | 12 | 12 | YES |
| `audit_events` | 2 | 2 | YES |

- Fail-closed RLS verification on restored DB as `parchi_app` (no `app.organization_id` set): **`0` rows returned from `outlets`**.
- Temporary DB `parchi_restore_check` and `/tmp/parchi_test.dump` cleaned up afterward.
