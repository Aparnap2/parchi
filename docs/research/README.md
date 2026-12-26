# Industry Research & Product Rationale

> **Not a customer case study.** Actual outlet pilots with measured before/after outcomes, operator interviews, and verified savings will live under `docs/case-studies/` once collected.

## Report
- **File:** [india-restaurant-procurement-leakage-report.pdf](india-restaurant-procurement-leakage-report.pdf) (18 pages)
- **Title:** *Procurement Leakage, Hybrid Vendor Ordering & Challan Reconciliation*
- **Publication date:** December 2026
- **Scope:** Independent Indian restaurants and small groups (1–10 outlets), India only (Tier-1 metros vs Tier-2/3 towns).

## What It Covers
1. Executive snapshot: closing-to-morning procurement bottleneck and why dashboards fail.
2. Market structure and staffing reality (NRAI 2024 figures, attrition, language mix).
3. Hybrid procurement anatomy (digital B2B platforms vs local mandi, dairy, poultry, and retail; informal units; credit; cutoffs).
4. Unit economics, commodity volatility, commission impact, and GST/ITC landed-cost math (`CBIC Notification 11/2017`).
5. Six daily procurement & challan leakage failure modes with illustrative rupee examples.
6. Workflow opportunity and benchmark design around a zero-dashboard Telegram desk.

## Evidence Methodology
Every figure in the report is tagged by source, year, and evidence type:
- **Primary survey** / **Company filing** / **Industry estimate** / **Government rule/data**
- **Illustrative arithmetic** — worked rupee sensitivity scenarios with stated assumptions (never survey averages or measured customer savings)
- **DATA GAP** — explicitly flagged where no reliable public Indian dataset exists

## Disclaimer
Illustrative leakage scenarios and arithmetic examples in this report are **not** measured customer savings or claims about `parchi` performance. Live pilot outcomes must be measured independently before publication.

## How This Informs `parchi` (and Intentional MVP Scope Difference)
- Drives `parchi`'s deterministic INR/paise landed-cost engine, explicit unit/pack conversion registry, GST/ITC separation, and human-confirmed challan reconciliation inside Telegram.
- **Scope note:** Page 2 of the report mentions `wa.me` deep links as a vendor bridge. The `parchi` MVP **intentionally stays Telegram-only** and emits copy-ready plain text without WhatsApp APIs, `wa.me` links, or automated vendor sending (see [ADR 0001](../decisions/0001-telegram-only-and-mit-license.md)).
