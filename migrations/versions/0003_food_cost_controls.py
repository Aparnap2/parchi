"""Food-cost controls: settlement classification, landed-cost observations, anomaly evidence.

Adds:
- vendors.default_settlement_channel
- purchase_settlements (vendor default / per-purchase override, independent payment status)
- landed_cost_observations (confirmed purchase/challan line facts)
- landed_cost_anomaly_evidence (persisted baseline version, comparison and review state)

All new tenant tables receive ENABLE+FORCE RLS and the standard fail-closed
``app.organization_id`` policy.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-28
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_ORG_TABLES = [
    "purchase_settlements",
    "landed_cost_observations",
    "landed_cost_anomaly_evidence",
]


def upgrade() -> None:
    bind = op.get_bind()
    ctx = "nullif(current_setting('app.organization_id', true), '')::uuid"

    bind.exec_driver_sql(
        "ALTER TABLE public.vendors ADD COLUMN default_settlement_channel "
        "VARCHAR(32) NOT NULL DEFAULT 'unknown'"
    )
    bind.exec_driver_sql(
        "ALTER TABLE public.vendors ADD CONSTRAINT ck_vendors_default_settlement_channel "
        "CHECK (default_settlement_channel IN "
        "('direct_bank','cash','upi','aggregator_payout_offset','vendor_credit','unknown'))"
    )

    bind.exec_driver_sql(
        """
        CREATE TABLE public.purchase_settlements (
            purchase_order_id UUID NOT NULL,
            settlement_channel VARCHAR(32) NOT NULL,
            classification_source VARCHAR(32) NOT NULL,
            payment_status VARCHAR(32) NOT NULL,
            override_note TEXT,
            classified_by UUID,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            id UUID NOT NULL,
            organization_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT uq_purchase_settlement_po UNIQUE (organization_id, purchase_order_id),
            CONSTRAINT ck_purchase_settlement_channel CHECK (settlement_channel IN
                ('direct_bank','cash','upi','aggregator_payout_offset','vendor_credit','unknown')),
            CONSTRAINT ck_purchase_settlement_source CHECK (classification_source IN
                ('vendor_default','per_purchase_override','default_unknown')),
            CONSTRAINT ck_purchase_settlement_payment_status CHECK (payment_status IN
                ('unpaid','partially_paid','paid','unknown')),
            FOREIGN KEY(purchase_order_id) REFERENCES public.purchase_orders (id) ON DELETE CASCADE,
            FOREIGN KEY(classified_by) REFERENCES public.users (id),
            FOREIGN KEY(organization_id) REFERENCES public.organizations (id) ON DELETE CASCADE
        )
        """
    )
    bind.exec_driver_sql(
        "CREATE INDEX ix_purchase_settlements_org_po ON public.purchase_settlements "
        "(organization_id, purchase_order_id)"
    )

    bind.exec_driver_sql(
        """
        CREATE TABLE public.landed_cost_observations (
            outlet_id UUID NOT NULL,
            vendor_id UUID NOT NULL,
            sku_id UUID NOT NULL,
            pack_id UUID NOT NULL,
            purchase_order_id UUID NOT NULL,
            po_line_id UUID NOT NULL,
            reconciliation_id UUID NOT NULL,
            reconciliation_version INTEGER NOT NULL,
            challan_id UUID,
            delivery_id UUID NOT NULL,
            observed_on DATE NOT NULL,
            canonical_unit VARCHAR(16) NOT NULL,
            pack_base_quantity NUMERIC(18, 6) NOT NULL,
            pack_base_unit VARCHAR(16) NOT NULL,
            received_base_qty NUMERIC(18, 6) NOT NULL,
            invoice_rate_paise BIGINT NOT NULL,
            taxable_value_paise BIGINT NOT NULL,
            gst_rate_bps INTEGER NOT NULL,
            itc_status VARCHAR(16) NOT NULL,
            price_basis VARCHAR(48) NOT NULL,
            gst_paise BIGINT NOT NULL,
            recoverable_tax_paise BIGINT NOT NULL,
            economic_landed_cost_paise BIGINT NOT NULL,
            landed_cost_per_unit_paise BIGINT NOT NULL,
            source_ref VARCHAR(200) NOT NULL,
            id UUID NOT NULL,
            organization_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT uq_landed_cost_observation_source UNIQUE (organization_id, source_ref),
            CONSTRAINT ck_landed_obs_pack_qty_positive CHECK (pack_base_quantity > 0),
            CONSTRAINT ck_landed_obs_received_qty_positive CHECK (received_base_qty > 0),
            CONSTRAINT ck_landed_obs_gst_non_negative CHECK (gst_rate_bps >= 0),
            CONSTRAINT ck_landed_obs_economic_non_negative CHECK (economic_landed_cost_paise >= 0),
            CONSTRAINT ck_landed_obs_unit_cost_non_negative CHECK (landed_cost_per_unit_paise >= 0),
            FOREIGN KEY(outlet_id) REFERENCES public.outlets (id) ON DELETE CASCADE,
            FOREIGN KEY(vendor_id) REFERENCES public.vendors (id) ON DELETE CASCADE,
            FOREIGN KEY(sku_id) REFERENCES public.skus (id) ON DELETE CASCADE,
            FOREIGN KEY(pack_id) REFERENCES public.sku_packs (id) ON DELETE CASCADE,
            FOREIGN KEY(purchase_order_id) REFERENCES public.purchase_orders (id) ON DELETE CASCADE,
            FOREIGN KEY(po_line_id) REFERENCES public.purchase_order_lines (id) ON DELETE CASCADE,
            FOREIGN KEY(reconciliation_id) REFERENCES public.challan_reconciliations (id) ON DELETE CASCADE,
            FOREIGN KEY(challan_id) REFERENCES public.challans (id) ON DELETE SET NULL,
            FOREIGN KEY(delivery_id) REFERENCES public.deliveries (id) ON DELETE CASCADE,
            FOREIGN KEY(organization_id) REFERENCES public.organizations (id) ON DELETE CASCADE
        )
        """
    )
    bind.exec_driver_sql(
        "CREATE INDEX ix_landed_cost_obs_context ON public.landed_cost_observations "
        "(organization_id, sku_id, canonical_unit, outlet_id, vendor_id, observed_on)"
    )

    bind.exec_driver_sql(
        """
        CREATE TABLE public.landed_cost_anomaly_evidence (
            observation_id UUID NOT NULL,
            outlet_id UUID NOT NULL,
            vendor_id UUID NOT NULL,
            sku_id UUID NOT NULL,
            baseline_version VARCHAR(80) NOT NULL,
            anomaly_status VARCHAR(48) NOT NULL,
            review_status VARCHAR(32) NOT NULL,
            current_landed_cost_per_unit_paise BIGINT NOT NULL,
            baseline_median_paise BIGINT,
            baseline_sample_count INTEGER NOT NULL,
            absolute_change_paise BIGINT,
            percentage_change_bps INTEGER,
            threshold_percentage_bps INTEGER NOT NULL,
            threshold_absolute_paise BIGINT,
            explanation TEXT NOT NULL,
            evidence_json JSONB NOT NULL,
            reviewed_by UUID,
            reviewed_at TIMESTAMP WITH TIME ZONE,
            review_note TEXT,
            id UUID NOT NULL,
            organization_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT uq_anomaly_evidence_observation UNIQUE (observation_id),
            CONSTRAINT ck_anomaly_evidence_status CHECK (anomaly_status IN
                ('normal','price_increase','price_decrease','suspicious_low_cost',
                 'insufficient_data','incompatible_basis','pack_size_mismatch',
                 'canonical_unit_mismatch')),
            CONSTRAINT ck_anomaly_evidence_review_status CHECK (review_status IN
                ('NOT_REQUIRED','UNREVIEWED','REVIEWED')),
            CONSTRAINT ck_anomaly_evidence_sample_count_non_negative
                CHECK (baseline_sample_count >= 0),
            FOREIGN KEY(observation_id) REFERENCES public.landed_cost_observations (id) ON DELETE CASCADE,
            FOREIGN KEY(outlet_id) REFERENCES public.outlets (id) ON DELETE CASCADE,
            FOREIGN KEY(vendor_id) REFERENCES public.vendors (id) ON DELETE CASCADE,
            FOREIGN KEY(sku_id) REFERENCES public.skus (id) ON DELETE CASCADE,
            FOREIGN KEY(reviewed_by) REFERENCES public.users (id),
            FOREIGN KEY(organization_id) REFERENCES public.organizations (id) ON DELETE CASCADE
        )
        """
    )
    bind.exec_driver_sql(
        "CREATE INDEX ix_anomaly_evidence_org_created ON public.landed_cost_anomaly_evidence "
        "(organization_id, created_at)"
    )

    for table in NEW_ORG_TABLES:
        bind.exec_driver_sql(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO parchi_app;"
        )
        bind.exec_driver_sql(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;")
        bind.exec_driver_sql(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY;")
        policy = f"{table}_tenant_policy"
        bind.exec_driver_sql(f"DROP POLICY IF EXISTS {policy} ON public.{table};")
        bind.exec_driver_sql(
            f"CREATE POLICY {policy} ON public.{table} "
            f"USING (organization_id = {ctx}) WITH CHECK (organization_id = {ctx});"
        )


def downgrade() -> None:
    bind = op.get_bind()
    for table in reversed(NEW_ORG_TABLES):
        bind.exec_driver_sql(f"DROP TABLE IF EXISTS public.{table} CASCADE;")
    bind.exec_driver_sql(
        "ALTER TABLE public.vendors DROP CONSTRAINT IF EXISTS ck_vendors_default_settlement_channel"
    )
    bind.exec_driver_sql(
        "ALTER TABLE public.vendors DROP COLUMN IF EXISTS default_settlement_channel"
    )
