"""SQLAlchemy 2.0 ORM schema (PostgreSQL 16 in production; SQLite for tests).

Every market-scoped domain table carries ``market`` + ``currency`` with CHECK constraints that pin the
1:1 US↔USD / IN↔INR mapping, so mixed-currency rows are impossible at the storage layer.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    DDL,
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    event,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

JSONType = JSON().with_variant(JSONB(), "postgresql")
MODES = ("US_BENCHMARK_6F", "US_CLINICAL_MEPS", "IN_BENCHMARK_10F", "IN_CLINICAL_NSS")
ROLES = ("MEMBER", "ACTUARY", "ADMIN")
PROVENANCE = ("LIVE_OFFICIAL", "OFFICIAL_SAMPLE", "PUBLIC_DATASET", "CALIBRATED_FIXTURE")


def utcnow() -> datetime:
    return datetime.now(UTC)


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


def market_checks(prefix: str) -> tuple[CheckConstraint, ...]:
    return (
        CheckConstraint("market IN ('US', 'IN')", name=f"ck_{prefix}_market"),
        CheckConstraint("currency IN ('USD', 'INR')", name=f"ck_{prefix}_currency"),
        CheckConstraint(
            "(market = 'US' AND currency = 'USD') OR (market = 'IN' AND currency = 'INR')",
            name=f"ck_{prefix}_market_currency",
        ),
    )


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSONType, list[Any]: JSONType}


class Organization(Base):
    __tablename__ = "organizations"
    __table_args__ = (CheckConstraint("default_market IN ('US', 'IN')", name="ck_organizations_market"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    default_market: Mapped[str] = mapped_column(String(2), default="US")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(_in("role", ROLES), name="ck_users_role"),
        CheckConstraint("preferred_market IN ('US', 'IN')", name="ck_users_market"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True)  # the unique constraint's index serves lookups
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    role: Mapped[str] = mapped_column(String(16), default="MEMBER")
    preferred_market: Mapped[str] = mapped_column(String(2), default="US")
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    family_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    replaced_by_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_created_at", "created_at"),
        Index("ix_audit_logs_action", "action"),
        CheckConstraint("market IS NULL OR market IN ('US', 'IN')", name="ck_audit_logs_market"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # Plain columns, deliberately no foreign key: the trail is append-only (database triggers block UPDATE, DELETE
    # and TRUNCATE), so it must never be touched by a cascade when a user is erased. It keeps the id and e-mail.
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    actor_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    action: Mapped[str] = mapped_column(String(64))
    resource_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resource_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    market: Mapped[str | None] = mapped_column(String(2), nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Scenario(Base):
    __tablename__ = "scenarios"
    __table_args__ = (
        *market_checks("scenarios"),
        CheckConstraint(_in("mode", MODES), name="ck_scenarios_mode"),
        Index("ix_scenarios_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(200))
    market: Mapped[str] = mapped_column(String(2))
    currency: Mapped[str] = mapped_column(String(3))
    mode: Mapped[str] = mapped_column(String(32))
    input_payload: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    members: Mapped[list[HouseholdMember]] = relationship(
        back_populates="scenario", cascade="all, delete-orphan", lazy="selectin"
    )


class HouseholdMember(Base):
    __tablename__ = "household_members"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    scenario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("scenarios.id", ondelete="CASCADE"), index=True)
    relationship_type: Mapped[str] = mapped_column("relationship", String(32))
    name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    input_payload: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)

    scenario: Mapped[Scenario] = relationship(back_populates="members")


class ModelVersion(Base):
    __tablename__ = "model_versions"
    __table_args__ = (
        *market_checks("model_versions"),
        CheckConstraint(_in("mode", MODES), name="ck_model_versions_mode"),
        CheckConstraint("status IN ('CHAMPION', 'CANDIDATE', 'ARCHIVED')", name="ck_model_versions_status"),
        CheckConstraint(_in("data_provenance", PROVENANCE), name="ck_model_versions_provenance"),
        Index(
            "uq_model_versions_one_champion",
            "market",
            "mode",
            unique=True,
            postgresql_where=text("status = 'CHAMPION'"),
            sqlite_where=text("status = 'CHAMPION'"),
        ),
        Index("ix_model_versions_market_mode", "market", "mode"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    registry_key: Mapped[str] = mapped_column(String(160), unique=True)
    market: Mapped[str] = mapped_column(String(2))
    currency: Mapped[str] = mapped_column(String(3))
    mode: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    algorithm: Mapped[str] = mapped_column(String(64))
    version_tag: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="CANDIDATE")
    is_baseline: Mapped[bool] = mapped_column(Boolean, default=False)
    data_provenance: Mapped[str] = mapped_column(String(32))
    artifact_path: Mapped[str] = mapped_column(String(500))
    metrics_json: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    feature_schema: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    reference_stats: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    trained_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    promoted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PredictionRun(Base):
    __tablename__ = "prediction_runs"
    __table_args__ = (
        *market_checks("prediction_runs"),
        CheckConstraint(_in("mode", MODES), name="ck_prediction_runs_mode"),
        Index("ix_prediction_runs_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    scenario_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("scenarios.id", ondelete="SET NULL"), nullable=True, index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    model_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("model_versions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    market: Mapped[str] = mapped_column(String(2))
    currency: Mapped[str] = mapped_column(String(3))
    mode: Mapped[str] = mapped_column(String(32))
    input_payload: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    expected_cost: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    p10_cost: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    p50_cost: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    p80_cost: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    p90_cost: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    risk_tier: Mapped[str] = mapped_column(String(16))
    service_breakdown: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    shap_attributions: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class InsurancePlan(Base):
    __tablename__ = "insurance_plans"
    __table_args__ = (
        *market_checks("insurance_plans"),
        Index("ix_insurance_plans_market_region_tier", "market", "region_code", "tier"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    market: Mapped[str] = mapped_column(String(2))
    currency: Mapped[str] = mapped_column(String(3))
    plan_code: Mapped[str] = mapped_column(String(64), unique=True)
    plan_year: Mapped[int] = mapped_column(Integer)
    region_code: Mapped[str] = mapped_column(String(16))
    rating_area: Mapped[str | None] = mapped_column(String(64), nullable=True)
    issuer_name: Mapped[str] = mapped_column(String(200))
    plan_name: Mapped[str] = mapped_column(String(300))
    tier: Mapped[str] = mapped_column(String(24))
    plan_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    benefit_rules: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)

    rates: Mapped[list[PlanRate]] = relationship(
        back_populates="plan", cascade="all, delete-orphan", lazy="selectin", order_by="PlanRate.age_min"
    )


class PlanRate(Base):
    __tablename__ = "plan_rates"
    __table_args__ = (Index("ix_plan_rates_plan_age", "plan_id", "age_min", "age_max"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("insurance_plans.id", ondelete="CASCADE"))
    age_min: Mapped[int] = mapped_column(Integer)
    age_max: Mapped[int] = mapped_column(Integer)
    base_annual_premium: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    tobacco_multiplier: Mapped[Decimal] = mapped_column(Numeric(6, 3), default=Decimal("1.0"))
    floater_multiplier: Mapped[Decimal] = mapped_column(Numeric(6, 3), default=Decimal("1.0"))

    plan: Mapped[InsurancePlan] = relationship(back_populates="rates")


class IndiaProcedureRate(Base):
    __tablename__ = "india_procedure_rates"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    hbp_code: Mapped[str] = mapped_column(String(32), unique=True)
    specialty: Mapped[str] = mapped_column(String(120), index=True)
    procedure_name: Mapped[str] = mapped_column(String(500))
    tier1_public_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    tier2_public_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    tier3_public_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    est_private_multiplier: Mapped[Decimal] = mapped_column(Numeric(6, 3))
    source: Mapped[str | None] = mapped_column(String(300), nullable=True)


class BatchJob(Base):
    __tablename__ = "batch_jobs"
    __table_args__ = (
        *market_checks("batch_jobs"),
        CheckConstraint(_in("mode", MODES), name="ck_batch_jobs_mode"),
        CheckConstraint("status IN ('QUEUED', 'RUNNING', 'COMPLETED', 'FAILED')", name="ck_batch_jobs_status"),
        Index("ix_batch_jobs_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    market: Mapped[str] = mapped_column(String(2))
    currency: Mapped[str] = mapped_column(String(3))
    mode: Mapped[str] = mapped_column(String(32))
    filename: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), default="QUEUED")
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    processed_rows: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    cohort_summary: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    input_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    output_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    model_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("model_versions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FairnessAudit(Base):
    __tablename__ = "fairness_audits"
    __table_args__ = (CheckConstraint("market IN ('US', 'IN')", name="ck_fairness_audits_market"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    model_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_versions.id", ondelete="CASCADE"), index=True
    )
    market: Mapped[str] = mapped_column(String(2))
    regime: Mapped[str] = mapped_column(String(16))
    results: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    overall_status: Mapped[str] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DriftReport(Base):
    __tablename__ = "drift_reports"
    __table_args__ = (CheckConstraint("market IN ('US', 'IN')", name="ck_drift_reports_market"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    model_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_versions.id", ondelete="CASCADE"), index=True
    )
    market: Mapped[str] = mapped_column(String(2))
    source: Mapped[str] = mapped_column(String(32))
    batch_job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    results: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    overall_status: Mapped[str] = mapped_column(String(8))
    max_psi: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# Append-only audit trail for databases created with ``Base.metadata.create_all`` (tests, ``seed --create-tables``).
# Alembic installs the same guards (0001_initial + 0002_review_platform).
AUDIT_APPEND_ONLY_DDL: dict[str, tuple[str, ...]] = {
    "postgresql": (
        "CREATE OR REPLACE FUNCTION audit_logs_immutable() RETURNS trigger AS $$ "
        "BEGIN RAISE EXCEPTION 'audit_logs is append-only'; END; $$ LANGUAGE plpgsql",
        "CREATE TRIGGER trg_audit_logs_immutable BEFORE UPDATE OR DELETE ON audit_logs "
        "FOR EACH ROW EXECUTE FUNCTION audit_logs_immutable()",
        "CREATE TRIGGER trg_audit_logs_no_truncate BEFORE TRUNCATE ON audit_logs "
        "FOR EACH STATEMENT EXECUTE FUNCTION audit_logs_immutable()",
    ),
    "sqlite": (
        "CREATE TRIGGER trg_audit_logs_no_update BEFORE UPDATE ON audit_logs "
        "BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END",
        "CREATE TRIGGER trg_audit_logs_no_delete BEFORE DELETE ON audit_logs "
        "BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END",
    ),
}
for _dialect, _statements in AUDIT_APPEND_ONLY_DDL.items():
    for _stmt in _statements:
        event.listen(AuditLog.__table__, "after_create", DDL(_stmt).execute_if(dialect=_dialect))
