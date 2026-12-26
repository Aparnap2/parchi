"""Initial parchi schema (PRD §7).

Generated explicitly from the SQLAlchemy metadata so historical migrations do
not silently change when models evolve. Revision 0002 then enables Row Level
Security, forces it, creates the runtime role and adds guard triggers.

Revision ID: 0001
Revises:
Create Date: 2026-12-26
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DDL = """
CREATE TABLE organizations (
	id UUID NOT NULL, 
	name VARCHAR(200) NOT NULL, 
	default_timezone VARCHAR(64) NOT NULL, 
	currency VARCHAR(3) NOT NULL, 
	business_day_cutoff VARCHAR(5) NOT NULL, 
	restaurant_tax_profile VARCHAR(64) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE telegram_updates (
	id UUID NOT NULL, 
	bot_id BIGINT NOT NULL, 
	update_id BIGINT NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	processing_status VARCHAR(16) NOT NULL, 
	received_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	processed_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_telegram_update UNIQUE (bot_id, update_id)
);
CREATE TABLE users (
	id UUID NOT NULL, 
	telegram_user_id BIGINT NOT NULL, 
	telegram_username VARCHAR(128), 
	display_name VARCHAR(200) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (telegram_user_id)
);
CREATE TABLE callback_tokens (
	token_hash VARCHAR(64) NOT NULL, 
	entity_id UUID NOT NULL, 
	entity_version INTEGER, 
	action VARCHAR(48) NOT NULL, 
	allowed_role VARCHAR(32) NOT NULL, 
	allowed_user_ids JSONB NOT NULL, 
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	consumed_at TIMESTAMP WITH TIME ZONE, 
	consumed_by_user_id UUID, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (token_hash), 
	FOREIGN KEY(consumed_by_user_id) REFERENCES users (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE media_assets (
	storage_key VARCHAR(400) NOT NULL, 
	content_type VARCHAR(128) NOT NULL, 
	byte_size BIGINT NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	kind VARCHAR(32) NOT NULL, 
	uploaded_by UUID, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (storage_key), 
	FOREIGN KEY(uploaded_by) REFERENCES users (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE organization_memberships (
	user_id UUID NOT NULL, 
	role VARCHAR(32) NOT NULL, 
	is_active BOOLEAN NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_membership_org_user UNIQUE (organization_id, user_id), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE organization_tax_settings (
	tax_profile VARCHAR(64) NOT NULL, 
	updated_by UUID, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_org_tax_settings UNIQUE (organization_id), 
	FOREIGN KEY(updated_by) REFERENCES users (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE outbox_messages (
	idempotency_key VARCHAR(160) NOT NULL, 
	telegram_chat_id BIGINT NOT NULL, 
	message_thread_id BIGINT, 
	payload_json JSONB NOT NULL, 
	delivery_status VARCHAR(16) NOT NULL, 
	retry_count INTEGER NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_outbox_idempotency UNIQUE (idempotency_key), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE outlets (
	name VARCHAR(200) NOT NULL, 
	address TEXT, 
	state_code VARCHAR(8), 
	gstin VARCHAR(32), 
	timezone VARCHAR(64) NOT NULL, 
	business_day_cutoff VARCHAR(5) NOT NULL, 
	is_active BOOLEAN NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_outlets_org_name UNIQUE (organization_id, name), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE skus (
	sku_code VARCHAR(64) NOT NULL, 
	canonical_name VARCHAR(200) NOT NULL, 
	category VARCHAR(100), 
	base_unit VARCHAR(16) NOT NULL, 
	hsn_code VARCHAR(16), 
	default_gst_rate_bps INTEGER NOT NULL, 
	is_active BOOLEAN NOT NULL, 
	version INTEGER NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_skus_org_code UNIQUE (organization_id, sku_code), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE telegram_chats (
	telegram_chat_id BIGINT NOT NULL, 
	chat_type VARCHAR(32) NOT NULL, 
	is_bound BOOLEAN NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_telegram_chat UNIQUE (organization_id, telegram_chat_id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE vendor_message_drafts (
	entity_id UUID NOT NULL, 
	purpose VARCHAR(32) NOT NULL, 
	entity_version INTEGER NOT NULL, 
	locale VARCHAR(16) NOT NULL, 
	style VARCHAR(16) NOT NULL, 
	telegram_text TEXT NOT NULL, 
	copy_text_value VARCHAR(256) NOT NULL, 
	approved_version INTEGER NOT NULL, 
	approved_actor_role VARCHAR(32) NOT NULL, 
	entity_state VARCHAR(32) NOT NULL, 
	rendered_by UUID NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_draft UNIQUE (organization_id, entity_id, purpose, entity_version), 
	FOREIGN KEY(rendered_by) REFERENCES users (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE vendors (
	vendor_name VARCHAR(200) NOT NULL, 
	contact_name VARCHAR(200), 
	phone_number VARCHAR(32), 
	gstin VARCHAR(32), 
	state_code VARCHAR(8), 
	vendor_type VARCHAR(32) NOT NULL, 
	is_active BOOLEAN NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_vendors_org_name UNIQUE (organization_id, vendor_name), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE audit_events (
	outlet_id UUID, 
	actor_user_id UUID, 
	actor_type VARCHAR(16) NOT NULL, 
	entity_type VARCHAR(48) NOT NULL, 
	entity_id UUID NOT NULL, 
	entity_version INTEGER, 
	action VARCHAR(64) NOT NULL, 
	before_json JSONB, 
	after_json JSONB, 
	reason TEXT, 
	telegram_update_id BIGINT, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(outlet_id) REFERENCES outlets (id), 
	FOREIGN KEY(actor_user_id) REFERENCES users (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE INDEX ix_audit_org_entity ON audit_events (organization_id, entity_type, entity_id);
CREATE TABLE dish_cost_scenarios (
	outlet_id UUID NOT NULL, 
	dish_name VARCHAR(200) NOT NULL, 
	menu_price_paise BIGINT NOT NULL, 
	menu_price_includes_tax BOOLEAN NOT NULL, 
	output_tax_rate_bps INTEGER NOT NULL, 
	ingredients_json JSONB NOT NULL, 
	result_json JSONB NOT NULL, 
	created_by UUID NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(outlet_id) REFERENCES outlets (id), 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE export_jobs (
	outlet_id UUID, 
	export_type VARCHAR(32) NOT NULL, 
	period_start DATE NOT NULL, 
	period_end DATE NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	storage_key VARCHAR(400), 
	row_count INTEGER NOT NULL, 
	requested_by UUID, 
	payload_meta JSONB NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(outlet_id) REFERENCES outlets (id), 
	FOREIGN KEY(requested_by) REFERENCES users (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE indents (
	outlet_id UUID NOT NULL, 
	business_date DATE NOT NULL, 
	state VARCHAR(32) NOT NULL, 
	current_version INTEGER NOT NULL, 
	created_by UUID NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (organization_id, outlet_id, id), 
	FOREIGN KEY(outlet_id) REFERENCES outlets (id) ON DELETE CASCADE, 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE llm_requests (
	outlet_id UUID, 
	provider VARCHAR(32) NOT NULL, 
	operation VARCHAR(48) NOT NULL, 
	model VARCHAR(64) NOT NULL, 
	input_tokens INTEGER NOT NULL, 
	output_tokens INTEGER NOT NULL, 
	latency_ms INTEGER NOT NULL, 
	estimated_cost_paise BIGINT NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(outlet_id) REFERENCES outlets (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE sku_aliases (
	sku_id UUID NOT NULL, 
	alias_text VARCHAR(200) NOT NULL, 
	normalized_alias VARCHAR(200) NOT NULL, 
	language VARCHAR(16) NOT NULL, 
	source VARCHAR(32) NOT NULL, 
	confidence NUMERIC(5, 4) NOT NULL, 
	approved_by UUID, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(sku_id) REFERENCES skus (id) ON DELETE CASCADE, 
	FOREIGN KEY(approved_by) REFERENCES users (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE INDEX ix_sku_aliases_org_normalized ON sku_aliases (organization_id, normalized_alias);
CREATE TABLE sku_packs (
	sku_id UUID NOT NULL, 
	pack_label VARCHAR(120) NOT NULL, 
	purchase_unit VARCHAR(64) NOT NULL, 
	base_quantity NUMERIC(18, 6) NOT NULL, 
	base_unit VARCHAR(16) NOT NULL, 
	is_active BOOLEAN NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_sku_pack_label UNIQUE (organization_id, sku_id, pack_label), 
	FOREIGN KEY(sku_id) REFERENCES skus (id) ON DELETE CASCADE, 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE telegram_topics (
	outlet_id UUID NOT NULL, 
	telegram_chat_id BIGINT NOT NULL, 
	workflow_type VARCHAR(32) NOT NULL, 
	message_thread_id BIGINT NOT NULL, 
	topic_name VARCHAR(200) NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_telegram_topic UNIQUE (organization_id, telegram_chat_id, message_thread_id), 
	FOREIGN KEY(outlet_id) REFERENCES outlets (id) ON DELETE CASCADE, 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE vendor_rate_cards (
	vendor_id UUID NOT NULL, 
	outlet_id UUID, 
	effective_from DATE NOT NULL, 
	effective_until DATE, 
	observed_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	source VARCHAR(32) NOT NULL, 
	minimum_order_paise BIGINT NOT NULL, 
	free_delivery_paise BIGINT NOT NULL, 
	delivery_fee_paise BIGINT NOT NULL, 
	freshness_status VARCHAR(32) NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(vendor_id) REFERENCES vendors (id) ON DELETE CASCADE, 
	FOREIGN KEY(outlet_id) REFERENCES outlets (id) ON DELETE CASCADE, 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE INDEX ix_rate_cards_org_vendor ON vendor_rate_cards (organization_id, vendor_id);
CREATE TABLE indent_lines (
	indent_id UUID NOT NULL, 
	line_sequence INTEGER NOT NULL, 
	raw_text TEXT NOT NULL, 
	normalized_text TEXT NOT NULL, 
	sku_id UUID, 
	requested_quantity NUMERIC(18, 6), 
	requested_unit VARCHAR(32), 
	resolved_base_quantity NUMERIC(18, 6), 
	pack_id UUID, 
	resolution_status VARCHAR(32) NOT NULL, 
	clarification_question TEXT, 
	candidates_json JSONB NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_indent_line_seq UNIQUE (indent_id, line_sequence), 
	FOREIGN KEY(indent_id) REFERENCES indents (id) ON DELETE CASCADE, 
	FOREIGN KEY(sku_id) REFERENCES skus (id), 
	FOREIGN KEY(pack_id) REFERENCES sku_packs (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE indent_revisions (
	indent_id UUID NOT NULL, 
	version INTEGER NOT NULL, 
	revision_json JSONB NOT NULL, 
	changed_by UUID NOT NULL, 
	change_reason VARCHAR(200) NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_indent_revision_version UNIQUE (indent_id, version), 
	FOREIGN KEY(indent_id) REFERENCES indents (id) ON DELETE CASCADE, 
	FOREIGN KEY(changed_by) REFERENCES users (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE purchase_orders (
	outlet_id UUID NOT NULL, 
	vendor_id UUID NOT NULL, 
	indent_id UUID, 
	po_number VARCHAR(64) NOT NULL, 
	business_date DATE NOT NULL, 
	delivery_date DATE NOT NULL, 
	delivery_slot VARCHAR(64), 
	state VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	approved_version INTEGER, 
	approved_by UUID, 
	approved_at TIMESTAMP WITH TIME ZONE, 
	gross_cash_paise BIGINT NOT NULL, 
	economic_cost_paise BIGINT NOT NULL, 
	delivery_fee_paise BIGINT NOT NULL, 
	currency VARCHAR(3) NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_po_number UNIQUE (organization_id, po_number), 
	FOREIGN KEY(outlet_id) REFERENCES outlets (id) ON DELETE CASCADE, 
	FOREIGN KEY(vendor_id) REFERENCES vendors (id), 
	FOREIGN KEY(indent_id) REFERENCES indents (id), 
	FOREIGN KEY(approved_by) REFERENCES users (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE INDEX ix_po_org_outlet_state ON purchase_orders (organization_id, outlet_id, state);
CREATE TABLE vendor_rate_card_lines (
	rate_card_id UUID NOT NULL, 
	sku_id UUID NOT NULL, 
	pack_id UUID NOT NULL, 
	unit_price_paise BIGINT NOT NULL, 
	gst_rate_bps INTEGER NOT NULL, 
	price_includes_tax BOOLEAN NOT NULL, 
	itc_status VARCHAR(16) NOT NULL, 
	available_quantity NUMERIC(18, 6), 
	valid_until DATE, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_rate_card_line UNIQUE (organization_id, rate_card_id, sku_id, pack_id), 
	FOREIGN KEY(rate_card_id) REFERENCES vendor_rate_cards (id) ON DELETE CASCADE, 
	FOREIGN KEY(sku_id) REFERENCES skus (id) ON DELETE CASCADE, 
	FOREIGN KEY(pack_id) REFERENCES sku_packs (id) ON DELETE CASCADE, 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE deliveries (
	purchase_order_id UUID NOT NULL, 
	vendor_id UUID NOT NULL, 
	delivery_sequence INTEGER NOT NULL, 
	delivery_date DATE NOT NULL, 
	is_final_delivery BOOLEAN NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_delivery_sequence UNIQUE (purchase_order_id, delivery_sequence), 
	FOREIGN KEY(purchase_order_id) REFERENCES purchase_orders (id) ON DELETE CASCADE, 
	FOREIGN KEY(vendor_id) REFERENCES vendors (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE order_approvals (
	purchase_order_id UUID NOT NULL, 
	entity_version INTEGER NOT NULL, 
	approved_by UUID NOT NULL, 
	telegram_user_id BIGINT NOT NULL, 
	approval_action VARCHAR(32) NOT NULL, 
	approved_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	callback_token_hash VARCHAR(64), 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_po_approval UNIQUE (purchase_order_id, entity_version, approval_action), 
	FOREIGN KEY(purchase_order_id) REFERENCES purchase_orders (id) ON DELETE CASCADE, 
	FOREIGN KEY(approved_by) REFERENCES users (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE purchase_order_lines (
	purchase_order_id UUID NOT NULL, 
	sku_id UUID NOT NULL, 
	pack_id UUID NOT NULL, 
	requested_base_qty NUMERIC(18, 6) NOT NULL, 
	ordered_pack_count INTEGER NOT NULL, 
	ordered_base_qty NUMERIC(18, 6) NOT NULL, 
	unit_rate_paise BIGINT NOT NULL, 
	taxable_value_paise BIGINT NOT NULL, 
	gst_rate_bps INTEGER NOT NULL, 
	itc_status VARCHAR(16) NOT NULL, 
	line_total_paise BIGINT NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_po_line UNIQUE (purchase_order_id, sku_id, pack_id), 
	FOREIGN KEY(purchase_order_id) REFERENCES purchase_orders (id) ON DELETE CASCADE, 
	FOREIGN KEY(sku_id) REFERENCES skus (id), 
	FOREIGN KEY(pack_id) REFERENCES sku_packs (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE purchase_order_versions (
	purchase_order_id UUID NOT NULL, 
	version INTEGER NOT NULL, 
	snapshot_json JSONB NOT NULL, 
	created_by UUID, 
	change_reason VARCHAR(200) NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_po_version UNIQUE (purchase_order_id, version), 
	FOREIGN KEY(purchase_order_id) REFERENCES purchase_orders (id) ON DELETE CASCADE, 
	FOREIGN KEY(created_by) REFERENCES users (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE challans (
	delivery_id UUID NOT NULL, 
	challan_reference VARCHAR(128), 
	invoice_reference VARCHAR(128), 
	document_storage_key VARCHAR(400) NOT NULL, 
	document_sha256 VARCHAR(64) NOT NULL, 
	extraction_status VARCHAR(32) NOT NULL, 
	uploaded_by UUID NOT NULL, 
	uploaded_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_challan_document_sha UNIQUE (organization_id, document_sha256), 
	FOREIGN KEY(delivery_id) REFERENCES deliveries (id) ON DELETE CASCADE, 
	FOREIGN KEY(uploaded_by) REFERENCES users (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE challan_reconciliations (
	purchase_order_id UUID NOT NULL, 
	delivery_id UUID NOT NULL, 
	challan_id UUID, 
	state VARCHAR(32) NOT NULL, 
	total_shortage_paise BIGINT NOT NULL, 
	total_price_variance_paise BIGINT NOT NULL, 
	confirmed_by UUID, 
	confirmed_at TIMESTAMP WITH TIME ZONE, 
	owner_review_status VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	summary_json JSONB NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_reconciliation_version UNIQUE (delivery_id, version), 
	FOREIGN KEY(purchase_order_id) REFERENCES purchase_orders (id) ON DELETE CASCADE, 
	FOREIGN KEY(delivery_id) REFERENCES deliveries (id) ON DELETE CASCADE, 
	FOREIGN KEY(challan_id) REFERENCES challans (id), 
	FOREIGN KEY(confirmed_by) REFERENCES users (id), 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE document_ai_jobs (
	challan_id UUID NOT NULL, 
	provider VARCHAR(32) NOT NULL, 
	provider_job_id VARCHAR(128), 
	operation VARCHAR(16) NOT NULL, 
	model VARCHAR(64) NOT NULL, 
	job_status VARCHAR(32) NOT NULL, 
	submitted_at TIMESTAMP WITH TIME ZONE, 
	completed_at TIMESTAMP WITH TIME ZONE, 
	attempt_count INTEGER NOT NULL, 
	normalized_result_json JSONB, 
	result_version VARCHAR(32) NOT NULL, 
	error_code VARCHAR(64), 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_ocr_attempt UNIQUE (organization_id, challan_id, attempt_count), 
	FOREIGN KEY(challan_id) REFERENCES challans (id) ON DELETE CASCADE, 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
CREATE TABLE challan_reconciliation_lines (
	reconciliation_id UUID NOT NULL, 
	po_line_id UUID NOT NULL, 
	ordered_base_qty NUMERIC(18, 6) NOT NULL, 
	received_base_qty NUMERIC(18, 6) NOT NULL, 
	cumulative_received_qty NUMERIC(18, 6) NOT NULL, 
	remaining_qty NUMERIC(18, 6) NOT NULL, 
	quantity_variance NUMERIC(18, 6) NOT NULL, 
	ordered_rate_paise BIGINT NOT NULL, 
	invoice_rate_paise BIGINT, 
	price_variance_paise BIGINT NOT NULL, 
	gst_variance_bps INTEGER, 
	human_confirmed BOOLEAN NOT NULL, 
	variance_types JSONB NOT NULL, 
	id UUID NOT NULL, 
	organization_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(reconciliation_id) REFERENCES challan_reconciliations (id) ON DELETE CASCADE, 
	FOREIGN KEY(po_line_id) REFERENCES purchase_order_lines (id) ON DELETE CASCADE, 
	FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(DDL)


TABLES = ['challan_reconciliation_lines', 'document_ai_jobs', 'challan_reconciliations', 'challans', 'purchase_order_lines', 'order_approvals', 'deliveries', 'vendor_rate_card_lines', 'purchase_orders', 'indent_revisions', 'indent_lines', 'vendor_rate_cards', 'telegram_topics', 'sku_packs', 'sku_aliases', 'llm_requests', 'indents', 'export_jobs', 'dish_cost_scenarios', 'audit_events', 'vendors', 'vendor_message_drafts', 'telegram_chats', 'skus', 'outlets', 'outbox_messages', 'organization_tax_settings', 'organization_memberships', 'media_assets', 'callback_tokens', 'users', 'telegram_updates', 'organizations']


def downgrade() -> None:
    bind = op.get_bind()
    for table in TABLES:
        bind.exec_driver_sql(f"DROP TABLE IF EXISTS public.{table} CASCADE;")
