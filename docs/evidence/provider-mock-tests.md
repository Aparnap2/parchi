# Provider Mock & Contract Test Evidence

- **Mock server:** `mockoon/cli:9.11.0` (`mocks/mockoon-environment.json`, `lastMigration: 33`)
- **WireMock mappings:** `mocks/wiremock/mappings/*.json`
- **Mode:** Live local HTTP container smoke test against the **real** `SarvamHttpClient` adapters (no live Sarvam API calls).

> **Honest note:** All current Mockoon, WireMock, and `mocks/recorded/fixtures.json` responses are **hand-authored synthetic fixtures**, not recordings from live `api.sarvam.ai` traffic. Live Sarvam LLM checks are opt-in and documented separately in [live-llm-tests.md](live-llm-tests.md); mock mode keeps `/v2/chat/completions` route parity while live LLM uses `/v1/chat/completions` JSON-object mode. `make mocks` enforces exact Mockoon route parity against `Sarvam*` adapters and runs `tests/contracts/test_sarvam_adapters.py` (`429 → 200` retry recovery, `500` exhausted retries, `401` fail-fast, read timeout, malformed JSON, extra schema fields, OCR `queued → failed` & stuck timeout, empty STT transcript). CI does not yet boot Mockoon/WireMock containers.

## Aligned Routes
| Adapter | Method & Path | Failure Fixture |
| --- | --- | --- |
| `SarvamLanguageModelProvider` | `POST /v2/chat/completions` | `x-mock-scenario: 429` → HTTP `429` |
| `SarvamOcrProvider` (submit) | `POST /doc-ai/v1/job/extract` | `x-mock-scenario: 500` → HTTP `500` |
| `SarvamOcrProvider` (status) | `GET /doc-ai/v1/job/:job_id/status` | — |
| `SarvamOcrProvider` (results) | `GET /doc-ai/v1/job/:job_id/results` | — |
| `SarvamSpeechToTextProvider` | `POST /speech-to-text` | `x-mock-scenario: 401` → HTTP `401` |

## Smoke Test Output
```text
MOCKOON_SARVAM_SMOKE_OK: piyaj Onion bn-IN
```

Reproduce locally:
```bash
docker run -d --rm --name parchi-mockoon-smoke -p 127.0.0.1:3100:3100 \
  -v "$PWD/mocks/mockoon-environment.json:/data/env.json:ro" \
  mockoon/cli:9.11.0 --data /data/env.json --port 3100
```
Stop afterward with `docker stop parchi-mockoon-smoke`.
