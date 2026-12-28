# Verification Evidence

- **Branch:** `feat/food-cost-control-phase1`
- **Commit:** `2b0e14d`
- **Generated (UTC):** `2026-12-28T05:41:44.302428+00:00`
- **Execution mode:** offline (real PostgreSQL 16 + recorded providers)
- **Python:** `3.12.11`
- **PostgreSQL:** `PostgreSQL 16.15 (Debian 16.15-1.pgdg13+2) on x86_64-pc-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit`
- **Docker:** `Docker version 29.10.2, build 57d3ebd`

## Command Results
| Check | Command | Result |
| --- | --- | --- |
| Pytest suite | `uv run pytest -q` | `200` tests, `0` failed/errored ([pytest-report.html](pytest-report.html)) |
| Ruff lint | `uv run ruff check src migrations tests scripts` | `All checks passed!` |
| mypy strict | `uv run mypy src` | `Success: no issues found in 60 source files` |
| Scope guard | `uv run python scripts/check_scope.py` | `SCOPE OK: Telegram-only MVP boundaries intact` |
| Traceability | `uv run python scripts/check_traceability.py` | `TRACEABILITY OK: 14 requirements verified` |
| OpenAPI drift | `uv run python scripts/export_openapi.py --check` | `contracts: 11 snapshots up to date` |
| RLS schema gate | `uv run python scripts/check_rls_schema.py` | `RLS OK: 34 tenant tables have ENABLE+FORCE RLS and policies; role parchi_app is least-privilege` |
| 25-night replay | `parchi replay --suite nights_25 --itc-eligible false` | `release_gate: PASS` ([replay-report.md](replay-report.md)) |

### Raw `pytest` Summary
```text
.......................................ss............................... [ 36%]
........................................................................ [ 72%]
........................................................                 [100%]
=============================== warnings summary ===============================
.venv/lib/python3.12/site-packages/starlette/testclient.py:45
  /home/aparna/Desktop/parchi/.venv/lib/python3.12/site-packages/starlette/testclient.py:45: DeprecationWarning: The anyio.abc.BlockingPortal alias is deprecated, use anyio.from_thread.BlockingPortal instead.
    _PortalFactoryType = Callable[[], AbstractContextManager[anyio.abc.BlockingPortal]]

.venv/lib/python3.12/site-packages/schemathesis/generation/coverage.py:305
  /home/aparna/Desktop/parchi/.venv/lib/python3.12/site-packages/schemathesis/generation/coverage.py:305: DeprecationWarning: jsonschema.exceptions.RefResolutionError is deprecated as of version 4.18.0. If you wish to catch potential reference resolution errors, directly catch referencing.exceptions.Unresolvable.
    ref_error: type[Exception] = jsonschema.RefResolutionError,

tests/contracts/test_contracts_and_mocks.py::test_schemathesis_health_and_openapi_contract
  /home/aparna/Desktop/parchi/.venv/lib/python3.12/site-packages/schemathesis/specs/openapi/references.py:11: DeprecationWarning: jsonschema.exceptions.RefResolutionError is deprecated as of version 4.18.0. If you wish to catch potential reference resolution errors, directly catch referencing.exceptions.Unresolvable.
    from jsonschema.exceptions import RefResolutionError

tests/contracts/test_contracts_and_mocks.py::test_schemathesis_health_and_openapi_contract
  /home/aparna/Desktop/parchi/.venv/lib/python3.12/site-packages/schemathesis/specs/openapi/references.py:51: DeprecationWarning: jsonschema.RefResolver is deprecated as of v4.18.0, in favor of the https://github.com/python-jsonschema/referencing library, which provides more compliant referencing behavior as well as more flexible APIs for customization. A future release will remove RefResolver. Please file a feature request (on referencing) if you are missing an API for the kind of customization you need.
    class InliningResolver(jsonschema.RefResolver):

tests/contracts/test_contracts_and_mocks.py::test_schemathesis_health_and_openapi_contract
  /home/aparna/Desktop/parchi/.venv/lib/python3.12/site-packages/schemathesis/specs/openapi/schemas.py:89: DeprecationWarning: jsonschema.exceptions.RefResolutionError is deprecated as of version 4.18.0. If you wish to catch potential reference resolution errors, directly catch referencing.exceptions.Unresolvable.
    SCHEMA_PARSING_ERRORS = (KeyError, AttributeError, jsonschema.exceptions.RefResolutionError)

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
---- generated xml file: /home/aparna/Desktop/parchi/var/evidence/junit.xml ----
```

### Raw `semgrep` Output
```text
┌─────────────┐
│ Scan Status │
└─────────────┘
  Scanning 60 files tracked by git with 6 Code rules:
  Scanning 60 files with 6 python rules.
                
                
┌──────────────┐
│ Scan Summary │
└──────────────┘
✅ Scan completed successfully.
 • Findings: 0 (0 blocking)
 • Rules run: 6
 • Targets scanned: 60
 • Parsed lines: ~100.0%
 • Scan was limited to files tracked by git
 • For a detailed list of skipped files and lines, run semgrep with the --verbose flag
Ran 6 rules on 60 files: 0 findings.
If Semgrep missed a finding, please send us feedback to let us know!
See https://semgrep.dev/docs/reporting-false-negatives/
```
