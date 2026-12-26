#!/usr/bin/env python3
"""Export OpenAPI spec and tool JSON Schemas, or fail on drift with ``--check``."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from parchi.api.app import create_app
from parchi.config import PROJECT_ROOT
from parchi.tools.schemas import TOOL_CONTRACTS

CONTRACTS_DIR = PROJECT_ROOT / "contracts"
OPENAPI_PATH = CONTRACTS_DIR / "openapi.json"
TOOLS_DIR = CONTRACTS_DIR / "tools"


def _render_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def _expected_files() -> dict[Path, str]:
    app = create_app()
    files: dict[Path, str] = {OPENAPI_PATH: _render_json(app.openapi())}
    for tool_name, (input_model, output_model) in TOOL_CONTRACTS.items():
        files[TOOLS_DIR / f"{tool_name}.input.v1.schema.json"] = _render_json(
            input_model.model_json_schema()
        )
        files[TOOLS_DIR / f"{tool_name}.output.v1.schema.json"] = _render_json(
            output_model.model_json_schema()
        )
    return files


def _verify_additional_properties_false(schema: dict[str, Any], name: str) -> list[str]:
    errors: list[str] = []
    if schema.get("type") == "object" and schema.get("additionalProperties") is not False:
        errors.append(f"{name}: object schema missing additionalProperties=false")
    for def_name, def_schema in (schema.get("$defs") or {}).items():
        if isinstance(def_schema, dict):
            errors.extend(
                _verify_additional_properties_false(def_schema, f"{name}.$defs.{def_name}")
            )
    return errors


def main() -> int:
    check = "--check" in sys.argv
    expected = _expected_files()
    schema_errors: list[str] = []
    for path, content in expected.items():
        if path.parent == TOOLS_DIR:
            schema_errors.extend(
                _verify_additional_properties_false(json.loads(content), path.name)
            )
    if schema_errors:
        for err in schema_errors:
            sys.stderr.write(f"schema error: {err}\n")
        return 1
    if check:
        drifted: list[str] = []
        for path, content in expected.items():
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                drifted.append(str(path.relative_to(PROJECT_ROOT)))
        if drifted:
            sys.stderr.write("Contract drift detected:\n")
            for rel in drifted:
                sys.stderr.write(f"  - {rel}\n")
            sys.stderr.write("Run: uv run python scripts/export_openapi.py\n")
            return 1
        sys.stdout.write(f"contracts: {len(expected)} snapshots up to date\n")
        return 0
    for path, content in expected.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    sys.stdout.write(f"contracts: wrote {len(expected)} snapshots\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
