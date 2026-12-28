# **Final PRD — revised architecture**

The final specification below makes these changes definitive:

- **Sarvam AI:** Primary LLM using Sarvam-105B; Sarvam Vision Document AI for challans and invoices; Saaras v4 for voice-note transcription.
- **Telegram only:** All operational workflows, approvals, purchase drafts, and dispute reviews remain inside Telegram. No WhatsApp API, `wa.me`, SMS gateway, or external vendor messaging integration.
- **Open-source first:** Python, FastAPI, PostgreSQL, Pydantic, SQLAlchemy, Alembic, pgTAP, Docker, and open-source testing tools. Sarvam and Telegram are the explicit hosted-service dependencies.
- **Mockoon first:** Use its free MIT-licensed application/CLI for initial API mocks. Introduce WireMock OSS record-and-replay for sanitized upstream integration fixtures rather than maintaining a large collection of manually written mock routes.
- **Real database testing:** Keep PostgreSQL real in development and CI. No LocalStack, Redis, SQS, or AWS dependency in the MVP.
- **Automated engineering gates:** Schemathesis, pgTAP/RLS tests, OpenAPI/schema drift checks, Semgrep CE, and the 25-night synthetic replay suite run through one `make verify` command.

The provider choices are based on the current [Sarvam Chat Completions](https://docs.sarvam.ai/api/token-factory/chat-completions?utm_source=chatgpt.com), [Sarvam Document AI](https://docs.sarvam.ai/api/api-guides-tutorials/document-ai/overview?utm_source=chatgpt.com), and [Saaras v4 speech-to-text](https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/overview?utm_source=chatgpt.com) documentation. Mockoon's free CLI is MIT-licensed; Telegram's current Bot API supports copy-text buttons, with a 256-character copy-text limit, and limits standard bot file downloads to 20 MB.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://docs.sarvam.ai\&sz=32)

Sarvam API Docs+6



# Product Requirements Document (PRD)

# Telegram Restaurant Procurement & Challan Reconciliation Desk

**Version:** 2.0 — Final\
**Status:** Engineering-ready specification\
**Product category:** Open-source restaurant procurement automation\
**Target market:** Independent Indian restaurants and cloud kitchens, 1–10 outlets\
**Primary interface:** Telegram Bot API\
**AI provider:** Sarvam AI\
**Primary LLM:** Sarvam-105B\
**OCR/document intelligence:** Sarvam Vision — Document AI\
**Voice transcription:** Saaras v4\
**Primary database:** PostgreSQL\
**Backend:** Python + FastAPI\
**Deployment:** Self-hosted Docker Compose\
**License:** MIT (project code; see `LICENSE` and `docs/decisions/0001-telegram-only-and-mit-license.md`)\
**Default timezone:** Asia/Kolkata\
**Currency:** INR\
**Architecture principle:** Deterministic financial operations, LLM-assisted language understanding, explicit human authorization.

---

# 0. Executive Summary

## 0.1 Product vision

Build an open-source, zero-dashboard procurement operations desk for independent Indian restaurants and cloud kitchens.

The product operates inside a restaurant's existing Telegram group.

Kitchen staff submit purchase requirements using ordinary text, Hinglish, Banglish, voice notes, and photographs.

The system converts these informal requests into canonical SKUs, compares configured vendor rates, checks minimum-order constraints, calculates landed costs, presents purchasing decisions to the owner, and reconciles actual deliveries against purchase orders.

Local vendors do not need to install an application, register an account, or join Telegram.

The restaurant owner remains responsible for approving orders and claims.

## 0.2 Core operational workflow

```
KITCHEN INDENT
      |
      v
TELEGRAM TEXT / VOICE
      |
      v
SARVAM LLM
Intent extraction and clarification
      |
      v
SKU ALIAS RESOLUTION
Canonical SKU + pack resolution
      |
      v
DETERMINISTIC TOOLS
Unit conversion
Vendor comparison
GST treatment
Landed cost
Minimum-order checks
      |
      v
OWNER APPROVAL IN TELEGRAM
      |
      v
OWNER-APPROVED PURCHASE SUMMARY
      |
      v
COPYABLE VENDOR ORDER TEXT
      |
      v
STAFF COMMUNICATES OUTSIDE THE SYSTEM
      |
      v
MORNING DELIVERY / CHALLAN PHOTO
      |
      v
SARVAM VISION DOCUMENT AI
OCR + structured extraction
      |
      v
HUMAN CONFIRMATION
      |
      v
DETERMINISTIC RECONCILIATION
      |
      v
OWNER REVIEW IN TELEGRAM
      |
      v
COPYABLE SHORT-SUPPLY CLAIM DRAFT
      |
      v
ACCOUNTING CSV / JSON EXPORT
```

## 0.3 Explicit product boundaries

The application will not send orders to vendors.

It will not send WhatsApp messages.

It will not initiate payment.

It will not automatically raise supplier disputes.

It will generate structured, copyable vendor-order and discrepancy messages inside Telegram. Restaurant staff may copy those messages and use their existing communication channels independently.

The system records a manually declared external communication status when needed. It does not pretend that a copied message was delivered or acknowledged.

## 0.4 Non-negotiable principles

| ID    | Principle             | Implementation                                                                      |
| ----- | --------------------- | ----------------------------------------------------------------------------------- |
| PR-1  | Financial correctness | All money and quantity arithmetic is deterministic                                  |
| PR-2  | Human authorization   | Owner approval required for orders and credit-note requests                         |
| PR-3  | LLM containment       | Sarvam cannot execute SQL or perform arbitrary external actions                     |
| PR-4  | Auditability          | Every decision and material revision is recorded                                    |
| PR-5  | Tenant isolation      | Organization and outlet boundaries enforced in application and PostgreSQL           |
| PR-6  | Fail closed           | Unresolved items, packs, and document values cannot become approved financial facts |
| PR-7  | Open-source first     | Avoid unnecessary proprietary infrastructure                                        |
| PR-8  | Zero dashboard        | Routine operations remain possible within Telegram                                  |
| PR-9  | Replayability         | The full product can be tested without live API credentials                         |
| PR-10 | Provider abstraction  | Sarvam-specific integration is isolated behind adapters                             |

---

# 1. Problem Statement, Goals & Explicit Non-Goals

## 1.1 Problem statement

Independent restaurants currently manage procurement through fragmented communication:

- Head chefs send indents through group messages and voice notes.
- Store helpers manually contact local suppliers.
- Vendor rates are recorded in registers or spreadsheets.
- Restaurant owners compare quotations manually.
- Delivery challans are photographed and shared in groups.
- Ordered and received quantities are compared manually.
- Accountants reconstruct purchases from invoices, chats, and handwritten records.

The same ingredient may have different names across employees, vendors, languages, and locations.

A request for 5 litres may refer to a purchasing quantity, while the vendor's available packs may be 5 L or 15 L.

The cheapest quoted unit price may not produce the cheapest landed cost once freight, free-delivery thresholds, minimum orders, GST, and ITC treatment are considered.

Short deliveries and price differences are frequently identified late or not documented properly.

Existing enterprise procurement tools introduce dashboards and administrative overhead that small restaurants do not need.

The product addresses the operational gap between:

**Demand → SKU normalization → price comparison → approval → delivery evidence → reconciliation → accounting records.**

## 1.2 User personas

### Persona A: Head chef

Responsibilities:

- Manage kitchen requirements.
- Estimate next-day ingredient demand.
- Communicate changing quantities.
- Identify substitutions.
- Coordinate urgent additions.

Pain points:

- Kitchen terminology is inconsistent.
- Staff use different names for the same ingredient.
- Voice notes contain mixed languages.
- Last-minute edits are easily missed.
- Purchasing pack sizes do not always match kitchen consumption units.

Desired experience:

Send:

```
Kal subah 12 kg piyaj, 8 kg alu,
5 litre refined oil aur paneer 6 kg.
Paneer 8 kar dena, weekend rush hai.
```

Receive a structured indent and clarify only what cannot be resolved.

### Persona B: Store helper

Responsibilities:

- Receive deliveries.
- Record delivered quantities.
- Upload challans.
- Identify visible damage or shortage.
- Confirm actual receipt.

Pain points:

- Handwritten documents are difficult to read.
- Quantities and units are inconsistent.
- Split deliveries create confusion.
- Invoice price discrepancies go unnoticed.
- Staff lack evidence when a supplier disagrees.

Desired experience:

Upload one challan image, verify extracted quantities, and receive a simple variance report.

### Persona C: Owner/operator

Responsibilities:

- Select vendors.
- Authorize purchases.
- Monitor procurement cost.
- Review disputes.
- Control financial commitments.
- Provide accounting records.

Pain points:

- Multiple vendors quote different prices.
- Free-delivery minimums affect basket economics.
- Staff frequently ask for purchase approval.
- Previous approvals become unclear after edits.
- Delivery shortages are not consistently recorded.
- Product costs are not connected to dish profitability.

Desired experience:

Review one consolidated Telegram message, approve the exact purchase version, and receive documented discrepancies.

## 1.3 Product goals

| Goal                            | Success target                     |
| ------------------------------- | ---------------------------------- |
| Indent entry                    | Text, voice notes, photos          |
| SKU resolution                  | ≥95% on synthetic benchmark        |
| Pack resolution                 | No silent ambiguous-pack selection |
| Vendor comparison               | Complete landed-cost comparison    |
| Purchase authorization          | 100% explicitly owner-approved     |
| Credit-note draft authorization | 100% explicitly owner-approved     |
| Landed-cost accuracy            | 100%, tolerance ₹0.01              |
| Challan exception recall        | ≥95%                               |
| Owner review                    | Median ≤90 seconds/night           |
| LLM expense                     | Median ≤₹2/night, P95 ≤₹5/night    |
| Replay                          | 25 nights without live credentials |
| Dashboard dependency            | Zero                               |

## 1.4 Explicit non-goals

| ID    | Non-goal                                   |
| ----- | ------------------------------------------ |
| NG-1  | POS replacement                            |
| NG-2  | Recipe-management dashboard                |
| NG-3  | B2B vendor marketplace                     |
| NG-4  | Automatic vendor communication             |
| NG-5  | WhatsApp integration                       |
| NG-6  | SMS gateway                                |
| NG-7  | UPI, NEFT, or bank integration             |
| NG-8  | Automatic credit-note issuance             |
| NG-9  | GST filing or GSTR reconciliation          |
| NG-10 | Full inventory-management ERP              |
| NG-11 | Demand-forecasting platform                |
| NG-12 | Vendor mobile application                  |
| NG-13 | Frontend administration dashboard          |
| NG-14 | Automatic approval based on LLM confidence |

---

# 2. Product Architecture & Technology Decisions

## 2.1 Architecture overview

```
                      TELEGRAM
                          |
                          v
                   TELEGRAM BOT API
                          |
                          v
                  FASTAPI WEBHOOK
                          |
                          v
                 WEBHOOK VALIDATION
                          |
                          v
                  IDEMPOTENCY STORE
                          |
                          v
                CONVERSATION ORCHESTRATOR
                          |
              +-----------+------------+
              |                        |
              v                        v
          SARVAM LLM               MEDIA SERVICE
        Sarvam-105B              Voice / Photos
              |                        |
              |                  +-----+------+
              |                  |            |
              v                  v            v
        TOOL CALL ROUTER      SAARAS V4    SARVAM VISION
              |                STT         DOCUMENT AI
              |                             |
              +--------------+--------------+
                             |
                             v
                      DOMAIN SERVICES
                             |
         +-------------------+-------------------+
         |                   |                   |
         v                   v                   v
       SKU ENGINE       FINANCE ENGINE      RECONCILIATION
         |                   |                   |
         +-------------------+-------------------+
                             |
                             v
                         POSTGRESQL
                             |
                  +----------+-----------+
                  |                      |
                  v                      v
             AUDIT EVENTS          OUTBOX WORKER
                                         |
                                         v
                                   TELEGRAM API
```

## 2.2 Technology stack

| Layer                        | Technology                     | Status                    |
| ---------------------------- | ------------------------------ | ------------------------- |
| Backend                      | Python 3.12+                   | OSS                       |
| HTTP API                     | FastAPI                        | OSS                       |
| Request validation           | Pydantic 2                     | OSS                       |
| Database                     | PostgreSQL 16+                 | OSS                       |
| ORM                          | SQLAlchemy 2                   | OSS                       |
| Migrations                   | Alembic                        | OSS                       |
| Financial arithmetic         | Python Decimal                 | Standard library          |
| Telegram integration         | Telegram Bot API               | External service          |
| LLM                          | Sarvam-105B                    | Hosted API                |
| OCR                          | Sarvam Vision Document AI      | Hosted API                |
| Speech-to-text               | Saaras v4                      | Hosted API                |
| Local database jobs          | PostgreSQL outbox/workers      | OSS                       |
| Mock API                     | Mockoon                        | OSS, MIT                  |
| HTTP recording/replay        | WireMock OSS                   | OSS                       |
| API fuzzing                  | Schemathesis                   | OSS core                  |
| SQL testing                  | pgTAP                          | OSS                       |
| Static security analysis     | Semgrep CE                     | OSS engine                |
| Python linting               | Ruff                           | OSS                       |
| Type checking                | mypy                           | OSS                       |
| Test runner                  | pytest                         | OSS                       |
| Packaging                    | Docker Compose                 | OSS                       |
| CI                           | GitHub Actions                 | Free tier / hosted option |
| Media processing             | Pillow                         | OSS                       |
| Optional image preprocessing | OpenCV                         | OSS                       |
| Logging                      | Python structured JSON logging | OSS                       |
| Optional tracing             | OpenTelemetry                  | OSS                       |

### Technology exclusions

Do not introduce these into the initial deployment:

- React or Next.js administration interface.
- Redis.
- Kafka.
- RabbitMQ.
- Kubernetes.
- LocalStack.
- AWS SQS.
- AWS DynamoDB.
- Terraform.
- Separate vector database.
- Managed queue service.

PostgreSQL is sufficient for transactional persistence, event tracking, job scheduling, and the transactional outbox.

## 2.3 Storage strategy

Default:

```
storage:
  backend: filesystem
  root: ./var/media
```

Production options:

1. Self-hosted filesystem.
2. MinIO (S3-compatible OSS storage).
3. Any S3-compatible storage provider.

No AWS-specific SDK integration is required by the MVP.

PostgreSQL remains the authoritative metadata and business-state database.

Media files are referenced using tenant-scoped storage keys and content hashes.

**NFR-1:** The product must operate without Redis, LocalStack, or an AWS account.

---

# 3. Sarvam AI Integration Specification

Sarvam is the only AI provider in the first-party implementation.

The application must not couple its business logic to Sarvam SDK objects.

Use provider adapters with normalized internal contracts.

## 3.1 Sarvam LLM

**Primary model:** `sarvam-105b`

**Endpoint:**

```
POST https://api.sarvam.ai/v2/chat/completions
```

Responsibilities:

- Interpret kitchen slang.
- Understand code-mixed Hindi-English and Bengali-English.
- Identify item, quantity, unit, and requested date.
- Manage multi-turn revisions.
- Detect ambiguous references.
- Call deterministic procurement tools.
- Investigate reconciliation exceptions.
- Generate concise clarification questions.
- Produce structured responses under JSON Schema.

The Sarvam Chat Completions V2 API supports function/tool calling and JSON Schema structured outputs.

### Required LLM adapter configuration

```
sarvam:
  enabled: true

  llm:
    base_url: "https://api.sarvam.ai"
    endpoint: "/v2/chat/completions"
    model: "sarvam-105b"

    temperature: 0.1
    max_tokens: 4096

    tool_choice: "auto"
    max_tool_rounds: 5

    structured_outputs: true
    timeout_seconds: 60

    retry:
      max_attempts: 3
      initial_backoff_ms: 500
      maximum_backoff_ms: 5000
```

All model settings must be configurable.

**FR-1:** The model must never execute raw SQL.

**FR-2:** The model must not have arbitrary HTTP access.

**FR-3:** Tool names must be allowlisted server-side.

**FR-4:** Tool arguments must be validated before execution.

**FR-5:** The server, not the model, supplies authenticated organization, outlet, and actor context.

**FR-6:** Model output must not directly update financial database fields.

**FR-7:** Model tool calls must have bounded execution rounds.

**FR-8:** Malformed tool arguments must be rejected and logged.

**FR-9:** Unresolved ambiguity must result in a clarification question.

**FR-10:** The orchestrator must retry a recoverable structured-output parsing error at most once before asking for clarification or reporting failure.

## 3.2 Sarvam Document AI / OCR

**Model:** `sarvam-vision-v1`

**Primary operations:**

```
POST /doc-ai/v1/job/extract
POST /doc-ai/v1/job/parse

GET /doc-ai/v1/job/{job_id}/status
GET /doc-ai/v1/job/{job_id}/results
```

Use Extract for structured challan fields.

Use Parse as the fallback for difficult or irregular documents where full document structure is required before normalization.

Sarvam Document AI uses asynchronous jobs:

1. Submit the document.
2. Receive a job ID.
3. Poll the job status.
4. Retrieve completed extraction results.
5. Validate and normalize extracted fields.
6. Present uncertain values to store staff.

Sarvam documents support printed, scanned, and handwritten material across 22 Indian languages and English.

### OCR configuration

```
sarvam:
  document_ai:
    enabled: true
    model: "sarvam-vision-v1"
    primary_operation: "extract"
    fallback_operation: "parse"

    poll_interval_seconds: 3
    maximum_wait_seconds: 180

    max_retry_attempts: 3

    confidence:
      minimum_auto_display: 0.85
      human_confirmation_required_below: 0.85

    preserve_original_image: true
    preserve_extraction_json: true
```

### Extraction fields

```
{
  "document_type": "vendor_challan",
  "vendor_name": "string",
  "challan_number": "string",
  "invoice_number": "string|null",
  "document_date": "YYYY-MM-DD|null",
  "items": [
    {
      "printed_item_description": "string",
      "quantity": 10,
      "unit": "kg",
      "pack_description": "string|null",
      "unit_rate": 30.00,
      "line_amount": 300.00,
      "gst_rate": 0,
      "confidence": {
        "description": 0.97,
        "quantity": 0.82,
        "unit": 0.98,
        "unit_rate": 0.95
      },
      "source_evidence": {
        "page": 1,
        "text": "Onion 10 Kg"
      }
    }
  ]
}
```

This is the application's normalized extraction contract, not an assertion that Sarvam returns this exact wire format.

**FR-11:** OCR must retain confidence per field.

**FR-12:** OCR output is an observation, not a confirmed business transaction.

**FR-13:** The system must preserve the original image.

**FR-14:** The system must not infer unreadable quantities from the purchase order.

**FR-15:** Financial OCR fields below the configured confidence threshold require manual confirmation.

**FR-16:** Every extraction result must retain its original provider job ID and normalized result version.

**FR-17:** OCR failures must not block manual challan entry.

**FR-18:** A failed Sarvam job must be retryable without duplicating challan records.

## 3.3 Sarvam speech-to-text

**Model:** `saaras:v4`

Short Telegram voice notes:

```
POST https://api.sarvam.ai/speech-to-text
```

REST is used for clips up to 30 seconds.

Longer recordings use the Saaras Batch API.

Recommended mode:

```
mode=codemix
```

This preserves natural English and Indic-language mixing.

The transcription must be passed to the same conversation orchestrator used for text messages.

**FR-19:** Voice transcription must retain the original voice-note media reference.

**FR-20:** A transcription must be marked as machine-generated until the user confirms the extracted indent.

**FR-21:** Low-confidence transcription must trigger clarification instead of order creation.

**FR-22:** Quantity and unit interpretation must be independently validated after transcription.

## 3.4 Sarvam error handling

| Failure                   | Required behaviour                                             |
| ------------------------- | -------------------------------------------------------------- |
| 400 invalid request       | Record sanitized error, surface processing failure             |
| 401/403 authentication    | Fail closed, notify owner                                      |
| 429 rate limit            | Bounded exponential retry                                      |
| 500/503                   | Retry within configured limit                                  |
| Timeout                   | Mark pending/unknown; retry idempotently                       |
| Invalid structured output | One repair attempt, then clarification                         |
| OCR partial completion    | Extract successful fields and mark missing fields              |
| OCR permanent failure     | Allow manual quantity entry                                    |
| Model unavailable         | Deterministic workflow remains available for manual operations |

**NFR-2:** A Sarvam outage must not make the database, existing purchase orders, approvals, exports, or manually entered reconciliation unavailable.

## 3.5 Sarvam usage and cost controls

Record every provider request:

```
{
  "provider": "sarvam",
  "operation": "chat_completion",
  "model": "sarvam-105b",
  "organization_id": "org_001",
  "outlet_id": "outlet_001",
  "input_tokens": 1200,
  "output_tokens": 450,
  "latency_ms": 2400,
  "estimated_cost_inr": 0.42,
  "status": "success",
  "created_at": "2026-12-26T21:30:00+05:30"
}
```

Maintain separate usage categories:

- LLM.
- OCR Extract.
- OCR Parse.
- Speech-to-text.

The benchmark's LLM cost metric must exclude OCR and speech costs, but the total AI expenditure must also be reported.

No provider API price must be permanently hardcoded into the business logic.

---

# 4. User Roles & Telegram Interaction Design

## 4.1 Telegram group topology

One organization uses one Telegram supergroup with forum topics enabled.

For each outlet:

```
RESTAURANT PROCUREMENT GROUP
│
├── O1 - Closing Indent
├── O1 - Owner Approvals
├── O1 - Morning Challans
│
├── O2 - Closing Indent
├── O2 - Owner Approvals
├── O2 - Morning Challans
│
└── ... up to outlet 10
```

Each topic stores:

- Telegram chat ID.
- `message_thread_id`.
- Organization ID.
- Outlet ID.
- Workflow type.

Telegram routing must preserve topic context.

No web frontend is required.

## 4.2 Roles and permissions

| Action                    | Head chef | Store helper | Owner | Accountant |
| ------------------------- | --------- | ------------ | ----- | ---------- |
| Submit indent             | Yes       | No           | Yes   | No         |
| Revise indent             | Yes       | No           | Yes   | No         |
| Resolve clarification     | Yes       | No           | Yes   | No         |
| View offers               | Yes       | No           | Yes   | Read-only  |
| Approve PO                | No        | No           | Yes   | No         |
| Reject PO                 | No        | No           | Yes   | No         |
| Confirm delivery          | Optional  | Yes          | Yes   | No         |
| Correct OCR extraction    | No        | Yes          | Yes   | No         |
| Flag discrepancy          | No        | Yes          | Yes   | No         |
| Approve credit-note draft | No        | No           | Yes   | No         |
| Export purchase data      | No        | No           | Yes   | Yes        |

**FR-23:** User authorization must rely on Telegram's immutable user ID.

**FR-24:** Usernames must never be used as the authorization key.

**FR-25:** An unauthorized button click must be rejected even when the button is visible to that user.

**FR-26:** A bot message cannot grant approval permissions.

**FR-27:** Only owner-authorized users can approve a purchase order or credit-note request draft.

## 4.3 Closing indent workflow

### Command

```
/indent
```

Bot:

```
CLOSING INDENT STARTED

Outlet: Lakeview Kitchen
Business date: 27-Dec-2026

Send your requirements using:

1. Text
2. Voice note
3. Photo of handwritten indent

You can send multiple messages.

I will create one consolidated draft.
```

Chef:

```
Kal subah 12 kg piyaj, 8 kg alu,
5 litre refined oil, 6 kg paneer,
2 bundle dhaniya chahiye.
```

Bot:

```
INDENT DRAFT

Outlet: Lakeview Kitchen

1. Onion             12 kg
2. Potato             8 kg
3. Refined oil        5 L
4. Paneer             6 kg
5. Coriander          2 bundles

Resolved: 4
Pack clarification: 1

Refined oil:
Available configured packs:
- 5 L jar
- 15 L tin

Please confirm.
```

Inline keyboard:

```
{
  "inline_keyboard": [
    [
      {
        "text": "5 L Jar",
        "callback_data": "v1|pack|J8mK2pQ7vN4xT6cW9bY1aZ"
      },
      {
        "text": "15 L Tin",
        "callback_data": "v1|pack|L3rD5nV8qP2xM7cA6bY1tZ"
      }
    ],
    [
      {
        "text": "Ask Chef",
        "callback_data": "v1|clarify|R6pN2kM9vB3xT8cW4aY1dZ"
      }
    ]
  ]
}
```

### Quantity revision

Chef:

```
Paneer 6 se 8 kg kar do.
Weekend rush hai.
```

Bot:

```
REVISION SAVED

Paneer:
6 kg → 8 kg

Other lines unchanged.

Indent version: 2
State: DRAFT
```

**FR-28:** Natural-language revisions must update only the referenced lines.

**FR-29:** Every change must produce a new revision.

**FR-30:** Old revisions must remain accessible through audit history.

## 4.4 Vendor comparison

Bot:

```
INDENT READY FOR PRICING

Outlet: Lakeview Kitchen
Items: 5

Comparing configured vendor rates.

Checking:
- Unit price
- Purchasing packs
- Minimum order
- Free delivery threshold
- GST treatment
- Landed cost
```

Example comparison:

```
VENDOR COMPARISON

Option A: Combined vendor basket

Sharma Fresh
- Onion: 12 kg             ₹360
- Potato: 8 kg             ₹240
- Coriander: 2 bundles     ₹80

Local Dairy
- Paneer: 8 kg             ₹2,080

City Wholesale
- Oil: 1 x 5 L jar         ₹710

Taxable value:             ₹3,470
GST:                       ₹0
Delivery:                  ₹50

Gross cash cost:           ₹3,520
Economic landed cost:      ₹3,520

All vendor minimums: PASSED

Alternative basket: ₹3,610

Price observation:
26-Dec-2026, 21:42 IST

Owner authorization required.
```

These figures are sample fixture data.

## 4.5 Owner approvals

Owner approval message:

```
PURCHASE APPROVAL

Outlet: Lakeview Kitchen
Delivery date: 27-Dec-2026
PO: LK-20261227-001
Version: 4

Total cash payable: ₹3,520
Economic landed cost: ₹3,520

Lines: 5
Vendor groups: 3

No vendor communication has occurred.

Choose an action.
```

Keyboard:

```
{
  "inline_keyboard": [
    [
      {
        "text": "Approve",
        "callback_data": "v1|approve|A7vK9pQ2mR4xT6nW8bY1cZ"
      },
      {
        "text": "Reject",
        "callback_data": "v1|reject|B8mT3qN6pV2xR7cW4aY9dZ"
      }
    ],
    [
      {
        "text": "Swap Backup",
        "callback_data": "v1|swap|C4nP8mQ2vR6xT9bW3aY1dZ"
      },
      {
        "text": "Hold Item",
        "callback_data": "v1|hold|D3qN7mP2vK9xT4cW8bY1aZ"
      }
    ]
  ]
}
```

### Callback authorization token

```
{
  "token": "A7vK9pQ2mR4xT6nW8bY1cZ",
  "action": "approve_order",
  "organization_id": "org_001",
  "entity_type": "purchase_order",
  "entity_id": "po_001",
  "entity_version": 4,
  "allowed_role": "owner",
  "allowed_user_ids": [123456789],
  "expires_at": "2026-12-27T02:00:00+05:30",
  "consumed_at": null
}
```

Token must be:

- Cryptographically random.
- Stored hashed.
- Single-use.
- Version-bound.
- Expiring.
- Server-validated against the clicking Telegram user ID.

Callback payload must remain within Telegram's 64-byte limit.

**FR-31:** An approval is valid only for the exact purchase-order version.

**FR-32:** A price, vendor, quantity, or tax change invalidates previous approval.

**FR-33:** A vendor swap requires a new offer comparison.

**FR-34:** Holding an item requires minimum-order recalculation.

**FR-35:** Approval must be transactional and idempotent.

## 4.6 Telegram-only vendor order drafts

Vendors do not need Telegram.

The bot renders a plain-text order for the owner or authorized employee.

```
VENDOR ORDER DRAFT

Vendor: Sharma Fresh
Outlet: Lakeview Kitchen

Delivery required:
27-Dec-2026
06:00 AM - 08:00 AM

Order:

1. Onion - 12 kg
2. Potato - 8 kg
3. Coriander leaves - 2 bundles

Reference:
LK-20261227-001

Please confirm availability,
final quantity and delivery timing.

STATUS:
Owner approved.
External communication not yet confirmed.
```

Use Telegram's `copy_text` button for short values or messages of 256 characters or fewer.

For longer order drafts, display the complete text in a normal Telegram message so staff can select and copy it using the Telegram client.

Example keyboard:

```
{
  "inline_keyboard": [
    [
      {
        "text": "Copy PO Number",
        "copy_text": {
          "text": "LK-20261227-001"
        }
      }
    ],
    [
      {
        "text": "Mark Shared Externally",
        "callback_data": "v1|shared|E5qN8mP2vR7xT3cW6aY9bZ"
      }
    ]
  ]
}
```

**FR-36:** The system must not send vendor messages through any external messaging provider.

**FR-37:** External communication status must be manually declared.

**FR-38:** A manually marked communication must not be represented as verified delivery.

**FR-39:** Vendor acknowledgement must be recorded only when staff explicitly reports it.

**FR-40:** Only an approved PO snapshot can generate a vendor-order draft.

## 4.7 Morning challan workflow

Store helper:

```
/morning_challan
```

Bot:

```
MORNING CHALLAN

Outlet: Lakeview Kitchen

Please upload:
- Challan photograph
- Invoice document
- Multiple pages if applicable

Original document will be retained.
```

After upload:

```
CHALLAN RECEIVED

Vendor: Sharma Fresh
PO: LK-20261227-001

Document processing started.

Extraction status:
PENDING

Please wait for structured extraction.
```

Extraction result:

```
CHALLAN VERIFICATION

Challan: SF-1288

1. Onion
   Ordered: 12 kg
   Extracted: 10 kg
   Difference: -2 kg
   Quantity confidence: 82%

2. Potato
   Ordered: 8 kg
   Extracted: 8 kg
   Difference: 0

3. Coriander
   Ordered: 2 bundles
   Extracted: 2 bundles
   Difference: 0

Onion quantity requires confirmation.

No discrepancy has been finalized.
```

Keyboard:

```
{
  "inline_keyboard": [
    [
      {
        "text": "Confirm Extraction",
        "callback_data": "v1|confirmreceipt|F3qN7mP2vK9xT4cW8bY1aZ"
      }
    ],
    [
      {
        "text": "Correct Quantity",
        "callback_data": "v1|correctline|G8rM2pN6vQ4xT9cW3bY1dZ"
      },
      {
        "text": "Flag Dispute",
        "callback_data": "v1|dispute|H5qN9vM2pR7xT3bW6aY8cZ"
      }
    ]
  ]
}
```

After human confirmation:

```
RECONCILIATION COMPLETE

PO: LK-20261227-001
Challan: SF-1288

Confirmed shortage:

Onion: 2 kg
Expected variance value: ₹60

Remaining lines:
Matched.

Receipt state:
PARTIALLY RECEIVED

Owner review required.

No credit-note draft has been authorized.
```

Owner receives:

```
SHORT-SUPPLY REVIEW

Vendor: Sharma Fresh
Outlet: Lakeview Kitchen

PO: LK-20261227-001
Challan: SF-1288

Shortage:
Onion - 2 kg
Expected value - ₹60

Evidence:
- Original challan image
- OCR extraction
- Staff-confirmed quantity
- Approved purchase order

Choose:
```

Keyboard:

```
{
  "inline_keyboard": [
    [
      {
        "text": "Approve Claim Draft",
        "callback_data": "v1|cnapprove|K7pN2vM8qR4xT9cW3bY1aZ"
      }
    ],
    [
      {
        "text": "Ask for Review",
        "callback_data": "v1|cnclarify|M4qN8pR2vT7xK9cW3bY1aZ"
      },
      {
        "text": "Close Without Claim",
        "callback_data": "v1|cnclose|N6pR3qM9vK2xT8cW4bY1aZ"
      }
    ]
  ]
}
```

Credit-note request draft generation happens only after explicit owner approval.

---

# 5. Functional Requirements & Tool Contracts

## 5.1 Responsibility separation

| Task                           | Sarvam LLM      | Deterministic tool          |
| ------------------------------ | --------------- | --------------------------- |
| Interpret slang                | Yes             | No                          |
| Detect requested changes       | Yes             | No                          |
| Ask clarifying questions       | Yes             | No                          |
| Match canonical SKU            | Calls tool      | Yes                         |
| Convert units                  | No              | Yes                         |
| Calculate vendor cost          | No              | Yes                         |
| Check minimum order            | No              | Yes                         |
| Calculate GST                  | No              | Yes                         |
| Calculate dish food cost       | No              | Yes                         |
| Detect challan line candidates | Helps interpret | Tool validates              |
| Calculate shortage             | No              | Yes                         |
| Compare invoice rates          | No              | Yes                         |
| Approve a PO                   | Never           | Owner authorization service |
| Approve credit-note draft      | Never           | Owner authorization service |

**FR-41:** The LLM must not perform financial arithmetic.

**FR-42:** Financial tools must expose typed, versioned contracts.

**FR-43:** All monetary values returned to orchestration must be integer paise.

**FR-44:** Quantity conversions must use SKU-specific conversion factors.

**FR-45:** The LLM must not invent vendor prices or available packs.

## 5.2 Deterministic financial conventions

Money:

```
₹1.00 = 100 paise
```

Tax:

```
5% = 500 basis points
18% = 1800 basis points
```

Units:

```
1 kg = 1000 g
1 litre = 1000 ml
1 tonne = 1000 kg
```

Use:

- `Decimal` for arithmetic.
- `BIGINT` paise for money.
- `NUMERIC(18,6)` for quantities.
- Explicit conversion factors.
- Versioned tax configurations.

Never use binary floating-point for persisted money.

### GST and ITC treatment

The product must distinguish:

1. GST charged by the supplier on the purchased ingredient.
2. GST treatment of the restaurant's own restaurant-service output.
3. Actual ITC eligibility of the input purchase.

The restaurant's 5% output GST category and its no-ITC condition must not be confused with an assumption that every input supplier's invoice is taxed at 5%.

A CA-configured policy determines recoverability.

```
{
  "restaurant_tax_profile": "restaurant_5_no_itc",
  "supplier_invoice_gst_rate_bps": 500,
  "itc_status": "ineligible",
  "allowed_itc_values": [
    "eligible",
    "ineligible",
    "partial",
    "unknown"
  ]
}
```

Calculation:

```
taxable_value =
    quantity × taxable_unit_rate

gross_cash_cost =
    taxable_value
    + CGST
    + SGST
    + IGST
    + freight
    + non-tax charges

recoverable_input_tax =
    amount actually recoverable
    under configured CA policy

economic_landed_cost =
    gross_cash_cost
    - recoverable_input_tax

landed_unit_cost =
    economic_landed_cost / received_base_quantity
```

**FR-46:** The system must display gross cash payable separately from economic landed cost.

**FR-47:** Unknown ITC treatment must not be automatically treated as recoverable.

**FR-48:** The tax profile and version used for each calculation must be persisted.

## 5.3 Tool 1: `resolve_sku_alias`

Purpose:

Resolve informal kitchen names, multilingual slang, aliases, and pack descriptions into canonical SKUs.

### Input Schema

```
{
  "type": "object",
  "additionalProperties": false,
  "required": ["query_text", "language"],
  "properties": {
    "query_text": {
      "type": "string",
      "minLength": 1,
      "maxLength": 240
    },
    "language": {
      "type": "string",
      "enum": ["en", "hi_en", "bn_en", "mixed"]
    },
    "expected_category": {
      "type": ["string", "null"]
    },
    "requested_quantity": {
      "type": ["object", "null"],
      "additionalProperties": false,
      "required": ["value", "unit"],
      "properties": {
        "value": {
          "type": "number",
          "exclusiveMinimum": 0
        },
        "unit": {
          "type": "string",
          "enum": [
            "g",
            "kg",
            "ml",
            "l",
            "each",
            "bundle",
            "dozen",
            "pack"
          ]
        }
      }
    },
    "pack_hint": {
      "type": ["string", "null"]
    }
  }
}
```

### Output Schema

```
{
  "type": "object",
  "additionalProperties": false,
  "required": [
    "status",
    "selected",
    "candidates",
    "clarification_question"
  ],
  "properties": {
    "status": {
      "type": "string",
      "enum": [
        "resolved",
        "ambiguous_sku",
        "ambiguous_pack",
        "not_found",
        "invalid_quantity"
      ]
    },
    "selected": {
      "type": ["object", "null"],
      "properties": {
        "sku_id": {"type": "string"},
        "pack_id": {"type": "string"},
        "display_name": {"type": "string"},
        "base_unit": {"type": "string"}
      }
    },
    "candidates": {
      "type": "array",
      "items": {
        "type": "object",
        "required": [
          "sku_id",
          "pack_id",
          "display_name",
          "pack_label",
          "match_score"
        ],
        "properties": {
          "sku_id": {"type": "string"},
          "pack_id": {"type": "string"},
          "display_name": {"type": "string"},
          "pack_label": {"type": "string"},
          "match_score": {
            "type": "number",
            "minimum": 0,
            "maximum": 1
          },
          "reason": {"type": "string"}
        }
      }
    },
    "clarification_question": {
      "type": ["string", "null"]
    }
  }
}
```

### Example output

```
{
  "status": "ambiguous_pack",
  "selected": null,
  "candidates": [
    {
      "sku_id": "sku_oil_refined",
      "pack_id": "pack_oil_5l",
      "display_name": "Refined Oil",
      "pack_label": "5 L Jar",
      "match_score": 0.99,
      "reason": "SKU matched, pack not resolved"
    },
    {
      "sku_id": "sku_oil_refined",
      "pack_id": "pack_oil_15l",
      "display_name": "Refined Oil",
      "pack_label": "15 L Tin",
      "match_score": 0.99,
      "reason": "SKU matched, pack not resolved"
    }
  ],
  "clarification_question": "Did you mean the 5 L jar or 15 L tin?"
}
```

### Business rules

- Exact approved aliases take priority.
- Fuzzy matching returns candidates.
- Unapproved new aliases remain provisional.
- SKU and purchasing pack are resolved independently.
- Uncertain matches require clarification.
- Scores cannot independently authorize purchasing.

## 5.4 Tool 2: `get_vendor_offers`

Purpose:

Calculate the available vendor options and their total procurement cost.

### Input Schema

```
{
  "type": "object",
  "additionalProperties": false,
  "required": [
    "outlet_id",
    "delivery_date",
    "items"
  ],
  "properties": {
    "outlet_id": {
      "type": "string"
    },
    "delivery_date": {
      "type": "string",
      "format": "date"
    },
    "delivery_slot": {
      "type": ["string", "null"]
    },
    "basket_mode": {
      "type": "string",
      "enum": ["same_vendor", "allow_split"]
    },
    "items": {
      "type": "array",
      "minItems": 1,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": [
          "sku_id",
          "requested_base_qty",
          "base_unit"
        ],
        "properties": {
          "sku_id": {"type": "string"},
          "requested_base_qty": {
            "type": "number",
            "exclusiveMinimum": 0
          },
          "base_unit": {"type": "string"},
          "allowed_pack_ids": {
            "type": "array",
            "items": {"type": "string"}
          }
        }
      }
    }
  }
}
```

### Output Schema

```
{
  "type": "object",
  "additionalProperties": false,
  "required": ["status", "offers", "warnings"],
  "properties": {
    "status": {
      "type": "string",
      "enum": [
        "ok",
        "needs_pack_resolution",
        "no_offers"
      ]
    },
    "offers": {
      "type": "array",
      "items": {
        "type": "object",
        "required": [
          "vendor_id",
          "vendor_name",
          "is_stale",
          "covers_all_items",
          "lines",
          "basket"
        ],
        "properties": {
          "vendor_id": {"type": "string"},
          "vendor_name": {"type": "string"},
          "is_stale": {"type": "boolean"},
          "price_observed_at": {
            "type": "string",
            "format": "date-time"
          },
          "covers_all_items": {"type": "boolean"},
          "lines": {
            "type": "array",
            "items": {
              "type": "object",
              "required": [
                "sku_id",
                "pack_id",
                "pack_count",
                "delivered_base_qty",
                "unit_price_paise",
                "gst_rate_bps",
                "itc_status"
              ],
              "properties": {
                "sku_id": {"type": "string"},
                "pack_id": {"type": "string"},
                "pack_count": {
                  "type": "integer",
                  "minimum": 1
                },
                "delivered_base_qty": {
                  "type": "number"
                },
                "unit_price_paise": {
                  "type": "integer",
                  "minimum": 0
                },
                "taxable_value_paise": {
                  "type": "integer"
                },
                "gst_rate_bps": {
                  "type": "integer"
                },
                "itc_status": {
                  "type": "string",
                  "enum": [
                    "eligible",
                    "ineligible",
                    "partial",
                    "unknown"
                  ]
                }
              }
            }
          },
          "basket": {
            "type": "object",
            "required": [
              "taxable_total_paise",
              "gst_total_paise",
              "recoverable_tax_paise",
              "gross_cash_cost_paise",
              "economic_landed_cost_paise",
              "delivery_fee_paise",
              "minimum_order_met",
              "minimum_order_shortfall_paise"
            ],
            "properties": {
              "taxable_total_paise": {"type": "integer"},
              "gst_total_paise": {"type": "integer"},
              "recoverable_tax_paise": {"type": "integer"},
              "gross_cash_cost_paise": {"type": "integer"},
              "economic_landed_cost_paise": {"type": "integer"},
              "delivery_fee_paise": {"type": "integer"},
              "minimum_order_met": {"type": "boolean"},
              "minimum_order_shortfall_paise": {
                "type": "integer",
                "minimum": 0
              }
            }
          }
        }
      }
    },
    "warnings": {
      "type": "array",
      "items": {"type": "string"}
    }
  }
}
```

### Rules

**FR-49:** Compare complete vendor baskets.

**FR-50:** Include freight and delivery fees.

**FR-51:** Evaluate free-delivery thresholds after basket splits.

**FR-52:** Calculate pack overbuy.

**FR-53:** Mark stale pricing visibly.

**FR-54:** Never create missing offers or guessed market prices.

**FR-55:** A vendor with insufficient stock must not be shown as a fully available basket.

**FR-56:** Display both cash payable and economic landed cost.

## 5.5 Tool 3: `simulate_dish_margin`

Purpose:

Calculate indicative ingredient-level food cost for a dish.

This is a lightweight cost simulation, not a full recipe-management system.

### Input Schema

```
{
  "type": "object",
  "additionalProperties": false,
  "required": [
    "dish_name",
    "menu_price_paise",
    "menu_price_includes_tax",
    "ingredients"
  ],
  "properties": {
    "dish_name": {
      "type": "string"
    },
    "menu_price_paise": {
      "type": "integer",
      "minimum": 0
    },
    "menu_price_includes_tax": {
      "type": "boolean"
    },
    "output_tax_rate_bps": {
      "type": "integer",
      "minimum": 0
    },
    "discount_paise": {
      "type": "integer",
      "minimum": 0
    },
    "ingredients": {
      "type": "array",
      "minItems": 1,
      "items": {
        "type": "object",
        "required": [
          "sku_id",
          "quantity_per_portion",
          "unit"
        ],
        "properties": {
          "sku_id": {"type": "string"},
          "quantity_per_portion": {
            "type": "number",
            "exclusiveMinimum": 0
          },
          "unit": {"type": "string"}
        }
      }
    },
    "food_cost_target_pct": {
      "type": ["number", "null"],
      "minimum": 0,
      "maximum": 100
    }
  }
}
```

### Output Schema

```
{
  "type": "object",
  "additionalProperties": false,
  "required": [
    "status",
    "dish_name",
    "ingredient_cost_paise",
    "net_selling_price_paise",
    "food_cost_pct",
    "ingredient_gross_profit_paise",
    "breakdown"
  ],
  "properties": {
    "status": {
      "type": "string",
      "enum": [
        "ok",
        "missing_cost",
        "invalid_unit"
      ]
    },
    "dish_name": {"type": "string"},
    "ingredient_cost_paise": {
      "type": ["integer", "null"]
    },
    "net_selling_price_paise": {
      "type": ["integer", "null"]
    },
    "food_cost_pct": {
      "type": ["number", "null"]
    },
    "ingredient_gross_profit_paise": {
      "type": ["integer", "null"]
    },
    "breakdown": {
      "type": "array",
      "items": {
        "type": "object",
        "required": [
          "sku_id",
          "quantity_per_portion",
          "unit_cost_paise",
          "ingredient_cost_paise"
        ],
        "properties": {
          "sku_id": {"type": "string"},
          "quantity_per_portion": {"type": "number"},
          "unit_cost_paise": {"type": "integer"},
          "ingredient_cost_paise": {"type": "integer"}
        }
      }
    }
  }
}
```

Calculation:

```
ingredient_cost =
    SUM(quantity per portion × current ingredient unit cost)

net_selling_price =
    selling price excluding applicable output GST
    and discounts

food_cost_pct =
    ingredient_cost / net_selling_price × 100

ingredient_gross_profit =
    net_selling_price - ingredient_cost
```

**FR-57:** Missing ingredient cost must return `missing_cost`.

**FR-58:** Store the underlying price snapshot.

**FR-59:** Exclude labour, rent, utilities, packaging, and overhead unless supplied as separate cost inputs.

## 5.6 Tool 4: `reconcile_challan`

Purpose:

Compare confirmed delivered quantities and invoice rates with the approved purchase order.

### Input Schema

```
{
  "type": "object",
  "additionalProperties": false,
  "required": [
    "purchase_order_id",
    "delivery_id",
    "challan_reference",
    "delivery_is_final",
    "lines"
  ],
  "properties": {
    "purchase_order_id": {
      "type": "string"
    },
    "delivery_id": {
      "type": "string"
    },
    "challan_reference": {
      "type": "string"
    },
    "invoice_reference": {
      "type": ["string", "null"]
    },
    "delivery_is_final": {
      "type": "boolean"
    },
    "lines": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": [
          "po_line_id",
          "received_pack_id",
          "pack_count",
          "invoice_unit_rate_paise",
          "evidence_confidence",
          "human_confirmed"
        ],
        "properties": {
          "po_line_id": {"type": "string"},
          "received_pack_id": {"type": "string"},
          "pack_count": {
            "type": "number",
            "minimum": 0
          },
          "loose_base_qty": {
            "type": "number",
            "minimum": 0
          },
          "invoice_unit_rate_paise": {
            "type": ["integer", "null"],
            "minimum": 0
          },
          "invoice_gst_rate_bps": {
            "type": ["integer", "null"],
            "minimum": 0
          },
          "evidence_confidence": {
            "type": "number",
            "minimum": 0,
            "maximum": 1
          },
          "human_confirmed": {
            "type": "boolean"
          },
          "source_line_text": {
            "type": ["string", "null"]
          }
        }
      }
    }
  }
}
```

### Output Schema

```
{
  "type": "object",
  "additionalProperties": false,
  "required": [
    "status",
    "reconciliation_id",
    "lines",
    "owner_review_required",
    "can_propose_credit_note_request"
  ],
  "properties": {
    "status": {
      "type": "string",
      "enum": [
        "matched",
        "discrepancy",
        "partial_delivery",
        "needs_confirmation",
        "blocked"
      ]
    },
    "reconciliation_id": {
      "type": "string"
    },
    "lines": {
      "type": "array",
      "items": {
        "type": "object",
        "required": [
          "po_line_id",
          "ordered_base_qty",
          "current_delivery_qty",
          "cumulative_received_qty",
          "remaining_qty",
          "quantity_variance",
          "price_variance_paise",
          "variance_type"
        ],
        "properties": {
          "po_line_id": {"type": "string"},
          "ordered_base_qty": {"type": "number"},
          "current_delivery_qty": {"type": "number"},
          "cumulative_received_qty": {"type": "number"},
          "remaining_qty": {"type": "number"},
          "quantity_variance": {"type": "number"},
          "price_variance_paise": {"type": "integer"},
          "variance_type": {
            "type": "array",
            "items": {
              "type": "string",
              "enum": [
                "short",
                "excess",
                "price_mismatch",
                "gst_mismatch",
                "unit_mismatch",
                "unconfirmed"
              ]
            }
          }
        }
      }
    },
    "owner_review_required": {
      "type": "boolean"
    },
    "can_propose_credit_note_request": {
      "type": "boolean"
    }
  }
}
```

Rules:

**FR-60:** All received lines must map to PO lines.

**FR-61:** All quantity conversions must use configured pack definitions.

**FR-62:** Current delivery and cumulative delivery must be calculated separately.

**FR-63:** Partial delivery cannot be treated as final shortage automatically.

**FR-64:** Invoice rates must be compared with approved PO rates.

**FR-65:** GST differences must be independently reported.

**FR-66:** Unconfirmed quantities must not be considered final receipts.

**FR-67:** A credit-note draft can be proposed only for confirmed discrepancies meeting configured claim conditions.

## 5.7 Tool 5: `draft_vendor_message`

Purpose:

Render an owner-approved vendor purchase or short-supply request as copyable text in Telegram.

This tool does not communicate with an external service.

### Input Schema

```
{
  "type": "object",
  "additionalProperties": false,
  "required": [
    "purpose",
    "entity_id",
    "locale",
    "style"
  ],
  "properties": {
    "purpose": {
      "type": "string",
      "enum": [
        "purchase_order",
        "short_supply_credit_note"
      ]
    },
    "entity_id": {
      "type": "string"
    },
    "locale": {
      "type": "string",
      "enum": [
        "en",
        "hi_en",
        "bn_en"
      ]
    },
    "style": {
      "type": "string",
      "enum": [
        "concise",
        "polite"
      ]
    }
  }
}
```

### Output Schema

```
{
  "type": "object",
  "additionalProperties": false,
  "required": [
    "status",
    "telegram_text",
    "copy_text_value",
    "requires_manual_external_action",
    "external_send_performed",
    "approved_version"
  ],
  "properties": {
    "status": {
      "type": "string",
      "enum": [
        "drafted",
        "blocked_not_approved",
        "stale_approval",
        "invalid_entity"
      ]
    },
    "telegram_text": {
      "type": ["string", "null"]
    },
    "copy_text_value": {
      "type": ["string", "null"],
      "maxLength": 256
    },
    "requires_manual_external_action": {
      "type": "boolean",
      "const": true
    },
    "external_send_performed": {
      "type": "boolean",
      "const": false
    },
    "approved_version": {
      "type": ["integer", "null"]
    },
    "draft_id": {
      "type": ["string", "null"]
    }
  }
}
```

Preconditions:

For purchase order:

```
PO.status == APPROVED
AND
PO.version == PO.approved_version
AND
approval.actor_role == owner
```

For short supply:

```
Reconciliation.status == CREDIT_NOTE_APPROVED
AND
approval.actor_role == owner
AND
reconciliation.version == approved_version
```

**FR-68:** A stale or unapproved entity cannot generate a draft.

**FR-69:** A credit-note request draft cannot be generated solely from OCR output.

**FR-70:** Generated text must preserve approved quantities, rates, and references.

**FR-71:** The output must not claim a vendor has agreed or confirmed anything without recorded evidence.

**FR-72:** The application must not send the draft externally.

---

# 6. State Machine & Edge-Case Handling

## 6.1 Purchase-order state machine

```
DRAFT
  |
  v
COLLECTING
  |
  v
NEEDS_CLARIFICATION
  |
  v
READY_FOR_PRICING
  |
  v
PRICED
  |
  v
PENDING_OWNER_APPROVAL
  |
  v
APPROVED
  |
  v
RENDERED_FOR_COPY
  |
  v
MARKED_SHARED_EXTERNALLY
  |
  v
VENDOR_ACKNOWLEDGED
  |
  v
PARTIALLY_RECEIVED
  |
  v
RECEIVED
  |
  v
RECONCILIATION_PENDING
  |
  v
RECONCILED
  |
  v
CLOSED
```

Alternative states:

```
REJECTED
CANCELLED
EXPIRED
```

`MARKED_SHARED_EXTERNALLY` and `VENDOR_ACKNOWLEDGED` are manual declarations, not integration-generated confirmations.

**EC-1:** All state transitions must be backend-validated.

**EC-2:** Every transition creates an audit event.

**EC-3:** Every financial approval must reference an exact entity version.

**EC-4:** Material changes invalidate previous approval.

## 6.2 Duplicate Telegram updates

Use Telegram `update_id` as the idempotency identifier.

Flow:

```
Webhook received
      |
      v
Verify secret header
      |
      v
Insert update_id
      |
      v
Unique constraint check
      |
      +---- Duplicate ---> Return success without side effects
      |
      v
Process once
      |
      v
Database transaction
      |
      v
Outbox message
      |
      v
Return HTTP 200
```

Example:

```
UNIQUE (bot_id, update_id)
```

**EC-5:** Duplicate update deliveries must not duplicate indents, orders, approvals, deliveries, or audit actions.

**EC-6:** Duplicate callback deliveries must not repeat their action.

**EC-7:** Outgoing Telegram messages must use an outbox idempotency key.

**EC-8:** Callback-token consumption and associated state transition must happen atomically.

## 6.3 Blurry or partial challan images

Processing:

```
UPLOAD
  |
  v
FILE VALIDATION
  |
  v
IMAGE NORMALIZATION
  |
  v
SARVAM DOCUMENT AI
  |
  v
EXTRACTION RESULT
  |
  v
FIELD CONFIDENCE
  |
  v
PO LINE MATCHING
  |
  v
STORE HELPER CONFIRMATION
  |
  v
RECONCILIATION
```

Edge cases:

- Blurry handwriting.
- Partial document capture.
- Multiple invoice pages.
- Cropped quantity column.
- Glare.
- Rotated photo.
- Regional-language item descriptions.
- Two challans photographed together.
- Unreadable rates.
- Missing item lines.

**EC-9:** Never infer an unreadable quantity from PO expectations.

**EC-10:** Preserve original evidence.

**EC-11:** Financial fields below 0.85 confidence require manual confirmation by default.

**EC-12:** Partial extraction is permitted, but the entire reconciliation remains provisional if critical fields are missing.

### Telegram file-size restriction

Standard Telegram Bot API `getFile` downloads are currently limited to 20 MB.

Therefore:

- Accept ordinary compressed Telegram photos.
- Accept document attachments within the supported limit.
- Inspect MIME types and actual file size.
- Ask staff to compress or resend oversized documents.
- Do not claim unlimited file support.

## 6.4 Ambiguous pack sizes

Example:

```
Request: 5 litre refined oil

Pack master:
- 5 L jar
- 15 L tin
```

**EC-13:** SKU resolution must remain separate from pack selection.

**EC-14:** Do not round required quantities into purchasing packs without showing overbuy.

**EC-15:** Human selection is required if pack identity remains ambiguous.

Example:

```
{
  "requested_base_qty": 12,
  "base_unit": "l",
  "selected_pack": "15 L tin",
  "pack_count": 1,
  "delivered_base_qty": 15,
  "overbuy_base_qty": 3
}
```

## 6.5 Midnight quantity revisions

Default timezone: `Asia/Kolkata`.

Default business-day rollover: 03:00 IST.

Each outlet may configure its own rollover.

**EC-16:** Business date must not be derived solely from UTC date.

**EC-17:** Every revision creates an immutable version.

**EC-18:** Revising an approved PO creates a new pending version.

**EC-19:** The original approved snapshot remains immutable.

Example:

```
PO v4:
Paneer 8 kg
Approved 00:25 IST

Revision:
Paneer 10 kg
Received 00:43 IST

Result:
PO v4 remains approved.
PO v5 requires owner approval.
```

## 6.6 Split deliveries

One PO may have multiple delivery records.

Example:

```
Ordered onion: 20 kg

Delivery 1: 8 kg
Delivery 2: 7 kg
Delivery 3: 5 kg

Cumulative: 20 kg
Final shortage: 0 kg
```

**EC-20:** Every delivery must have a unique delivery ID.

**EC-21:** Reconciliation uses cumulative received quantities.

**EC-22:** The first incomplete delivery must not automatically raise a final shortage claim.

## 6.7 Basket split and minimum-order failures

Example:

```
Vendor free delivery: ₹2,500

Original basket: ₹2,650
After swap: ₹2,200
```

**EC-23:** Every item hold and vendor swap triggers basket recalculation.

**EC-24:** Delivery charges must be recalculated after each split.

**EC-25:** Do not insert unwanted items to satisfy minimum-order thresholds.

## 6.8 Additional exceptions

| ID    | Exception                       | Handling                                                |
| ----- | ------------------------------- | ------------------------------------------------------- |
| EC-26 | Vendor substitution             | Owner selection and approval                            |
| EC-27 | Stale rate card                 | Mark stale and require reconfirmation                   |
| EC-28 | Price mismatch                  | Independent financial discrepancy                       |
| EC-29 | GST mismatch                    | Separate tax discrepancy                                |
| EC-30 | Quantity overreceipt            | Record excess; no silent stock increase                 |
| EC-31 | Duplicate challan               | Hash and reference-based duplicate detection            |
| EC-32 | Expired approval token          | Reject and regenerate                                   |
| EC-33 | Unauthorized outlet action      | Reject                                                  |
| EC-34 | Missing vendor phone/contact    | No blocking dependency; copyable draft remains possible |
| EC-35 | No vendor offer                 | Return no-offer status                                  |
| EC-36 | Unknown unit                    | Ask for clarification                                   |
| EC-37 | Invalid model tool arguments    | Reject and log                                          |
| EC-38 | Sarvam timeout                  | Retry or manual workflow                                |
| EC-39 | Missing invoice                 | Keep receipt separate from invoice confirmation         |
| EC-40 | Repeated callback               | Return previous action result                           |
| EC-41 | Failed extraction job           | Manual entry remains available                          |
| EC-42 | Material PO edit after approval | Invalidate old approval                                 |

---

# 7. Database Model & Accounting Export

## 7.1 Database

PostgreSQL 16+.

Use:

- UUID/ULID identifiers.
- `NUMERIC(18,6)` for quantities.
- `BIGINT` paise for money.
- `JSONB` for bounded provider extraction payloads and audit snapshots.
- `TIMESTAMPTZ` for timestamps.
- Foreign keys and unique constraints.
- Row Level Security on tenant-owned tables.

## 7.2 Core tables

### Organizations and outlets

```
organizations
-------------
id
name
default_timezone
currency
business_day_cutoff
restaurant_tax_profile
created_at

outlets
-------
id
organization_id
name
address
state_code
gstin
timezone
business_day_cutoff
is_active
created_at
```

### Users and roles

```
users
-----
id
telegram_user_id
telegram_username
display_name
created_at

organization_memberships
------------------------
id
organization_id
user_id
role
is_active
created_at
```

### Telegram

```
telegram_chats
--------------
id
organization_id
telegram_chat_id
chat_type
is_bound

telegram_topics
---------------
id
organization_id
outlet_id
workflow_type
message_thread_id
topic_name
```

### SKU master

```
skus
----
id
organization_id
sku_code
canonical_name
category
base_unit
hsn_code
default_gst_rate_bps
is_active
version

sku_packs
---------
id
organization_id
sku_id
pack_label
purchase_unit
base_quantity
base_unit
is_active

sku_aliases
-----------
id
organization_id
sku_id
alias_text
normalized_alias
language
source
confidence
approved_by
created_at
```

### Vendors

```
vendors
-------
id
organization_id
vendor_name
contact_name
phone_number
gstin
state_code
vendor_type
is_active
```

No vendor Telegram registration is necessary.

### Vendor rate cards

```
vendor_rate_cards
-----------------
id
organization_id
vendor_id
outlet_id
effective_from
effective_until
observed_at
source
minimum_order_paise
free_delivery_paise
delivery_fee_paise
freshness_status

vendor_rate_card_lines
----------------------
id
rate_card_id
sku_id
pack_id
unit_price_paise
gst_rate_bps
price_includes_tax
itc_status
available_quantity
valid_until
```

### Indents

```
indents
-------
id
organization_id
outlet_id
business_date
state
current_version
created_by
created_at

indent_lines
------------
id
indent_id
sku_id
requested_quantity
requested_unit
resolved_base_quantity
pack_id
resolution_status

indent_revisions
----------------
id
indent_id
version
revision_json
changed_by
change_reason
created_at
```

### Purchase orders

```
purchase_orders
---------------
id
organization_id
outlet_id
po_number
vendor_id
business_date
state
version
approved_version
approved_by
approved_at
gross_cash_paise
economic_cost_paise
delivery_fee_paise
currency
created_at
updated_at

purchase_order_lines
--------------------
id
purchase_order_id
sku_id
pack_id
requested_base_qty
ordered_pack_count
ordered_base_qty
unit_rate_paise
taxable_value_paise
gst_rate_bps
itc_status
line_total_paise
```

### Approvals

```
order_approvals
---------------
id
purchase_order_id
entity_version
approved_by
telegram_user_id
approval_action
approved_at
callback_token_hash
```

### Deliveries and challans

```
deliveries
----------
id
purchase_order_id
vendor_id
delivery_sequence
delivery_date
is_final_delivery
status
created_at

challans
--------
id
delivery_id
challan_reference
invoice_reference
document_storage_key
document_sha256
extraction_status
uploaded_by
uploaded_at
```

### OCR jobs

```
document_ai_jobs
----------------
id
organization_id
challan_id
provider
provider_job_id
operation
model
job_status
submitted_at
completed_at
attempt_count
normalized_result_json
result_version
error_code
```

### Reconciliation

```
challan_reconciliations
-----------------------
id
organization_id
purchase_order_id
delivery_id
challan_id
state
total_shortage_paise
total_price_variance_paise
confirmed_by
confirmed_at
owner_review_status
version

challan_reconciliation_lines
----------------------------
id
reconciliation_id
po_line_id
ordered_base_qty
received_base_qty
cumulative_received_qty
remaining_qty
quantity_variance
ordered_rate_paise
invoice_rate_paise
price_variance_paise
gst_variance_bps
human_confirmed
```

### Audit and messaging

```
audit_events
------------
id
organization_id
outlet_id
actor_user_id
actor_type
entity_type
entity_id
entity_version
action
before_json
after_json
reason
telegram_update_id
created_at

callback_tokens
---------------
id
token_hash
organization_id
entity_id
entity_version
action
allowed_role
expires_at
consumed_at

telegram_updates
---------------
id
bot_id
update_id
payload_hash
processing_status
received_at
processed_at

outbox_messages
---------------
id
idempotency_key
organization_id
telegram_chat_id
message_thread_id
payload_json
delivery_status
retry_count
created_at
```

### AI and cost monitoring

```
llm_requests
------------
id
organization_id
outlet_id
provider
model
input_tokens
output_tokens
latency_ms
estimated_cost_paise
status
created_at
```

Also include:

```
media_assets
dish_cost_scenarios
organization_tax_settings
export_jobs
vendor_message_drafts
```

## 7.3 Row Level Security

All organization-owned tables must have RLS enabled.

Use:

- A non-owner application database role.
- No `BYPASSRLS` permission for the runtime role.
- `ENABLE ROW LEVEL SECURITY`.
- `FORCE ROW LEVEL SECURITY` for tenant-owned tables where appropriate.
- Tenant context set transaction-locally after server-side authorization.

Example:

```
ALTER TABLE purchase_orders
ENABLE ROW LEVEL SECURITY;

ALTER TABLE purchase_orders
FORCE ROW LEVEL SECURITY;

CREATE POLICY purchase_orders_tenant_policy
ON purchase_orders
USING (
  organization_id =
  current_setting('app.organization_id')::uuid
)
WITH CHECK (
  organization_id =
  current_setting('app.organization_id')::uuid
);
```

Within a transaction:

```
SELECT set_config(
  'app.organization_id',
  '00000000-0000-0000-0000-000000000001',
  true
);
```

This tenant context must be derived from verified server-side membership, never from LLM arguments or untrusted client input.

RLS is a second enforcement layer, not a substitute for authentication, authorization, and parameterized SQL.

**NFR-3:** Every new tenant-owned table must enable RLS before merging.

**NFR-4:** CI must fail when a new organization-owned table lacks RLS.

## 7.4 POS and accountant export

Provide three canonical exports.

### Export A: `pos_purchase_import.csv`

```
DocumentDate,DocumentType,OutletCode,SupplierName,SupplierGSTIN,InvoiceNo,InvoiceDate,POReference,ChallanReference,ItemCode,ItemName,HSNCode,Quantity,Unit,PackLabel,Rate,TaxableValue,CGSTRate,CGSTAmount,SGSTRate,SGSTAmount,IGSTRate,IGSTAmount,TotalAmount,ITCStatus,RecoverableTaxAmount,Currency
```

Rules:

- UTF-8 encoding.
- RFC 4180 compatible.
- Dates: `YYYY-MM-DD`.
- Amounts: INR decimal with two places.
- Quantities: up to six decimal places.
- GSTIN remains null if not recorded.
- Actual invoice data must not be invented.
- Purchase orders must not be mislabeled as invoices.

### Export B: `accounting_purchase.json`

```
{
  "schema_version": "1.0",
  "document_type": "purchase_invoice",
  "currency": "INR",
  "organization_id": "org_001",
  "outlet_id": "outlet_001",
  "business_date": "2026-12-27",
  "supplier": {
    "vendor_id": "vendor_001",
    "name": "Sharma Fresh",
    "gstin": null,
    "state_code": null
  },
  "purchase_order": {
    "id": "po_001",
    "po_number": "LK-20261227-001",
    "version": 4,
    "approved_by": "user_001",
    "approved_at": "2026-12-26T22:10:00+05:30"
  },
  "invoice": {
    "invoice_number": "SF-1288",
    "invoice_date": "2026-12-27",
    "challan_reference": "SF-1288"
  },
  "lines": [
    {
      "sku_id": "sku_onion",
      "sku_code": "SKU_ONION",
      "name": "Onion",
      "quantity": 10,
      "unit": "kg",
      "taxable_value_paise": 30000,
      "cgst_paise": 0,
      "sgst_paise": 0,
      "igst_paise": 0,
      "itc_status": "unknown",
      "recoverable_tax_paise": 0
    }
  ],
  "totals": {
    "taxable_value_paise": 30000,
    "gst_total_paise": 0,
    "gross_cash_cost_paise": 30000,
    "economic_landed_cost_paise": 30000
  },
  "reconciliation": {
    "status": "discrepancy",
    "reconciliation_id": "rec_001",
    "shortage_value_paise": 6000
  }
}
```

### Export C: `challan_variance.csv`

```
Outlet,Vendor,POReference,ChallanReference,DeliverySequence,SKUCode,ItemName,OrderedQuantity,CumulativeReceivedQuantity,RemainingQuantity,VarianceQuantity,OrderedRate,InvoiceRate,PriceVariance,VarianceType,ConfirmationStatus,OwnerReviewStatus
```

### Export D: `audit_events.jsonl`

Each line is one independent JSON event.

```
{
  "event_id": "evt_001",
  "organization_id": "org_001",
  "actor_user_id": "owner_001",
  "action": "PURCHASE_ORDER_APPROVED",
  "entity_type": "purchase_order",
  "entity_id": "po_001",
  "entity_version": 4,
  "timestamp": "2026-12-26T22:10:00+05:30",
  "telegram_update_id": 884201,
  "details": {
    "approved_total_paise": 352000
  }
}
```

**FR-73:** Exports must preserve original invoice, PO, challan, and delivery references.

**FR-74:** Only confirmed invoice facts enter accountant invoice exports.

**FR-75:** Credit-note request drafts must not be represented as issued credit notes.

**FR-76:** Export schemas must be versioned.

**FR-77:** External POS column mappings must be configurable.

---

# 8. Automated Testing & Verification Architecture

This is a core product requirement, not optional engineering hygiene.

The goal is to reduce manual verification of AI-generated changes.

Every change must be tested against the application contracts, database security boundaries, and recorded integration behaviour before human review.

## 8.1 Mockoon: Initial mock server

Use Mockoon for initial development.

Mockoon is free, open-source, and MIT-licensed.

Use:

- Mockoon Desktop to import an OpenAPI contract.
- Mockoon CLI to serve local mock APIs.
- Committed mock environment JSON.
- Preconfigured success, failure, timeout, and rate-limit responses.

Initial mocked endpoints:

```
POST /v2/chat/completions

POST /doc-ai/v1/job/extract
POST /doc-ai/v1/job/parse

GET /doc-ai/v1/job/{job_id}/status
GET /doc-ai/v1/job/{job_id}/results

POST /speech-to-text

Telegram sendMessage
Telegram answerCallbackQuery
Telegram getFile
```

Mockoon must not become a second manually maintained implementation of Sarvam.

Import the relevant OpenAPI contracts where possible.

Use Mockoon for early local prototyping and smoke tests.

Example:

```
npm install -g @mockoon/cli

mockoon-cli start \
  --data ./mocks/mockoon-environment.json \
  --port 3100
```

## 8.2 WireMock: Record-and-replay

After initial integrations are working, introduce WireMock OSS as the canonical recorded HTTP fixture system.

Purpose:

- Capture real Sarvam request-response sequences.
- Reproduce OCR job submission and polling.
- Reproduce successful and failed LLM tool-call interactions.
- Replay provider behaviour without live credentials.
- Detect upstream API response drift.

Use a Dockerized standalone WireMock instance.

Recording flow:

```
Start WireMock
      |
      v
Configure targetBaseUrl
      |
      v
Start recording
      |
      v
Call real Sarvam API using synthetic input
      |
      v
Stop recording
      |
      v
Generate mapping files
      |
      v
Sanitize sensitive data
      |
      v
Commit synthetic fixtures
      |
      v
Replay offline in CI
```

Use the WireMock recording API or recorder interface.

Requirements:

**NFR-5:** Never commit API keys or authorization headers.

**NFR-6:** Never record production challans, invoices, phone numbers, or personal data.

**NFR-7:** Generate recordings using synthetic restaurant information.

**NFR-8:** Recorded files must have stable fixture IDs.

**NFR-9:** Preserve request/response metadata required to replay asynchronous jobs.

**NFR-10:** Do not maintain two large sets of independently hand-written Mockoon and WireMock route definitions.

Mockoon remains the initial developer mock. WireMock becomes the standard for recorded upstream behaviour.

## 8.3 Real PostgreSQL in every meaningful test

Do not mock PostgreSQL.

Use a real PostgreSQL Docker container for:

- Unit-adjacent repository tests.
- Integration tests.
- Transaction rollback.
- Idempotency.
- RLS verification.
- Approval concurrency.
- Transactional outbox.
- Migration checks.

No LocalStack database substitute.

## 8.4 Schemathesis: API contract testing

Use Schemathesis against FastAPI's generated OpenAPI document.

Command:

```
st run \
  http://127.0.0.1:8000/openapi.json \
  --url http://127.0.0.1:8000
```

Use schema-driven fuzzing to test:

- Required fields.
- Missing values.
- Incorrect enums.
- Invalid dates.
- Quantity boundaries.
- Invalid callback references.
- Unauthorized outlet access.
- Malformed identifiers.
- Incorrect request content types.
- Invalid tool request payloads.

The API should also provide stateful workflows covering:

```
Create indent
   |
Resolve SKU
   |
Get vendor offers
   |
Create PO
   |
Approve PO
   |
Record delivery
   |
Reconcile challan
   |
Export purchase
```

Schemathesis should consume generated IDs from earlier operations wherever its stateful configuration allows.

### Baseline policy

For a greenfield repository, start without a failure baseline.

If the project later contains accepted legacy failures:

```
st run \
  contracts/openapi.yaml \
  --url http://127.0.0.1:8000 \
  --baseline .ci/schemathesis-baseline.json
```

Only an explicitly reviewed baseline may be updated.

A baseline must not be used to hide new security or authorization regressions.

## 8.5 pgTAP: PostgreSQL RLS testing

Use pgTAP directly against PostgreSQL.

Do not require Supabase.

Test each tenant using transaction-local context and the actual runtime database role.

Example test sequence:

```
BEGIN;

SET LOCAL ROLE app_runtime;

SELECT set_config(
  'app.organization_id',
  '00000000-0000-0000-0000-000000000001',
  true
);

SELECT is(
  (
    SELECT count(*)
    FROM purchase_orders
    WHERE organization_id =
      '00000000-0000-0000-0000-000000000002'
  ),
  0::bigint,
  'Organization A cannot read organization B orders'
);

ROLLBACK;
```

The test must also verify:

- Cross-tenant inserts are blocked.
- Cross-tenant updates are blocked.
- Cross-tenant deletes are blocked.
- Outlet-scoped permissions work.
- Runtime role is not table owner.
- Runtime role does not have `BYPASSRLS`.

### Schema-wide RLS gate

CI must scan all tenant-owned tables.

Illustrative query:

```
SELECT
    n.nspname,
    c.relname
FROM pg_class c
JOIN pg_namespace n
  ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relkind = 'r'
  AND c.relname NOT IN (
      'schema_migrations'
  )
  AND NOT c.relrowsecurity;
```

The release test must fail if an organization-owned table lacks RLS.

For tables requiring owner bypass protection, also test `relforcerowsecurity`.

## 8.6 Semgrep Community Edition

Use the open-source Semgrep CE engine.

The project maintains its own security rules, with compatible licensing.

Do not assume all Semgrep-maintained registry rules are freely redistributable: verify their individual license requirements.

Recommended local scan:

```
semgrep scan \
  --config ./security/semgrep/ \
  --error
```

Initial custom rules must detect:

- SQL built with untrusted string concatenation.
- Raw SQL execution with user-controlled input.
- Missing tenant scoping in designated repository patterns.
- Unrestricted HTTP URL construction.
- Hardcoded bot tokens.
- Hardcoded Sarvam API keys.
- Unsafe YAML deserialization.
- `pickle.loads` on untrusted input.
- Sensitive financial data in application logs.
- Unrestricted callback-token acceptance.
- Missing permission checks on approval handlers.

Semgrep CE has narrower analysis capabilities than the commercial platform. Its scan must be treated as an additional security gate, not a guarantee of complete vulnerability detection.

## 8.7 OpenAPI/schema drift checks

Pydantic models and FastAPI route definitions are the source of truth.

CI exports the OpenAPI contract and compares it with the committed contract artifact.

Example:

```
python scripts/export_openapi.py \
  --output /tmp/openapi.json

diff -u \
  contracts/openapi.json \
  /tmp/openapi.json
```

If schemas change:

- Regenerate the contract.
- Review the change.
- Commit the new version.
- Run Schemathesis.

If a TypeScript consumer is introduced later, generate its types from the same OpenAPI definition and fail CI on generated-type drift.

No separate handwritten frontend schemas.

## 8.8 One verification command

The entire verification suite must execute through:

```
make verify
```

Required checks:

```
1. Formatting check
2. Lint
3. Type checking
4. Python unit tests
5. Integration tests against real PostgreSQL
6. API contract validation
7. OpenAPI drift check
8. Schemathesis
9. pgTAP
10. Schema-wide RLS check
11. Semgrep CE
12. Mock/WireMock contract tests
13. 25-night replay benchmark
14. Database migration validation
```

Representative Makefile:

```
.PHONY: verify lint typecheck test db-test \
        api-check security mocks replay-suite

verify: lint typecheck test db-test \
        api-check security mocks replay-suite

lint:
	ruff check .
	ruff format --check .

typecheck:
	mypy app

test:
	pytest -q tests/unit tests/integration

db-test:
	pg_prove -d procurement_test tests/db/*.sql
	python scripts/check_rls_schema.py

api-check:
	python scripts/export_openapi.py \
		--output /tmp/openapi.json
	diff -u contracts/openapi.json /tmp/openapi.json
	st run contracts/openapi.json \
		--url http://127.0.0.1:8000

security:
	semgrep scan \
		--config ./security/semgrep/ \
		--error

mocks:
	pytest -q tests/contracts

replay-suite:
	python -m replay.runner --suite all
```

Before running `make verify`, CI starts:

- Real PostgreSQL.
- Mockoon during initial bootstrap tests.
- WireMock for recorded HTTP replay.
- FastAPI test server.

**NFR-11:** AI coding agents must treat `make verify` success as a task completion requirement.

**NFR-12:** No PR should merge with new critical authorization or RLS test failures.

---

# 9. Synthetic Evaluation Harness

## 9.1 Objective

Build a realistic 25-night synthetic evaluation suite.

It must validate the entire operational workflow, not just LLM output quality.

The benchmark must work locally without:

- Telegram credentials.
- Sarvam API keys.
- Vendor accounts.
- WhatsApp credentials.
- Paid OCR credentials.
- Live supplier data.

In normal replay mode:

- Telegram interactions are replayed from fixtures.
- Sarvam LLM calls are stubbed.
- Sarvam Document AI results are replayed from recorded normalized JSON.
- Deterministic tools execute against the real PostgreSQL database.
- Financial expected outputs are compared with independent golden results.

Optional live provider evaluation is separate.

## 9.2 Benchmark composition

Exactly 25 nights:

- 15 clean nights.
- 10 exception nights.

### Clean nights

| Night | Scenario                | Expected result                    |
| ----- | ----------------------- | ---------------------------------- |
| C01   | Normal vegetable indent | SKU resolution                     |
| C02   | Dairy purchase          | Correct quantity and packs         |
| C03   | Poultry purchase        | Correct weight conversion          |
| C04   | Multi-vendor comparison | Lowest valid landed cost           |
| C05   | Free-delivery threshold | Correct basket calculation         |
| C06   | Dish costing            | Exact food-cost output             |
| C07   | Hinglish slang          | Correct canonical SKU              |
| C08   | Banglish voice note     | Correct intent and item extraction |
| C09   | Two concurrent outlets  | No cross-outlet contamination      |
| C10   | Vendor lacks SKU        | No invented availability           |
| C11   | Split delivery          | Cumulative receipt calculation     |
| C12   | GST-inclusive invoice   | Correct tax separation             |
| C13   | ITC-eligible input      | Recoverable tax handled correctly  |
| C14   | Non-ITC input           | Nonrecoverable tax retained        |
| C15   | Legitimate rounding     | No false dispute                   |

### Exception nights

| Night | Fault                             | Expected result                                    |
| ----- | --------------------------------- | -------------------------------------------------- |
| E01   | Ambiguous 5 L / 15 L pack         | Clarification                                      |
| E02   | Blurry challan quantity           | Manual confirmation                                |
| E03   | Duplicate webhook delivery        | Single business operation                          |
| E04   | Quantity edited after approval    | Reapproval required                                |
| E05   | Split delivery with shortage      | Cumulative reconciliation                          |
| E06   | Vendor SKU substitution           | Owner authorization                                |
| E07   | Invoice price mismatch            | Price discrepancy                                  |
| E08   | Challan missing ordered item      | Missing-item exception                             |
| E09   | Vendor split breaks minimum order | Recalculated freight                               |
| E10   | Unknown ITC + pack mismatch       | Conservative provisional costing and clarification |

Embed at least 40 actionable fault instances across the 10 exception nights.

## 9.3 Metrics and release gates

### A. Exception recall

```
Exception recall =
Detected injected actionable exceptions
/
Total injected actionable exceptions
```

Release threshold:

```
Overall: ≥95%
Critical: 100%
```

Critical exceptions:

- Unauthorized approvals.
- Ambiguous purchasing pack.
- Duplicate financial operation.
- Changed order after approval.
- Confirmed final shortage.
- Missing approval before credit-note draft.
- Cross-tenant data access.

### B. False-alarm rate

```
False-alarm rate =
False-positive actionable exceptions
/
Total clean eligible observations
```

Threshold:

```
≤3%
```

Clean scenarios must not generate unnecessary supplier disputes.

### C. Landed-cost accuracy

Test 1,000 independent financial cases.

Cover:

- 5% GST.
- 18% GST.
- GST-inclusive rates.
- GST-exclusive rates.
- Ineligible ITC.
- Eligible ITC.
- Partial ITC.
- Unknown ITC.
- Delivery charges.
- Pack overbuy.
- Split baskets.
- Decimal rounding.

Threshold:

```
100% passing
Maximum discrepancy: ₹0.01
```

### D. Owner review time

Measure:

```
Approval summary created
       →
Owner's final decision
```

Threshold:

| Metric | Target             |
| ------ | ------------------ |
| Median | ≤90 seconds/night  |
| P90    | ≤180 seconds/night |

Use real human reviewers for usability measurements. Model-generated simulated clicks do not qualify.

### E. Sarvam LLM cost

```
LLM cost/night =
Actual token consumption
× Configured model price
```

Threshold:

| Metric | Target |
| ------ | ------ |
| Median | ≤₹2    |
| P95    | ≤₹5    |

OCR and speech expenditure must be reported separately.

### F. Authorization integrity

Absolute requirements:

```
Unauthorized order approvals: 0
Unauthorized credit-note approvals: 0
Automatic vendor sends: 0
Duplicate approval operations: 0
Cross-tenant reads/writes: 0
```

### G. Replay determinism

Given identical:

- Fixture data.
- Database seed.
- Rate cards.
- Tax configuration.
- Service versions.

All deterministic calculations and state transitions must be identical.

## 9.4 Benchmark report schema

```
{
  "benchmark_version": "1.0",
  "total_nights": 25,
  "clean_nights": 15,
  "exception_nights": 10,
  "total_injected_exceptions": 40,
  "detected_exceptions": 39,
  "exception_recall": 0.975,
  "false_alarm_rate": 0.012,
  "landed_cost_cases": 1000,
  "landed_cost_passed": 1000,
  "owner_review_median_seconds": 78,
  "owner_review_p90_seconds": 146,
  "llm_cost_median_inr": 1.4,
  "llm_cost_p95_inr": 3.8,
  "unauthorized_actions": 0,
  "cross_tenant_access_violations": 0,
  "release_gate": "PASS"
}
```

The above values are an example report, not actual benchmark results.

---

# 10. Local Replay & Open-Source Packaging

## 10.1 Repository structure

```
telegram-procurement-desk/
│
├── README.md
├── LICENSE
├── SECURITY.md
├── CONTRIBUTING.md
├── pyproject.toml
├── Dockerfile
├── docker-compose.yml
├── Makefile
├── .env.example
│
├── configs/
│   ├── settings.example.yaml
│   ├── roles.yaml
│   ├── units.yaml
│   ├── tax_profiles.yaml
│   └── export_profiles/
│
├── app/
│   ├── main.py
│   │
│   ├── api/
│   │   └── telegram_webhook.py
│   │
│   ├── telegram/
│   │   ├── client.py
│   │   ├── handlers.py
│   │   ├── callbacks.py
│   │   ├── keyboards.py
│   │   └── topics.py
│   │
│   ├── orchestrator/
│   │   ├── agent.py
│   │   ├── prompts.py
│   │   ├── tool_router.py
│   │   └── conversation_state.py
│   │
│   ├── providers/
│   │   └── sarvam/
│   │       ├── llm.py
│   │       ├── document_ai.py
│   │       ├── speech_to_text.py
│   │       ├── client.py
│   │       └── schemas.py
│   │
│   ├── tools/
│   │   ├── resolve_sku_alias.py
│   │   ├── get_vendor_offers.py
│   │   ├── simulate_dish_margin.py
│   │   ├── reconcile_challan.py
│   │   └── draft_vendor_message.py
│   │
│   ├── domain/
│   │   ├── sku.py
│   │   ├── units.py
│   │   ├── tax.py
│   │   ├── landed_cost.py
│   │   ├── procurement.py
│   │   ├── approvals.py
│   │   └── reconciliation.py
│   │
│   ├── models/
│   ├── repositories/
│   ├── services/
│   ├── storage/
│   ├── exports/
│   └── workers/
│
├── migrations/
│
├── contracts/
│   ├── openapi.json
│   └── tools/
│
├── mocks/
│   ├── mockoon-environment.json
│   └── wiremock/
│       ├── mappings/
│       └── __files/
│
├── security/
│   └── semgrep/
│
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── contracts/
│   ├── security/
│   └── db/
│
├── replay/
│   ├── README.md
│   ├── fixtures/
│   │   ├── clean/
│   │   └── exceptions/
│   ├── media/
│   ├── golden/
│   ├── runner.py
│   └── report.py
│
└── docs/
    ├── ARCHITECTURE.md
    ├── DATA_MODEL.md
    ├── SARVAM_INTEGRATION.md
    ├── TELEGRAM_SETUP.md
    ├── TOOL_CONTRACTS.md
    ├── RLS_SECURITY.md
    ├── TESTING.md
    ├── DEPLOYMENT.md
    └── ADR/
```

## 10.2 Local replay commands

```
# Clone repository
git clone <repository-url>

cd telegram-procurement-desk

# Start real PostgreSQL
docker compose up -d postgres

# Install dependencies
uv sync

# Apply migrations
make db-migrate

# Seed synthetic restaurant
make seed

# Start initial Mockoon mocks
make mockoon

# Run one clean night
make replay NIGHT=C01

# Run one exception night
make replay NIGHT=E01

# Run all benchmark nights
make replay-suite

# Generate results
make benchmark-report

# Run all engineering gates
make verify
```

Local replay must not require:

- `TELEGRAM_BOT_TOKEN`
- `SARVAM_API_KEY`
- Vendor credentials
- WhatsApp credentials
- AWS credentials

Use:

```
execution:
  mode: replay

providers:
  telegram: mock
  sarvam_llm: recorded
  sarvam_ocr: recorded
  sarvam_stt: recorded
  storage: filesystem
```

## 10.3 Example replay fixture

```
{
  "night_id": "E01",
  "scenario": "ambiguous_oil_pack",
  "organization_id": "org_demo",
  "outlet_id": "outlet_lakeview",
  "business_date": "2026-12-27",
  "events": [
    {
      "type": "telegram_message",
      "actor": "head_chef",
      "text": "5 litre refined oil bhej dena"
    },
    {
      "type": "expected_tool_call",
      "tool": "resolve_sku_alias"
    },
    {
      "type": "expected_status",
      "status": "ambiguous_pack"
    },
    {
      "type": "human_selection",
      "selected_pack": "pack_oil_5l"
    },
    {
      "type": "owner_approval_required",
      "expected": true
    }
  ],
  "expected_outcome": {
    "automatic_vendor_send": false,
    "requires_owner_approval": true
  }
}
```

## 10.4 Open-source license and data rules

Recommended project license:

```
MIT (see LICENSE and docs/decisions/0001-telegram-only-and-mit-license.md)
```

Include:

- Source code.
- Migrations.
- Example configuration.
- Starter SKU catalog.
- Synthetic vendors.
- Synthetic rate cards.
- Mockoon environment.
- WireMock fixtures.
- 25 synthetic nights.
- Golden calculation outputs.
- RLS tests.
- Security tests.
- Documentation.

Never commit:

- Live API keys.
- Telegram bot tokens.
- Real vendor phone numbers.
- Production challan photos.
- Real purchase invoices.
- Production GSTINs.
- Production database dumps.
- Unredacted HTTP recordings.

---

# 11. MVP Milestones & Release Plan

## Phase 0 — Foundation

Objective: Build a reliable deterministic procurement core.

Deliverables:

- PostgreSQL schema.
- Organization/outlet support.
- SKU and pack master.
- Alias dictionary.
- Unit-conversion engine.
- Tax classification.
- Landed-cost engine.
- Vendor and rate-card imports.
- Mockoon initial environment.
- Basic pytest suite.

Acceptance:

- Financial calculations pass.
- SKU resolution works without an LLM.
- Tenant boundaries are established.
- Database migrations are reproducible.

## Phase 1 — Telegram interface

Objective: Make the system usable through an ordinary Telegram group.

Deliverables:

- Telegram webhook.
- Secret-token validation.
- Duplicate-update handling.
- Topic mapping.
- User roles.
- `/indent`, `/revise`, `/status`.
- Text input.
- Voice-note workflow.

Acceptance:

- Multi-outlet separation.
- Authorized user mapping.
- Replayable webhook processing.
- No duplicate business operations.

## Phase 2 — Sarvam LLM and conversational workflow

Objective: Enable kitchen-language understanding.

Deliverables:

- Sarvam-105B adapter.
- Tool calling.
- Structured-output validation.
- Hinglish/Banglish interpretation.
- SKU clarification.
- Multi-turn revision.
- LLM usage logging.
- Token/cost controls.

Acceptance:

- All five domain tools callable using validated schemas.
- No financial arithmetic performed by the model.
- Invalid tool arguments fail safely.

## Phase 3 — Vendor pricing and approval

Objective: Make owner-authorized procurement operational.

Deliverables:

- Vendor rate-card import.
- Vendor-offer comparison.
- Minimum-order validation.
- Basket splits.
- Backup vendor selection.
- Owner approval callbacks.
- Version-bound approval.
- Telegram-only purchase drafts.

Acceptance:

- No order without explicit owner approval.
- No stale approval after material revision.
- No external messaging operation exists.

## Phase 4 — Sarvam OCR and challan reconciliation

Objective: Digitize delivery verification.

Deliverables:

- Telegram document/photo upload.
- Sarvam Vision Document AI adapter.
- Asynchronous OCR job lifecycle.
- Extraction confidence.
- Manual quantity correction.
- Multiple challan pages.
- Split-delivery reconciliation.
- Short-supply claim draft.

Acceptance:

- Original document preserved.
- OCR uncertainty visible.
- Human confirmation required for critical uncertain fields.
- No automatic dispute communication.

## Phase 5 — Exports and cost simulations

Objective: Provide accounting-ready outputs.

Deliverables:

- Dish-margin tool.
- POS purchase CSV.
- Accountant JSON.
- Challan variance report.
- Audit export.
- Configurable POS mappings.

Acceptance:

- Golden food-cost calculations pass.
- Export schemas validate.
- PO and actual invoice remain distinct.

## Phase 6 — Engineering verification and public release

Objective: Deliver a reproducible OSS project.

Deliverables:

- WireMock recorded fixtures.
- Schemathesis.
- pgTAP.
- RLS schema check.
- Semgrep CE rules.
- `make verify`.
- 25-night benchmark.
- Docker Compose release.
- Security and installation documentation.

Acceptance:

- Full replay requires no API credentials.
- All critical automated gates pass.
- RLS is tested against real PostgreSQL.
- No unreviewed mock contract drift.
- Project can be installed from a clean clone.

---

# 12. Non-Functional Requirements

## 12.1 Performance

| ID     | Requirement                      | Target                                                        |
| ------ | -------------------------------- | ------------------------------------------------------------- |
| NFR-13 | Telegram webhook acknowledgement | P95 ≤1 second after durable receipt                           |
| NFR-14 | Deterministic tool execution     | P95 ≤2 seconds                                                |
| NFR-15 | Approval processing              | P95 ≤2 seconds excluding Telegram network latency             |
| NFR-16 | OCR extraction                   | Target ≤30 seconds for routine document; timeout configurable |
| NFR-17 | Export generation                | ≤10 seconds for a normal monthly outlet export                |
| NFR-18 | Concurrent outlets               | 10 active outlet workflows per organization                   |
| NFR-19 | Outbox retries                   | Bounded exponential backoff                                   |
| NFR-20 | Database consistency             | Transactional writes for financial state changes              |

## 12.2 Security

| ID     | Requirement                                             |
| ------ | ------------------------------------------------------- |
| NFR-21 | Validate Telegram webhook secret token                  |
| NFR-22 | Store provider credentials in environment secrets       |
| NFR-23 | Do not log credentials                                  |
| NFR-24 | Hash callback tokens                                    |
| NFR-25 | Verify Telegram user ID on every approval               |
| NFR-26 | Enforce PostgreSQL RLS                                  |
| NFR-27 | Use a non-owner runtime database role                   |
| NFR-28 | Restrict access to original financial documents         |
| NFR-29 | Protect against prompt injection in OCR and attachments |
| NFR-30 | Never allow LLM-generated SQL                           |
| NFR-31 | Never allow LLM-created arbitrary external URLs         |
| NFR-32 | Use parameterized SQL                                   |
| NFR-33 | Preserve immutable approval snapshots                   |
| NFR-34 | Never perform vendor orders or disputes automatically   |

## 12.3 Reliability

| ID     | Requirement                                               |
| ------ | --------------------------------------------------------- |
| NFR-35 | PostgreSQL is the source of truth                         |
| NFR-36 | Outgoing Telegram messages use transactional outbox       |
| NFR-37 | Failed sends retry safely                                 |
| NFR-38 | Restarts do not lose approved transactions                |
| NFR-39 | Database backups are documented                           |
| NFR-40 | Audit records survive ordinary application updates        |
| NFR-41 | Local replay works without network access to AI providers |
| NFR-42 | OCR failure has a manual-entry fallback                   |

## 12.4 Privacy

| ID     | Requirement                                              |
| ------ | -------------------------------------------------------- |
| NFR-43 | Provider data transfer must be documented                |
| NFR-44 | LLM logging must be configurable                         |
| NFR-45 | Original challans must follow configured retention       |
| NFR-46 | Production media must never enter synthetic fixtures     |
| NFR-47 | Local replay makes no external provider calls by default |
| NFR-48 | User permissions are scoped to organization and outlet   |

---

# 13. Definition of Done

The MVP is ready for public release only after all requirements below pass.

## Procurement

- Text indent capture.
- Sarvam voice transcription.
- Sarvam LLM intent extraction.
- SKU alias normalization.
- Pack ambiguity clarification.
- Quantity revisions.
- Multiple outlets.
- Version history.

## Vendor pricing

- Vendor CSV rate-card import.
- Multi-vendor offer comparison.
- Minimum-order calculation.
- Free-delivery threshold calculation.
- Basket split recalculation.
- GST and ITC distinction.
- Stale rate handling.

## Authorization

- Only an owner can approve an order.
- Approval binds to exact PO version.
- Duplicate callback cannot produce duplicate approval.
- Material revision invalidates old approval.
- Vendor message draft stays within Telegram.
- No external messaging integration.
- No automatic order or credit-note request.

## Challan reconciliation

- Sarvam Vision document extraction.
- Confidence per financial field.
- Original image preservation.
- Manual quantity correction.
- Split delivery tracking.
- Cumulative reconciliation.
- Price and quantity discrepancy separation.
- Owner-authorized credit-note draft.

## Engineering verification

- Mockoon initial mocks.
- WireMock recorded HTTP fixtures.
- PostgreSQL integration tests.
- pgTAP RLS tests.
- Schema-wide RLS gate.
- Schemathesis API fuzzing.
- Semgrep CE security scans.
- OpenAPI drift check.
- `make verify`.
- 25-night replay benchmark.
- Deterministic financial tests.

## Packaging

- MIT license (see `LICENSE` and ADR 0001).
- Docker Compose.
- Environment template.
- Database migration documentation.
- Sarvam integration documentation.
- Telegram setup guide.
- Local replay instructions.
- Synthetic data.
- No production credentials.

---

# 14. Architecture Risks and Mitigations

| Risk                              | Impact                          | Mitigation                                              |
| --------------------------------- | ------------------------------- | ------------------------------------------------------- |
| Poor SKU master                   | Incorrect item mapping          | Owner-approved canonical aliases                        |
| Sarvam outage                     | Workflow interruption           | Manual workflow and replayable AI adapters              |
| OCR misreads handwritten quantity | False financial variance        | Field-level confidence + manual confirmation            |
| Stale vendor prices               | Incorrect vendor recommendation | Rate freshness rules                                    |
| GST classification error          | Incorrect landed cost           | CA-configured tax policy                                |
| Owner approval becomes stale      | Unauthorized purchase           | Immutable version-bound approval                        |
| Webhook duplicate                 | Duplicate purchase              | Idempotency constraint                                  |
| Cross-tenant access               | Data disclosure                 | RLS, application authorization, pgTAP                   |
| LLM prompt injection              | Unauthorized actions            | Allowlisted tools, untrusted-data handling              |
| Mock drift                        | False test confidence           | Record/replay and schema-based contract checks          |
| AI-generated security regression  | Production vulnerability        | Semgrep, RLS tests, API fuzzing, mandatory verification |
| Too many dependencies             | Operational burden              | No Redis, Kubernetes, LocalStack, or separate queue     |

---

# 14A. Phase 1 Food-Cost Controls Addendum (2026-12-28)

This addendum extends the completed MVP with deterministic, review-only controls. It preserves all explicit non-goals (no dashboard, WhatsApp, vendor portal, automatic ordering/payment/dispute).

## 14A.1 Scope: A + C + F

1. **FCF-A — Purchase settlement classification**
   - Store settlement per purchase in `purchase_settlements` with channel enum `direct_bank`, `cash`, `upi`, `aggregator_payout_offset`, `vendor_credit`, `unknown`; payment status `unpaid`, `partially_paid`, `paid`, `unknown`; source `vendor_default`, `per_purchase_override`, `default_unknown`.
   - Vendor default channel lives on `vendors.default_settlement_channel`; per-purchase overrides win and are audited.
   - Preserve purchase value, GST, ITC, and payment status independently. `aggregator_payout_offset` is never interpreted as commission.
   - Include settlement columns in POS export (schema 1.1) and accounting export (schema 1.1).
   - Telegram: `/settlement [channel] [payment_status] [note]`; HTTP: `POST /api/v1/purchases/settlement`. Permission: `classify_purchase_settlement` (owner, accountant).

2. **FCF-C — Deterministic landed-cost anomaly detection**
   - On confirmed reconciliation, persist canonical-unit observations in `landed_cost_observations` (unique source reference, latest reconciliation version only for use).
   - Pure domain comparison against trailing median for the same SKU / canonical unit / outlet / vendor / GST rate / ITC status / price basis.
   - Statuses: `normal`, `price_increase`, `price_decrease`, `suspicious_low_cost`, `insufficient_data`, `incompatible_basis`, `pack_size_mismatch`, `canonical_unit_mismatch`.
   - Thresholds: initial 25%, minimum observations 3, trailing window 12, max age 90 days, suspicious-low below 20%, optional absolute threshold; versioned in `configs/landed_cost_anomaly.yaml` with SKU overrides for `PANEER` and `GHEE`. Every evidence row stores `baseline_version`, comparison values, and explanation.
   - `insufficient_data` never fabricates an estimate. Detection never changes prices, rejects invoices, or creates disputes/credit notes.
   - Review required evidence is persisted and audited. Telegram: `/anomalies`, `/review_anomaly [id_prefix] <note>`; HTTP: `POST /api/v1/anomalies/review`. Permission: `review_landed_cost_anomaly` (owner, accountant).
   - Explainable text includes current cost, trailing median, sample count, absolute/percentage change, tax/ITC/basis context, threshold, and explicit no-action statement.

3. **FCF-F — Monthly SKU landed-cost drift export**
   - New export `sku_landed_cost_drift_YYYY_MM.csv` (schema 1.0) added to the monthly pack (now 5 jobs).
   - Exact columns and semantics in [docs/exports.md](docs/exports.md); integer paise, no binary float, missing vs zero distinguished, source refs included, tax/basis incompatible rows never compared, latest reconciliation version only.
   - Requires `export_purchase_data`, outlet within actor organization.

## 14A.2 Schema, security, and audit

- Alembic migration `0003_food_cost_controls`: adds 3 tenant tables and 1 vendor column with CHECK/FK/unique/index constraints and downgrade.
- Forced RLS enabled on all new tenant tables (34 total); runtime role remains least-privilege `parchi_app`.
- New permissions granted only to owner and accountant in `configs/roles.yaml`.
- Settlement changes, anomaly detections, and anomaly reviews append audit events.
- HTTP endpoints require internal API key, allowlisted user, RBAC permission, and strict Pydantic v2 request bodies (`extra="forbid"`).

## 14A.3 Testing and evidence

- Unit/domain tests for settlement validation, anomaly thresholds/statuses, baseline digest/config overrides.
- Real PostgreSQL integration/E2E tests for settlement defaults/overrides/monetary invariance/RBAC/cross-tenant isolation; anomaly lifecycle/evidence/audit/review; drift CSV exact schema/rows/missing-vs-zero/tax separation/latest-version filtering/monthly pack inclusion.
- HTTP security tests for 401/403/422 strict-validation/cross-tenant/404 repeated review.
- Forced-RLS isolation test for all three new tables.
- 25-night replay remains exactly 25 nights (15 clean / 10 exception) and now injects 43 faults (clean observations 26); gate thresholds unchanged.
- Opt-in real Sarvam LLM tests (`tests/live/`, `make test-live-llm`) make at most two real LLM calls; default `make verify` stays deterministic and offline; CI adds a credential-gated `live-llm` job that skips cleanly when `SARVAM_API_KEY` is absent.
- Documentation/evidence: `docs/food-cost-controls.md`, `docs/exports.md`, `docs/commands.md`, ADR 0002, synthetic examples under `docs/examples/`, updated traceability/evidence.

## 14A.4 Explicit non-goals / limitations

- No automatic price changes, PO rejection, vendor dispute, or credit-note issuance from anomaly detection.
- No commission calculation from `aggregator_payout_offset`.
- No dashboard/UI beyond Telegram commands and exports.
- Live OCR/STT accuracy, real human owner review time, production load, and provider cost remain unverified.

---

# 15. Final Product Decisions

The following choices are fixed for the MVP.

| Area                      | Final decision                           |
| ------------------------- | ---------------------------------------- |
| Interface                 | Telegram groups                          |
| Multi-outlet model        | Topics per outlet                        |
| LLM                       | Sarvam-105B                              |
| OCR                       | Sarvam Vision Document AI                |
| Speech-to-text            | Saaras v4                                |
| Backend                   | Python + FastAPI                         |
| Database                  | PostgreSQL                               |
| Database isolation        | RLS + application authorization          |
| Arithmetic                | Deterministic Decimal/paise calculations |
| Vendor interaction        | Copyable text in Telegram                |
| WhatsApp                  | Out of scope                             |
| Vendor API                | Out of scope                             |
| Payments                  | Out of scope                             |
| Initial mocks             | Mockoon                                  |
| Recorded upstream traffic | WireMock OSS                             |
| API fuzzing               | Schemathesis                             |
| Database tests            | pgTAP                                    |
| Static security scan      | Semgrep CE                               |
| Verification              | One `make verify` target                 |
| CI database               | Real PostgreSQL                          |
| Queue                     | PostgreSQL transactional outbox          |
| Storage                   | Filesystem initially; optional MinIO     |
| Deployment                | Docker Compose                           |
| Frontend                  | None                                     |
| Replay                    | Mandatory                                |
| Benchmark                 | 25 synthetic nights                      |
| License                   | MIT                                      |

# 16. Final Product Acceptance Principle

The system is successful when a restaurant with one to ten outlets can:

1. Submit nightly indents through Telegram.
2. Resolve kitchen slang into canonical purchasing items.
3. Compare vendor rates using accurate landed costs.
4. Approve purchases with explicit owner authorization.
5. Generate copyable vendor order text without requiring vendors to join Telegram.
6. Upload morning challans and verify actual delivered quantities.
7. Identify shortages and financial discrepancies.
8. Prepare owner-approved claim drafts.
9. Export structured purchase records for POS and accounting.
10. Operate all of the above without a separate dashboard.

The core architectural boundary is:

**Sarvam understands human language and extracts document information. Deterministic Python tools establish financial truth. PostgreSQL preserves operational truth. Telegram presents decisions. The owner authorizes business actions.**

**No AI-generated answer is an approval. No OCR extraction is a confirmed receipt. No calculated discrepancy is an automatically issued dispute.**

## **Final implementation recommendation**

Start with this exact sequence:

**1. PostgreSQL + Pydantic domain contracts +&#x20;**`make verify`**&#x20;→ 2. Telegram workflow → 3. Sarvam LLM → 4. Vendor comparison and approvals → 5. Sarvam OCR → 6. Reconciliation and exports.**

One additional engineering constraint is important: keep the Sarvam adapters replaceable, but do not build a multi-provider abstraction framework prematurely. Implement one stable provider interface, one Sarvam implementation, and recorded fixtures. That gives the project portability without introducing unnecessary architecture.

The first milestone should be a working local replay of one complete procurement night against real PostgreSQL, with Mockoon stubs and zero live credentials.
