# Telegram Command and HTTP Reference

All commands require an allowlisted numeric Telegram user ID, active organization membership, and the listed RBAC permission from `configs/roles.yaml`. Inline buttons use single-use, hashed, version-bound callback tokens.

## Telegram commands

| Command | Permission | Behavior |
| --- | --- | --- |
| `/start`, `/help` | active membership | Show workflow and command help |
| `/indent <text>` | `create_indent` | Start/replace a closing indent draft from text |
| `/revise <change>` | `create_indent` | Revise a draft; post-approval revision voids prior approval |
| `/correct <item> <qty> <unit>` | `confirm_challan_line` | Manually confirm/correct an unconfirmed challan line |
| `/status` | active membership | Show outlet-scoped pending indent/PO/reconciliation state |
| `/morning_challan` | `upload_challan` | Prompt for/upload the morning delivery challan |
| `/settlement` | `classify_purchase_settlement` | Show effective settlement/payment classification for the latest outlet PO |
| `/settlement <channel> [payment_status] [note]` | `classify_purchase_settlement` | Override settlement channel (and optionally payment status/note); never changes value/GST/ITC |
| `/anomalies` | `review_landed_cost_anomaly` | List unreviewed landed-cost anomalies for the current outlet |
| `/review_anomaly [id_prefix] <note>` | `review_landed_cost_anomaly` | Acknowledge an anomaly as reviewed with a required note |

Settlement channels: `direct_bank`, `cash`, `upi`, `aggregator_payout_offset`, `vendor_credit`, `unknown`.
Payment statuses: `unpaid`, `partially_paid`, `paid`, `unknown`.

`aggregator_payout_offset` is recorded as a settlement fact only; it is never treated as commission.

## HTTP endpoints

All endpoints except `/health` require secrets and strict Pydantic validation; API requests also carry `X-Internal-API-Key` and an allowlisted actor ID.

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | DB connectivity; `503` when degraded |
| `POST /telegram/webhook` | Telegram update ingress (`X-Telegram-Bot-Api-Secret-Token`, 2 MiB cap) |
| `POST /api/v1/exports/monthly` | Monthly export pack (5 jobs) |
| `POST /api/v1/tools/*` | Deterministic tool endpoints (5 tools) |
| `POST /api/v1/purchases/settlement` | Settlement classification (`classify_purchase_settlement`) |
| `POST /api/v1/anomalies/review` | Review latest/prefixed anomaly (`review_landed_cost_anomaly`) |
