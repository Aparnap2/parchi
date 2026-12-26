# Demo Recordings & Screenshots

No synthetic mockups are committed as fake Telegram screenshots.

## Capture Plan (requires a staging Telegram bot token + test supergroup)
Once a staging bot is configured, record and redact (Telegram user IDs, tokens, phone numbers, vendor names) into:
- `01-closing-indent.mp4` — chef submits `/indent` + Hinglish text, clarifies pack ambiguity, receives approval card.
- `02-owner-approval.mp4` — owner approves PO and receives copy-ready vendor order draft (no auto-send).
- `03-challan-reconciliation.mp4` — store helper uploads challan, confirms extraction / runs `/correct`, sees deterministic variance summary.
- `04-dispute-workflow.mp4` — owner approves short-supply credit-note **draft** (never auto-sent).
- `full-e2e-walkthrough.mp4` — end-to-end single take.

For immediate offline reproduction without live Telegram credentials, run:
```bash
uv run parchi replay --suite nights_25 --itc-eligible false
```
and inspect [docs/evidence/replay-report.md](../../evidence/replay-report.md).
