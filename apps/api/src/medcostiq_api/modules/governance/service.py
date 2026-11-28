"""Fairness parity, NAIC / IRDAI governance cards and drift reports."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pandas as pd
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import files
from ...core.exceptions import AppError, market_mismatch, not_found
from ...core.mlbridge import get_spec
from ...core.money import format_money
from ...core.pdf import PdfDocument, Section, generated_stamp, render_pdf
from ...db.models import BatchJob, DriftReport, FairnessAudit, ModelVersion
from . import drift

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
                  "algorithm": mv.algorithm, "data_provenance": mv.data_provenance, "status": mv.status},
        "regime": regime, "thresholds": {"pass": list(AE_PASS), "warn": list(AE_WARN)},
        "rows": rows, "groups": groups, "overall_status": overall(rows) if rows else "WARN", "audited_at": created,
    }


NAIC_PRINCIPLES = [
    "Governance & accountability: documented model ownership, versioning and champion promotion audit trail.",
    "Risk management: hold-out, 5-fold cross-validation and conformal coverage reported for every version.",
    "Fairness: subgroup actual-to-expected (A/E) parity tested across sex, age band and US Census region "
    "(PASS 0.90–1.10, WARN 0.85–1.15).",
    "Transparency: per-prediction SHAP attributions sum exactly to the expected cost.",
    "Third-party data: provenance of every training dataset (AHRQ MEPS, CMS PUFs, insurance.csv) is recorded.",
]
IRDAI_PRINCIPLES = [
    "Policyholder protection: outputs are advisory and non-binding; claim admissibility follows the IRDAI Master "
    "Circular on Health Insurance (2024) and filed policy wordings.",
    "Fair treatment: A/E parity audited across sex, age band (incl. 60+ seniors), urban/rural sector and city "
    "pricing zones 1–3.",
    "Data protection: batch uploads reject direct identifiers (Aadhaar, PAN, phone, name, DOB) in line with the "
    "Digital Personal Data Protection Act 2023.",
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
            return "—"
        return format_money(float(v), mv.market) if money else f"{float(v):.4f}"

    perf = [["Metric", "Hold-out", "5-fold CV mean"],
            ["R²", num(h.get("r2")), num(cv.get("r2_mean"))],
            ["MAE", num(h.get("mae"), True), num(cv.get("mae_mean"), True)],
            ["RMSE", num(h.get("rmse"), True), num(cv.get("rmse_mean"), True)],
            ["Tweedie deviance", num(h.get("tweedie_deviance")), num(cv.get("deviance_mean"))]]
    fair = [["Group", "Subgroup", "n", "MAE", "Mean bias", "A/E", "Status"]] + [
        [str(r.get("group")), str(r.get("subgroup")), str(r.get("n", "")), num(r.get("mae"), True),
         num(r.get("mean_bias"), True), f"{float(r['ae_ratio']):.3f}" if r.get("ae_ratio") is not None else "—",
         str(r.get("status"))] for r in data["rows"]
    ]
    sections = [
        Section("Model identity", table=[["Field", "Value"], ["Model", mv.name], ["Algorithm", mv.algorithm],
                                         ["Mode", f"{mv.mode} — {spec.title}"], ["Version", mv.version_tag],
                                         ["Status", mv.status], ["Data provenance", mv.data_provenance],
                                         ["Target", spec.target_label]]),
        Section("Predictive performance", table=perf,
                paragraphs=[f"Conformal coverage — P90: {num(cov.get('p90'))}, 80% interval: {num(cov.get('interval_80'))}"]),
        Section(f"Subgroup fairness parity ({regime}) — overall {data['overall_status']}", table=fair if len(fair) > 1 else None,
                paragraphs=[] if len(fair) > 1 else ["No subgroup audit rows recorded for this model."]),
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
    pdf, engine = render_pdf(doc)
    return pdf, engine, f"medcostiq-{regime.lower()}-governance-card-{mv.id}.pdf"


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


async def run_drift(session: AsyncSession, model_id: uuid.UUID, *, batch_job_id: uuid.UUID | None,
                    synthetic: bool) -> dict[str, Any]:
    mv = await _model(session, model_id)
    ref = mv.reference_stats or {}
    if not ref:
        raise AppError(409, "Model version has no reference statistics", code="no-reference-stats")
    if batch_job_id is not None:
        job = await session.get(BatchJob, batch_job_id)
        if job is None or not job.output_path or not await files.exists(job.output_path):
            raise not_found("Completed batch job")
        if job.market != mv.market:
            raise market_mismatch("Batch job and model belong to different markets")
        df = await asyncio.to_thread(pd.read_csv, job.output_path)
        source = "BATCH_JOB"
    else:
        df = drift.reference_frame(mv.mode, ref)
        source = "REFERENCE"
        if synthetic:
            df = drift.synthetic_shift(df, mv.mode)
            source = "SYNTHETIC_SHIFT"
    result = drift.compute_drift(ref, df)
    report = DriftReport(model_version_id=mv.id, market=mv.market, source=source, batch_job_id=batch_job_id,
                         results=result, overall_status=str(result.get("overall_status", "STABLE"))[:8],
                         max_psi=float(result.get("max_psi") or 0.0))
    session.add(report)
    await session.commit()
    return report_to_dict(report)
