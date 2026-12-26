#!/usr/bin/env python3
"""Generate reproducible evidence reports under docs/evidence/ from real runs."""

from __future__ import annotations

import html
import json
import platform
import shutil
import subprocess
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

from parchi.config import PROJECT_ROOT

EVIDENCE_DIR = PROJECT_ROOT / "docs" / "evidence"


def _run(cmd: list[str]) -> str:
    exe = shutil.which(cmd[0])
    if exe is None:
        return f"<missing binary: {cmd[0]}>"
    proc = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, check=False)  # noqa: S603
    return (proc.stdout + proc.stderr).strip()


def _junit_to_html(
    junit_path: Path, out_html: Path, *, commit: str, branch: str
) -> tuple[int, int]:
    tree = ET.parse(junit_path)  # noqa: S314
    root = tree.getroot()
    suites = root.findall("testsuite") if root.tag == "testsuites" else [root]
    rows: list[str] = []
    total = failures = errors = skipped = 0
    for suite in suites:
        for tc in suite.findall("testcase"):
            total += 1
            cls = tc.attrib.get("classname", "")
            name = tc.attrib.get("name", "")
            dur = tc.attrib.get("time", "0")
            status = "PASS"
            if tc.find("failure") is not None:
                status = "FAIL"
                failures += 1
            elif tc.find("error") is not None:
                status = "ERROR"
                errors += 1
            elif tc.find("skipped") is not None:
                status = "SKIP"
                skipped += 1
            color = "#16a34a" if status == "PASS" else "#dc2626"
            rows.append(
                f"<tr><td>{html.escape(cls)}</td><td>{html.escape(name)}</td>"
                f"<td style='color:{color};font-weight:600'>{status}</td>"
                f"<td style='text-align:right'>{html.escape(dur)}s</td></tr>"
            )
    meta = (
        f"branch={html.escape(branch)} · commit={html.escape(commit)} · "
        f"total={total} · failures={failures} · errors={errors} · skipped={skipped}"
    )
    css = (
        "body{font-family:ui-sans-serif,system-ui,sans-serif;"
        "background:#18181B;color:#FAF9F6;margin:2rem}"
        "h1{margin:0 0 .25rem;color:#F59E0B}"
        ".meta{color:#A1A1AA;margin-bottom:1.5rem;font-family:monospace}"
        "table{border-collapse:collapse;width:100%;font-size:.9rem}"
        "th,td{border-bottom:1px solid #27272A;padding:.45rem .6rem;text-align:left}"
        "th{color:#F59E0B;background:#27272A}"
    )
    doc = (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"/>'
        f"<title>parchi pytest report</title><style>{css}</style></head><body>"
        f"<h1>parchi — pytest evidence report</h1><div class='meta'>{meta}</div>"
        f"<table><thead><tr><th>Suite</th><th>Test</th><th>Status</th><th>Time</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></body></html>\n"
    )
    out_html.write_text(doc, encoding="utf-8")
    return total, failures + errors


def main() -> int:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    commit = _run(["git", "rev-parse", "--short", "HEAD"])
    branch = _run(["git", "branch", "--show-current"])
    stamp = datetime.now(UTC).isoformat()

    var_ev = PROJECT_ROOT / "var" / "evidence"
    var_ev.mkdir(parents=True, exist_ok=True)
    junit = var_ev / "junit.xml"
    pytest_out = _run(["uv", "run", "pytest", "-q", f"--junitxml={junit}"])
    total, bad = _junit_to_html(
        junit, EVIDENCE_DIR / "pytest-report.html", commit=commit, branch=branch
    )

    replay_src = PROJECT_ROOT / "var" / "replay" / "report.json"
    replay = json.loads(replay_src.read_text(encoding="utf-8"))
    (EVIDENCE_DIR / "replay-report.json").write_text(
        json.dumps(replay, indent=2) + "\n", encoding="utf-8"
    )

    cat_rows = "\n".join(
        f"| `{cid}` | {c['scenario']} | {c['injected']} | {c['detected']} | "
        f"{c['false_negatives']} | {c['critical_detected']}/{c['critical_injected']} | "
        f"{'PASS' if c['passed'] else 'FAIL'} |"
        for cid, c in replay["by_fault_category"].items()
    )
    den = replay["denominators"]
    pricing_flag = str(replay["provider_pricing_configured"]).lower()
    summary_lines = [
        "# 25-Night Synthetic Replay Report",
        "",
        f"- **Branch / Commit:** `{branch}` / `{commit}`",
        f"- **Generated (UTC):** `{stamp}`",
        f"- **Execution mode:** `{replay['mode']}` (offline; real PostgreSQL 16 + forced RLS)",
        "- **Command:** `parchi replay --suite nights_25 --itc-eligible false`",
        f"- **Release gate:** **`{replay['release_gate']}`**",
        "",
        f"> **Disclaimer:** {replay['disclaimer']}",
        "",
        "## Summary Metrics",
        "| Metric | Value | Denominator |",
        "| --- | --- | --- |",
        (
            f"| Nights | {replay['total_nights']} "
            f"({replay['clean_nights']} clean / {replay['exception_nights']} exception) "
            "| fixed benchmark suite |"
        ),
        (
            f"| Exception recall | {replay['exception_recall']:.3f} "
            f"({replay['detected_exceptions']}/{replay['total_injected_exceptions']}) "
            f"| `{den['exception_recall']}` |"
        ),
        (
            f"| Critical recall | {replay['critical_recall']:.3f} "
            f"({replay['critical_detected']}/{replay['critical_injected']}) "
            "| critical injected faults |"
        ),
        (
            f"| Precision | {replay['precision']:.3f} "
            f"(TP={replay['true_positives']}, FP={replay['false_positives']}) "
            f"| `{den['precision']}` |"
        ),
        (
            f"| False-alarm rate | {replay['false_alarm_rate']:.4f} "
            f"({replay['false_alarms']}/{replay['clean_observations']}) "
            f"| `{den['false_alarm_rate']}` |"
        ),
        (
            f"| Landed-cost matrix | {replay['landed_cost_passed']}/"
            f"{replay['landed_cost_cases']} | {replay['landed_cost_oracle']} |"
        ),
        "| Owner review time | `not_measured` | requires real human reviewers |",
        (
            f"| Sarvam LLM cost | `provider_pricing_configured: {pricing_flag}` "
            "| requires configured provider rates |"
        ),
        "",
        "## Exception Breakdown by Category",
        "| Night | Scenario | Injected | Detected | FN | Critical | Result |",
        "| --- | --- | ---: | ---: | ---: | ---: | --- |",
        cat_rows,
        "",
    ]
    (EVIDENCE_DIR / "replay-report.md").write_text("\n".join(summary_lines), encoding="utf-8")

    rls_out = _run(["uv", "run", "python", "scripts/check_rls_schema.py"])
    scope_out = _run(["uv", "run", "python", "scripts/check_scope.py"])
    trace_out = _run(["uv", "run", "python", "scripts/check_traceability.py"])
    openapi_out = _run(["uv", "run", "python", "scripts/export_openapi.py", "--check"])
    mypy_out = _run(["uv", "run", "mypy", "src"])
    ruff_out = _run(["uv", "run", "ruff", "check", "src", "migrations", "tests", "scripts"])
    semgrep_out = _run(
        [
            "uv",
            "run",
            "semgrep",
            "scan",
            "--config",
            "security/semgrep/parchi.yml",
            "--error",
            "src",
        ]
    )
    docker_ver = _run(["docker", "--version"])
    pg_ver = _run(
        ["docker", "exec", "parchi-pg-dev", "psql", "-U", "postgres", "-tAc", "SELECT version();"]
    )
    ver_lines = [
        "# Verification Evidence",
        "",
        f"- **Branch:** `{branch}`",
        f"- **Commit:** `{commit}`",
        f"- **Generated (UTC):** `{stamp}`",
        "- **Execution mode:** offline (real PostgreSQL 16 + recorded providers)",
        f"- **Python:** `{platform.python_version()}`",
        f"- **PostgreSQL:** `{pg_ver}`",
        f"- **Docker:** `{docker_ver}`",
        "",
        "## Command Results",
        "| Check | Command | Result |",
        "| --- | --- | --- |",
        (
            f"| Pytest suite | `uv run pytest -q` | `{total}` tests, `{bad}` failed/errored "
            "([pytest-report.html](pytest-report.html)) |"
        ),
        f"| Ruff lint | `uv run ruff check src migrations tests scripts` | `{ruff_out}` |",
        f"| mypy strict | `uv run mypy src` | `{mypy_out}` |",
        f"| Scope guard | `uv run python scripts/check_scope.py` | `{scope_out}` |",
        f"| Traceability | `uv run python scripts/check_traceability.py` | `{trace_out}` |",
        f"| OpenAPI drift | `uv run python scripts/export_openapi.py --check` | `{openapi_out}` |",
        f"| RLS schema gate | `uv run python scripts/check_rls_schema.py` | `{rls_out}` |",
        (
            f"| 25-night replay | `parchi replay --suite nights_25 --itc-eligible false` "
            f"| `release_gate: {replay['release_gate']}` ([replay-report.md](replay-report.md)) |"
        ),
        "",
        "### Raw `pytest` Summary",
        "```text",
        pytest_out,
        "```",
        "",
        "### Raw `semgrep` Output",
        "```text",
        semgrep_out,
        "```",
        "",
    ]
    (EVIDENCE_DIR / "verification.md").write_text("\n".join(ver_lines), encoding="utf-8")

    print(
        f"evidence generated: commit={commit} tests={total} bad={bad} gate={replay['release_gate']}"
    )
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
