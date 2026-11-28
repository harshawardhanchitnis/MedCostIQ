"""Initial dual-market schema (US/USD + IN/INR).

Revision ID: 0001_initial
Revises:
Create Date: 2026-11-28
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
TS = sa.DateTime(timezone=True)
MODES = "('US_BENCHMARK_6F', 'US_CLINICAL_MEPS', 'IN_BENCHMARK_10F', 'IN_CLINICAL_NSS')"
PROVENANCE = "('LIVE_OFFICIAL', 'OFFICIAL_SAMPLE', 'PUBLIC_DATASET', 'CALIBRATED_FIXTURE')"


def market_checks(prefix: str) -> list[sa.CheckConstraint]:
    return [
        sa.CheckConstraint("market IN ('US', 'IN')", name=f"ck_{prefix}_market"),
        sa.CheckConstraint("currency IN ('USD', 'INR')", name=f"ck_{prefix}_currency"),
        sa.CheckConstraint("(market = 'US' AND currency = 'USD') OR (market = 'IN' AND currency = 'INR')",
                           name=f"ck_{prefix}_market_currency"),
    ]


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False, unique=True),
        sa.Column("default_market", sa.String(2), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.CheckConstraint("default_market IN ('US', 'IN')", name="ck_organizations_market"),
    )
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("full_name", sa.String(200)),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("preferred_market", sa.String(2), nullable=False),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id", ondelete="SET NULL")),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("last_login_at", TS),
        sa.CheckConstraint("role IN ('MEMBER', 'ACTUARY', 'ADMIN')", name="ck_users_role"),
        sa.CheckConstraint("preferred_market IN ('US', 'IN')", name="ck_users_market"),
    )
    op.create_index("ix_users_email", "users", ["email"])
    op.create_table(
        "refresh_tokens",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("family_id", sa.Uuid(), nullable=False),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("revoked_at", TS),
        sa.Column("replaced_by_id", sa.Uuid()),
        sa.Column("user_agent", sa.String(255)),
        sa.Column("created_at", TS, nullable=False),
    )
    op.create_index("ix_refresh_tokens_user_id", "refresh_tokens", ["user_id"])
    op.create_index("ix_refresh_tokens_family_id", "refresh_tokens", ["family_id"])
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("actor_email", sa.String(320)),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("resource_type", sa.String(64)),
        sa.Column("resource_id", sa.String(128)),
        sa.Column("market", sa.String(2)),
        sa.Column("details", JSONB, nullable=False),
        sa.Column("ip", sa.String(64)),
        sa.Column("request_id", sa.String(128)),
        sa.Column("created_at", TS, nullable=False),
        sa.CheckConstraint("market IS NULL OR market IN ('US', 'IN')", name="ck_audit_logs_market"),
    )
    op.create_index("ix_audit_logs_created_at", "audit_logs", ["created_at"])
    op.create_index("ix_audit_logs_action", "audit_logs", ["action"])
    op.create_table(
        "scenarios",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("market", sa.String(2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("mode", sa.String(32), nullable=False),
        sa.Column("input_payload", JSONB, nullable=False),
        sa.Column("notes", sa.Text()),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        *market_checks("scenarios"),
        sa.CheckConstraint(f"mode IN {MODES}", name="ck_scenarios_mode"),
    )
    op.create_index("ix_scenarios_user_created", "scenarios", ["user_id", "created_at"])
    op.create_table(
        "household_members",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("scenario_id", sa.Uuid(), sa.ForeignKey("scenarios.id", ondelete="CASCADE"), nullable=False),
        sa.Column("relationship", sa.String(32), nullable=False),
        sa.Column("name", sa.String(120)),
        sa.Column("input_payload", JSONB, nullable=False),
    )
    op.create_index("ix_household_members_scenario_id", "household_members", ["scenario_id"])
    op.create_table(
        "model_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("registry_key", sa.String(160), nullable=False, unique=True),
        sa.Column("market", sa.String(2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("mode", sa.String(32), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("algorithm", sa.String(64), nullable=False),
        sa.Column("version_tag", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("is_baseline", sa.Boolean(), nullable=False),
        sa.Column("data_provenance", sa.String(32), nullable=False),
        sa.Column("artifact_path", sa.String(500), nullable=False),
        sa.Column("metrics_json", JSONB, nullable=False),
        sa.Column("feature_schema", JSONB, nullable=False),
        sa.Column("reference_stats", JSONB, nullable=False),
        sa.Column("trained_at", TS),
        sa.Column("promoted_at", TS),
        sa.Column("created_at", TS, nullable=False),
        *market_checks("model_versions"),
        sa.CheckConstraint(f"mode IN {MODES}", name="ck_model_versions_mode"),
        sa.CheckConstraint("status IN ('CHAMPION', 'CANDIDATE', 'ARCHIVED')", name="ck_model_versions_status"),
        sa.CheckConstraint(f"data_provenance IN {PROVENANCE}", name="ck_model_versions_provenance"),
    )
    op.create_index("ix_model_versions_market_mode", "model_versions", ["market", "mode"])
    op.create_index("uq_model_versions_one_champion", "model_versions", ["market", "mode"], unique=True,
                    postgresql_where=sa.text("status = 'CHAMPION'"), sqlite_where=sa.text("status = 'CHAMPION'"))
    op.create_table(
        "prediction_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("scenario_id", sa.Uuid(), sa.ForeignKey("scenarios.id", ondelete="SET NULL")),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("model_version_id", sa.Uuid(), sa.ForeignKey("model_versions.id", ondelete="SET NULL")),
        sa.Column("market", sa.String(2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("mode", sa.String(32), nullable=False),
        sa.Column("input_payload", JSONB, nullable=False),
        sa.Column("expected_cost", sa.Numeric(14, 2), nullable=False),
        sa.Column("p10_cost", sa.Numeric(14, 2), nullable=False),
        sa.Column("p50_cost", sa.Numeric(14, 2), nullable=False),
        sa.Column("p80_cost", sa.Numeric(14, 2), nullable=False),
        sa.Column("p90_cost", sa.Numeric(14, 2), nullable=False),
        sa.Column("risk_tier", sa.String(16), nullable=False),
        sa.Column("service_breakdown", JSONB, nullable=False),
        sa.Column("shap_attributions", JSONB, nullable=False),
        sa.Column("created_at", TS, nullable=False),
        *market_checks("prediction_runs"),
        sa.CheckConstraint(f"mode IN {MODES}", name="ck_prediction_runs_mode"),
    )
    op.create_index("ix_prediction_runs_scenario_id", "prediction_runs", ["scenario_id"])
    op.create_index("ix_prediction_runs_user_created", "prediction_runs", ["user_id", "created_at"])
    op.create_table(
        "insurance_plans",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("market", sa.String(2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("plan_code", sa.String(64), nullable=False, unique=True),
        sa.Column("plan_year", sa.Integer(), nullable=False),
        sa.Column("region_code", sa.String(16), nullable=False),
        sa.Column("rating_area", sa.String(64)),
        sa.Column("issuer_name", sa.String(200), nullable=False),
        sa.Column("plan_name", sa.String(300), nullable=False),
        sa.Column("tier", sa.String(24), nullable=False),
        sa.Column("plan_type", sa.String(32)),
        sa.Column("benefit_rules", JSONB, nullable=False),
        *market_checks("insurance_plans"),
    )
    op.create_index("ix_insurance_plans_market_region_tier", "insurance_plans", ["market", "region_code", "tier"])
    op.create_table(
        "plan_rates",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("plan_id", sa.Uuid(), sa.ForeignKey("insurance_plans.id", ondelete="CASCADE"), nullable=False),
        sa.Column("age_min", sa.Integer(), nullable=False),
        sa.Column("age_max", sa.Integer(), nullable=False),
        sa.Column("base_annual_premium", sa.Numeric(14, 2), nullable=False),
        sa.Column("tobacco_multiplier", sa.Numeric(6, 3), nullable=False),
        sa.Column("floater_multiplier", sa.Numeric(6, 3), nullable=False),
    )
    op.create_index("ix_plan_rates_plan_age", "plan_rates", ["plan_id", "age_min", "age_max"])
    op.create_table(
        "india_procedure_rates",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("hbp_code", sa.String(32), nullable=False, unique=True),
        sa.Column("specialty", sa.String(120), nullable=False),
        sa.Column("procedure_name", sa.String(500), nullable=False),
        sa.Column("tier1_public_inr", sa.Numeric(14, 2), nullable=False),
        sa.Column("tier2_public_inr", sa.Numeric(14, 2), nullable=False),
        sa.Column("tier3_public_inr", sa.Numeric(14, 2), nullable=False),
        sa.Column("est_private_multiplier", sa.Numeric(6, 3), nullable=False),
        sa.Column("source", sa.String(300)),
    )
    op.create_index("ix_india_procedure_rates_specialty", "india_procedure_rates", ["specialty"])
    op.create_table(
        "batch_jobs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("market", sa.String(2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("mode", sa.String(32), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("total_rows", sa.Integer(), nullable=False),
        sa.Column("processed_rows", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text()),
        sa.Column("cohort_summary", JSONB, nullable=False),
        sa.Column("input_path", sa.String(500)),
        sa.Column("output_path", sa.String(500)),
        sa.Column("model_version_id", sa.Uuid(), sa.ForeignKey("model_versions.id", ondelete="SET NULL")),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("completed_at", TS),
        *market_checks("batch_jobs"),
        sa.CheckConstraint(f"mode IN {MODES}", name="ck_batch_jobs_mode"),
        sa.CheckConstraint("status IN ('QUEUED', 'RUNNING', 'COMPLETED', 'FAILED')", name="ck_batch_jobs_status"),
    )
    op.create_index("ix_batch_jobs_user_created", "batch_jobs", ["user_id", "created_at"])
    op.create_table(
        "fairness_audits",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("model_version_id", sa.Uuid(), sa.ForeignKey("model_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("market", sa.String(2), nullable=False),
        sa.Column("regime", sa.String(16), nullable=False),
        sa.Column("results", JSONB, nullable=False),
        sa.Column("overall_status", sa.String(8), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.CheckConstraint("market IN ('US', 'IN')", name="ck_fairness_audits_market"),
    )
    op.create_index("ix_fairness_audits_model_version_id", "fairness_audits", ["model_version_id"])
    op.create_table(
        "drift_reports",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("model_version_id", sa.Uuid(), sa.ForeignKey("model_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("market", sa.String(2), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("batch_job_id", sa.Uuid()),
        sa.Column("results", JSONB, nullable=False),
        sa.Column("overall_status", sa.String(8), nullable=False),
        sa.Column("max_psi", sa.Float(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.CheckConstraint("market IN ('US', 'IN')", name="ck_drift_reports_market"),
    )
    op.create_index("ix_drift_reports_model_version_id", "drift_reports", ["model_version_id"])

    if op.get_bind().dialect.name == "postgresql":
        # Immutable audit trail: block UPDATE / DELETE on audit_logs at the database level.
        op.execute("""
            CREATE OR REPLACE FUNCTION audit_logs_immutable() RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'audit_logs is append-only';
            END;
            $$ LANGUAGE plpgsql;
        """)
        op.execute("""
            CREATE TRIGGER trg_audit_logs_immutable BEFORE UPDATE OR DELETE ON audit_logs
            FOR EACH ROW EXECUTE FUNCTION audit_logs_immutable();
        """)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_immutable ON audit_logs")
        op.execute("DROP FUNCTION IF EXISTS audit_logs_immutable()")
    for t in ("drift_reports", "fairness_audits", "batch_jobs", "india_procedure_rates", "plan_rates",
              "insurance_plans", "prediction_runs", "model_versions", "household_members", "scenarios",
              "audit_logs", "refresh_tokens", "users", "organizations"):
        op.drop_table(t)
