# Opt-in Live Sarvam LLM Test Evidence

- **Date:** 2026-12-28
- **Mode:** Live provider bundle built via `build_providers(settings, mode="live")`; opt-in via `PARCHI_LIVE_LLM=1`.
- **Endpoint used:** `POST /v1/chat/completions` with `model=sarvam-105b`, `reasoning_effort=null`, `response_format={"type":"json_object"}`, and the JSON schema embedded in the system prompt.
- **Bounded calls:** 2 real LLM requests in this test run (1 direct intent extraction + 1 Telegram indent workflow with recorded OCR/STT fixtures). No live Vision OCR or live speech-to-text calls were made.
- **Not part of default gates:** `make verify` runs offline with recorded providers and does not require `SARVAM_API_KEY`. The CI `live-llm` job runs only when the secret is configured and skips cleanly otherwise.

## Command
```bash
PARCHI_LIVE_LLM=1 uv run pytest tests/live -m live_llm -q
```

## Observed Output (verbatim)
```text
..                                                                       [100%]
=============================== warnings summary ===============================
.venv/lib/python3.12/site-packages/schemathesis/generation/coverage.py:305
  /home/aparna/Desktop/parchi/.venv/lib/python3.12/site-packages/schemathesis/generation/coverage.py:305: DeprecationWarning: jsonschema.exceptions.RefResolutionError is deprecated as of version 4.18.0. If you wish to catch potential reference resolution errors, directly catch referencing.exceptions.Unresolvable.
    ref_error: type[Exception] = jsonschema.RefResolutionError,

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
```

## What Passed
1. `tests/live/test_sarvam_live.py::test_live_sarvam_llm_parse_intent_strict_schema`
   - Hinglish text `"25 kg piyaj aur 5 kg paneer bhej do"` produced strict Pydantic intent lines with quantities `{25.0, 5.0}`, item terms `piyaj` and `paneer`, `unit=kg`, no digits embedded in `query`, valid confidence, and positive recorded input/output token usage for model `sarvam-105b`.
2. `tests/live/test_sarvam_live.py::test_live_sarvam_llm_telegram_indent_end_to_end`
   - Real LLM extraction fed the Telegram orchestrator (`process_update`) with recorded OCR/STT providers against real PostgreSQL 16. The workflow created a pending indent, enforced clarification/approval flow without auto-sending, surfaced the `Approve` callback, and persisted `LlmRequest` usage rows with positive output tokens for `sarvam-105b`.

## Offline Contract Coverage for the Same Adapter
`tests/contracts/test_sarvam_adapters.py` verifies offline with `httpx.MockTransport` that:
- live mode sends `/v1/chat/completions`, `model=sarvam-105b`, `response_format={"type":"json_object"}`, and a system message containing the JSON schema;
- trailing whitespace padding around JSON is tolerated;
- fenced JSON is parsed, while truncated JSON raises `ProviderInvalidOutputError`;
- existing Mockoon route parity for `/v2/chat/completions` remains intact.

## Honest Limitations
- This proves two bounded intent-extraction flows against the real Sarvam chat endpoint on 2026-12-28; it does not prove production latency, provider cost targets, multi-turn conversations, OCR accuracy, or STT accuracy.
- Results are not benchmark evidence and are not included in the 25-night replay gates.
