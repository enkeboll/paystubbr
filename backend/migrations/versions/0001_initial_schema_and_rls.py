"""Initial schema and PostgreSQL Row-Level Security (RLS) policies.

Revision ID: 0001_initial
Revises: None
Create Date: 2026-12-02 02:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from app.models import entities  # noqa: F401
from app.models.db import Base

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


RLS_FUNCTIONS_AND_POLICIES_SQL = """
-- Helper: current authenticated user ID or system bypass check
CREATE OR REPLACE FUNCTION app_current_uid() RETURNS text
LANGUAGE sql STABLE AS $$
  SELECT COALESCE(NULLIF(current_setting('app.current_user_id', true), ''), '');
$$;

CREATE OR REPLACE FUNCTION app_is_system_bypass() RETURNS boolean
LANGUAGE sql STABLE AS $$
  SELECT COALESCE(current_setting('app.system_bypass', true), 'off') = 'on';
$$;

-- Helper: can current user read analytics/records for `target_person_id`?
CREATE OR REPLACE FUNCTION app_can_read_person(target_person_id text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER AS $$
  SELECT
    app_is_system_bypass()
    OR EXISTS (
      SELECT 1 FROM person_profiles p
      WHERE p.id = target_person_id AND p.user_id = app_current_uid()
    )
    OR EXISTS (
      SELECT 1
      FROM person_profiles p
      JOIN account_shares s ON s.owner_user_id = p.user_id
      WHERE p.id = target_person_id
        AND s.grantee_user_id = app_current_uid()
        AND s.status = 'ACCEPTED'
        AND s.revoked_at IS NULL
        AND s.scope IN ('ANALYTICS_READ', 'FULL_READ', 'COLLABORATOR')
    );
$$;

-- Helper: can current user read raw source PDF documents for `target_person_id`?
CREATE OR REPLACE FUNCTION app_can_read_person_docs(target_person_id text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER AS $$
  SELECT
    app_is_system_bypass()
    OR EXISTS (
      SELECT 1 FROM person_profiles p
      WHERE p.id = target_person_id AND p.user_id = app_current_uid()
    )
    OR EXISTS (
      SELECT 1
      FROM person_profiles p
      JOIN account_shares s ON s.owner_user_id = p.user_id
      WHERE p.id = target_person_id
        AND s.grantee_user_id = app_current_uid()
        AND s.status = 'ACCEPTED'
        AND s.revoked_at IS NULL
        AND s.scope IN ('FULL_READ', 'COLLABORATOR')
    );
$$;

-- Helper: can current user write/collaborate on `target_person_id`?
CREATE OR REPLACE FUNCTION app_can_write_person(target_person_id text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER AS $$
  SELECT
    app_is_system_bypass()
    OR EXISTS (
      SELECT 1 FROM person_profiles p
      WHERE p.id = target_person_id AND p.user_id = app_current_uid()
    )
    OR EXISTS (
      SELECT 1
      FROM person_profiles p
      JOIN account_shares s ON s.owner_user_id = p.user_id
      WHERE p.id = target_person_id
        AND s.grantee_user_id = app_current_uid()
        AND s.status = 'ACCEPTED'
        AND s.revoked_at IS NULL
        AND s.scope = 'COLLABORATOR'
    );
$$;

-- Enable & Force RLS across tenant-scoped tables
ALTER TABLE person_profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE person_profiles FORCE ROW LEVEL SECURITY;
CREATE POLICY p_person_profiles_select ON person_profiles
  FOR SELECT USING (app_can_read_person(id));
CREATE POLICY p_person_profiles_modify ON person_profiles
  FOR ALL USING (app_is_system_bypass() OR user_id = app_current_uid())
  WITH CHECK (app_is_system_bypass() OR user_id = app_current_uid());

ALTER TABLE legal_names ENABLE ROW LEVEL SECURITY;
ALTER TABLE legal_names FORCE ROW LEVEL SECURITY;
CREATE POLICY p_legal_names_select ON legal_names
  FOR SELECT USING (app_can_read_person(person_id));
CREATE POLICY p_legal_names_modify ON legal_names
  FOR ALL USING (app_can_write_person(person_id))
  WITH CHECK (app_can_write_person(person_id));

ALTER TABLE residence_periods ENABLE ROW LEVEL SECURITY;
ALTER TABLE residence_periods FORCE ROW LEVEL SECURITY;
CREATE POLICY p_residence_periods_select ON residence_periods
  FOR SELECT USING (app_can_read_person(person_id));
CREATE POLICY p_residence_periods_modify ON residence_periods
  FOR ALL USING (app_can_write_person(person_id))
  WITH CHECK (app_can_write_person(person_id));

ALTER TABLE employments ENABLE ROW LEVEL SECURITY;
ALTER TABLE employments FORCE ROW LEVEL SECURITY;
CREATE POLICY p_employments_select ON employments
  FOR SELECT USING (app_can_read_person(person_id));
CREATE POLICY p_employments_modify ON employments
  FOR ALL USING (app_can_write_person(person_id))
  WITH CHECK (app_can_write_person(person_id));

ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents FORCE ROW LEVEL SECURITY;
CREATE POLICY p_documents_select ON documents
  FOR SELECT USING (app_can_read_person_docs(person_id));
CREATE POLICY p_documents_modify ON documents
  FOR ALL USING (app_can_write_person(person_id))
  WITH CHECK (app_can_write_person(person_id));

ALTER TABLE paystubs ENABLE ROW LEVEL SECURITY;
ALTER TABLE paystubs FORCE ROW LEVEL SECURITY;
CREATE POLICY p_paystubs_select ON paystubs
  FOR SELECT USING (app_can_read_person(person_id));
CREATE POLICY p_paystubs_modify ON paystubs
  FOR ALL USING (app_can_write_person(person_id))
  WITH CHECK (app_can_write_person(person_id));

ALTER TABLE paystub_line_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE paystub_line_items FORCE ROW LEVEL SECURITY;
CREATE POLICY p_line_items_select ON paystub_line_items
  FOR SELECT USING (
    app_is_system_bypass() OR EXISTS (
      SELECT 1 FROM paystubs ps WHERE ps.id = paystub_id AND app_can_read_person(ps.person_id)
    )
  );
CREATE POLICY p_line_items_modify ON paystub_line_items
  FOR ALL USING (
    app_is_system_bypass() OR EXISTS (
      SELECT 1 FROM paystubs ps WHERE ps.id = paystub_id AND app_can_write_person(ps.person_id)
    )
  );

ALTER TABLE w2_forms ENABLE ROW LEVEL SECURITY;
ALTER TABLE w2_forms FORCE ROW LEVEL SECURITY;
CREATE POLICY p_w2_select ON w2_forms
  FOR SELECT USING (app_can_read_person(person_id));
CREATE POLICY p_w2_modify ON w2_forms
  FOR ALL USING (app_can_write_person(person_id))
  WITH CHECK (app_can_write_person(person_id));

ALTER TABLE tax_year_settlements ENABLE ROW LEVEL SECURITY;
ALTER TABLE tax_year_settlements FORCE ROW LEVEL SECURITY;
CREATE POLICY p_settlements_select ON tax_year_settlements
  FOR SELECT USING (app_can_read_person(person_id));
CREATE POLICY p_settlements_modify ON tax_year_settlements
  FOR ALL USING (app_can_write_person(person_id))
  WITH CHECK (app_can_write_person(person_id));

ALTER TABLE account_shares ENABLE ROW LEVEL SECURITY;
ALTER TABLE account_shares FORCE ROW LEVEL SECURITY;
CREATE POLICY p_account_shares_access ON account_shares
  FOR ALL USING (
    app_is_system_bypass()
    OR owner_user_id = app_current_uid()
    OR grantee_user_id = app_current_uid()
  );

-- HARD OWNER-ONLY BOUNDARY: Payroll credentials & sync jobs are NEVER visible to shared users
ALTER TABLE provider_connections ENABLE ROW LEVEL SECURITY;
ALTER TABLE provider_connections FORCE ROW LEVEL SECURITY;
CREATE POLICY p_provider_connections_owner_only ON provider_connections
  FOR ALL USING (app_is_system_bypass() OR owner_user_id = app_current_uid())
  WITH CHECK (app_is_system_bypass() OR owner_user_id = app_current_uid());

ALTER TABLE provider_sync_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE provider_sync_jobs FORCE ROW LEVEL SECURITY;
CREATE POLICY p_provider_sync_jobs_owner_only ON provider_sync_jobs
  FOR ALL USING (app_is_system_bypass() OR owner_user_id = app_current_uid())
  WITH CHECK (app_is_system_bypass() OR owner_user_id = app_current_uid());
"""


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)
    if bind.dialect.name == "postgresql":
        for stmt in [s.strip() for s in RLS_FUNCTIONS_AND_POLICIES_SQL.split(";") if s.strip()]:
            op.execute(stmt)


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)
