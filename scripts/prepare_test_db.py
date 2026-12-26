#!/usr/bin/env python3
"""Prepare the dedicated test database (schema reset + migrations + runtime role).

Usage:
    uv run python scripts/prepare_test_db.py

Reads ``TEST_DATABASE_URL`` and ``TEST_ADMIN_DATABASE_URL`` (environment or
``.env``). Never points at production: it drops the ``public`` schema.
"""

from __future__ import annotations

import sys

from parchi.config import Settings
from parchi.db.bootstrap import prepare_test_database


def main() -> int:
    settings = Settings()
    admin_url = settings.test_admin_database_url
    runtime_url = settings.test_database_url
    if "parchi_test" not in admin_url and "--force" not in sys.argv:
        sys.stderr.write(
            "Refusing to reset a database whose name does not contain 'parchi_test' "
            "(pass --force if intentional).\n"
        )
        return 2
    prepare_test_database(admin_url, runtime_url)
    sys.stdout.write(
        "test database prepared: migrations applied to head; runtime role activated\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
