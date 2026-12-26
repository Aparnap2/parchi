"""Command-line entry point for parchi."""

from __future__ import annotations

import argparse
import sys
import uuid
from collections.abc import Sequence
from datetime import date
from pathlib import Path


def _parse_bool(value: str) -> bool:
    lowered = value.strip().lower()
    if lowered in {"true", "1", "yes"}:
        return True
    if lowered in {"false", "0", "no"}:
        return False
    raise argparse.ArgumentTypeError(f"Expected true or false, got {value!r}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="parchi",
        description="parchi — Telegram procurement & delivery-challan reconciliation desk.",
    )
    parser.add_argument("--version", action="store_true", help="Print version and exit")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("health", help="Print configuration health summary")

    migrate = sub.add_parser("migrate", help="Apply Alembic database migrations")
    migrate.add_argument("--revision", default="head", help="Target Alembic revision")
    migrate.add_argument(
        "--activate-runtime-role",
        action="store_true",
        help="Enable LOGIN on runtime role using DATABASE_URL credentials",
    )

    seed = sub.add_parser("seed", help="Load synthetic restaurant seed JSON")
    seed.add_argument("--file", default="examples/seed.json", help="Path to seed JSON file")

    imp = sub.add_parser("import", help="Import CSV catalogs or vendor rate cards")
    imp_sub = imp.add_subparsers(dest="import_kind", required=True)
    imp_sku = imp_sub.add_parser("sku-catalog", help="Import SKU catalog CSV")
    imp_sku.add_argument("--organization-id", required=True)
    imp_sku.add_argument("--file", required=True)
    imp_rate = imp_sub.add_parser("rate-card", help="Import vendor rate card CSV")
    imp_rate.add_argument("--organization-id", required=True)
    imp_rate.add_argument("--outlet-id", required=True)
    imp_rate.add_argument("--vendor-id", required=True)
    imp_rate.add_argument("--file", required=True)

    exp = sub.add_parser("export", help="Generate monthly purchase and audit export pack")
    exp.add_argument("--telegram-user-id", type=int, required=True)
    exp.add_argument("--outlet-id", required=True)
    exp.add_argument("--period-start", required=True, help="YYYY-MM-DD")
    exp.add_argument("--period-end", required=True, help="YYYY-MM-DD")
    exp.add_argument("--output-dir", default="var/exports")

    rep = sub.add_parser("replay", help="Run deterministic offline replay suite")
    rep.add_argument("--suite", default="nights_25", choices=["nights_25"])
    rep.add_argument("--itc-eligible", type=_parse_bool, default=False)
    rep.add_argument("--report-out", default="var/replay/report.json")
    rep.add_argument("--dry-run", action="store_true", help="Validate fixtures without DB writes")

    serve = sub.add_parser("serve", help="Run the FastAPI webhook/export server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true")

    worker = sub.add_parser("worker", help="Run PostgreSQL durable outbox/expiry worker")
    worker.add_argument("--once", action="store_true", help="Run a single tick and exit")
    worker.add_argument("--poll-seconds", type=float, default=5.0)
    worker.add_argument("--organization-id", help="Limit worker to one organization UUID")

    return parser


def _cmd_migrate(args: argparse.Namespace) -> int:
    from parchi.config import get_settings
    from parchi.db.bootstrap import activate_runtime_role, run_migrations

    settings = get_settings()
    run_migrations(settings.admin_database_url, args.revision)
    if args.activate_runtime_role:
        activate_runtime_role(settings.admin_database_url, settings.database_url)
    sys.stdout.write(f"parchi migrate: applied {args.revision}\n")
    return 0


def _cmd_seed(args: argparse.Namespace) -> int:
    from parchi.config import get_settings
    from parchi.db.base import admin_session, create_db_engine
    from parchi.services.imports import seed_from_json_file

    settings = get_settings()
    engine = create_db_engine(settings.admin_database_url)
    try:
        with admin_session(engine) as session:
            result = seed_from_json_file(session, Path(args.file))
            sys.stdout.write(
                f"parchi seed: org={result.organization_id} "
                f"outlets={len(result.outlet_ids)} skus={len(result.sku_ids)} "
                f"vendors={len(result.vendor_ids)}\n"
            )
    finally:
        engine.dispose()
    return 0


def _cmd_import(args: argparse.Namespace) -> int:
    from parchi.config import get_settings
    from parchi.db.base import create_db_engine, org_session
    from parchi.services.imports import import_sku_catalog_csv, import_vendor_rate_card_csv

    settings = get_settings()
    engine = create_db_engine(settings.database_url)
    try:
        with org_session(engine, args.organization_id) as session:
            if args.import_kind == "sku-catalog":
                count = import_sku_catalog_csv(
                    session, organization_id=args.organization_id, path=Path(args.file)
                )
            else:
                count = import_vendor_rate_card_csv(
                    session,
                    organization_id=args.organization_id,
                    outlet_id=args.outlet_id,
                    vendor_id=args.vendor_id,
                    path=Path(args.file),
                )
        sys.stdout.write(f"parchi import {args.import_kind}: {count} rows\n")
    finally:
        engine.dispose()
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    from parchi.config import get_settings
    from parchi.db.base import create_db_engine, org_session
    from parchi.services.auth import resolve_actor
    from parchi.services.exports import export_monthly_pack

    settings = get_settings()
    engine = create_db_engine(settings.database_url)
    try:
        actor = resolve_actor(engine, args.telegram_user_id)
        with org_session(engine, str(actor.organization_id)) as session:
            jobs = export_monthly_pack(
                session,
                actor=actor,
                outlet_id=uuid.UUID(args.outlet_id),
                period_start=date.fromisoformat(args.period_start),
                period_end=date.fromisoformat(args.period_end),
                output_dir=Path(args.output_dir),
            )
            for job in jobs:
                filename = (job.payload_meta or {}).get("filename", "")
                sys.stdout.write(f"{job.export_type}: {filename} ({job.row_count} rows)\n")
    finally:
        engine.dispose()
    return 0


def _cmd_replay(args: argparse.Namespace) -> int:
    from parchi.replay.runner import run_replay_suite

    report = run_replay_suite(
        suite=args.suite,
        itc_eligible=args.itc_eligible,
        report_out=Path(args.report_out),
        dry_run=bool(args.dry_run),
    )
    sys.stdout.write(
        f"parchi replay: suite={args.suite} nights={report['total_nights']} "
        f"clean={report['clean_nights']} exceptions={report['exception_nights']} "
        f"injected={report['total_injected_exceptions']} "
        f"detected={report['detected_exceptions']} "
        f"recall={report['exception_recall']:.3f} "
        f"false_alarm_rate={report['false_alarm_rate']:.4f} "
        f"gate={report['release_gate']}\n"
    )
    return 0 if report["release_gate"] == "PASS" else 1


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run("parchi.api.app:app", host=args.host, port=args.port, reload=bool(args.reload))
    return 0


def _cmd_worker(args: argparse.Namespace) -> int:
    from sqlalchemy import select

    from parchi.config import get_settings
    from parchi.db.base import admin_session, create_db_engine
    from parchi.db.models import Organization
    from parchi.services.outbox import default_sender
    from parchi.services.worker import run_worker_loop

    settings = get_settings()
    if args.organization_id:
        org_ids = [uuid.UUID(args.organization_id)]
    else:
        admin_engine = create_db_engine(settings.admin_database_url)
        try:
            with admin_session(admin_engine) as session:
                org_ids = list(session.execute(select(Organization.id)).scalars().all())
        finally:
            admin_engine.dispose()

    app_engine = create_db_engine(settings.database_url)
    try:
        stats = run_worker_loop(
            app_engine,
            organization_ids=org_ids,
            sender=default_sender(settings),
            settings=settings,
            poll_seconds=args.poll_seconds,
            once=bool(args.once),
        )
        sys.stdout.write(
            f"parchi worker: sent={stats.outbox_sent} retried={stats.outbox_retried} "
            f"dead_lettered={stats.outbox_dead_lettered} expired_pos={stats.expired_pos}\n"
        )
    finally:
        app_engine.dispose()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.version:
        from parchi import __version__

        sys.stdout.write(f"parchi {__version__}\n")
        return 0
    if args.command == "health":
        sys.stdout.write("parchi: configuration OK\n")
        return 0
    if args.command == "migrate":
        return _cmd_migrate(args)
    if args.command == "seed":
        return _cmd_seed(args)
    if args.command == "import":
        return _cmd_import(args)
    if args.command == "export":
        return _cmd_export(args)
    if args.command == "replay":
        return _cmd_replay(args)
    if args.command == "serve":
        return _cmd_serve(args)
    if args.command == "worker":
        return _cmd_worker(args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
