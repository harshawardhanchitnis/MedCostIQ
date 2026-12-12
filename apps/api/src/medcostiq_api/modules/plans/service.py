"""Plan catalogue queries, premium resolution and the TCO optimiser."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.database import LIKE_ESCAPE, contains_pattern
from ...core.exceptions import AppError, market_mismatch, not_found
from ...db.models import IndiaProcedureRate, InsurancePlan
from ..predictions.model_service import ModelService, validate_market_mode
from .engines import (
    DEFAULT_ROOM_RENT_BY_ZONE,
    ROOM_CATEGORY_MULTIPLIER,
    IndiaBenefitEngine,
    PlanQuote,
    SpendPoints,
    USBenefitEngine,
    assign_badges,
)
from .schemas import OptimizeRequest

US_STATE_NAMES = {
    "AK": "Alaska", "AL": "Alabama", "AR": "Arkansas", "AZ": "Arizona", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DC": "District of Columbia", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "IA": "Iowa", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "MA": "Massachusetts", "MD": "Maryland", "ME": "Maine", "MI": "Michigan",
    "MN": "Minnesota", "MO": "Missouri", "MS": "Mississippi", "MT": "Montana", "NC": "North Carolina",
    "ND": "North Dakota", "NE": "Nebraska", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico",
    "NV": "Nevada", "NY": "New York", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
    "UT": "Utah", "VA": "Virginia", "VT": "Vermont", "WA": "Washington", "WI": "Wisconsin", "WV": "West Virginia",
    "WY": "Wyoming",
}
ZONE_LABELS = {"ZONE_1": "Zone 1 — Metro", "ZONE_2": "Zone 2 — Tier-2 cities", "ZONE_3": "Zone 3 — Rest of India"}
US_ENGINE = USBenefitEngine()
IN_ENGINE = IndiaBenefitEngine()


# Catalogue rule fields the engines do not price (APP-35). Returned in /plans/optimize "assumptions" so rankings
# are not read as accounting for them.
UNPRICED_RULES = {
    "icu_cap_per_day": "ICU daily caps are not applied; the 45% IRDAI-exempt share (ICU, medicines, implants, "
                       "diagnostics) is paid in full up to the sum insured.",
    "restoration": "Sum-insured restoration is shown as a badge only; it is not added to the payout.",
    "ncb_pct_per_year": "No-claim bonus increases to the sum insured are not modelled.",
    "waiting_periods": "Initial, specific-illness and pre-existing-disease waiting periods are warnings only; claims "
                       "are priced as payable.",
}


def premium_for(plan: InsurancePlan, age: int, *, tobacco: bool = False) -> float:
    rates = plan.rates
    if not rates:  # never price a plan at zero because its rate table is missing (APP-35)
        raise AppError(422, f"Plan {plan.plan_code} has no premium rate table", code="plan-without-rates")
    row = next((r for r in rates if r.age_min <= age <= r.age_max), None)
    if row is None:
        row = rates[0] if age < rates[0].age_min else rates[-1]
    prem = float(row.base_annual_premium)
    if tobacco:
        prem *= float(row.tobacco_multiplier or 1)
    return prem


def floater_multiplier_for(plan: InsurancePlan, eldest_age: int) -> float:
    rates = plan.rates
    row = next((r for r in rates if r.age_min <= eldest_age <= r.age_max), rates[-1] if rates else None)
    return float(row.floater_multiplier) if row is not None and row.floater_multiplier else 1.0


def plan_to_dict(plan: InsurancePlan, age: int | None = None, tobacco: bool = False) -> dict[str, Any]:
    d: dict[str, Any] = {
        "plan_code": plan.plan_code,
        "market": plan.market,
        "currency": plan.currency,
        "plan_year": plan.plan_year,
        "issuer_name": plan.issuer_name,
        "plan_name": plan.plan_name,
        "tier": plan.tier,
        "plan_type": plan.plan_type,
        "region_code": plan.region_code,
        "rating_area": plan.rating_area,
        "benefit_rules": plan.benefit_rules,
    }
    if age is not None:
        annual = premium_for(plan, age, tobacco=tobacco)
        d["annual_premium"] = round(annual, 2)
        d["monthly_premium"] = round(annual / 12.0, 2)
    return d


def quote(plan: InsurancePlan, age: int, tobacco: bool) -> PlanQuote:
    return PlanQuote(plan.plan_code, plan.plan_name, plan.issuer_name, plan.tier, plan.region_code,
                     dict(plan.benefit_rules or {}), premium_for(plan, age, tobacco=tobacco), plan.plan_type)


async def list_regions(session: AsyncSession, market: str) -> list[dict[str, Any]]:
    rows = (await session.execute(
        select(InsurancePlan.region_code, func.count()).where(InsurancePlan.market == market)
        .group_by(InsurancePlan.region_code).order_by(InsurancePlan.region_code)
    )).all()
    labels = US_STATE_NAMES if market == "US" else ZONE_LABELS
    return [{"code": code, "label": labels.get(code, code), "plan_count": int(n)} for code, n in rows]


async def get_plan(session: AsyncSession, plan_code: str) -> InsurancePlan:
    plan = (await session.execute(select(InsurancePlan).where(InsurancePlan.plan_code == plan_code))).scalar_one_or_none()
    if plan is None:
        raise not_found(f"Plan {plan_code}")
    return plan


def age_eligible(plan: InsurancePlan, age: int) -> bool:
    """Catalogue ``eligibility_min_age`` / ``eligibility_max_age`` (e.g. SENIOR plans from 60)."""
    r = plan.benefit_rules or {}
    lo, hi = r.get("eligibility_min_age"), r.get("eligibility_max_age")
    return not ((lo is not None and age < float(lo)) or (hi is not None and age > float(hi)))


def _rule_filters(*, hsa_eligible: bool | None = None, sum_insured: float | None = None,
                  no_room_cap: bool | None = None, consumables: bool | None = None,
                  policy_types: set[str] | None = None) -> list[Any]:
    """SQL predicates on ``benefit_rules`` JSON (JSON_EXTRACT on SQLite, ->> on PostgreSQL) plus 'has rate rows'."""
    rules = InsurancePlan.benefit_rules
    conds: list[Any] = [InsurancePlan.rates.any()]
    if hsa_eligible is not None:
        flag = func.coalesce(rules["hsa_eligible"].as_boolean(), False)
        conds.append(flag if hsa_eligible else not_(flag))
    if sum_insured is not None:
        conds.append(rules["sum_insured"].as_float() == float(sum_insured))
    if no_room_cap:
        conds.append(func.upper(rules["room_rent_rule"].as_string()) == "NO_CAP")
    if consumables:
        conds.append(func.coalesce(rules["consumables_covered"].as_boolean(), False))
    if policy_types:
        conds.append(func.upper(rules["policy_type"].as_string()).in_(sorted(t.upper() for t in policy_types)))
    return conds


async def search_plans(session: AsyncSession, *, market: str, region: str | None = None, tier: str | None = None,
                       hsa_eligible: bool | None = None, sum_insured: float | None = None,
                       no_room_cap: bool | None = None, consumables: bool | None = None,
                       policy_type: str | None = None, age: int = 40, tobacco: bool = False,
                       limit: int = 50) -> list[dict[str, Any]]:
    stmt = select(InsurancePlan).where(InsurancePlan.market == market)
    if region:
        stmt = stmt.where(InsurancePlan.region_code == region.upper())
    if tier:
        stmt = stmt.where(InsurancePlan.tier == tier.upper())
    stmt = stmt.where(*_rule_filters(hsa_eligible=hsa_eligible, sum_insured=sum_insured, no_room_cap=no_room_cap,
                                     consumables=consumables, policy_types={policy_type} if policy_type else None))
    plans = (await session.execute(stmt.order_by(InsurancePlan.plan_code))).scalars().all()
    out = [plan_to_dict(p, age, tobacco) for p in plans if age_eligible(p, age)]
    out.sort(key=lambda d: d.get("annual_premium", 0.0))
    return out[:limit]


async def spend_from_request(session: AsyncSession, models: ModelService, req: OptimizeRequest) -> tuple[SpendPoints, dict[str, Any] | None]:
    if req.spend is not None:
        s = req.spend
        return SpendPoints(s.expected, s.p50, s.p80, s.p90), None
    assert req.prediction is not None
    validate_market_mode(req.market, req.prediction.mode)
    if req.prediction.mode == "IN_BENCHMARK_10F":
        raise AppError(422, "IN_BENCHMARK_10F predicts a premium, not medical spend; use IN_CLINICAL_NSS for plan TCO",
                       code="invalid-mode-for-tco")
    resolved = await models.resolve(session, req.market, req.prediction.mode)
    pred = await models.predict(resolved, req.prediction.inputs, explain=False, kind="optimize")
    q = pred["quantiles"]
    sp = SpendPoints(float(pred["expected_cost"]), float(q["p50"]), float(q["p80"]), float(q["p90"]))
    if req.market == "IN":
        share = outpatient_share(pred)
        if share > 0:
            sp = SpendPoints(*(v * (1 - share) for v in (sp.expected, sp.p50, sp.p80, sp.p90)))
    return sp, pred


def outpatient_share(pred: dict[str, Any]) -> float:
    """Outpatient share of predicted spend: not indemnified by retail hospitalisation policies (India)."""
    op = next((b for b in pred.get("service_breakdown", []) if b.get("key") == "outpatient"), None)
    share = float(op["share"]) if op and op.get("share") is not None else 0.0
    return share if 0 < share < 1 else 0.0


async def optimize(session: AsyncSession, models: ModelService, req: OptimizeRequest) -> dict[str, Any]:
    spend, pred = await spend_from_request(session, models, req)
    region = req.region.upper()
    n_plans = (await session.execute(select(func.count()).select_from(InsurancePlan).where(
        InsurancePlan.market == req.market, InsurancePlan.region_code == region))).scalar_one()
    if not n_plans:
        other = (await session.execute(
            select(InsurancePlan.market).where(InsurancePlan.region_code == region).limit(1)
        )).scalar_one_or_none()
        if other and other != req.market:
            raise market_mismatch(f"Region {region} belongs to market {other}")
        raise not_found(f"Plans for region {region}")
    base_stmt = select(InsurancePlan).where(InsurancePlan.market == req.market, InsurancePlan.region_code == region,
                                            *_rule_filters()).order_by(InsurancePlan.plan_code)
    assumptions: dict[str, Any] = {}
    plans_out: list[dict[str, Any]] = []
    bundles_out: list[dict[str, Any]] = []
    best: dict[str, str | None]
    if req.market == "US":
        us = req.us or None
        hsa = us.hsa_contribution if us else 0.0
        rate = us.marginal_tax_rate if us else 0.22
        stmt = base_stmt.where(InsurancePlan.tier == req.tier.upper()) if req.tier else base_stmt
        candidates = [p for p in (await session.execute(stmt)).scalars().all() if age_eligible(p, req.age)]
        results = [US_ENGINE.evaluate(quote(p, req.age, req.tobacco), spend, hsa_contribution=hsa,
                                      marginal_tax_rate=rate) for p in candidates]
        results.sort(key=lambda r: r.tco["expected"])
        results = results[: req.limit]
        best = assign_badges(results)
        plans_out = [r.as_dict() for r in results]
        assumptions = {"hsa_contribution": hsa, "marginal_tax_rate": rate,
                       "note": "Premiums are unsubsidised CMS rate-PUF list rates (no APTC)."}
    else:
        opts = req.in_ or None
        from .schemas import INOptions

        opts = opts or INOptions()
        room = opts.room_rent_per_day
        if room is None:
            zone = opts.treatment_zone or region
            room = DEFAULT_ROOM_RENT_BY_ZONE.get(zone, 5000.0) * ROOM_CATEGORY_MULTIPLIER.get(
                opts.room_category or "SINGLE_PRIVATE_AC", 1.0)
        wanted: set[str] = {opts.policy_type} if opts.policy_type else ({"RETAIL_INDIVIDUAL", "SENIOR"} if req.age >= 60
                                                                else {"RETAIL_INDIVIDUAL"})
        sec = opts.sec80d.model_dump()
        bases = [p for p in (await session.execute(base_stmt.where(InsurancePlan.tier == "BASE",
                                                                    *_rule_filters(policy_types=wanted)))).scalars().all()
                 if age_eligible(p, req.age)]
        topups = [p for p in (await session.execute(base_stmt.where(InsurancePlan.tier == "SUPER_TOPUP"))).scalars().all()
                  if age_eligible(p, req.age)]
        kw: dict[str, Any] = {"age": req.age, "availed_room_rent": room, "sec80d": sec, "has_ped": opts.has_ped,
                              "treatment_zone": opts.treatment_zone}
        base_res = [IN_ENGINE.evaluate(quote(p, req.age, req.tobacco), spend, **kw) for p in bases]
        base_res.sort(key=lambda r: r.tco["expected"])
        bundle_res = []
        if opts.include_topups and topups:
            for b in bases:
                si = float((b.benefit_rules or {}).get("sum_insured") or 0)
                for t in topups:
                    ded = float((t.benefit_rules or {}).get("topup_deductible") or 0)
                    if si > 0 and abs(ded - si) <= 0.25 * si:
                        bundle_res.append(IN_ENGINE.evaluate(quote(b, req.age, req.tobacco), spend,
                                                             topup=quote(t, req.age, req.tobacco), **kw))
            bundle_res.sort(key=lambda r: r.tco["expected"])
        all_res = base_res[: req.limit] + bundle_res[: req.limit]
        best = assign_badges(all_res)
        plans_out = [r.as_dict() for r in base_res[: req.limit]]
        bundles_out = [r.as_dict() for r in bundle_res[: req.limit]]
        assumptions = {"availed_room_rent_per_day": room, "room_category": opts.room_category or "SINGLE_PRIVATE_AC",
                       "policy_types": sorted(wanted),
                       "split": "55% associated (room/nursing/surgeon/OT) vs 45% IRDAI-exempt (ICU/medicines/implants/diagnostics)",
                       "gst": "0% on retail individual/floater/senior policies; 18% on corporate GMC",
                       "not_priced": UNPRICED_RULES}
    return {
        "market": req.market,
        "currency": "USD" if req.market == "US" else "INR",
        "region": region,
        "spend_points": spend.as_dict(),
        "plans": plans_out,
        "bundles": bundles_out,
        "best": best,
        "assumptions": assumptions,
        "prediction": {"expected_cost": pred["expected_cost"], "quantiles": pred["quantiles"],
                       "mode": pred["mode"]} if pred else None,
    }


async def list_procedures(session: AsyncSession, *, q: str | None, specialty: str | None, city_tier: str,
                          limit: int) -> list[dict[str, Any]]:
    stmt = select(IndiaProcedureRate)
    if q:
        like = contains_pattern(q)
        stmt = stmt.where(or_(func.lower(IndiaProcedureRate.procedure_name).like(like, escape=LIKE_ESCAPE),
                              func.lower(IndiaProcedureRate.hbp_code).like(like, escape=LIKE_ESCAPE),
                              func.lower(IndiaProcedureRate.specialty).like(like, escape=LIKE_ESCAPE)))
    if specialty:
        stmt = stmt.where(func.lower(IndiaProcedureRate.specialty) == specialty.lower())
    rows = (await session.execute(stmt.order_by(IndiaProcedureRate.specialty, IndiaProcedureRate.hbp_code)
                                  .limit(limit))).scalars().all()
    col = {"ZONE_1": "tier1_public_inr", "ZONE_2": "tier2_public_inr", "ZONE_3": "tier3_public_inr"}[city_tier]
    out = []
    for r in rows:
        public = float(getattr(r, col))
        out.append({
            "hbp_code": r.hbp_code, "specialty": r.specialty, "procedure_name": r.procedure_name,
            "tier1_public_inr": float(r.tier1_public_inr), "tier2_public_inr": float(r.tier2_public_inr),
            "tier3_public_inr": float(r.tier3_public_inr), "est_private_multiplier": float(r.est_private_multiplier),
            "city_tier": city_tier, "public_rate_inr": public,
            "est_private_inr": round(public * float(r.est_private_multiplier), 2), "source": r.source,
        })
    return out


async def list_specialties(session: AsyncSession) -> list[str]:
    rows = (await session.execute(select(IndiaProcedureRate.specialty).distinct().order_by(IndiaProcedureRate.specialty))).all()
    return [r[0] for r in rows]
