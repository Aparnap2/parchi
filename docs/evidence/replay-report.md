# 25-Night Synthetic Replay Report

- **Branch / Commit:** `feat/mvp` / `cc24bdc`
- **Generated (UTC):** `2026-12-26T06:38:31.892393+00:00`
- **Execution mode:** `live_postgres_recorded_providers` (offline; recorded Sarvam fixtures, real PostgreSQL 16 + forced RLS)
- **Command:** `parchi replay --suite nights_25 --itc-eligible false`
- **Release gate:** **`PASS`**

> **Disclaimer:** Offline synthetic replay only. Does not establish live restaurant pilot accuracy, human review time, or live Sarvam API cost.

## Summary Metrics
| Metric | Value | Denominator |
| --- | --- | --- |
| Nights | 25 (15 clean / 10 exception) | fixed benchmark suite |
| Exception recall | 1.000 (40/40) | `detected_exceptions / total_injected_exceptions` |
| Critical recall | 1.000 (28/28) | critical injected faults |
| Precision | 1.000 (TP=40, FP=0) | `true_positives / (true_positives + false_positives)` |
| False-alarm rate | 0.0000 (0/24) | `false_positives / clean_observations (clean-night assertion checks: tool outputs, reply assertions, DB states; not a live restaurant line-item rate)` |
| Landed-cost matrix | 1000/1000 | 1,000 deterministic SplitMix64(20261226) cases covering GST 0/5/12/18%, inclusive/exclusive prices, eligible/ineligible/partial/unknown ITC, compared against an independent Decimal ROUND_HALF_UP formula (<= 1 paise). |
| Owner review time | `not_measured` | requires real human reviewers |
| Sarvam LLM cost | `provider_pricing_configured: false` | requires configured provider rates |

## Exception Breakdown by Category
| Night | Scenario | Injected | Detected | FN | Critical | Result |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| `E01` | Ambiguous 5L/15L pack requires clarification | 4 | 4 | 0 | 4/4 | PASS |
| `E02` | Blurry challan quantity requires manual confirmation | 4 | 4 | 0 | 3/3 | PASS |
| `E03` | Duplicate webhook and callback replay | 4 | 4 | 0 | 4/4 | PASS |
| `E04` | Quantity edited after approval invalidates prior approval | 4 | 4 | 0 | 4/4 | PASS |
| `E05` | Split delivery with confirmed final shortage | 4 | 4 | 0 | 4/4 | PASS |
| `E06` | Vendor SKU/pack substitution requires owner auth | 4 | 4 | 0 | 3/3 | PASS |
| `E07` | Invoice price and GST mismatch | 4 | 4 | 0 | 0/0 | PASS |
| `E08` | Challan missing ordered item stays unconfirmed until /correct | 4 | 4 | 0 | 4/4 | PASS |
| `E09` | Vendor split breaks free-delivery minimum and recalculates freight | 4 | 4 | 0 | 0/0 | PASS |
| `E10` | Unknown ITC + pack mismatch conservative provisional costing | 4 | 4 | 0 | 2/2 | PASS |
