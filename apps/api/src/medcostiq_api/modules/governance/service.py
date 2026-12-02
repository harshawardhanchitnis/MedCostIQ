"""Subgroup calibration (A/E), NAIC / IRDAI governance cards and drift reports.

Drift sources: ``LIVE_TRAFFIC`` (inputs of recent estimates served by the model, from ``prediction_runs``),
``BATCH_JOB`` (a completed census the caller owns), ``SYNTHETIC_SHIFT`` (a deliberately shifted sample: a
demonstration that the check fires) and ``REFERENCE`` (the model's own reference sample: a sanity check that should be
stable). ``scheduled_drift`` runs the first two for every champion from the ARQ worker's cron.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import pandas as pd
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ...core import files
from ...core.exceptions import AppError, market_mismatch, not_found
from ...core.mlbridge import get_spec
from ...core.money import format_money
from ...core.pdf import PdfDocument, Section, generated_stamp, render_pdf
from ...db.models import BatchJob, DriftReport, FairnessAudit, ModelVersion, PredictionRun, User
from . import drift

log = structlog.get_logger("medcostiq.governance")
DriftSource = Literal["live", "batch_job", "synthetic", "reference"]
#: Fewer live requests than this give PSI dominated by noise: report NO_DATA instead of a verdict.
MIN_LIVE_ROWS = 50
MAX_LIVE_ROWS = 5_000
DEFAULT_LIVE_DAYS = 30

REGIME = {"US": "NAIC", "IN": "IRDAI"}
AE_PASS = (0.90, 1.10)
AE_WARN = (0.85, 1.15)


def ae_status(ae: float | None) -> str:
    if ae is None:
        return "WARN"
    if AE_PASS[0] <= ae <= AE_PASS[1]:
        return "PASS"
    if AE_WARN[0] <= ae <= AE_WARN[1]:
        return "WARN"
    return "FAIL"


def overall(rows: list[dict[str, Any]]) -> str:
    statuses = {r.get("status") for r in rows}
    return "FAIL" if "FAIL" in statuses else "WARN" if "WARN" in statuses else "PASS"


def normalise_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        ae = r.get("ae_ratio")
        out.append({**r, "status": r.get("status") or ae_status(float(ae) if ae is not None else None)})
    return out


async def _model(session: AsyncSession, model_id: uuid.UUID) -> ModelVersion:
    mv = await session.get(ModelVersion, model_id)
    if mv is None:
        raise not_found("Model version")
    return mv


async def fairness(session: AsyncSession, model_id: uuid.UUID) -> dict[str, Any]:
    mv = await _model(session, model_id)
    audit = (await session.execute(select(FairnessAudit).where(FairnessAudit.model_version_id == mv.id)
                                   .order_by(FairnessAudit.created_at.desc()).limit(1))).scalar_one_or_none()
    if audit is not None:
        rows = normalise_rows(list((audit.results or {}).get("rows", [])))
        regime, created = audit.regime, audit.created_at.isoformat()
    else:
        f = (mv.metrics_json or {}).get("fairness") or {}
        rows = normalise_rows(list(f.get("rows", [])))
        regime, created = REGIME[mv.market], None
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault(str(r.get("group")), []).append(r)
    return {
        "model": {"id": str(mv.id), "name": mv.name, "mode": mv.mode, "market": mv.market,
                  "algorithm": mv.algorithm, "data_provenance": mv.data_provenance, "status": mv.status,
                  "champion_gate": (mv.metrics_json or {}).get("champion_gate")},
        "audit": "subgroup_calibration",
        "regime": regime, "thresholds": {"pass": list(AE_PASS), "warn": list(AE_WARN)},
        "rows": rows, "groups": groups, "overall_status": overall(rows) if rows else "WARN", "audited_at": created,
    }


NAIC_PRINCIPLES = [
    "Governance & accountability: documented model ownership, versioning and champion promotion audit trail.",
    "Risk management: hold-out, cross-validation and conformal coverage reported for every version; promotion is "
    "gated on subgroup calibration and on metrics no worse than the current champion.",
    "Subgroup calibration: actual-to-expected (A/E) ratios by sex, age band and US Census region "
    "(PASS 0.90–1.10, WARN 0.85–1.15). This is a calibration check, not a complete fairness assessment.",
    "Transparency: per-prediction SHAP attributions accompany every estimate.",
    "Third-party data: provenance of every training dataset (AHRQ MEPS, CMS PUFs, insurance.csv) is recorded.",
]
IRDAI_PRINCIPLES = [
    "Policyholder protection: outputs are advisory and non-binding; claim admissibility follows the IRDAI Master "
    "Circular on Health Insurance (2024) and filed policy wordings.",
    "Subgroup calibration: A/E ratios checked across sex, age band (incl. 60+ seniors), urban/rural sector and "
    "city pricing zones 1–3. This is a calibration check, not a complete fairness assessment.",
    "Data minimisation: batch uploads accept only model input columns, member ids are pseudonymised before "
    "storage, the stored census is deleted after scoring and exports are deleted after the retention period.",
    "Explainability: SHAP attributions in ₹ accompany every estimate; room-rent proportionate-deduction maths is "
    "shown transparently.",
    "Provenance: NSS 75th Round-calibrated, PM-JAY HBP and Medicalpremium.csv sources are disclosed per model.",
]


async def governance_card(session: AsyncSession, model_id: uuid.UUID) -> tuple[bytes, str, str]:
    data = await fairness(session, model_id)
    mv = await _model(session, model_id)
    spec = get_spec(mv.mode)
    m = mv.metrics_json or {}
    h, cv, cov = m.get("holdout", {}), m.get("cv", {}), m.get("coverage", {})
    regime = data["regime"]

    def num(v: Any, money: bool = False) -> str:
        if v is None:
            return "n/a"
        return format_money(float(v), mv.market) if money else f"{float(v):.4f}"

    def ci(r: dict[str, Any]) -> str:
        lo_hi = r.get("ae_ci95")
        if isinstance(lo_hi, list | tuple) and len(lo_hi) == 2 and None not in lo_hi:
            return f"{float(lo_hi[0]):.2f}–{float(lo_hi[1]):.2f}"
        return "—"

    perf = [["Metric", "Hold-out", "5-fold CV mean"],
            ["R²", num(h.get("r2")), num(cv.get("r2_mean"))],
            ["MAE", num(h.get("mae"), True), num(cv.get("mae_mean"), True)],
            ["RMSE", num(h.get("rmse"), True), num(cv.get("rmse_mean"), True)],
            ["Tweedie deviance", num(h.get("tweedie_deviance")), num(cv.get("deviance_mean"))]]
    fair = [["Group", "Subgroup", "n", "MAE", "Mean bias", "A/E", "A/E 95% CI", "Status"]] + [
        [str(r.get("group")), str(r.get("subgroup")), str(r.get("n", "")), num(r.get("mae"), True),
         num(r.get("mean_bias"), True), f"{float(r['ae_ratio']):.3f}" if r.get("ae_ratio") is not None else "—",
         ci(r), str(r.get("status"))] for r in data["rows"]
    ]
    sections = [
        Section("Model identity", table=[["Field", "Value"], ["Model", mv.name], ["Algorithm", mv.algorithm],
                                         ["Mode", f"{mv.mode} — {spec.title}"], ["Version", mv.version_tag],
                                         ["Status", mv.status], ["Data provenance", mv.data_provenance],
                                         ["Target", spec.target_label]]),
        Section("Predictive performance", table=perf, paragraphs=[coverage_text(cov)]),
        Section(f"Subgroup calibration (A/E), {regime}: overall {data['overall_status']}",
                table=fair if len(fair) > 1 else None,
                paragraphs=[] if len(fair) > 1 else ["No subgroup calibration rows recorded for this model."]),
        Section("NAIC Model Bulletin on the Use of AI Systems by Insurers" if regime == "NAIC"
                else "IRDAI responsible-AI & policyholder-protection alignment",
                bullets=NAIC_PRINCIPLES if regime == "NAIC" else IRDAI_PRINCIPLES),
    ]
    doc = PdfDocument(
        title=f"{regime} Governance Card — {mv.name}",
        subtitle=f"{'USA (USD $)' if mv.market == 'US' else 'India (INR ₹)'} · generated {generated_stamp()}",
        sections=sections,
        footer="Educational actuarial governance artefact; not a regulatory filing or legal opinion.",
    )
    pdf, engine = await asyncio.to_thread(render_pdf, doc)  # rendering is CPU-bound: keep it off the event loop
    return pdf, engine, f"medcostiq-{regime.lower()}-governance-card-{mv.id}.pdf"


def coverage_text(cov: dict[str, Any]) -> str:
    """Coverage of the predicted quantiles, for both registry shapes (per-level objects, or the older flat floats)."""
    def pct(v: Any) -> str:
        return "n/a" if v is None else f"{float(v):.1%}"

    levels = cov.get("levels")
    if isinstance(levels, dict) and levels:
        parts = []
        for k in ("p10", "p50", "p80", "p90"):
            lv = levels.get(k)
            if isinstance(lv, dict):
                parts.append(f"{k.upper()} {pct(lv.get('coverage'))} (target {pct(lv.get('target'))}, "
                             f"{str(lv.get('status', 'n/a')).replace('_', ' ').lower()})")
        text = "Quantile coverage on the hold-out: " + "; ".join(parts) + "."
        if cov.get("interval_p10_p90") is not None:
            text += f" P10–P90 interval: {pct(cov['interval_p10_p90'])}."
        return text
    return f"Conformal coverage: P90 {pct(cov.get('p90'))}, 80% interval {pct(cov.get('interval_80'))}."


def report_to_dict(r: DriftReport) -> dict[str, Any]:
    return {"id": str(r.id), "model_version_id": str(r.model_version_id), "market": r.market, "source": r.source,
            "batch_job_id": str(r.batch_job_id) if r.batch_job_id else None, "overall_status": r.overall_status,
            "max_psi": r.max_psi, "created_at": r.created_at.isoformat(), **(r.results or {})}


async def latest_drift(session: AsyncSession, model_id: uuid.UUID) -> dict[str, Any]:
    mv = await _model(session, model_id)
    r = (await session.execute(select(DriftReport).where(DriftReport.model_version_id == mv.id)
                               .order_by(DriftReport.created_at.desc()).limit(1))).scalar_one_or_none()
    if r is None:
        return {"model_version_id": str(mv.id), "market": mv.market, "overall_status": "NOT_RUN", "features": [],
                "max_psi": None}
    return report_to_dict(r)


async def live_frame(session: AsyncSession, mv: ModelVersion, days: int, *, now: datetime | None = None) -> pd.DataFrame:
    """Inputs of the most recent estimates this model version served within ``days`` (newest first, capped)."""
    since = (now or datetime.now(UTC)) - timedelta(days=days)
    payloads = (await session.execute(
        select(PredictionRun.input_payload).where(PredictionRun.model_version_id == mv.id,
                                                  PredictionRun.created_at >= since)
        .order_by(PredictionRun.created_at.desc()).limit(MAX_LIVE_ROWS))).scalars().all()
    features = get_spec(mv.mode).feature_names
    frame = pd.DataFrame([p for p in payloads if isinstance(p, dict)])
    return frame[[c for c in features if c in frame.columns]] if not frame.empty else frame


async def _store(session: AsyncSession, mv: ModelVersion, df: pd.DataFrame, source: str,
                 batch_job_id: uuid.UUID | None = None, extra: dict[str, Any] | None = None) -> DriftReport:
    result = await asyncio.to_thread(drift.compute_drift, mv.reference_stats or {}, df)  # KS over 50k rows: off-loop
    result.update(extra or {})
    report = DriftReport(model_version_id=mv.id, market=mv.market, source=source, batch_job_id=batch_job_id,
                         results=result, overall_status=str(result.get("overall_status", "STABLE"))[:8],
                         max_psi=float(result.get("max_psi") or 0.0))
    session.add(report)
    await session.commit()
    return report


async def _owned_completed_job(session: AsyncSession, user: User, mv: ModelVersion, job_id: uuid.UUID) -> BatchJob:
    job = await session.get(BatchJob, job_id)
    if job is None or (job.user_id != user.id and user.role != "ADMIN"):
        raise not_found("Batch job")  # same rule as the batch router: another user's job does not exist
    if job.status != "COMPLETED":
        raise AppError(409, "The batch job has not completed", code="not-ready")
    if job.market != mv.market:
        raise market_mismatch("Batch job and model belong to different markets")
    if job.mode != mv.mode:
        raise AppError(422, f"The batch job was scored with {job.mode}, not {mv.mode}", code="mode-mismatch")
    if not job.output_path or not await files.exists(job.output_path):
        raise AppError(410, "The batch job's scored file was deleted under the retention policy", title="Gone",
                       code="export-expired")
    return job


async def run_drift(session: AsyncSession, model_id: uuid.UUID, user: User, *, source: DriftSource,
                    batch_job_id: uuid.UUID | None = None, days: int = DEFAULT_LIVE_DAYS) -> dict[str, Any]:
    mv = await _model(session, model_id)
    ref = mv.reference_stats or {}
    if not ref:
        raise AppError(409, "Model version has no reference statistics", code="no-reference-stats")
    if source == "batch_job":
        if batch_job_id is None:
            raise AppError(422, "batch_job_id is required when source is batch_job", code="invalid-input")
        job = await _owned_completed_job(session, user, mv, batch_job_id)
        df = await asyncio.to_thread(pd.read_csv, job.output_path)
        return report_to_dict(await _store(session, mv, df, "BATCH_JOB", job.id))
    if source == "live":
        df = await live_frame(session, mv, days)
        if len(df) < MIN_LIVE_ROWS:
            # not stored: "no verdict yet" must not replace the latest real report
            return {"model_version_id": str(mv.id), "market": mv.market, "source": "LIVE_TRAFFIC",
                    "overall_status": "NO_DATA", "features": [], "max_psi": None, "n_rows": int(len(df)),
                    "days": days, "min_rows": MIN_LIVE_ROWS, "batch_job_id": None}
        return report_to_dict(await _store(session, mv, df, "LIVE_TRAFFIC", extra={"days": days}))
    df = drift.reference_frame(mv.mode, ref)
    if source == "synthetic":
        return report_to_dict(await _store(session, mv, drift.synthetic_shift(df, mv.mode), "SYNTHETIC_SHIFT",
                                           extra={"demonstration": True}))
    return report_to_dict(await _store(session, mv, df, "REFERENCE", extra={"sanity_check": True}))


async def scheduled_drift(maker: async_sessionmaker[AsyncSession], *, days: int = DEFAULT_LIVE_DAYS,
                          now: datetime | None = None) -> dict[str, int]:
    """ARQ cron: live-traffic drift for every champion, and drift for each completed batch job not yet analysed."""
    now = now or datetime.now(UTC)
    out = {"live": 0, "batch": 0, "skipped": 0}
    async with maker() as session:
        champions = (await session.execute(select(ModelVersion).where(ModelVersion.status == "CHAMPION"))).scalars().all()
        for mv in champions:
            if not mv.reference_stats:
                continue
            df = await live_frame(session, mv, days, now=now)
            if len(df) < MIN_LIVE_ROWS:
                out["skipped"] += 1
                continue
            await _store(session, mv, df, "LIVE_TRAFFIC", extra={"days": days, "scheduled": True})
            out["live"] += 1
        analysed = select(DriftReport.batch_job_id).where(DriftReport.batch_job_id.is_not(None))
        jobs = (await session.execute(select(BatchJob).where(
            BatchJob.status == "COMPLETED", BatchJob.output_path.is_not(None),
            BatchJob.model_version_id.is_not(None), BatchJob.completed_at >= now - timedelta(days=days),
            BatchJob.id.not_in(analysed)))).scalars().all()
        for job in jobs:
            scorer = await session.get(ModelVersion, job.model_version_id)
            if scorer is None or not scorer.reference_stats or not job.output_path or not await files.exists(job.output_path):
                continue
            df = await asyncio.to_thread(pd.read_csv, job.output_path)
            await _store(session, scorer, df, "BATCH_JOB", job.id, extra={"scheduled": True})
            out["batch"] += 1
    log.info("scheduled_drift", **out)
    return out
