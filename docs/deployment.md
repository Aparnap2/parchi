# Deployment

1. Copy `.env.example` to `.env` and populate `DATABASE_URL` (`parchi_app`), `ADMIN_DATABASE_URL`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, and `SARVAM_API_KEY`.
2. Start PostgreSQL 16 (single container locally, or `docker-compose.yml` for self-hosted deployments).
3. Run migrations and activate the runtime role:
   ```bash
   parchi migrate --activate-runtime-role
   ```
   Migration `0003_food_cost_controls` adds the settlement, landed-cost observation, and anomaly evidence tables with forced RLS; it also adds `vendors.default_settlement_channel`. New Telegram commands are `/settlement`, `/anomalies`, and `/review_anomaly`, and the API exposes `POST /api/v1/purchases/settlement` and `POST /api/v1/anomalies/review`.
4. Seed initial restaurant config (optional synthetic demo):
   ```bash
   parchi seed --file examples/seed.json
   ```
5. Start the FastAPI webhook server behind TLS:
   ```bash
   parchi serve --host 0.0.0.0 --port 8000
   ```
6. Configure Telegram Bot API webhook pointing to `/telegram/webhook` with `secret_token` matching `TELEGRAM_WEBHOOK_SECRET`.
