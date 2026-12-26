# Verification Evidence

- **Branch:** `feat/mvp`
- **Commit:** `cc24bdc`
- **Generated (UTC):** `2026-12-26T06:38:31.892393+00:00`
- **Execution mode:** offline (real PostgreSQL 16 + recorded providers; no live Sarvam or Telegram credentials)
- **Python:** `3.12.11`
- **PostgreSQL:** `PostgreSQL 16.15 (Debian 16.15-1.pgdg13+2) on x86_64-pc-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit`
- **Docker:** `Docker version 29.10.2, build 57d3ebd`

## Command Results
| Check | Command | Result |
| --- | --- | --- |
| Pytest suite | `uv run pytest -q` | `98` tests, `0` failed/errored ([pytest-report.html](pytest-report.html)) |
| Ruff lint | `uv run ruff check src migrations tests scripts` | `F401 [*] `pathlib.Path` imported but unused
  --> scripts/check_docs_links.py:8:21
   |
 6 | import re
 7 | import sys
 8 | from pathlib import Path
   |                     ^^^^
 9 |
10 | from parchi.config import PROJECT_ROOT
   |
help: Remove unused import: `pathlib.Path`
  |
7 | import sys
  - from pathlib import Path
8 |
  |

E501 Line too long (103 > 100)
  --> scripts/generate_evidence.py:62:101
   |
60 | <style>
61 | body{{font-family:ui-sans-serif,system-ui,sans-serif;background:#18181B;color:#FAF9F6;margin:2rem}}
62 | h1{{margin:0 0 .25rem;color:#F59E0B}} .meta{{color:#A1A1AA;margin-bottom:1.5rem;font-family:monospace}}
   |                                                                                                     ^^^
63 | table{{border-collapse:collapse;width:100%;font-size:.9rem}}
64 | th,td{{border-bottom:1px solid #27272A;padding:.45rem .6rem;text-align:left}}
   |

E501 Line too long (159 > 100)
  --> scripts/generate_evidence.py:68:101
   |
66 | …
67 | …
68 | …scape(commit)} · total={total} · failures={failures} · errors={errors} · skipped={skipped}</div>
   |                                       ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
69 | …>Time</th></tr></thead>
70 | …
   |

E501 Line too long (109 > 100)
   --> scripts/generate_evidence.py:110:101
    |
108 | - **Branch / Commit:** `{branch}` / `{commit}`
109 | - **Generated (UTC):** `{stamp}`
110 | - **Execution mode:** `{replay["mode"]}` (offline; recorded Sarvam fixtures, real PostgreSQL 16 + forced RLS)
    |                                                                                                     ^^^^^^^^^
111 | - **Command:** `parchi replay --suite nights_25 --itc-eligible false`
112 | - **Release gate:** **`{replay["release_gate"]}`**
    |

E501 Line too long (135 > 100)
   --> scripts/generate_evidence.py:119:101
    |
117 | …
118 | …
119 | …nights"]} clean / {replay["exception_nights"]} exception) | fixed benchmark suite |
    |                                                  ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
120 | …} ({replay["detected_exceptions"]}/{replay["total_injected_exceptions"]}) | `{replay["denominators"]["exception_recall"]}` |
121 | …({replay["critical_detected"]}/{replay["critical_injected"]}) | critical injected faults |
    |

E501 Line too long (176 > 100)
   --> scripts/generate_evidence.py:120:101
    |
118 | …
119 | …eplay["exception_nights"]} exception) | fixed benchmark suite |
120 | …_exceptions"]}/{replay["total_injected_exceptions"]}) | `{replay["denominators"]["exception_recall"]}` |
    |                              ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
121 | …etected"]}/{replay["critical_injected"]}) | critical injected faults |
122 | …FP={replay["false_positives"]}) | `{replay["denominators"]["precision"]}` |
    |

E501 Line too long (142 > 100)
   --> scripts/generate_evidence.py:121:101
    |
119 | …hts"]} clean / {replay["exception_nights"]} exception) | fixed benchmark suite |
120 | …{replay["detected_exceptions"]}/{replay["total_injected_exceptions"]}) | `{replay["denominators"]["exception_recall"]}` |
121 | …eplay["critical_detected"]}/{replay["critical_injected"]}) | critical injected faults |
    |                                               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
122 | …ue_positives"]}, FP={replay["false_positives"]}) | `{replay["denominators"]["precision"]}` |
123 | …{replay["false_alarms"]}/{replay["clean_observations"]}) | `{replay["denominators"]["false_alarm_rate"]}` |
    |

E501 Line too long (147 > 100)
   --> scripts/generate_evidence.py:122:101
    |
120 | …play["detected_exceptions"]}/{replay["total_injected_exceptions"]}) | `{replay["denominators"]["exception_recall"]}` |
121 | …ay["critical_detected"]}/{replay["critical_injected"]}) | critical injected faults |
122 | …positives"]}, FP={replay["false_positives"]}) | `{replay["denominators"]["precision"]}` |
    |                                            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
123 | …play["false_alarms"]}/{replay["clean_observations"]}) | `{replay["denominators"]["false_alarm_rate"]}` |
124 | …lay["landed_cost_cases"]} | {replay["landed_cost_oracle"]} |
    |

E501 Line too long (162 > 100)
   --> scripts/generate_evidence.py:123:101
    |
121 | …tical_detected"]}/{replay["critical_injected"]}) | critical injected faults |
122 | …es"]}, FP={replay["false_positives"]}) | `{replay["denominators"]["precision"]}` |
123 | …alse_alarms"]}/{replay["clean_observations"]}) | `{replay["denominators"]["false_alarm_rate"]}` |
    |                                     ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
124 | …nded_cost_cases"]} | {replay["landed_cost_oracle"]} |
125 | …ers |
    |

E501 Line too long (118 > 100)
   --> scripts/generate_evidence.py:124:101
    |
122 | | Precision | {replay["precision"]:.3f} (TP={replay["true_positives"]}, FP={replay["false_positives"]}) | `{replay["denominators"]["p…
123 | | False-alarm rate | {replay["false_alarm_rate"]:.4f} ({replay["false_alarms"]}/{replay["clean_observations"]}) | `{replay["denominat…
124 | | Landed-cost matrix | {replay["landed_cost_passed"]}/{replay["landed_cost_cases"]} | {replay["landed_cost_oracle"]} |
    |                                                                                                     ^^^^^^^^^^^^^^^^^^
125 | | Owner review time | `not_measured` | requires real human reviewers |
126 | | Sarvam LLM cost | `provider_pricing_configured: {str(replay["provider_pricing_configured"]).lower()}` | requires configured provide…
    |

E501 Line too long (142 > 100)
   --> scripts/generate_evidence.py:126:101
    |
124 | …replay["landed_cost_cases"]} | {replay["landed_cost_oracle"]} |
125 | …man reviewers |
126 | …replay["provider_pricing_configured"]).lower()}` | requires configured provider rates |
    |                                               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
127 | …
128 | …
    |

E501 Line too long (111 > 100)
   --> scripts/generate_evidence.py:166:101
    |
164 | - **Commit:** `{commit}`
165 | - **Generated (UTC):** `{stamp}`
166 | - **Execution mode:** offline (real PostgreSQL 16 + recorded providers; no live Sarvam or Telegram credentials)
    |                                                                                                     ^^^^^^^^^^^
167 | - **Python:** `{platform.python_version()}`
168 | - **PostgreSQL:** `{pg_ver}`
    |

E501 Line too long (122 > 100)
   --> scripts/generate_evidence.py:174:101
    |
172 | | Check | Command | Result |
173 | | --- | --- | --- |
174 | | Pytest suite | `uv run pytest -q` | `{total}` tests, `{bad}` failed/errored ([pytest-report.html](pytest-report.html)) |
    |                                                                                                     ^^^^^^^^^^^^^^^^^^^^^^
175 | | Ruff lint | `uv run ruff check src migrations tests scripts` | `{ruff_out}` |
176 | | mypy strict | `uv run mypy src` | `{mypy_out}` |
    |

E501 Line too long (158 > 100)
   --> scripts/generate_evidence.py:181:101
    |
179 | …eck` | `{openapi_out}` |
180 | … | `{rls_out}` |
181 | …ible false` | `release_gate: {replay["release_gate"]}` ([replay-report.md](replay-report.md)) |
    |                                       ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
182 | …
183 | …
    |

Found 14 errors.
[*] 1 fixable with `--fix`.` |
| mypy strict | `uv run mypy src` | `Success: no issues found in 55 source files` |
| Scope guard | `uv run python scripts/check_scope.py` | `SCOPE OK: Telegram-only MVP boundaries intact` |
| Traceability | `uv run python scripts/check_traceability.py` | `TRACEABILITY OK: 9 requirements verified` |
| OpenAPI drift | `uv run python scripts/export_openapi.py --check` | `contracts: 11 snapshots up to date` |
| RLS schema gate | `uv run python scripts/check_rls_schema.py` | `RLS OK: 31 tenant tables have ENABLE+FORCE RLS and policies; role parchi_app is least-privilege` |
| 25-night replay | `parchi replay --suite nights_25 --itc-eligible false` | `release_gate: PASS` ([replay-report.md](replay-report.md)) |

### Raw `pytest` Summary
```text
........................................................................ [ 73%]
..........................                                               [100%]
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
  Scanning 55 files tracked by git with 6 Code rules:
  Scanning 55 files with 6 python rules.
                
                
┌──────────────┐
│ Scan Summary │
└──────────────┘
✅ Scan completed successfully.
 • Findings: 0 (0 blocking)
 • Rules run: 6
 • Targets scanned: 55
 • Parsed lines: ~100.0%
 • Scan was limited to files tracked by git
 • For a detailed list of skipped files and lines, run semgrep with the --verbose flag
Ran 6 rules on 55 files: 0 findings.
If Semgrep missed a finding, please send us feedback to let us know!
See https://semgrep.dev/docs/reporting-false-negatives/
```
