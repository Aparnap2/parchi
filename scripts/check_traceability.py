#!/usr/bin/env python3
"""Verify every requirement in docs/requirements-traceability.yaml maps to real files."""

from __future__ import annotations

import sys

import yaml

from parchi.config import PROJECT_ROOT


def main() -> int:
    path = PROJECT_ROOT / "docs" / "requirements-traceability.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    reqs = data.get("requirements", [])
    errors: list[str] = []
    if not reqs:
        errors.append("No requirements defined")
    for req in reqs:
        rid = str(req.get("id", "<missing>"))
        impls = req.get("implementation") or []
        tests = req.get("tests") or []
        if not impls:
            errors.append(f"{rid}: missing implementation references")
        if not tests:
            errors.append(f"{rid}: missing test references")
        for rel in [*impls, *tests]:
            if not (PROJECT_ROOT / str(rel)).exists():
                errors.append(f"{rid}: missing referenced file {rel}")
    if errors:
        for err in errors:
            sys.stderr.write(f"TRACEABILITY FAIL: {err}\n")
        return 1
    sys.stdout.write(f"TRACEABILITY OK: {len(reqs)} requirements verified\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
