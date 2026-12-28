"""CI workflow contract: offline verify stays deterministic; live LLM is opt-in."""

from __future__ import annotations

import yaml

from parchi.config import PROJECT_ROOT


def _workflow() -> dict[str, object]:
    loaded = yaml.safe_load((PROJECT_ROOT / ".github" / "workflows" / "ci.yml").read_text())
    assert isinstance(loaded, dict)
    return loaded


def test_offline_verify_job_does_not_require_sarvam_secret_or_live_mode() -> None:
    jobs = _workflow()["jobs"]
    assert isinstance(jobs, dict)
    verify = jobs["verify"]
    assert isinstance(verify, dict)
    env = verify["env"]
    assert isinstance(env, dict)
    assert env["PROVIDER_MODE"] == "recorded"
    assert "SARVAM_API_KEY" not in env
    steps = verify["steps"]
    assert isinstance(steps, list)
    assert any(isinstance(step, dict) and step.get("run") == "make verify" for step in steps)


def test_live_llm_job_is_credential_gated_and_opt_in() -> None:
    jobs = _workflow()["jobs"]
    assert isinstance(jobs, dict)
    live = jobs["live-llm"]
    assert isinstance(live, dict)
    assert live["needs"] == ["verify"]
    env = live["env"]
    assert isinstance(env, dict)
    assert env["PARCHI_LIVE_LLM"] == "1"
    assert "SARVAM_API_KEY" in env
    steps = live["steps"]
    assert isinstance(steps, list)
    run_text = "\n".join(str(step.get("run", "")) for step in steps if isinstance(step, dict))
    assert "SARVAM_API_KEY" in run_text
    assert "skipped" in run_text
    assert "make test-live-llm" in run_text


def test_make_verify_does_not_include_live_llm_target() -> None:
    makefile = (PROJECT_ROOT / "Makefile").read_text()
    verify_line = next(line for line in makefile.splitlines() if line.startswith("verify:"))
    assert "test-live-llm" not in verify_line
    assert "verify" in verify_line
