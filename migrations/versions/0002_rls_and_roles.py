"""Row Level Security, runtime role and audit guards (PRD §7.3, §8.5).

Every table in ``public`` gets RLS ENABLED and FORCED. Tenant-owned tables use
``app.organization_id`` (transaction-local) for USING and WITH CHECK. The
schema-wide gate script checks this invariant so future tables cannot merge
without RLS.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-26
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORG_TABLES = [
    "callback_tokens",
    "media_assets",
    "organization_memberships",
    "organization_tax_settings",
    "outbox_messages",
    "outlets",
    "skus",
    "telegram_chats",
    "vendor_message_drafts",
    "vendors",
    "audit_events",
    "dish_cost_scenarios",
    "export_jobs",
    "indents",
    "llm_requests",
    "sku_aliases",
    "sku_packs",
    "telegram_topics",
    "vendor_rate_cards",
    "indent_lines",
    "indent_revisions",
    "purchase_orders",
    "vendor_rate_card_lines",
    "deliveries",
    "order_approvals",
    "purchase_order_lines",
    "purchase_order_versions",
    "challans",
    "challan_reconciliations",
    "document_ai_jobs",
    "challan_reconciliation_lines",
]

GLOBAL_TABLES = ["organizations", "telegram_updates", "users"]


def upgrade() -> None:
    bind = op.get_bind()
    ctx = "nullif(current_setting('app.organization_id', true), '')::uuid"

    # --- Runtime role (NOLOGIN here; `parchi migrate` sets LOGIN + password).
    bind.exec_driver_sql(
        """
        DO $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'parchi_app') THEN
            CREATE ROLE parchi_app NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
          ELSE
            ALTER ROLE parchi_app NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
          END IF;
        END
        $$;
        """
    )
    bind.exec_driver_sql(
        "DO $$ BEGIN EXECUTE format('GRANT CONNECT ON DATABASE %%I TO parchi_app', current_database()); END $$;"
    )
    bind.exec_driver_sql("GRANT USAGE ON SCHEMA public TO parchi_app;")
    bind.exec_driver_sql("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO parchi_app;")
    bind.exec_driver_sql(
        "REVOKE UPDATE, DELETE, TRUNCATE ON audit_events FROM parchi_app;"
    )
    bind.exec_driver_sql(
        "DO $$ BEGIN IF to_regclass('public.alembic_version') IS NOT NULL THEN "
        "REVOKE ALL ON TABLE alembic_version FROM parchi_app; END IF; END $$;"
    )

    # --- Tenant tables: enabled + forced RLS with fail-closed context policy.
    for table in ORG_TABLES:
        bind.exec_driver_sql(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;")
        bind.exec_driver_sql(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;")
        policy = f"{table}_tenant_policy"
        bind.exec_driver_sql(f"DROP POLICY IF EXISTS {policy} ON public.{table};")
        bind.exec_driver_sql(
            f"CREATE POLICY {policy} ON public.{table} "
            f"USING (organization_id = {ctx}) WITH CHECK (organization_id = {ctx});"
        )

    # --- organizations: a tenant can only see/update its own row.
    bind.exec_driver_sql("ALTER TABLE public.organizations ENABLE ROW LEVEL SECURITY;")
    bind.exec_driver_sql("ALTER TABLE public.organizations FORCE ROW LEVEL SECURITY;")
    bind.exec_driver_sql("DROP POLICY IF EXISTS organizations_tenant_policy ON public.organizations;")
    bind.exec_driver_sql(
        "CREATE POLICY organizations_tenant_policy ON public.organizations "
        f"USING (id = {ctx}) WITH CHECK (id = {ctx});"
    )

    # --- users: visible only when the user belongs to the current organization.
    bind.exec_driver_sql("ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;")
    bind.exec_driver_sql("ALTER TABLE public.users FORCE ROW LEVEL SECURITY;")
    bind.exec_driver_sql("DROP POLICY IF EXISTS users_tenant_policy ON public.users;")
    bind.exec_driver_sql(
        "CREATE POLICY users_tenant_policy ON public.users "
        "USING (EXISTS (SELECT 1 FROM public.organization_memberships m "
        f"WHERE m.user_id = users.id AND m.organization_id = {ctx})) "
        "WITH CHECK (EXISTS (SELECT 1 FROM public.organization_memberships m "
        f"WHERE m.user_id = users.id AND m.organization_id = {ctx}));"
    )

    # --- telegram_updates is a global webhook idempotency ledger, not tenant data.
    bind.exec_driver_sql("ALTER TABLE public.telegram_updates ENABLE ROW LEVEL SECURITY;")
    bind.exec_driver_sql("ALTER TABLE public.telegram_updates FORCE ROW LEVEL SECURITY;")
    bind.exec_driver_sql("DROP POLICY IF EXISTS telegram_updates_dedupe_policy ON public.telegram_updates;")
    bind.exec_driver_sql(
        "CREATE POLICY telegram_updates_dedupe_policy ON public.telegram_updates "
        "USING (true) WITH CHECK (true);"
    )

    # --- Audit immutability: database trigger blocks UPDATE/DELETE for everyone.
    bind.exec_driver_sql(
        """
        CREATE OR REPLACE FUNCTION public.parchi_forbid_audit_mutation()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION 'audit_events is append-only' USING ERRCODE = '42501';
        END
        $$;
        """
    )
    bind.exec_driver_sql("DROP TRIGGER IF EXISTS audit_events_immutable ON public.audit_events;")
    bind.exec_driver_sql(
        "CREATE TRIGGER audit_events_immutable BEFORE UPDATE OR DELETE ON public.audit_events "
        "FOR EACH ROW EXECUTE FUNCTION public.parchi_forbid_audit_mutation();"
    )

    # --- Actor resolution (Telegram user id -> active membership).
    # SECURITY DEFINER lets the runtime resolve a Telegram actor before tenant
    # context is known, without granting the runtime role BYPASSRLS. The
    # function only returns active memberships keyed by the immutable Telegram
    # user id and is pinned to a safe search_path.
    bind.exec_driver_sql(
        """
        CREATE OR REPLACE FUNCTION public.parchi_resolve_telegram_actor(p_telegram_user_id bigint)
        RETURNS TABLE (
          user_id uuid,
          organization_id uuid,
          role text,
          display_name text,
          telegram_username text
        )
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        STABLE
        AS $$
          SELECT u.id, m.organization_id, m.role, u.display_name, u.telegram_username
          FROM public.users u
          JOIN public.organization_memberships m ON m.user_id = u.id
          WHERE u.telegram_user_id = p_telegram_user_id
            AND m.is_active = true
          ORDER BY m.organization_id
        $$;
        """
    )
    bind.exec_driver_sql(
        "REVOKE ALL ON FUNCTION public.parchi_resolve_telegram_actor(bigint) FROM PUBLIC;"
    )
    bind.exec_driver_sql(
        "GRANT EXECUTE ON FUNCTION public.parchi_resolve_telegram_actor(bigint) TO parchi_app;"
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql("DROP FUNCTION IF EXISTS public.parchi_resolve_telegram_actor(bigint);")
    bind.exec_driver_sql("DROP TRIGGER IF EXISTS audit_events_immutable ON public.audit_events;")
    bind.exec_driver_sql("DROP FUNCTION IF EXISTS public.parchi_forbid_audit_mutation();")
    for table in [*ORG_TABLES, *GLOBAL_TABLES]:
        bind.exec_driver_sql(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY;")
