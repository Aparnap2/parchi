Create this as a **separate file from the PRD**, for example `AGENT_INSTRUCTIONS.md` in the repository root. The PRD defines *what to build*; this file defines *how the coding agent must build it, what constraints it must obey, and how it must prove the implementation works*.

One important consistency rule: your earlier decision was **Telegram only for the initial release**. The launch-pack text mentions WhatsApp and `wa.me` links, but this instruction preserves the earlier scope: generate copy-ready vendor messages, without implementing WhatsApp integration or `wa.me` links.

# AGENT_INSTRUCTIONS.md

# parchi — Coding Agent Instructions

These instructions are mandatory for any AI coding agent, autonomous development agent, or human engineer contributing to **parchi**.

Read this file and `PRD.md` before making implementation changes.

The PRD defines product requirements. This document defines engineering principles, implementation constraints, project identity, quality gates, and delivery expectations.

If an implementation decision conflicts with the PRD, follow the PRD unless the user explicitly changes it. If requirements conflict with each other, stop and identify the conflict rather than silently choosing an interpretation.

---

## 1. Project identity

**Project name:** `parchi`

**Product description:**

Zero-dashboard Telegram procurement and delivery-challan reconciliation desk for independent Indian restaurants and cloud kitchens.

A parchi is the handwritten slip used in Indian kitchens and wholesale markets for closing indents and morning delivery challans.

The product should feel operationally familiar to Indian restaurant owners, chefs, store helpers, and procurement staff.

### Naming rules

- Use `parchi` consistently in code, documentation, CLI commands, Docker services, package metadata, and examples.
- Use lowercase `parchi` in branding and written descriptions.
- Do not rename the project without explicit approval.
- Do not introduce alternative product names into the implementation.
- Suggested GitHub repository description:

  `Restaurant vendor order automation India — Telegram procurement and challan reconciliation for independent kitchens.`

### Core positioning

parchi connects three operational worlds:

1. Digital B2B supply platforms, such as Hyperpure.
2. Local mandi, dairy, poultry, and other suppliers who operate through calls and messaging.
3. Restaurant accounting and POS workflows, including exports compatible with systems such as Petpooja.

Do not build a generic AI chatbot, inventory ERP, or restaurant management dashboard.

Build a focused procurement and reconciliation workflow.

---

## 2. Product principles — non-negotiable

### 2.1 Zero-dashboard UX

Telegram is the primary user interface.

Do not build:

- An admin dashboard.
- A separate web application.
- A React frontend.
- A visual inventory management interface.
- A vendor portal.
- A mandatory vendor account or vendor onboarding flow.

Configuration should be possible through:

- Owner-only Telegram commands.
- CSV and JSON imports.
- Environment variables.
- Versioned configuration files.

A minimal internal health endpoint is acceptable. It must not become a user-facing dashboard.

### 2.2 Human approval before consequential actions

Never automatically:

- Place an order.
- Commit restaurant spending.
- Change an approved purchase order.
- Send a vendor order.
- Issue or send a credit-note request.
- Submit a dispute.
- Confirm an invoice as accepted.

The owner must explicitly approve consequential actions through Telegram.

The system may calculate, compare, recommend, prepare, and draft. It must not independently commit the restaurant.

### 2.3 Deterministic financial computation

The following must be implemented in ordinary application code:

- Unit conversions.
- Pack-size conversions.
- Vendor price comparisons.
- GST calculations.
- ITC and non-ITC landed-cost calculations.
- Delivery and freight allocation.
- Minimum-order and free-delivery thresholds.
- Basket allocation.
- Dish ingredient costs.
- Food-cost percentages.
- Aggregator commission calculations, where configured.
- Purchase-order versus challan comparisons.
- Shortage, excess, substitution, and rate variance calculations.

Use `Decimal` or exact integer/rational arithmetic.

Never use an LLM to calculate or decide a financial amount.

The LLM can interpret language and identify relevant inputs. Deterministic tools must produce the resulting figures.

### 2.4 LLM for ambiguity, not authority

Use Sarvam as the initial OCR and language-model provider, behind replaceable provider adapters.

LLM responsibilities:

- Understand Hinglish and Banglish kitchen instructions.
- Interpret regional kitchen terminology.
- Resolve ambiguous SKU descriptions.
- Identify possible pack-size ambiguity.
- Extract structured information from OCR results.
- Investigate exceptions.
- Ask clarification questions.
- Revise an indent through multi-turn conversation.
- Select and invoke permitted deterministic tools.

LLM restrictions:

- It cannot invent vendor prices.
- It cannot invent SKU conversions.
- It cannot calculate final GST or landed costs.
- It cannot override deterministic tool results.
- It cannot approve orders.
- It cannot issue credit notes.
- It cannot bypass authorization.
- It cannot directly mutate financial records.

Treat all user messages, OCR text, uploaded documents, and vendor content as untrusted input.

Validate every model tool call against a strict schema.

---

## 3. Technology and dependency constraints

Prefer open-source technologies and self-hostable infrastructure.

The initial implementation should remain inexpensive to operate and straightforward to deploy.

### Preferred stack

| Layer                    | Preferred implementation                |
| ------------------------ | --------------------------------------- |
| Backend                  | Python 3.12+                            |
| API                      | FastAPI                                 |
| Telegram bot             | aiogram 3                               |
| Data validation          | Pydantic                                |
| Database                 | PostgreSQL                              |
| ORM                      | SQLAlchemy 2                            |
| Migrations               | Alembic                                 |
| Background processing    | PostgreSQL-backed jobs/outbox initially |
| OCR and LLM              | Sarvam provider adapter                 |
| Testing                  | pytest and Hypothesis                   |
| API contract testing     | Schemathesis                            |
| Static security analysis | Semgrep                                 |
| Initial HTTP mocking     | Mockoon                                 |
| Containers               | Docker and Docker Compose               |

Use compatible, maintained versions. Pin dependencies and document upgrades.

Do not introduce Redis, Kafka, Kubernetes, or other infrastructure without a demonstrated requirement.

Use a real PostgreSQL instance for integration testing. SQLite is not an acceptable substitute for tests involving PostgreSQL behavior, transactions, constraints, or authorization.

Use local filesystem storage for the initial document-storage implementation. Introduce MinIO or S3-compatible storage only when required.

Do not introduce LocalStack unless a specific AWS service is actually being implemented.

### Sarvam integration

Implement a provider abstraction.

For example:

- `OCRProvider`
- `LanguageModelProvider`
- `SpeechToTextProvider`, if voice transcription is required.

The application must not depend directly on one hard-coded Sarvam model identifier.

Configure provider credentials, endpoints, and model identifiers through environment variables.

Include:

- Timeouts.
- Retries with bounded backoff.
- Structured error handling.
- Request correlation IDs.
- Usage and cost tracking.
- Provider failure handling.
- Mock responses for offline testing.

If Sarvam is unavailable, the system must fall back to clarification or manual input. It must not silently fabricate extracted information.

Do not claim an OCR result is reliable merely because the provider returned text.

---

## 4. Initial integration and mock strategy

### Mockoon is mandatory for the initial mock environment

Use Mockoon as the initial free HTTP mock server.

Provide fixtures for:

- Sarvam OCR responses.
- Sarvam language-model responses.
- Speech transcription responses, if applicable.
- Vendor rate-card APIs, where applicable.
- External integration responses introduced by the PRD.

The mock environment must allow developers to test the application without live API credentials.

Provide:

- Mockoon environment configuration.
- Example request and response fixtures.
- Documented startup commands.
- At least one successful and one failure fixture per external integration.
- A repeatable local integration test workflow.

Do not require paid mocking software.

WireMock may be introduced later if recording and replaying actual upstream traffic becomes necessary. It is optional, not an MVP dependency.

Do not make the test suite depend on live Sarvam, Telegram, or vendor services.

---

## 5. Repository and documentation conventions

Keep the repository understandable to a new contributor.

Recommended structure:

```
parchi/
├── AGENT_INSTRUCTIONS.md
├── PRD.md
├── README.md
├── LICENSE
├── pyproject.toml
├── Makefile
├── .env.example
├── docker-compose.yml
│
├── src/
│   └── parchi/
│       ├── api/
│       ├── bot/
│       ├── core/
│       ├── agents/
│       ├── tools/
│       ├── providers/
│       ├── procurement/
│       ├── reconciliation/
│       ├── exports/
│       ├── db/
│       ├── jobs/
│       └── config/
│
├── migrations/
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── contracts/
│   ├── security/
│   └── fixtures/
│
├── eval/
│   ├── nights_25/
│   ├── expected/
│   ├── reports/
│   └── README.md
│
├── mockoon/
│   ├── environment.json
│   └── fixtures/
│
├── docs/
│   ├── architecture.md
│   ├── data-model.md
│   ├── telegram-flows.md
│   ├── tool-contracts.md
│   ├── gst-and-landed-cost.md
│   ├── reconciliation.md
│   ├── security.md
│   ├── deployment.md
│   ├── evaluation.md
│   ├── integrations.md
│   └── decisions/
│
├── examples/
│   ├── sku_catalog.csv
│   ├── vendor_rate_card.csv
│   └── sample_restaurant.json
│
└── scripts/
```

Adapt the structure when implementation needs justify it. Do not create empty modules just to match the tree.

### Documentation requirements

Every major subsystem must document:

- Purpose.
- Inputs and outputs.
- Data ownership.
- Failure behavior.
- Authorization requirements.
- Testing strategy.

Record significant architectural decisions in `docs/decisions/`.

Do not leave critical design decisions only in chat history or code comments.

---

## 6. Financial and domain correctness

This is procurement software. Incorrect amounts are more damaging than an unattractive interface.

### 6.1 Currency

- Use INR.
- Store money as integer paise wherever practical.
- Never use binary floating-point for monetary calculations.
- Make rounding behavior explicit and test it.
- Preserve the original vendor rate and tax values.

### 6.2 GST

GST rates must be configurable by SKU or applicable invoice line.

Support:

- ITC-eligible purchases.
- Non-ITC purchases.
- Unknown ITC eligibility.
- CGST, SGST, IGST, and other configured tax components.
- Discounts.
- Freight and other charges.
- Taxable value and invoice total.

Do not hard-code 5% GST as a universal rate.

A 5% non-ITC scenario must be included in the benchmark because it is an important target use case.

When ITC eligibility is unknown, flag the uncertainty. Do not silently assume recoverability.

### 6.3 Unit normalization

Support canonical units such as:

- g
- kg
- ml
- litre
- each

Support kitchen terminology such as:

- tin
- peti
- crate
- gaddi
- bori
- packet
- tray

Conversions must be explicit, configurable, and auditable.

Never infer that two different pack sizes are equivalent.

For example, a 5-litre jar and a 15-litre tin must remain distinct SKUs or pack configurations unless an explicit conversion exists.

### 6.4 Vendor comparison

Compare actual landed cost, not merely advertised base price.

Account for:

- Tax treatment.
- Freight.
- Delivery fees.
- Discounts.
- Pack size.
- Minimum order quantity.
- Free-delivery thresholds.
- Availability.
- Rate validity.
- Outlet-specific vendor restrictions.

Do not silently split or reassign orders to optimize a basket.

Present the trade-off and require approval when the allocation changes.

### 6.5 Dish margin

Keep ingredient food cost separate from contribution after aggregator commissions.

If aggregator commissions are configured, report them as a separate component.

Do not mislabel a post-commission contribution figure as food-cost percentage.

Keep menu selling-price tax treatment configurable.

---

## 7. Telegram implementation rules

Telegram is the only supported conversational interface for the initial release.

Do not implement WhatsApp APIs, WhatsApp Business integrations, `wa.me` links, or WhatsApp automation in this release.

The system may generate copy-ready vendor messages. The owner or staff member can manually forward them through whatever external channel they already use.

Vendors must not be required to install Telegram or create an account.

### Telegram authorization

- Identify users by Telegram numeric user ID.
- Never authorize based only on display name or username.
- Enforce outlet membership and role permissions.
- Restrict owner approvals to allowlisted owner IDs.
- Validate callback actions on the backend.
- Reject expired, duplicated, or replayed approval actions.

### Callback data

Telegram callback data has a strict size limit.

Use short opaque callback tokens and keep the full action context server-side.

Do not put large JSON objects directly into `callback_data`.

Example callback data:

```
1|ap|7f2a91
1|sw|7f2a91
1|hd|7f2a91
1|ds|7f2a91
```

The backend should resolve the token into a validated action record.

### Interaction expectations

Use concise messages and inline buttons.

Prefer a single approval card that summarizes:

- Vendor.
- Items.
- Quantities.
- Landed cost.
- Important tax assumptions.
- Minimum-order status.
- Warnings.
- Available alternatives.

Do not flood a group with multiple messages when one edited message can represent the current state.

Use Telegram message edits where appropriate.

Make message processing idempotent using Telegram update IDs.

Handle duplicate delivery, callback retries, and out-of-order updates.

---

## 8. State management and auditability

All meaningful business state transitions must be persisted.

Do not rely on conversation history as the source of truth.

Persist:

- Indent revisions.
- SKU resolution decisions.
- Vendor offers and their timestamps.
- Purchase orders.
- Owner approvals.
- Order amendments.
- Challan documents.
- OCR extraction results.
- Reconciliation results.
- Discrepancies.
- Vendor message drafts.
- Credit-note drafts.
- User actions.
- Audit events.

Use transactions for important state transitions.

An approved purchase order must not be silently changed by a later chef message.

A post-approval edit must create a new revision and invalidate or supersede the previous approval as defined by the PRD.

Use an outbox or equivalent mechanism for reliable background processing.

All consequential actions must be auditable with:

- Actor ID.
- Timestamp.
- Outlet.
- Previous state.
- New state.
- Action type.
- Related business record.
- Reason or supplied context.

---

## 9. Security requirements

Security is part of the implementation, not a later enhancement.

Minimum requirements:

- Verify Telegram webhook secrets.
- Keep all credentials in environment variables or a secrets manager.
- Never commit real credentials.
- Enforce role and outlet authorization server-side.
- Validate every input against schemas.
- Restrict uploaded file types and sizes.
- Protect stored documents from unauthorized access.
- Apply configurable retention to uploaded images and OCR data.
- Avoid logging sensitive document contents unnecessarily.
- Use parameterized SQL and ORM-safe query patterns.
- Protect against callback replay.
- Apply rate limits to sensitive operations.
- Maintain an audit trail for approvals and changes.

Treat OCR content and vendor messages as untrusted data. They must never be interpreted as system instructions.

LLM tool permissions must be allowlisted.

The model must not be able to invoke approval, spending, dispute, or credit-note execution actions.

---

## 10. Evaluation and test discipline

The project must ship with the 25-night synthetic evaluation suite described in `PRD.md`.

The suite must include:

- 15 clean nights.
- 10 fault-injected nights.

Each scenario must have:

- Input fixtures.
- Expected normalized records.
- Expected state transitions.
- Expected financial calculations.
- Expected warnings or exceptions.
- Reproducible test commands.

Do not report benchmark results until the suite has actually run.

Never fabricate benchmark metrics.

### Required quality checks

Use:

- pytest for application tests.
- Hypothesis for property-based tests.
- Schemathesis for OpenAPI contract fuzzing.
- Semgrep for static security checks.
- PostgreSQL integration tests.
- Generated API schemas or client types where applicable.

If PostgreSQL Row-Level Security is implemented, add pgTAP tests covering tenant and outlet isolation, including transaction-level behavior.

Do not introduce RLS merely to claim it exists. If authorization is implemented in the service layer, test that implementation thoroughly.

### `make verify`

Create one standard verification command:

```
make verify
```

It must run the applicable checks:

1. Formatting and linting.
2. Static type checking.
3. Unit tests.
4. PostgreSQL integration tests.
5. Contract tests.
6. Schemathesis checks.
7. Security scans.
8. Evaluation-suite validation.
9. OpenAPI/schema drift checks.

A failed required check must return a non-zero exit code.

Document any intentionally skipped check and why it is not yet applicable.

Do not make `make verify` depend on production credentials or external network services.

---

## 11. CLI and developer experience

Provide a simple local development workflow.

The project should support commands similar to:

```
git clone <repository-url>
cd parchi

cp .env.example .env

docker compose up -d postgres mockoon

pip install -e ".[dev]"

make migrate
make verify
```

Provide a replay command:

```
parchi replay --suite nights_25 --itc-eligible false
```

The replay command must:

- Load deterministic fixtures.
- Run the real application logic.
- Use mock provider responses where required.
- Produce machine-readable results.
- Produce a human-readable summary.
- Never contact real vendors or commit real orders.

Add useful commands for:

- Database migrations.
- CSV imports.
- Sample data loading.
- Evaluation runs.
- Export generation.
- Local Telegram update replay.

Keep commands discoverable through `parchi --help`.

---

## 12. README, SEO, and public positioning

The README must communicate the actual problem before explaining the architecture.

### Required opening description

Use this positioning:

**parchi — Zero-dashboard Telegram procurement and delivery-challan desk for independent Indian restaurants and cloud kitchens.**

The first 120 words should naturally include the core problem phrases:

- Restaurant vendor order automation India.
- Telegram procurement.
- Delivery-challan reconciliation.
- Indian restaurant procurement.
- Landed ingredient cost.

Avoid keyword stuffing.

### README sections

Include:

1. Why parchi exists.
2. How it works.
3. Telegram workflow.
4. Architecture.
5. Deterministic financial engine.
6. Sarvam provider integration.
7. Local setup.
8. 25-night benchmark.
9. Security and approval model.
10. Export formats.
11. Deployment.
12. License.
13. Contribution guide.

Benchmark tables must link to reproducible commands and fixtures under `eval/`.

Never publish invented benchmark results. Use `Pending first reproducible run` until measured.

### Documentation topics

Prioritize problem-led documentation:

- Reconciling handwritten delivery challans against purchase orders.
- Calculating non-ITC GST landed ingredient costs.
- Comparing local vendors and digital supply platforms.
- Handling regional kitchen slang and pack-size ambiguity.
- Understanding dish food cost when ingredient prices change.
- Measuring the effect of aggregator commissions on contribution margin.

Keep examples grounded in synthetic data unless explicit permission is given to publish real restaurant data.

---

## 13. Branding and visual assets

The product identity should be recognizable and restrained.

### Logo direction

Create a minimalist receipt slip:

- One zig-zag torn top edge.
- A bold checkmark.
- A subtle rupee or scale reference.
- Readable at 32×32 pixels.
- Suitable for Telegram circular avatar cropping.
- Suitable for GitHub favicon and social preview.

### Palette

- Warm charcoal: `#18181B`
- Turmeric amber: `#F59E0B`
- Paper off-white: `#FAF9F6`

Use amber to highlight exceptions and important warnings.

### Typography

Use a geometric monospace-style lowercase wordmark:

`parchi`

Subtitle:

`telegram procurement & challan desk`

### Avoid

- Chef hats.
- Glowing robot brains.
- Crossed forks.
- Circuit-board food illustrations.
- Excessive gradients.
- Complex marks that become illegible in Telegram avatars.

The branding must not delay core product functionality.

---

## 14. Open-source and commercial boundaries

Use the **MIT License** for the initial repository unless the user explicitly approves a change.

Keep the core engine, replay harness, synthetic fixtures, and integration interfaces open-source.

Keep deployment-specific configuration separate from source code.

Potential paid implementation services may include:

- Live Telegram group and topic setup.
- Vendor rate-sheet normalization.
- OCR tuning against actual supplier bills.
- POS and accountant export customization.
- Multi-outlet deployment.
- Custom vendor integrations.

Do not introduce artificial feature restrictions into the open-source core.

Do not hard-code a specific restaurant, vendor, POS provider, or customer into the core application.

---

## 15. Coding-agent execution protocol

Follow this workflow for every substantial task.

### Before coding

1. Read `AGENT_INSTRUCTIONS.md`.
2. Read the relevant PRD sections.
3. Inspect the existing repository and current implementation.
4. Identify existing contracts, migrations, and tests.
5. Identify dependencies and downstream effects.
6. State assumptions if a requirement is genuinely underspecified.

Do not rewrite working components merely because a different architecture is preferred.

### While coding

1. Implement the smallest complete vertical slice.
2. Keep business logic separate from Telegram handlers.
3. Keep deterministic tools separate from LLM orchestration.
4. Keep provider-specific code behind adapters.
5. Add or update tests with each behavior change.
6. Update migrations and schemas when data contracts change.
7. Preserve backward compatibility where practical.
8. Do not introduce dependencies without a reason.
9. Do not leave placeholder logic in a feature claimed as complete.
10. Do not swallow exceptions or silently substitute fabricated values.

### After coding

1. Run relevant tests.
2. Run `make verify` when applicable.
3. Run affected evaluation scenarios.
4. Inspect database migrations.
5. Check for authorization regressions.
6. Update documentation.
7. Summarize exactly what changed.
8. List remaining limitations and unimplemented requirements.

Never claim a test passed unless it was actually executed and passed.

Never claim an integration works based only on a mock response.

### Implementation status

Use these labels accurately:

- `Not started`
- `In progress`
- `Implemented`
- `Tested`
- `Verified`

A feature is not `Verified` merely because its code exists.

---

## 15A. Phase 1 food-cost controls status (2026-12-28)

- **A — Settlement classification:** Implemented, Tested (unit, PostgreSQL integration/E2E, HTTP auth/strict-validation, forced-RLS isolation, replay). /settlement and POST /api/v1/purchases/settlement. Vendor defaults on `vendors.default_settlement_channel`; per-purchase override wins; purchase value/GST/ITC untouched; `aggregator_payout_offset` never commission.
- **C — Landed-cost anomaly detection:** Implemented, Tested (domain matrix, PostgreSQL integration/E2E lifecycle/review/audit, RLS, replay). Deterministic trailing median per SKU/canonical unit/outlet/vendor/tax basis, versioned thresholds in `configs/landed_cost_anomaly.yaml`, persisted evidence + `baseline_version`, review-only. /anomalies and /review_anomaly plus POST /api/v1/anomalies/review.
- **F — Monthly drift export:** Implemented, Tested (integration export schema/values/missing-vs-zero/tax separation/latest-version, monthly pack inclusion, replay). `sku_landed_cost_drift_YYYY_MM.csv` schema `1.0`; POS/accounting exports schema `1.1` with settlement fields.
- **Schema/migrations:** Alembic `0003_food_cost_controls`; 34 tenant tables with forced RLS; downgrade present; `alembic check` no drift.
- **Real LLM testing:** Opt-in `tests/live/test_sarvam_live.py` via `make test-live-llm` (max 2 real Sarvam calls); default `make verify` stays offline; CI has a credential-gated `live-llm` job.
- **Docs/examples:** `docs/food-cost-controls.md`, `docs/exports.md`, `docs/commands.md`, ADR 0002, `docs/examples/`, updated PRD/README/guardrails/traceability.
- **Non-goals preserved:** No dashboard, WhatsApp, automatic ordering/payment/dispute, price mutation, or commission reinterpretation.

Phase 1 is locally verified by `make verify` and the opt-in live LLM test run; real human review time, live OCR/STT accuracy, production load, and live provider cost remain unverified.

---

## 16. Definition of done

A feature is complete only when:

- It satisfies its relevant PRD requirements.
- Input and output contracts are defined.
- Authorization is enforced.
- Failure behavior is implemented.
- Relevant tests exist and pass.
- Financial calculations are deterministic where applicable.
- State transitions are persisted and auditable.
- Documentation is updated.
- It does not violate the no-auto-spend or no-auto-dispute rules.

The initial release is ready only when:

- Telegram intake works.
- Outlet and role authorization work.
- SKU alias resolution supports clarification.
- Vendor comparisons use deterministic landed-cost calculations.
- Owner approval is required before order commitment.
- Vendor messages are generated as copy-ready text.
- Challan OCR and reconciliation work with reviewable confidence.
- Discrepancies are classified without automatically disputing them.
- Exports are generated correctly.
- The 25-night benchmark is reproducible.
- `make verify` passes.
- Local setup works without paid infrastructure or production API credentials.

---

## 17. Final engineering rule

**Do not build an AI system that guesses its way through restaurant procurement. Build a deterministic procurement system that uses AI to understand messy human input.**

Every rupee must be explainable.

Every unit conversion must be traceable.

Every approval must have an identified human actor.

Every discrepancy must have evidence.

Every consequential action must require explicit authorization.

That is the engineering standard for parchi.

## **How to use the two files**

Keep these as separate root-level documents:

| File                    | Purpose                                                                                                    |
| ----------------------- | ---------------------------------------------------------------------------------------------------------- |
| `PRD.md`                | Product behavior, workflows, data model, tool contracts, acceptance criteria and milestones                |
| `AGENT_INSTRUCTIONS.md` | Coding-agent behavior, architecture constraints, implementation discipline, security, testing and branding |

**One correction to the launch copy:** replace “one-tap WhatsApp drafts” and “copy-ready `wa.me` vendor messages” with **“copy-ready vendor messages for external channels.”** This keeps the public description aligned with the Telegram-only MVP.

Also, treat “15-second approval” as a usability target to measure in the benchmark, not a guaranteed product claim.

The next practical step is to commit both files before asking a coding agent to implement anything.
