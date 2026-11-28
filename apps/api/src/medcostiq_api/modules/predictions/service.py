"""Estimator, counterfactual what-if levers and household / family-floater analysis."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.exceptions import AppError, market_mismatch, not_found
from ...core.mlbridge import MARKET_CURRENCY, coerce_payload, get_spec
from ...db.models import InsurancePlan, PredictionRun, Scenario, User
from ..plans.engines import USBenefitEngine
from ..plans.service import floater_multiplier_for, get_plan, premium_for
from .model_service import ModelService, ResolvedModel, validate_market_mode
from .schemas import DISCLAIMER, CounterfactualRequest, EstimateRequest, HouseholdRequest
from .simulation import sample_members, summarize

TREND = {"US": 0.07, "IN": 0.12}


def _dec(v: float) -> Decimal:
    return Decimal(str(round(float(v), 2)))


async def persist_run(session: AsyncSession, *, user: User | None, scenario_id: uuid.UUID | None,
                      resolved: ResolvedModel, market: str, mode: str, result: dict[str, Any]) -> PredictionRun:
    q = result["quantiles"]
    run = PredictionRun(
        scenario_id=scenario_id, user_id=user.id if user else None, model_version_id=resolved.model_version_id,
        market=market, currency=MARKET_CURRENCY[market], mode=mode, input_payload=result.get("inputs", {}),
        expected_cost=_dec(result["expected_cost"]), p10_cost=_dec(q["p10"]), p50_cost=_dec(q["p50"]),
        p80_cost=_dec(q["p80"]), p90_cost=_dec(q["p90"]), risk_tier=result["risk_tier"],
        service_breakdown=result.get("service_breakdown", []), shap_attributions=result.get("shap") or {},
    )
    session.add(run)
    await session.commit()
    return run


async def estimate(session: AsyncSession, models: ModelService, req: EstimateRequest, user: User | None) -> dict[str, Any]:
    validate_market_mode(req.market, req.mode, req.currency)
    scenario: Scenario | None = None
    if req.scenario_id is not None:
        if user is None:
            raise AppError(401, "Authentication required to attach a scenario", code="auth-required")
        scenario = await session.get(Scenario, req.scenario_id)
        if scenario is None or scenario.user_id != user.id:
            raise not_found("Scenario")
        if scenario.market != req.market or scenario.mode != req.mode:
            raise market_mismatch("Scenario market/mode does not match the request")
    resolved = await models.resolve(session, req.market, req.mode)
    result = await models.predict(resolved, req.inputs, explain=req.explain)
    run_id: str | None = None
    if user is not None:
        run = await persist_run(session, user=user, scenario_id=scenario.id if scenario else None, resolved=resolved,
                                market=req.market, mode=req.mode, result=result)
        run_id = str(run.id)
    return {**result, "prediction_run_id": run_id, "model_version": resolved.info(),
            "model_version_id": resolved.info()["id"], "disclaimer": DISCLAIMER[req.market]}


def auto_levers(mode: str, inputs: dict[str, Any]) -> list[dict[str, Any]]:
    """Generate realistic, *modifiable* what-if levers for a validated input payload."""
    spec = get_spec(mode)
    names = set(spec.feature_names)
    levers: list[dict[str, Any]] = []
    smoke_key = "tobacco_user" if "tobacco_user" in names else ("smoker" if "smoker" in names else None)
    if smoke_key and inputs.get(smoke_key):
        levers.append({"key": "quit_tobacco", "label": "Quit smoking / tobacco", "overrides": {smoke_key: False}})
    if "bmi" in names and inputs.get("bmi") is not None:
        bmi = float(inputs["bmi"])
        if bmi > 25:
            levers.append({"key": "bmi_25", "label": "Reach a healthy BMI of 25", "overrides": {"bmi": 25.0}})
            target = max(18.5, round(bmi * 0.9, 1))
            if target > 25:
                levers.append({"key": "bmi_minus_10", "label": "Lose 10% body weight", "overrides": {"bmi": target}})
    if "weight_kg" in names and "height_cm" in names:
        h = float(inputs["height_cm"]) / 100.0
        w25 = round(25.0 * h * h)
        if float(inputs["weight_kg"]) > w25:
            levers.append({"key": "bmi_25", "label": f"Reach a healthy weight ({w25} kg, BMI 25)",
                           "overrides": {"weight_kg": int(max(w25, 40))}})
    for key, label in (("diabetes", "Diabetes well controlled"), ("hypertension", "Blood pressure controlled"),
                       ("high_cholesterol", "Cholesterol controlled")):
        if key in names and spec.feature(key).modifiable and inputs.get(key):
            levers.append({"key": f"{key}_controlled", "label": label, "overrides": {key: False}})
    for key in ("physical_health_rating", "mental_health_rating"):
        if key in names and int(inputs.get(key, 1)) > 1:
            label = "Improve self-rated physical health by one step" if key.startswith("physical") else \
                "Improve self-rated mental health by one step"
            levers.append({"key": f"{key}_improve", "label": label, "overrides": {key: int(inputs[key]) - 1}})
    if "hospital_preference" in names:
        hp = inputs.get("hospital_preference")
        if hp == "CORPORATE_TIER1":
            levers.append({"key": "hospital_mid", "label": "Use a mid-tier private hospital",
                           "overrides": {"hospital_preference": "PRIVATE_MID"}})
        if hp != "PUBLIC":
            levers.append({"key": "hospital_public", "label": "Use a public / government hospital",
                           "overrides": {"hospital_preference": "PUBLIC"}})
    if "city_tier" in names:
        ct = inputs.get("city_tier")
        if ct == "ZONE_1":
            levers.append({"key": "zone_2", "label": "Get treated in a Zone 2 (tier-2) city",
                           "overrides": {"city_tier": "ZONE_2"}})
        if ct in ("ZONE_1", "ZONE_2"):
            levers.append({"key": "zone_3", "label": "Get treated in a Zone 3 city", "overrides": {"city_tier": "ZONE_3"}})
    lifestyle: dict[str, Any] = {}
    for lv in levers:
        if lv["key"] in {"quit_tobacco", "bmi_25", "diabetes_controlled", "hypertension_controlled",
                         "high_cholesterol_controlled"}:
            lifestyle.update(lv["overrides"])
    if len(lifestyle) > 1:
        levers.append({"key": "all_lifestyle", "label": "All lifestyle & condition-control changes", "overrides": lifestyle})
    return levers


async def counterfactuals(session: AsyncSession, models: ModelService, req: CounterfactualRequest) -> dict[str, Any]:
    validate_market_mode(req.market, req.mode)
    spec = get_spec(req.mode)
    try:
        base_inputs = coerce_payload(spec, req.inputs)
    except ValueError as exc:
        raise AppError(422, str(exc), code="invalid-inputs")
    resolved = await models.resolve(session, req.market, req.mode)
    base = await models.predict(resolved, base_inputs, explain=False, kind="counterfactual")
    changes = [c.model_dump() for c in req.changes] if req.changes else auto_levers(req.mode, base_inputs)
    trend = TREND[req.market]
    growth = sum((1 + trend) ** t for t in range(5))
    scenarios = []
    for ch in changes:
        merged = {**base_inputs, **ch["overrides"]}
        res = await models.predict(resolved, merged, explain=False, kind="counterfactual")
        saving = float(base["expected_cost"]) - float(res["expected_cost"])
        scenarios.append({
            "key": ch["key"], "label": ch["label"], "overrides": ch["overrides"],
            "expected_cost": res["expected_cost"], "p50": res["quantiles"]["p50"], "p90": res["quantiles"]["p90"],
            "annual_savings": round(saving, 2), "five_year_savings": round(saving * growth, 2),
        })
    scenarios.sort(key=lambda s: -s["annual_savings"])
    return {
        "market": req.market, "currency": MARKET_CURRENCY[req.market], "mode": req.mode, "trend_rate": trend,
        "baseline": {"expected_cost": base["expected_cost"], "p50": base["quantiles"]["p50"],
                     "p90": base["quantiles"]["p90"], "inputs": base_inputs},
        "scenarios": scenarios, "model_version": resolved.info(), "disclaimer": DISCLAIMER[req.market],
    }


def _member_summary(m: dict[str, Any], pred: dict[str, Any]) -> dict[str, Any]:
    return {"relationship": m["relationship"], "name": m.get("name"), "age": pred["inputs"].get("age"),
            "expected_cost": pred["expected_cost"], "quantiles": pred["quantiles"], "risk_tier": pred["risk_tier"],
            "service_breakdown": pred.get("service_breakdown", [])}


async def _default_floater_plan(session: AsyncSession, region: str | None) -> InsurancePlan | None:
    plans = (await session.execute(select(InsurancePlan).where(InsurancePlan.market == "IN",
                                                               InsurancePlan.tier == "BASE"))).scalars().all()
    floaters = [p for p in plans if (p.benefit_rules or {}).get("policy_type") == "FAMILY_FLOATER"]
    if region:
        floaters = [p for p in floaters if p.region_code == region] or floaters
    floaters.sort(key=lambda p: (abs(float((p.benefit_rules or {}).get("sum_insured") or 0) - 1_000_000), p.plan_code))
    return floaters[0] if floaters else None


def floater_premium(plan: InsurancePlan, ages: list[int]) -> float:
    """Floater priced on the eldest member's age band.

    Uses the plan's composition table (``benefit_rules.floater_multipliers`` e.g. ``{"2A+1C": 2.0}``) when present,
    otherwise ``base(eldest) × m_n`` with ``m_n = 1 + (m − 1)(1 + 0.35·(n − 2))`` from the rate row multiplier.
    """
    eldest = max(ages)
    base = premium_for(plan, eldest)
    if len(ages) == 1:
        return base
    table = (plan.benefit_rules or {}).get("floater_multipliers") or {}
    adults = sum(1 for a in ages if a >= 18)
    kids = len(ages) - adults
    key = f"{adults}A" + (f"+{kids}C" if kids else "")
    if isinstance(table, dict) and key in table:
        return base * float(table[key])
    m = floater_multiplier_for(plan, eldest)
    m = m if m > 1 else 1.5
    m_n = 1 + (m - 1) * (1 + 0.35 * max(0, len(ages) - 2))
    return base * m_n


async def household(session: AsyncSession, models: ModelService, req: HouseholdRequest) -> dict[str, Any]:
    validate_market_mode(req.market, req.mode)
    if req.mode == "IN_BENCHMARK_10F":
        raise AppError(422, "Use IN_CLINICAL_NSS for household spend analysis", code="invalid-mode-for-household")
    resolved = await models.resolve(session, req.market, req.mode)
    members = [m.model_dump() for m in req.members]
    preds = [await models.predict(resolved, m["inputs"], explain=False, kind="household") for m in members]
    draws = sample_members(preds, req.n_draws, req.seed)
    total = draws.sum(axis=0)
    out: dict[str, Any] = {
        "market": req.market, "currency": MARKET_CURRENCY[req.market], "mode": req.mode,
        "members": [_member_summary(m, p) for m, p in zip(members, preds, strict=True)],
        "household": {**summarize(total), "expected_sum": round(sum(float(p["expected_cost"]) for p in preds), 2)},
        "n_draws": req.n_draws, "model_version": resolved.info(), "disclaimer": DISCLAIMER[req.market],
    }
    if req.market == "US":
        if req.plan_code:
            plan = await get_plan(session, req.plan_code)
            if plan.market != "US":
                raise market_mismatch("A US household can only be priced against US plans")
            ages = [int(p["inputs"].get("age", 40)) for p in preds]
            tobacco = [bool(p["inputs"].get("smoker")) for p in preds]
            kids = sorted((i for i, a in enumerate(ages) if a < 21), key=lambda i: -ages[i])[:3]
            billable = [i for i, a in enumerate(ages) if a >= 21] + kids  # ACA: only 3 oldest children <21 are rated
            premium = sum(premium_for(plan, ages[i], tobacco=tobacco[i]) for i in billable)
            fam_oop = USBenefitEngine().family_oop(draws, plan.benefit_rules or {})
            out["plan"] = {
                "plan_code": plan.plan_code, "plan_name": plan.plan_name, "annual_premium": round(premium, 2),
                "family_oop": summarize(fam_oop), "family_tco": summarize(fam_oop + premium),
                "rules": plan.benefit_rules,
            }
        return out
    # ---------------- India: individual vs family floater ----------------
    region = str(preds[0]["inputs"].get("city_tier") or "ZONE_1")
    fplan: InsurancePlan | None = (await get_plan(session, req.plan_code) if req.plan_code
                                   else await _default_floater_plan(session, region))
    if fplan is None:
        out["floater"] = None
        return out
    plan = fplan
    if plan.market != "IN":
        raise market_mismatch("An India household can only be analysed against IN plans")
    ages = [int(p["inputs"].get("age", 35)) for p in preds]
    indiv = [premium_for(plan, a) for a in ages]
    floater = floater_premium(plan, ages)
    seniors = [a for a in ages if a >= 60]
    young = [a for a in ages if a < 60]
    split: dict[str, Any] | None = None
    recommendation = "Family floater is the most economical structure for this household."
    savings = 0.0
    if seniors and young:
        young_prem = floater_premium(plan, young)
        senior_prems = [premium_for(plan, a) for a in seniors]
        split_total = young_prem + sum(senior_prems)
        split = {"young_floater_premium": round(young_prem, 2), "senior_premiums": [round(x, 2) for x in senior_prems],
                 "total": round(split_total, 2)}
        if split_total < floater * 0.97:
            savings = floater - split_total
            recommendation = (f"Move senior parent(s) to a separate senior policy: saves ₹{savings:,.0f} "
                              f"({savings / floater:.0%}) versus one floater priced on the eldest member's age.")
    if sum(indiv) < floater and not split:
        recommendation = "Individual policies are cheaper than a floater for this household."
        savings = floater - sum(indiv)
    si = float((plan.benefit_rules or {}).get("sum_insured") or 0)
    hosp = total
    out["floater"] = {
        "plan_code": plan.plan_code, "plan_name": plan.plan_name, "floater_sum_insured": si,
        "individual_premiums": [round(x, 2) for x in indiv], "individual_total": round(sum(indiv), 2),
        "floater_premium": round(floater, 2), "split_option": split, "recommendation": recommendation,
        "savings": round(savings, 2), "gst_rate": 0.0,
        "si_exhaustion_probability": round(float(np.mean(hosp > si)) if si > 0 else 0.0, 4),
    }
    return out
