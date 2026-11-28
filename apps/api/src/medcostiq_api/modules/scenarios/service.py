from __future__ import annotations

import uuid
from typing import Any

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.audit import record_audit
from ...core.exceptions import AppError, not_found
from ...core.mlbridge import MARKET_CURRENCY, coerce_payload, get_spec
from ...core.money import format_compact_inr, format_money
from ...core.pdf import PdfDocument, Section, generated_stamp, render_pdf
from ...db.models import HouseholdMember, PredictionRun, Scenario, User
from ..predictions.model_service import ModelService, validate_market_mode
from ..predictions.schemas import DISCLAIMER
from ..predictions.service import persist_run
from .schemas import ScenarioCreate


def run_to_dict(run: PredictionRun) -> dict[str, Any]:
    return {
        "id": str(run.id), "expected_cost": float(run.expected_cost),
        "quantiles": {"p10": float(run.p10_cost), "p50": float(run.p50_cost), "p80": float(run.p80_cost),
                      "p90": float(run.p90_cost)},
        "risk_tier": run.risk_tier, "service_breakdown": run.service_breakdown, "shap": run.shap_attributions,
        "model_version_id": str(run.model_version_id) if run.model_version_id else None,
        "created_at": run.created_at.isoformat(),
    }


async def latest_run(session: AsyncSession, scenario_id: uuid.UUID) -> PredictionRun | None:
    return (await session.execute(
        select(PredictionRun).where(PredictionRun.scenario_id == scenario_id)
        .order_by(PredictionRun.created_at.desc()).limit(1)
    )).scalar_one_or_none()


async def to_out(session: AsyncSession, sc: Scenario) -> dict[str, Any]:
    run = await latest_run(session, sc.id)
    return {
        "id": sc.id, "name": sc.name, "market": sc.market, "currency": sc.currency, "mode": sc.mode,
        "inputs": sc.input_payload, "notes": sc.notes, "created_at": sc.created_at,
        "members": [{"id": str(m.id), "relationship": m.relationship_type, "name": m.name, "inputs": m.input_payload}
                    for m in sc.members],
        "latest_prediction": run_to_dict(run) if run else None,
    }


async def create(session: AsyncSession, models: ModelService, request: Request, user: User,
                 body: ScenarioCreate) -> dict[str, Any]:
    validate_market_mode(body.market, body.mode, body.currency)
    spec = get_spec(body.mode)
    try:
        inputs = coerce_payload(spec, body.inputs)
        members = [(m, coerce_payload(spec, m.inputs)) for m in body.members]
    except ValueError as exc:
        raise AppError(422, str(exc), code="invalid-inputs")
    sc = Scenario(user_id=user.id, name=body.name, market=body.market, currency=MARKET_CURRENCY[body.market],
                  mode=body.mode, input_payload=inputs, notes=body.notes,
                  members=[HouseholdMember(relationship_type=m.relationship, name=m.name, input_payload=mi)
                           for m, mi in members])
    session.add(sc)
    await session.flush()
    await record_audit(session, request, "scenario.create", user=user, resource_type="scenario",
                       resource_id=str(sc.id), market=sc.market, commit=False)
    await session.commit()
    if body.run_estimate:
        resolved = await models.resolve(session, body.market, body.mode)
        result = await models.predict(resolved, inputs, explain=True, kind="scenario")
        await persist_run(session, user=user, scenario_id=sc.id, resolved=resolved, market=body.market,
                          mode=body.mode, result=result)
    await session.refresh(sc)
    return await to_out(session, sc)


async def get_owned(session: AsyncSession, user: User, scenario_id: uuid.UUID) -> Scenario:
    sc = await session.get(Scenario, scenario_id)
    if sc is None or (sc.user_id != user.id and user.role != "ADMIN"):
        raise not_found("Scenario")
    return sc


async def list_for(session: AsyncSession, user: User, market: str | None) -> list[dict[str, Any]]:
    stmt = select(Scenario).where(Scenario.user_id == user.id)
    if market:
        stmt = stmt.where(Scenario.market == market)
    rows = (await session.execute(stmt.order_by(Scenario.created_at.desc()))).scalars().all()
    return [await to_out(session, s) for s in rows]


async def delete(session: AsyncSession, request: Request, user: User, scenario_id: uuid.UUID) -> None:
    sc = await get_owned(session, user, scenario_id)
    await session.delete(sc)
    await record_audit(session, request, "scenario.delete", user=user, resource_type="scenario",
                       resource_id=str(scenario_id), market=sc.market, commit=False)
    await session.commit()


def _money(v: float, market: str) -> str:
    s = format_money(v, market)
    return f"{s} ({format_compact_inr(v)})" if market == "IN" and abs(v) >= 1e5 else s


def build_report(sc: Scenario, run: PredictionRun | None) -> PdfDocument:
    m = sc.market
    spec = get_spec(sc.mode)
    labels = {f.name: f.label for f in spec.features}
    sections = [Section("Scenario inputs", table=[["Input", "Value"]] + [
        [labels.get(k, k), "Yes" if v is True else "No" if v is False else str(v)] for k, v in sc.input_payload.items()
    ])]
    if run is not None:
        sections.append(Section("Cost estimate", paragraphs=[f"Target: {spec.target_label}"], table=[
            ["Statistic", "Amount"],
            ["Expected (mean)", _money(float(run.expected_cost), m)],
            ["P10", _money(float(run.p10_cost), m)], ["P50 (median)", _money(float(run.p50_cost), m)],
            ["P80", _money(float(run.p80_cost), m)], ["P90", _money(float(run.p90_cost), m)],
            ["Risk tier", run.risk_tier],
        ]))
        if run.service_breakdown:
            sections.append(Section("Service-line breakdown", table=[["Service line", "Amount", "Share"]] + [
                [b.get("label", b.get("key")), _money(float(b.get("amount", 0)), m), f"{float(b.get('share', 0)):.0%}"]
                for b in run.service_breakdown
            ]))
        contribs = (run.shap_attributions or {}).get("contributions") or []
        if contribs:
            sections.append(Section("Top cost drivers (SHAP)", table=[["Driver", "Value", "Contribution"]] + [
                [c.get("label", c.get("feature")), str(c.get("value")), _money(float(c.get("contribution", 0)), m)]
                for c in contribs[:8]
            ]))
    if sc.members:
        sections.append(Section("Household members", table=[["Relationship", "Name", "Age"]] + [
            [hm.relationship_type, hm.name or "—", str(hm.input_payload.get("age", "—"))] for hm in sc.members
        ]))
    flag = "USA (USD $)" if m == "US" else "India (INR ₹)"
    return PdfDocument(
        title=f"MedCostIQ Scenario Brief — {sc.name}",
        subtitle=f"{flag} · {spec.title} · generated {generated_stamp()}",
        sections=sections, footer=DISCLAIMER[m],
    )


async def report_pdf(session: AsyncSession, user: User, scenario_id: uuid.UUID) -> tuple[bytes, str, str]:
    sc = await get_owned(session, user, scenario_id)
    run = await latest_run(session, sc.id)
    pdf, engine = render_pdf(build_report(sc, run))
    return pdf, engine, f"medcostiq-scenario-{sc.id}.pdf"
