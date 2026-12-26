"""Benchmark report builder and release gate evaluator (PRD §9.3 & §9.4)."""

from __future__ import annotations

import platform
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass
class NightResult:
    night_id: str
    kind: str  # "clean" | "exception"
    scenario: str
    passed: bool
    clean_observations: int = 0
    false_alarms: int = 0
    injected_exceptions: int = 0
    detected_exceptions: int = 0
    critical_injected: int = 0
    critical_detected: int = 0
    unauthorized_actions: int = 0
    cross_tenant_violations: int = 0
    errors: list[str] = field(default_factory=list)
    digest: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "night_id": self.night_id,
            "kind": self.kind,
            "scenario": self.scenario,
            "passed": self.passed,
            "clean_observations": self.clean_observations,
            "false_alarms": self.false_alarms,
            "injected_exceptions": self.injected_exceptions,
            "detected_exceptions": self.detected_exceptions,
            "critical_injected": self.critical_injected,
            "critical_detected": self.critical_detected,
            "unauthorized_actions": self.unauthorized_actions,
            "cross_tenant_violations": self.cross_tenant_violations,
            "errors": self.errors,
            "digest": self.digest,
        }


def _git_head_short() -> str:
    git_bin = shutil.which("git")
    if git_bin is None:
        return "unknown"
    try:
        out = subprocess.check_output(  # noqa: S603
            [git_bin, "rev-parse", "--short", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        return out or "unknown"
    except Exception:
        return "unknown"


def build_report(
    *,
    suite: str,
    itc_eligible_default: bool,
    results: list[NightResult],
    landed_cost_cases: int,
    landed_cost_passed: int,
    provider_pricing_configured: bool,
    llm_cost_median_inr: float | None = None,
    llm_cost_p95_inr: float | None = None,
    mode: str = "live_postgres_recorded_providers",
) -> dict[str, Any]:
    """Aggregate night results into an auditable PRD §9.4 benchmark report."""
    clean_nights = sum(1 for r in results if r.kind == "clean")
    exception_nights = sum(1 for r in results if r.kind == "exception")
    total_injected = sum(r.injected_exceptions for r in results)
    true_positives = sum(r.detected_exceptions for r in results)
    false_negatives = total_injected - true_positives
    critical_injected = sum(r.critical_injected for r in results)
    critical_detected = sum(r.critical_detected for r in results)
    clean_obs = sum(r.clean_observations for r in results)
    false_positives = sum(r.false_alarms for r in results)
    unauthorized = sum(r.unauthorized_actions for r in results)
    cross_tenant = sum(r.cross_tenant_violations for r in results)

    exception_recall = (true_positives / total_injected) if total_injected > 0 else 1.0
    precision = (
        true_positives / (true_positives + false_positives)
        if (true_positives + false_positives) > 0
        else 1.0
    )
    critical_recall = (critical_detected / critical_injected) if critical_injected > 0 else 1.0
    false_alarm_rate = (false_positives / clean_obs) if clean_obs > 0 else 0.0

    by_fault_category = {
        r.night_id: {
            "scenario": r.scenario,
            "injected": r.injected_exceptions,
            "detected": r.detected_exceptions,
            "false_negatives": r.injected_exceptions - r.detected_exceptions,
            "critical_injected": r.critical_injected,
            "critical_detected": r.critical_detected,
            "passed": r.passed,
        }
        for r in results
        if r.kind == "exception"
    }

    gate_ok = (
        len(results) == 25
        and clean_nights == 15
        and exception_nights == 10
        and total_injected >= 40
        and exception_recall >= 0.95
        and critical_recall == 1.0
        and false_alarm_rate <= 0.03
        and landed_cost_cases == 1000
        and landed_cost_passed == 1000
        and unauthorized == 0
        and cross_tenant == 0
        and all(r.passed for r in results)
    )

    return {
        "benchmark_version": "1.1",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "commit_sha": _git_head_short(),
        "python_version": platform.python_version(),
        "mode": mode,
        "suite": suite,
        "itc_eligible_default": itc_eligible_default,
        "total_nights": len(results),
        "clean_nights": clean_nights,
        "exception_nights": exception_nights,
        "total_injected_exceptions": total_injected,
        "detected_exceptions": true_positives,
        "true_positives": true_positives,
        "false_positives": false_positives,
        "false_negatives": false_negatives,
        "exception_recall": round(exception_recall, 6),
        "precision": round(precision, 6),
        "critical_injected": critical_injected,
        "critical_detected": critical_detected,
        "critical_recall": round(critical_recall, 6),
        "clean_observations": clean_obs,
        "false_alarms": false_positives,
        "false_alarm_rate": round(false_alarm_rate, 6),
        "denominators": {
            "exception_recall": "detected_exceptions / total_injected_exceptions",
            "precision": "true_positives / (true_positives + false_positives)",
            "false_alarm_rate": (
                "false_positives / clean_observations "
                "(clean-night assertion checks: tool outputs, reply assertions, DB states; "
                "not a live restaurant line-item rate)"
            ),
        },
        "landed_cost_cases": landed_cost_cases,
        "landed_cost_passed": landed_cost_passed,
        "landed_cost_oracle": (
            "1,000 deterministic SplitMix64(20261226) cases covering GST 0/5/12/18%, "
            "inclusive/exclusive prices, eligible/ineligible/partial/unknown ITC, "
            "compared against an independent Decimal ROUND_HALF_UP formula (<= 1 paise)."
        ),
        "by_fault_category": by_fault_category,
        "owner_review_median_seconds": None,
        "owner_review_p90_seconds": None,
        "owner_review_status": "not_measured",
        "llm_cost_median_inr": llm_cost_median_inr,
        "llm_cost_p95_inr": llm_cost_p95_inr,
        "provider_pricing_configured": provider_pricing_configured,
        "unauthorized_actions": unauthorized,
        "cross_tenant_access_violations": cross_tenant,
        "disclaimer": (
            "Offline synthetic replay only. Does not establish live restaurant pilot "
            "accuracy, human review time, or live Sarvam API cost."
        ),
        "release_gate": "PASS" if gate_ok else "FAIL",
        "per_night": [r.to_dict() for r in results],
    }
