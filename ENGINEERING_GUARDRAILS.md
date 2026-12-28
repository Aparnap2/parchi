The missing piece is an **enforceable engineering contract**, not another prose checklist. The coding agent needs machine-checkable constraints that fail CI when it drifts from the PRD.

I recommend adding a separate `ENGINEERING_GUARDRAILS.md`, backed by automated checks in `make verify`. Treat the PRD as the product authority, this document as the implementation authority, and CI as the enforcement mechanism.

The critical rule: **the agent must not silently change schemas, financial semantics, state transitions, authorization rules, or product scope.** Changes to those areas require an explicit documented decision and corresponding tests.

Add the following as `ENGINEERING_GUARDRAILS.md`. Give it to the coding agent alongside the PRD and `AGENT_INSTRUCTIONS.md`.

# parchi — Engineering Guardrails

**Status:** Mandatory implementation contract\
**Applies to:** All coding agents, contributors, pull requests and releases\
**Authority:** PRD defines product behavior. This document defines enforceable engineering constraints.

## 1. Non-negotiable rules

The implementation MUST satisfy these constraints:

1. Python owns all financial calculations.
2. PostgreSQL is the source of truth for business state.
3. Pydantic validates all external input and tool contracts.
4. SQLAlchemy models and Alembic migrations define persisted data.
5. Every consequential action requires explicit owner authorization.
6. Every state transition is persisted and audited.
7. All Telegram updates and callbacks are idempotent.
8. LLM output is untrusted until validated.
9. No business decision may depend exclusively on chat history.
10. No new product feature may be introduced without a documented scope decision.

The coding agent MUST NOT:

- Change GST or ITC semantics.
- Change money representation.
- Add WhatsApp, dashboard, vendor portal or automatic ordering.
- Introduce a new database or infrastructure dependency without justification.
- Weaken authorization or validation to make tests pass.
- Replace real PostgreSQL integration tests with SQLite.
- Delete, skip or weaken tests to obtain a green CI run.
- silently alter public API or tool schemas.

## 2. Repository structure

Use this structure unless a documented architectural decision justifies a change.

```
parchi/
├── pyproject.toml
├── Makefile
├── Dockerfile
├── docker-compose.yml
├── .env.example
├── alembic.ini
├── PRD.md
├── AGENT_INSTRUCTIONS.md
├── ENGINEERING_GUARDRAILS.md
├── src/parchi/
│   ├── main.py
│   ├── config.py
│   ├── domain/
│   │   ├── money.py
│   │   ├── units.py
│   │   ├── gst.py
│   │   ├── landed_cost.py
│   │   ├── state_machine.py
│   │   └── exceptions.py
│   ├── schemas/
│   │   ├── common.py
│   │   ├── procurement.py
│   │   ├── challan.py
│   │   ├── vendor.py
│   │   └── tools.py
│   ├── models/
│   ├── repositories/
│   ├── services/
│   ├── tools/
│   ├── providers/
│   │   ├── sarvam/
│   │   └── mocks/
│   ├── telegram/
│   ├── workers/
│   └── exports/
├── migrations/
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── contract/
│   ├── security/
│   ├── property/
│   └── fixtures/
├── eval/
│   ├── nights_25/
│   ├── schemas/
│   └── run.py
├── mockoon/
│   ├── environments/
│   └── fixtures/
└── docs/
    ├── architecture.md
    ├── data-model.md
    ├── state-machine.md
    ├── tool-contracts.md
    └── decisions/
```

Do not put financial calculations in Telegram handlers, LLM prompts, repositories or ORM event hooks.

## 3. Pydantic validation standards

Use Pydantic v2.

All external inputs MUST:

- Use strict validation where practical.
- Reject unexpected fields.
- Have explicit length, range and enum constraints.
- Normalize only when normalization is unambiguous.
- Return actionable validation errors.
- Never silently coerce ambiguous business values.

Base model:

```
from pydantic import BaseModel, ConfigDict

class StrictSchema(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        validate_assignment=True,
        use_enum_values=False,
    )
```

Use separate models for:

- API request and response.
- LLM tool arguments and results.
- Database persistence.
- Domain objects.
- Provider-specific OCR responses.

Do not reuse an untrusted provider response model as a database model.

### Money schema

```
from typing import Annotated
from pydantic import Field

Paise = Annotated[int, Field(ge=0)]

class Money(StrictSchema):
    currency: str = "INR"
    amount_paise: Paise
```

Requirements:

- Persist INR in integer paise.
- Reject negative values unless a specific signed adjustment model permits them.
- Use Decimal for intermediate calculations requiring fractional paise.
- Define rounding policy centrally.
- Round only at documented monetary boundaries.
- Test every rounding boundary.
- Never use Python `float` for financial values.

### Quantity schema

```
from decimal import Decimal
from typing import Literal
from pydantic import Field

Unit = Literal["g", "kg", "ml", "l", "each"]

class Quantity(StrictSchema):
    value: Decimal = Field(gt=0)
    unit: Unit
```

Pack sizes must be explicit.

Do not infer:

- 5L tin = 15L tin.
- One crate = a fixed number of units without a vendor/SKU-specific definition.
- One packet = a standard weight without evidence.

### Confidence schema

```
from decimal import Decimal
from pydantic import Field

class Confidence(StrictSchema):
    value: Decimal = Field(ge=0, le=1)
```

OCR confidence is not permission to invent missing data.

Critical missing fields must trigger review or clarification.

### Tool schemas

All five tools must have:

- Strict Pydantic input models.
- Strict Pydantic output models.
- JSON Schema snapshots.
- Positive and negative contract tests.
- Explicit error codes.
- Versioned contract definitions.

Required tool names:

```
resolve_sku_alias
get_vendor_offers
simulate_dish_margin
reconcile_challan
draft_vendor_message
```

JSON Schema requirements:

- `additionalProperties: false`
- Explicit `required` fields.
- Enumerations for status and classification.
- Numeric minimum and maximum constraints.
- Explicit nullable fields.
- No untyped arbitrary dictionaries for business-critical structures.

Any contract change requires:

1. Updated Pydantic model.
2. Updated generated JSON Schema.
3. Updated contract tests.
4. Updated tool documentation.
5. Compatibility assessment.
6. Explicit versioning decision.

CI must fail when committed schema snapshots differ from generated schemas.

## 4. PostgreSQL and SQLAlchemy requirements

Use SQLAlchemy 2.x and Alembic.

### Required persistence entities

At minimum:

```
outlets
users
outlet_memberships
vendors
vendor_contacts
skus
sku_aliases
vendor_skus
vendor_offers
purchase_orders
purchase_order_lines
deliveries
challans
challan_lines
reconciliation_results
discrepancies
approval_records
credit_note_drafts
telegram_updates
callback_tokens
audit_events
outbox_events
```

Use UUID primary keys for business entities.

Every outlet-owned business entity must have an `outlet_id`.

Use:

- `TIMESTAMPTZ` for timestamps.
- Explicit outlet timezone configuration.
- `DATE` for business dates where appropriate.
- Integer paise for INR monetary columns.
- `NUMERIC` for quantities requiring decimal precision.
- Foreign keys for relationships.
- Unique constraints for business identifiers.
- Check constraints for valid ranges and states.
- Indexes for frequently queried foreign keys and status fields.

### Required database constraints

Examples:

```
CHECK (amount_paise >= 0);

CHECK (quantity > 0);

CHECK (confidence >= 0 AND confidence <= 1);

UNIQUE (telegram_update_id);

UNIQUE (callback_token_hash);
```

Use composite uniqueness where business scope matters.

For example:

```
UNIQUE (outlet_id, sku_id, alias_normalized)
```

Do not rely exclusively on application validation for database invariants.

### Tenant isolation

Every repository query involving outlet-owned data MUST scope by authorized `outlet_id`.

Never trust an `outlet_id` supplied by an LLM or Telegram callback.

The authenticated user context determines accessible outlets.

Tests MUST attempt cross-outlet reads and writes.

PostgreSQL RLS is optional, not mandatory. If implemented, test policies using the actual application database role and transaction behavior. Never assume RLS works because the migration exists.

### Migration rules

- Every schema change requires an Alembic migration.
- No manual production database changes.
- Never edit an already released migration.
- Test upgrade from an empty database.
- Test upgrade from the previous supported schema.
- Verify migration downgrade where the operation is reversible.
- Never silently drop production data.
- CI must detect model/migration drift.

Required command:

```
alembic check
```

Also test migrations against a real PostgreSQL instance.

## 5. Financial invariants

Create pure domain functions for:

```
calculate_landed_cost(...)
calculate_tax_component(...)
convert_quantity(...)
calculate_vendor_basket(...)
calculate_dish_food_cost(...)
calculate_dish_contribution(...)
calculate_challan_variance(...)
```

They must not depend on:

- Telegram.
- FastAPI.
- LLM providers.
- Network calls.
- Database sessions.

### Mandatory financial tests

1. Eligible ITC excludes recoverable GST from ingredient cost.
2. Ineligible ITC includes GST in ingredient cost.
3. Unknown ITC never silently becomes eligible.
4. GST rate is line-specific.
5. Freight and packing charges are included according to allocation policy.
6. Discounts are applied exactly once.
7. No double counting of GST.
8. Unit conversions preserve quantity.
9. Pack-size mismatch is not automatically accepted.
10. MOQ is respected.
11. Free-delivery thresholds are recalculated after basket changes.
12. Dish food cost excludes aggregator commission.
13. Contribution calculation reports aggregator commission separately.
14. Challan overdelivery and shortage are classified independently.
15. Price and tax variances use configured tolerances.
16. Rounding is consistent and deterministic.

### Property-based tests

Use Hypothesis.

Required properties:

- Converting kg to g and back preserves quantity.
- Converting litres to ml and back preserves quantity.
- Landed cost is deterministic for identical inputs.
- Adding a nonnegative charge cannot reduce landed cost.
- Increasing quantity does not reduce total line cost when unit price is constant and no discount threshold applies.
- Splitting a delivery does not silently change total received quantity.
- Duplicate event processing does not duplicate business effects.
- Reconciliation is repeatable for the same PO and challan evidence.

Property tests must define assumptions and exceptions rather than asserting invalid universal rules.

## 6. State machine enforcement

Implement an explicit transition service.

Do not permit arbitrary state assignment in handlers or repositories.

Every transition must specify:

```
entity_id
outlet_id
previous_state
new_state
actor_id
actor_role
action
reason
timestamp
idempotency_key
```

Transitions must be checked against an explicit allowed-transition table.

Required test cases:

- Invalid transition rejected.
- Unauthorized actor rejected.
- Owner approval required for consequential actions.
- Approval cannot be replayed.
- Stale approval cannot approve an amended order.
- Post-approval amendment invalidates previous approval.
- Duplicate Telegram update has no duplicate effect.
- Out-of-order update cannot roll state backwards.
- Failed external provider call does not falsely advance business state.
- Retry does not create duplicate orders or audit events.

All transition and audit writes must occur in a transaction.

## 7. Telegram security and idempotency

Required safeguards:

- Allowlist Telegram numeric user IDs.
- Verify membership and role for each action.
- Never authorize using display name or username.
- Validate callback token ownership, expiry and usage.
- Store opaque callback token hashes.
- Store full action envelope server-side.
- Enforce Telegram callback payload length <=64 bytes.
- Verify the action is still valid against current database state.
- Use unique Telegram update IDs.
- Persist update receipt before processing.
- Make processing idempotent.
- Prevent duplicate approvals.
- Prevent callbacks from one outlet acting on another outlet.

Required tests:

1. Unauthorized user attempts approval.
2. Helper attempts owner-only action.
3. Expired callback.
4. Replayed callback.
5. Callback for another outlet.
6. Duplicate update ID.
7. Concurrent callback execution.
8. Stale PO revision.
9. Invalid callback token.
10. Callback payload exceeds configured limit.

## 8. LLM and provider boundaries

Treat all model output as untrusted.

Required execution path:

```
Telegram input
    ↓
Input validation
    ↓
LLM interpretation
    ↓
Pydantic tool-argument validation
    ↓
Authorization and business-state validation
    ↓
Deterministic domain tool
    ↓
Persist result and audit
    ↓
Human approval if consequential
```

The LLM MUST NOT:

- Calculate final landed costs.
- Calculate GST payable or recoverable amounts.
- Invent SKU IDs.
- Invent vendor offers.
- Approve orders.
- Send vendor messages.
- Issue credit notes.
- Bypass validation by producing arbitrary JSON.

Provider adapters must have:

- Timeouts.
- Bounded retries.
- Error classification.
- Structured logging.
- Configurable model IDs.
- Configurable endpoints.
- Mock implementations.

Mockoon fixtures must cover:

- Successful OCR.
- Low-confidence OCR.
- Missing OCR fields.
- Malformed provider response.
- Provider timeout.
- Provider 429.
- Provider 500.
- Invalid credentials.
- LLM invalid tool arguments.

No production credentials are required to run tests.

## 9. Mandatory CI pipeline

Use GitHub Actions.

Required workflow: `.github/workflows/ci.yml`

Run on:

- Pull requests.
- Pushes to main.
- Manual workflow dispatch.

Required jobs:

| Job        | Required check                     |
| ---------- | ---------------------------------- |
| quality    | Ruff lint and format               |
| types      | mypy or Pyright                    |
| unit       | pytest unit suite                  |
| postgres   | Real PostgreSQL integration suite  |
| migrations | Alembic upgrade and drift          |
| contracts  | Pydantic JSON Schema validation    |
| security   | Semgrep and dependency audit       |
| api        | Schemathesis                       |
| properties | Hypothesis tests                   |
| eval       | 25-night regression suite          |
| packaging  | Install package and CLI smoke test |

Use PostgreSQL as a GitHub Actions service.

Example workflow:

```
name: CI

on:
  pull_request:
  push:
    branches: [main]
  workflow_dispatch:

permissions:
  contents: read

jobs:
  verify:
    runs-on: ubuntu-latest

    services:
      postgres:
        image: postgres:16
        env:
          POSTGRES_USER: parchi
          POSTGRES_PASSWORD: parchi_test
          POSTGRES_DB: parchi_test
        ports:
          - 5432:5432
        options: >-
          --health-cmd "pg_isready -U parchi -d parchi_test"
          --health-interval 5s
          --health-timeout 5s
          --health-retries 10

    env:
      DATABASE_URL: postgresql+psycopg://parchi:parchi_test@localhost:5432/parchi_test
      APP_ENV: test
      SARVAM_API_KEY: mock-test-key

    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
          cache: pip

      - name: Install
        run: |
          python -m pip install --upgrade pip
          pip install -e ".[dev]"

      - name: Lint
        run: ruff check .

      - name: Format
        run: ruff format --check .

      - name: Types
        run: mypy src

      - name: Unit tests
        run: pytest tests/unit -q

      - name: Migrations
        run: |
          alembic upgrade head
          alembic check

      - name: PostgreSQL integration tests
        run: pytest tests/integration -q

      - name: Contract tests
        run: pytest tests/contract -q

      - name: Property tests
        run: pytest tests/property -q

      - name: Security
        run: |
          semgrep scan --config auto src
          pip-audit

      - name: API fuzz tests
        run: pytest tests/api -q

      - name: Evaluation regression
        run: python -m eval.run --suite nights_25 --offline

      - name: CLI smoke test
        run: |
          parchi --help
          parchi replay --suite nights_25 --itc-eligible false --dry-run
```

Pin GitHub Actions to reviewed immutable commit SHAs before treating this as a production supply-chain control. The version tags above are illustrative starting points.

The coding agent must implement any missing test directories or commands before claiming CI completion. It must not remove a CI step because its implementation is unfinished.

## 10. Test coverage and quality gates

Coverage is not a substitute for correctness.

Initial targets:

| Area                | Minimum coverage |
| ------------------- | ---------------- |
| Financial domain    | 95%              |
| State machine       | 95%              |
| Authorization       | 95%              |
| Unit conversion     | 95%              |
| Reconciliation      | 90%              |
| Overall application | 85%              |

Use branch coverage for critical domain modules.

Additional rules:

- No untested financial calculation.
- No untested state transition.
- No untested owner approval path.
- No untested authorization boundary.
- No untested duplicate-event path.
- No ignored failing test without a tracked issue and explicit approval.

Mutation testing with `mutmut` is recommended for financial and state-machine modules. Target a mutation score of at least 80% on those modules before pilot release.

## 11. 25-night evaluation gate

The benchmark is a regression test, not marketing material.

Required suite:

```
parchi replay --suite nights_25 --itc-eligible false
```

The suite must include:

- 15 clean nights.
- 10 fault-injected nights.

Required metrics:

| Metric                              | Target                       |
| ----------------------------------- | ---------------------------- |
| Deterministic financial calculation | Exact to 1 paise             |
| Exception recall                    | >=95%                        |
| False alarms                        | <=1% of clean line-items     |
| Median owner review time            | <=60 seconds                 |
| p95 owner review time               | <=120 seconds                |
| Sarvam cost                         | Report actual cost per night |

The false-alarm denominator and exception-recall denominator must be explicitly documented.

Sarvam cost thresholds must be configurable and based on actual configured provider pricing.

Do not fabricate benchmark outcomes. Until the suite has been run, report:

`Pending first reproducible run`

A CI failure caused by an evaluation regression must block merging unless an approved, documented baseline change explains it.

## 12. Dependency and architecture guardrails

Use `pyproject.toml` as the dependency source of truth.

Required controls:

- Lock or reproducibly constrain dependencies.
- Audit dependencies for known vulnerabilities.
- Review newly introduced dependencies.
- No unmaintained dependency without documented justification.
- No runtime network dependency in deterministic unit tests.
- No direct Sarvam SDK calls outside provider adapters.
- No SQL queries embedded in Telegram handlers.
- No financial logic embedded in Pydantic validators.
- No circular imports between domain, services and infrastructure.

Use import-linter or equivalent architectural checks to enforce:

```
domain → no infrastructure dependencies
schemas → no database dependencies
providers → no domain state mutation
telegram → services only, never direct database writes
repositories → persistence only
tools → domain services, never direct LLM calculations
```

## 13. Mandatory Makefile interface

All developers and agents use the same commands.

```
.PHONY: install lint format-check typecheck unit integration contract property security eval verify

install:
	pip install -e ".[dev]"

lint:
	ruff check .

format-check:
	ruff format --check .

typecheck:
	mypy src

unit:
	pytest tests/unit -q

integration:
	pytest tests/integration -q

contract:
	pytest tests/contract -q

property:
	pytest tests/property -q

security:
	semgrep scan --config auto src
	pip-audit

eval:
	python -m eval.run --suite nights_25 --offline

verify: lint format-check typecheck unit integration contract property security eval
```

`make verify` is the single local verification entry point.

Do not make it depend on production API keys, live Telegram, live Sarvam services or external vendor systems.

## 14. Pull request policy

Every pull request must include:

```
## What changed
Specific implementation changes.

## PRD requirements addressed
Reference exact sections.

## Schema changes
Pydantic / OpenAPI / JSON Schema / DB changes.

## Financial impact
Describe any change to money, GST, ITC, units, cost or reconciliation.

## State machine impact
Describe any changed transition or approval behavior.

## Security impact
Describe authorization, tenant isolation and callback implications.

## Tests
List tests added and commands executed.

## Migration
Required / Not required, with reason.

## Scope deviation
None, or explicit approved decision reference.
```

Pull requests modifying these areas require maintainer review:

- `domain/`
- `schemas/`
- `models/`
- `migrations/`
- `telegram/security`
- `state_machine.py`
- Financial tool contracts.
- Authorization and approval services.
- CI workflows.

Protect `main`:

- Require CI success.
- Require pull request review.
- Require conversation resolution.
- Disable direct pushes.
- Require CODEOWNERS review for critical paths where supported.

## 14A. Food-cost controls invariants (Phase 1)

These rules are mandatory for settlement classification, landed-cost anomaly detection, and drift exports:

1. **Settlement is metadata, never valuation:** `purchase_settlements` must never mutate purchase order totals, line rates, taxable values, GST/ITC, or reconciliation. `aggregator_payout_offset` is never commission accounting.
2. **No invented trend:** Deterministic detection only (`src/parchi/domain/landed_cost_anomaly.py`). `insufficient_data` must not produce an estimate; incompatible tax/ITC/basis or invalid pack/unit metadata must be reported rather than compared.
3. **Version everything:** Thresholds and SKU overrides live in `configs/landed_cost_anomaly.yaml` with an explicit `version`; every observation/evidence row persists the deterministic `baseline_version` digest.
4. **Evidence, not action:** Anomaly detection/review persists evidence + audit and never changes prices, rejects invoices, or creates disputes/credit notes.
5. **Latest reconciliation only:** Observations, history, anomaly lists, review, and drift exports must exclude superseded reconciliation versions.
6. **Least-privilege permissions:** Only owner/accountant receive `classify_purchase_settlement` and `review_landed_cost_anomaly`.
7. **Export contract:** Drift CSV schema is versioned (`DRIFT_SCHEMA_VERSION`), integer paise only, distinguishes missing from zero, never emits incompatible comparisons, and is included in the monthly pack. POS/accounting schema bumps must be reflected in snapshots/docs.
8. **RLS and audit:** New tenant tables require `ENABLE` + `FORCE RLS`, org-scoped policies, and append-only audit events for classification/detection/review.
9. **Offline-first gates with opt-in live LLM:** `make verify` must never call a real LLM or require credentials. Live Sarvam tests are opt-in via `PARCHI_LIVE_LLM=1` + `SARVAM_API_KEY`, marked `live_llm`, bounded to <= 2 real requests per run, and separate from default CI verification.

## 15. Coding agent execution protocol

The agent MUST follow this sequence:

### Phase 1 — Inspect

Read:

- `PRD.md`
- `AGENT_INSTRUCTIONS.md`
- `ENGINEERING_GUARDRAILS.md`

Identify contradictions, missing requirements and unimplemented contracts.

Do not start implementation if a material contradiction affects financial correctness, authorization or product scope.

### Phase 2 — Plan

Produce:

- Repository implementation plan.
- Database ERD.
- Pydantic schema inventory.
- Tool contract inventory.
- State transition table.
- Test matrix.
- CI implementation plan.

Wait for approval on material architecture or scope decisions.

### Phase 3 — Implement foundations

Implement in this order:

1. Configuration and application structure.
2. Domain primitives: money, units, GST.
3. Pydantic schemas.
4. PostgreSQL models and migrations.
5. Repositories and authorization.
6. State machine and audit trail.
7. Deterministic tools.
8. Provider adapters and Mockoon.
9. Telegram workflows.
10. Exports and CLI.
11. Evaluation suite and CI.

Do not build Telegram interactions before the domain and persistence contracts are stable.

### Phase 4 — Verify

Run:

```
make verify
```

Fix failures at their root cause.

Do not suppress errors, lower thresholds or delete tests without an approved decision.

### Phase 5 — Report

Provide:

- Implemented features.
- Files created or changed.
- Database migrations.
- Tool schemas generated.
- Tests passed and failed.
- Coverage results.
- Security findings.
- Benchmark results.
- Known gaps.
- Scope deviations.
- Commands to reproduce verification.

Never report a test as passed unless it was actually executed.

## 16. Definition of engineering completion

The implementation is not complete merely because the Telegram bot responds.

It is complete when:

- All PRD requirements have traceable implementation references.
- All tool contracts validate.
- Database migrations work from a clean PostgreSQL database.
- Financial invariants pass.
- Tenant isolation and approval rules pass.
- Duplicate and stale Telegram updates are safe.
- Provider failures do not corrupt business state.
- Exports are validated.
- The 25-night evaluation runs reproducibly.
- `make verify` passes.
- Documentation reflects the actual implementation.

**Final enforcement principle:**

A feature that works in a demo but violates a schema, financial invariant, authorization rule, persisted state transition or test contract is a failed implementation. Do not optimize for apparent completion. Optimize for verifiable correctness.

## **Additional guardrails I would implement beyond the document**

These are particularly effective at preventing coding-agent drift.

### **1. Add&#x20;**`CODEOWNERS`

```plaintext
# .github/CODEOWNERS

/src/parchi/domain/          @YOUR_GITHUB_USERNAME
/src/parchi/schemas/         @YOUR_GITHUB_USERNAME
/src/parchi/models/          @YOUR_GITHUB_USERNAME
/migrations/                 @YOUR_GITHUB_USERNAME
/.github/workflows/          @YOUR_GITHUB_USERNAME
/ENGINEERING_GUARDRAILS.md   @YOUR_GITHUB_USERNAME
/PRD.md                      @YOUR_GITHUB_USERNAME
```

Replace the placeholder with your GitHub username. Protect these files against unreviewed changes.

### **2. Add a requirements traceability matrix**

Create `docs/requirements-traceability.yaml`.

```yaml
requirements:
  - id: FIN-001
    description: All monetary calculations use exact arithmetic
    implementation:
      - src/parchi/domain/money.py
      - src/parchi/domain/landed_cost.py
    tests:
      - tests/unit/domain/test_money.py
      - tests/unit/domain/test_landed_cost.py
    severity: critical

  - id: SEC-001
    description: Every action is authorized against outlet membership
    implementation:
      - src/parchi/services/authorization.py
    tests:
      - tests/security/test_outlet_isolation.py
    severity: critical

  - id: TEL-001
    description: Duplicate Telegram updates cannot duplicate business effects
    implementation:
      - src/parchi/telegram/
      - src/parchi/repositories/
    tests:
      - tests/integration/test_telegram_idempotency.py
    severity: critical

  - id: GST-001
    description: Unknown ITC eligibility requires review
    implementation:
      - src/parchi/domain/gst.py
    tests:
      - tests/unit/domain/test_gst.py
    severity: critical
```

Extend this to every PRD requirement. Write a small CI script that checks every requirement has implementation and test references, and that referenced files exist.

### **3. Make schema changes deliberate**

Use committed schema snapshots:

```plaintext
contracts/
├── resolve_sku_alias.v1.schema.json
├── get_vendor_offers.v1.schema.json
├── simulate_dish_margin.v1.schema.json
├── reconcile_challan.v1.schema.json
└── draft_vendor_message.v1.schema.json
```

CI should regenerate them and fail on differences.

This catches accidental tool-contract changes even when ordinary unit tests pass.

### **4. Add a drift detector for product scope**

Create `scripts/check_scope.py`.

It should flag unexpected additions of:

- WhatsApp integrations.
- Dashboard/frontend applications.
- Vendor-facing portals.
- Automatic order submission.
- Automatic payment or spending.
- Automatic dispute submission.
- Automatic credit-note issuance.

This should be a warning initially, followed by explicit allowlist-based enforcement. Avoid crude keyword scanning that blocks harmless documentation or tests.

### **5. Prioritize the gates correctly**

**Merge blockers — mandatory**

Critical

- Financial arithmetic and GST invariants.
- Database constraints and migration correctness.
- Authorization and outlet isolation.
- Owner approval enforcement.
- Idempotency and replay protection.
- Tool schema compatibility.
- CI security and test failures.

**Pilot blockers — mandatory before live restaurant use**

High

- OCR failure handling.
- Challan reconciliation accuracy.
- Backup and restore.
- Audit export.
- Operational error reporting.
- Evaluation benchmark execution.

**Can follow after MVP**

- Mutation testing automation.
- Advanced RLS.
- Sophisticated observability stack.
- Multi-provider failover.
- Advanced performance optimization.

## **Recommendation**

Do not ask the coding agent to implement all these controls in one pass. First have it produce the repository skeleton, Pydantic schemas, PostgreSQL models, migrations, deterministic domain functions, and CI pipeline. Review those foundations before allowing it to implement Telegram workflows.

**The most important protection is this:** make financial rules, schemas, state transitions and authorization executable contracts—not instructions that an agent can reinterpret.
