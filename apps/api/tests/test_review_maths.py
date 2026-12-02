"""Property-style tests for the benefit maths and pricing fixes (review issues APP-04, 05, 10, 19, 23, 24, 25, 26, 35).

No hypothesis dependency: properties are checked over many numpy-generated cases with fixed seeds.
"""

from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import numpy as np
import pandas as pd
import pytest

from conftest import FIXTURES as DATA
from medcostiq_api.core.config import REPO_ROOT
from medcostiq_api.core.money import format_compact_inr, format_money, money_float, round_half_up
from medcostiq_api.modules.plans.engines import (
    HSA_LIMIT_SELF,
    IndiaBenefitEngine,
    PlanQuote,
    SpendPoints,
    USBenefitEngine,
    validate_benefit_rules,
)
from medcostiq_api.modules.plans.service import premium_for
from medcostiq_api.modules.predictions import simulation as sim
from medcostiq_api.modules.predictions.service import floater_premium

FIXTURES = Path(__file__).parent / "fixtures"
WEB_FIXTURES = REPO_ROOT / "apps" / "web" / "src" / "lib" / "__fixtures__"
IN_ENGINE = IndiaBenefitEngine()
US_ENGINE = USBenefitEngine()
CHAMPIONS = json.loads((FIXTURES / "champion_spend_quantiles.json").read_text(encoding="utf-8"))["members"]
QKEYS = ("p10", "p50", "p80", "p90")
REPRO_Q = {"p10": 27064.68, "p50": 37552.98, "p80": 38875.73, "p90": 39867.08}
REPRO_EXPECTED = 39151.51


# ------------------------------------------------------------------------------------------------ APP-04 sampler
def _quantiles_close(x: np.ndarray, q: dict[str, float]) -> list[str]:
    """Sampled P10/P50/P80/P90 within 2 % of the inputs.

    A zero knot cannot be matched "within 2 %" by value, so a knot also passes when the empirical CDF at the input
    value is within 0.003 of the target probability (e.g. the share of zero draws is 10 % when P10 is 0).
    """
    probs = (0.10, 0.50, 0.80, 0.90)
    got = np.quantile(x, probs)
    return [f"{k}: {g:.2f} vs {q[k]:.2f}" for k, p, g in zip(QKEYS, probs, got, strict=True)
            if abs(g - q[k]) > 0.02 * q[k] and abs((x <= q[k]).mean() - p) > 0.003]


def test_app04_review_reproduction_has_no_hole_above_p90() -> None:
    x = sim.sample_spend(REPRO_Q, REPRO_EXPECTED, 200_000, np.random.default_rng(0))
    p90 = REPRO_Q["p90"]
    assert _quantiles_close(x, REPRO_Q) == []
    # the old sampler put 0 % of draws between 40k and 80k and P95 at ~94k (2.4 x P90)
    assert ((x > 40_000) & (x < 80_000)).mean() > 0.02
    assert ((x > p90) & (x < 1.5 * p90)).mean() >= 0.02
    assert np.quantile(x, 0.95) < 1.6 * p90
    # the lower tail starts at a floor derived from P10, not at zero
    assert (x < REPRO_Q["p10"] / 2).mean() == 0.0
    assert abs(x.mean() - REPRO_EXPECTED) / REPRO_EXPECTED < 0.05
    assert not sim.quantiles_inconsistent(REPRO_Q, REPRO_EXPECTED)


def test_app04_sampler_is_deterministic_for_a_fixed_seed() -> None:
    a = sim.sample_spend(REPRO_Q, REPRO_EXPECTED, 5_000, np.random.default_rng(42))
    b = sim.sample_spend(REPRO_Q, REPRO_EXPECTED, 5_000, np.random.default_rng(42))
    assert np.array_equal(a, b)
    preds = [{"quantiles": m["quantiles"], "expected_cost": m["expected_cost"]} for m in CHAMPIONS[:6]]
    assert np.array_equal(sim.sample_members(preds, 2_000, 7), sim.sample_members(preds, 2_000, 7))
    assert not np.array_equal(sim.sample_members(preds, 2_000, 7), sim.sample_members(preds, 2_000, 8))


@pytest.mark.parametrize("member", CHAMPIONS, ids=[m["source"][:60] for m in CHAMPIONS])
def test_app04_properties_on_real_champion_outputs(member: dict) -> None:
    q, expected = member["quantiles"], member["expected_cost"]
    x = sim.sample_spend(q, expected, 200_000, np.random.default_rng(11))
    assert (x >= 0).all() and np.isfinite(x).all()
    assert _quantiles_close(x, q) == []
    if q["p90"] > 0:
        assert ((x > q["p90"]) & (x < 1.5 * q["p90"])).mean() >= 0.02
    fit = sim.fit_quantiles([q], [expected])
    # the fitted mean is the expected cost (within 5 %) unless the member is explicitly flagged
    assert fit.inconsistent[0] or abs(fit.mean[0] - expected) / expected <= 0.05
    # the analytic mean is the mean of the quantile function (midpoint rule over 2M points)
    u = (np.arange(2_000_000) + 0.5) / 2_000_000
    assert fit.ppf(u[None, :])[0].mean() == pytest.approx(fit.mean[0], rel=0.02)


def _random_case(rng: np.random.Generator) -> tuple[dict[str, float], float]:
    zero_p10 = rng.random() < 0.4
    p90 = float(np.exp(rng.uniform(np.log(200), np.log(200_000))))
    p80 = p90 * rng.uniform(0.3, 1.0)
    p50 = p80 * rng.uniform(0.02, 1.0) if rng.random() > 0.1 else 0.0
    p10 = 0.0 if zero_p10 else p50 * rng.uniform(0.0, 1.0)
    expected = p90 * float(np.exp(rng.uniform(np.log(0.05), np.log(4.0))))
    return {"p10": p10, "p50": p50, "p80": p80, "p90": p90}, expected


def test_app04_random_quantile_sets_mean_or_flag_and_continuous_tail() -> None:
    rng = np.random.default_rng(2026)
    flagged = 0
    u = np.concatenate([np.linspace(0.0, 0.999, 4000), [0.92]])
    for _ in range(2_000):
        q, expected = _random_case(rng)
        fit = sim.fit_quantiles([q], [expected])
        flagged += int(fit.inconsistent[0])
        assert fit.inconsistent[0] or abs(fit.mean[0] - expected) / expected <= 0.05
        y = fit.ppf(u[None, :])[0]
        assert np.all(np.diff(y[:-1]) >= -1e-9), "quantile function must be monotone"
        # knots reproduced exactly
        assert fit.ppf(np.array([[0.1, 0.5, 0.8, 0.9]]))[0] == pytest.approx([q[k] for k in QKEYS], rel=1e-9, abs=1e-9)
        # >= 2 % of the mass between P90 and 1.5 x P90  <=>  Q(0.92) <= 1.5 x P90
        assert y[-1] <= 1.5 * q["p90"] + 1e-9
        # no jump from the floor to P95: the largest step on a 1/4000 grid stays small next to P90
        body = y[:-1][u[:-1] <= 0.95]
        assert np.max(np.diff(body)) < 0.05 * q["p90"] + 1e-6
    assert 0 < flagged < 2_000  # the random set exercises both branches


def test_app04_zero_inflated_and_degenerate_members() -> None:
    rng = np.random.default_rng(5)
    z = sim.sample_spend({"p10": 0.0, "p50": 900.0, "p80": 5000.0, "p90": 9000.0}, 4000.0, 100_000, rng)
    assert (z == 0).mean() == pytest.approx(0.10, abs=0.01)  # point mass at zero when P10 is 0
    mostly_zero = sim.sample_spend({"p10": 0.0, "p50": 0.0, "p80": 0.0, "p90": 0.0}, 1500.0, 200_000, rng)
    assert (mostly_zero > 0).mean() == pytest.approx(0.10, abs=0.01)
    assert mostly_zero.mean() == pytest.approx(1500.0, rel=0.05)
    assert sim.sample_spend({"p10": 0, "p50": 0, "p80": 0, "p90": 0}, 0.0, 100, rng).max() == 0.0
    assert sim.sample_members([], 10, 1).shape == (0, 10)
    assert sim.summarize(np.array([]))["mean"] == 0.0


def test_app04_inconsistent_expected_is_flagged_not_forced() -> None:
    q = {"p10": 1000.0, "p50": 5000.0, "p80": 9000.0, "p90": 12000.0}
    for expected in (3_000.0, 60_000.0):  # the old sampler returned means of 5,646 and 11,407 silently
        assert sim.quantiles_inconsistent(q, expected)
        x = sim.sample_spend(q, expected, 100_000, np.random.default_rng(1))
        assert _quantiles_close(x, q) == []  # the quantiles are kept, not distorted to chase the mean
    assert not sim.quantiles_inconsistent(q, 7_000.0)
    preds = [{"quantiles": q, "expected_cost": 60_000.0}, {"quantiles": REPRO_Q, "expected_cost": REPRO_EXPECTED}]
    draws, flags = sim.simulate_members(preds, 1_000, 7)
    assert draws.shape == (2, 1_000) and flags == [True, False]


async def test_app04_household_surfaces_inconsistent_quantiles(client: httpx.AsyncClient) -> None:
    members = [{"relationship": "SELF", "inputs": {"age": 45, "smoker": True}}, {"relationship": "SPOUSE", "inputs": {"age": 43}}]
    r = await client.post("/api/v1/predictions/household", json={"market": "US", "mode": "US_CLINICAL_MEPS",
                                                                 "members": members, "n_draws": 500})
    assert r.status_code == 200, r.text
    b = r.json()
    assert isinstance(b["household"]["inconsistent_quantiles"], bool)
    assert all(isinstance(m["inconsistent_quantiles"], bool) for m in b["members"])
    assert b["household"]["inconsistent_quantiles"] == any(m["inconsistent_quantiles"] for m in b["members"])


# ------------------------------------------------------------------------------------------------ APP-19 seed
@pytest.mark.parametrize("seed", [-1, 2**32, 10**30])
async def test_app19_household_seed_out_of_range_is_422(client: httpx.AsyncClient, seed: int) -> None:
    r = await client.post("/api/v1/predictions/household", json={
        "market": "US", "mode": "US_BENCHMARK_6F", "members": [{"inputs": {"age": 40}}], "seed": seed})
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("seed", [0, 2**32 - 1])
async def test_app19_household_seed_bounds_accepted(client: httpx.AsyncClient, seed: int) -> None:
    r = await client.post("/api/v1/predictions/household", json={
        "market": "US", "mode": "US_BENCHMARK_6F", "members": [{"inputs": {"age": 40}}], "seed": seed, "n_draws": 100})
    assert r.status_code == 200, r.text


# ------------------------------------------------------------------------------------------------ APP-23 floater
def _catalogue_plans(market: str = "IN") -> list[SimpleNamespace]:
    plans = pd.read_parquet(DATA / f"{'in_irdai' if market == 'IN' else 'us_cms'}_plans_sample.parquet")
    rates = pd.read_parquet(DATA / f"{'in_irdai' if market == 'IN' else 'us_cms'}_rates_sample.parquet")
    by_code = {k: g.sort_values("age_min") for k, g in rates.groupby("plan_code")}
    out = []
    for rec in plans.to_dict(orient="records"):
        rules = rec["benefit_rules"]
        rules = json.loads(rules) if isinstance(rules, str) else dict(rules)
        rows = [SimpleNamespace(age_min=int(r.age_min), age_max=int(r.age_max), base_annual_premium=float(r.base_annual_premium),
                                tobacco_multiplier=float(r.tobacco_multiplier), floater_multiplier=float(r.floater_multiplier))
                for r in by_code[rec["plan_code"]].itertuples()]
        out.append(SimpleNamespace(plan_code=rec["plan_code"], benefit_rules=rules, rates=rows, tier=rec["tier"],
                                   region_code=rec["region_code"], market=market))
    return out


def test_app23_review_reproduction() -> None:
    table = {"1A": 1.0, "1A+1C": 1.45, "1A+2C": 1.75, "2A": 1.7, "2A+1C": 2.0, "2A+2C": 2.2, "2A+3C": 2.4}
    plan = SimpleNamespace(benefit_rules={"floater_multipliers": table},
                           rates=[SimpleNamespace(age_min=0, age_max=99, base_annual_premium=10_000.0,
                                                  tobacco_multiplier=1.0, floater_multiplier=1.7)])
    # the old fallback priced three adults (19,450) below two adults and a child (20,000)
    assert floater_premium(plan, [40, 38, 20]) >= floater_premium(plan, [40, 38, 10]) == pytest.approx(20_000)
    assert floater_premium(plan, [40, 38, 20, 19]) >= floater_premium(plan, [40, 38, 10, 8]) == pytest.approx(22_000)


def test_app23_floater_monotone_in_members_on_catalogue_plans() -> None:
    rng = np.random.default_rng(23)
    plans = _catalogue_plans("IN")
    checked = 0
    for _ in range(3_000):
        plan = plans[int(rng.integers(len(plans)))]
        adults = [int(a) for a in rng.integers(18, 80, size=int(rng.integers(1, 5)))]
        kids = [int(a) for a in rng.integers(0, 18, size=int(rng.integers(0, 5)))]
        ages = adults + kids
        base = floater_premium(plan, ages)
        if kids:  # replacing a child with an adult never lowers the premium
            i = len(adults) + int(rng.integers(len(kids)))
            swapped = [*ages[:i], int(rng.integers(18, 80)), *ages[i + 1:]]
            assert floater_premium(plan, swapped) >= base - 1e-6, (plan.plan_code, ages, swapped)
        # adding a member (adult or child) never lowers it
        assert floater_premium(plan, [*ages, int(rng.integers(0, 80))]) >= base - 1e-6, (plan.plan_code, ages)
        checked += 1
    assert checked == 3_000


def test_app23_table_values_are_kept() -> None:
    for plan in _catalogue_plans("IN"):
        table = plan.benefit_rules.get("floater_multipliers") or {}
        for key, mult in table.items():
            a, _, c = key.partition("+")
            ages = [40] * int(a.rstrip("A")) + [10] * (int(c.rstrip("C")) if c else 0)
            if len(ages) > 1:
                assert floater_premium(plan, ages) == pytest.approx(premium_for(plan, 40) * mult)


# ------------------------------------------------------------------------------------------------ APP-10 waterfall
def _claim_case(rng: np.random.Generator) -> tuple[float, dict, float | None, dict | None, int]:
    si = float(rng.choice([300_000, 500_000, 1_000_000, 2_500_000]))
    rules = {"sum_insured": si, "room_rent_rule": str(rng.choice(["PCT_SI_1", "PCT_SI_2", "SINGLE_PRIVATE_AC", "NO_CAP"])),
             "room_rent_cap_per_day": None if rng.random() < 0.6 else float(rng.uniform(1_000, 20_000)),
             "copay_rate": float(rng.choice([0.0, 0.1, 0.2, rng.uniform(0, 0.5)])),
             "consumables_covered": bool(rng.random() < 0.5), "senior_copay_rate": float(rng.uniform(0, 0.3))}
    topup = None
    if rng.random() < 0.5:
        topup = {"sum_insured": float(rng.choice([1_000_000, 2_000_000, 5_000_000])),
                 "topup_deductible": float(rng.choice([si, rng.uniform(0, 2 * si)]))}
    bill = float(np.exp(rng.uniform(np.log(5_000), np.log(8_000_000))))
    room = None if rng.random() < 0.1 else float(rng.uniform(500, 30_000))
    return bill, rules, room, topup, int(rng.integers(0, 90))


def test_app10_itemised_deductions_sum_to_out_of_pocket() -> None:
    rng = np.random.default_rng(10)
    for _ in range(3_000):
        bill, rules, room, topup, age = _claim_case(rng)
        r = IN_ENGINE.claim(bill, rules, availed_room_rent=room, age=age, topup_rules=topup,
                            treatment_zone=str(rng.choice(["ZONE_1", "ZONE_2", "ZONE_3"])))
        parts = {k: float(r[k]) for k in ("proportionate_deduction_penalty", "consumables_deduction", "copay",
                                          "sum_insured_overflow", "base_payout", "topup_payout", "oop")}
        assert all(v >= -1e-9 for v in parts.values()), parts
        items = (parts["proportionate_deduction_penalty"] + parts["consumables_deduction"] + parts["copay"]
                 + parts["sum_insured_overflow"])
        assert abs(items - parts["oop"]) < 0.01, parts
        assert abs(parts["oop"] + parts["base_payout"] + parts["topup_payout"] - bill) < 0.01, parts
        assert parts["copay"] <= float(r["copay_nominal"]) + 1e-9


def test_app10_review_reproductions() -> None:
    out = IN_ENGINE.room_rent_sim(hospital_bill=400_000, sum_insured=500_000, room_rent_rule="PCT_SI_1",
                                  room_rent_cap_per_day=None, availed_room_rent_per_day=10_000)
    # was: oop 133,200 but penalty + consumables 124,400 (8,800 in neither line)
    assert out["oop"] == pytest.approx(133_200)
    assert out["proportionate_deduction_penalty_inr"] + out["consumables_deduction_inr"] == pytest.approx(133_200)
    absorbed = IN_ENGINE.room_rent_sim(hospital_bill=1_000_000, sum_insured=500_000, room_rent_rule="NO_CAP",
                                       room_rent_cap_per_day=None, availed_room_rent_per_day=5_000, copay_rate=0.2,
                                       consumables_covered=True, topup_sum_insured=2_000_000, topup_deductible=500_000)
    # was: oop 0 with copay_inr 200,000 reported; the top-up absorbs it, so no co-pay is paid
    assert absorbed["oop"] == 0.0 and absorbed["copay_inr"] == 0.0 and absorbed["copay_nominal_inr"] == 200_000


# ------------------------------------------------------------------------------------------------ APP-25 room caps
def test_app25_room_cap_resolution() -> None:
    spac = {"sum_insured": 500_000, "room_rent_rule": "SINGLE_PRIVATE_AC", "room_rent_cap_per_day": None}
    # was: 1 % of SI (5,000) whatever the zone; now the zone's single-private-AC tariff
    assert IndiaBenefitEngine.room_cap(spac) == 7_500
    assert IndiaBenefitEngine.room_cap(spac, "ZONE_2") == 5_000 and IndiaBenefitEngine.room_cap(spac, "ZONE_3") == 3_500
    with pytest.raises(ValueError):  # was: an explicit 0 silently fell back to 1 % of SI
        IndiaBenefitEngine.room_cap({"sum_insured": 500_000, "room_rent_rule": "PCT_SI_1", "room_rent_cap_per_day": 0})
    # was: 1,00,000/day for SI 50 L; the standard-product rule is 2 % of SI, at most 5,000
    assert IndiaBenefitEngine.room_cap({"sum_insured": 5_000_000, "room_rent_rule": "PCT_SI_2"}) == 5_000
    sim6000 = IN_ENGINE.room_rent_sim(hospital_bill=400_000, sum_insured=500_000, room_rent_rule="SINGLE_PRIVATE_AC",
                                      room_rent_cap_per_day=None, availed_room_rent_per_day=6_000)
    assert sim6000["rho"] == 1.0 and sim6000["room_rent_cap_per_day"] == 7_500  # a single AC room is not penalised


async def test_app25_api_rejects_zero_cap_and_resolves_zone(client: httpx.AsyncClient) -> None:
    base = {"hospital_bill": 400000, "sum_insured": 500000, "availed_room_rent_per_day": 6000}
    zero = await client.post("/api/v1/plans/india/room-rent-sim", json={**base, "room_rent_cap_per_day": 0})
    assert zero.status_code == 422
    z3 = await client.post("/api/v1/plans/india/room-rent-sim",
                           json={**base, "room_rent_rule": "SINGLE_PRIVATE_AC", "treatment_zone": "ZONE_3"})
    assert z3.status_code == 200 and z3.json()["rho"] == pytest.approx(3500 / 6000, abs=1e-6)


# ------------------------------------------------------------------------------------------------ APP-24 US TCO
def test_app24_tco_never_negative_on_catalogue_plans() -> None:
    plans = _catalogue_plans("US")
    spends = [SpendPoints(0, 0, 0, 0), SpendPoints(500, 100, 800, 3000), SpendPoints(6000, 2000, 9000, 25000)]
    for plan in plans:
        for age in (21, 40, 64):
            q = PlanQuote(plan.plan_code, "P", "I", plan.tier, plan.region_code, plan.benefit_rules, premium_for(plan, age))
            for rate in (0.0, 0.22, 0.37, 0.5, 0.9):
                for contribution in (0.0, 4_400.0, 20_000.0):
                    for sp in spends:
                        r = US_ENGINE.evaluate(q, sp, hsa_contribution=contribution, marginal_tax_rate=rate)
                        assert min(r.tco.values()) >= 0 and min(c["tco"] for c in r.curve) >= 0
                        assert r.tax_credit <= HSA_LIMIT_SELF * 0.5 + 1e-9


def test_app24_coinsurance_outside_zero_one_is_rejected() -> None:
    with pytest.raises(ValueError):
        USBenefitEngine.oop(10_000, 750, 20, 6_000)  # was silently treated as 100 % coinsurance
    with pytest.raises(ValueError):
        validate_benefit_rules("US", {"coinsurance": 20})
    validate_benefit_rules("US", {"coinsurance": 0.2})
    with pytest.raises(ValueError):
        validate_benefit_rules("IN", {"room_rent_cap_per_day": 0})
    for plan in _catalogue_plans("US") + _catalogue_plans("IN"):  # the shipped catalogue is valid
        validate_benefit_rules(plan.market, plan.benefit_rules)


async def test_app24_api_caps_marginal_rate_and_floors_tco(client: httpx.AsyncClient) -> None:
    body = {"market": "US", "region": "TX", "age": 21, "spend": {"expected": 0, "p50": 0, "p80": 0, "p90": 0},
            "us": {"hsa_contribution": 4400, "marginal_tax_rate": 0.6}}
    assert (await client.post("/api/v1/plans/optimize", json=body)).status_code == 422
    body["us"]["marginal_tax_rate"] = 0.5
    r = await client.post("/api/v1/plans/optimize", json=body)
    assert r.status_code == 200 and all(p["tco"]["expected"] >= 0 for p in r.json()["plans"])


# ------------------------------------------------------------------------------------------------ APP-35 coverage
async def test_app35_age_eligibility_and_unpriced_rules(client: httpx.AsyncClient) -> None:
    body = {"market": "IN", "region": "ZONE_1", "age": 30, "spend": {"expected": 50000, "p50": 20000, "p80": 80000,
                                                                     "p90": 150000},
            "in": {"policy_type": "SENIOR", "include_topups": False}}
    r = await client.post("/api/v1/plans/optimize", json=body)
    assert r.status_code == 200 and r.json()["plans"] == []  # a 30-year-old is not quoted a 60+ SENIOR plan
    body["age"] = 65
    senior = (await client.post("/api/v1/plans/optimize", json=body)).json()
    assert senior["plans"] and {"icu_cap_per_day", "restoration", "waiting_periods"} <= set(senior["assumptions"]["not_priced"])
    s30 = (await client.get("/api/v1/plans/search", params={"market": "IN", "policy_type": "SENIOR", "age": 30})).json()
    assert s30 == []


async def test_app35_plans_without_rates_are_excluded_not_free(app: object, client: httpx.AsyncClient) -> None:
    from medcostiq_api.db.models import InsurancePlan

    async with app.state.sessionmaker() as session:  # type: ignore[attr-defined]
        session.add(InsurancePlan(market="IN", currency="INR", plan_code="NO-RATES-1", plan_year=2026,
                                  region_code="ZONE_1", issuer_name="X", plan_name="No rates", tier="BASE",
                                  plan_type="INDIVIDUAL", benefit_rules={"policy_type": "RETAIL_INDIVIDUAL",
                                                                          "sum_insured": 500000, "room_rent_rule": "NO_CAP"}))
        await session.commit()
    found = (await client.get("/api/v1/plans/search", params={"market": "IN", "region": "ZONE_1", "limit": 200})).json()
    assert "NO-RATES-1" not in {p["plan_code"] for p in found}
    opt = (await client.post("/api/v1/plans/optimize", json={
        "market": "IN", "region": "ZONE_1", "age": 40, "spend": {"expected": 1, "p50": 1, "p80": 1, "p90": 1}})).json()
    assert "NO-RATES-1" not in {p["plan_code"] for p in opt["plans"]}
    hh = await client.post("/api/v1/predictions/household", json={
        "market": "IN", "mode": "IN_CLINICAL_NSS", "members": [{"inputs": {"age": 40}}], "plan_code": "NO-RATES-1"})
    assert hh.status_code == 422 and hh.json()["type"].endswith("plan-without-rates")


# ------------------------------------------------------------------------------------------------ APP-30 SQL filters
def test_app30_plan_filters_compile_to_sql_on_both_dialects() -> None:
    from sqlalchemy import select
    from sqlalchemy.dialects import postgresql, sqlite

    from medcostiq_api.db.models import InsurancePlan
    from medcostiq_api.modules.plans.service import _rule_filters

    stmt = select(InsurancePlan).where(*_rule_filters(hsa_eligible=True, sum_insured=500000, no_room_cap=True,
                                                      consumables=True, policy_types={"SENIOR"}))
    pg = str(stmt.compile(dialect=postgresql.dialect()))
    lite = str(stmt.compile(dialect=sqlite.dialect()))
    assert "->>" in pg and "EXISTS" in pg
    assert "JSON_EXTRACT" in lite.upper() and "EXISTS" in lite


# ------------------------------------------------------------------------------------------------ APP-19 / APP-26 money
def test_app26_money_rounding_and_guards() -> None:
    assert format_money(2.5, "US") == "$3" and format_money(0.5, "US") == "$1" and format_money(1.5, "US") == "$2"
    assert format_money(1.005, "US", decimals=2) == "$1.01"  # same as the browser's Intl.NumberFormat
    assert format_compact_inr(9_999_999.6) == "₹1 Cr"  # unit chosen after rounding (was "₹100.00 L")
    assert format_compact_inr(-300_000) == "-₹3 L"
    for bad in (float("nan"), float("inf"), -float("inf"), None, "abc"):
        assert format_money(bad, "US") == "—" and format_compact_inr(bad) == "—"  # was ValueError -> HTTP 500
    assert round_half_up(2.675, 2) == Decimal("2.68") and money_float(39151.514916775566) == 39151.51
    assert money_float(float("nan")) is None
    with pytest.raises(ValueError):
        round_half_up(float("nan"))


def _money_vectors() -> list[dict]:
    rng = np.random.default_rng(26)
    values: list[float] = [0.5, 1.5, 2.5, -2.5, 1.005, 2.675, 0.125, 999.5, 99_999.5, 99_999.996, 9_999_999.6,
                           9_994_999.5, 12_345_678.9, 485_000.0, 12_000_000.0, -950.0, 0.0, 149_999.995, 1_234.565]
    while len(values) < 200:
        mag = float(np.exp(rng.uniform(np.log(0.1), np.log(5e8))))
        v = round(mag, int(rng.integers(0, 4))) + (0.5 if rng.random() < 0.2 else 0.0)
        values.append(-v if rng.random() < 0.15 else v)
    out = []
    for v in values:
        row = {"value": v, "US": format_money(v, "US"), "IN": format_money(v, "IN"),
               "US_2dp": format_money(v, "US", decimals=2), "IN_2dp": format_money(v, "IN", decimals=2)}
        if abs(v) >= 1e5:
            row["IN_compact"] = format_compact_inr(v)
        out.append(row)
    return out


def _check_golden(path: Path, payload: dict) -> None:
    """Committed vector files must match what the server computes; UPDATE_GOLDEN=1 rewrites them."""
    text = json.dumps(payload, indent=1, ensure_ascii=False) + "\n"
    if os.environ.get("UPDATE_GOLDEN") == "1" or not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    assert path.read_text(encoding="utf-8") == text, f"{path} is stale: rerun with UPDATE_GOLDEN=1 and commit it"


def test_app26_shared_money_vectors_are_current() -> None:
    vectors = _money_vectors()
    assert len(vectors) == 200
    _check_golden(WEB_FIXTURES / "money_format_vectors.json",
                  {"source": "apps/api/tests/test_review_maths.py (core/money.py)", "vectors": vectors})


# ------------------------------------------------------------------------------------------------ APP-05 golden vectors
# the requests the web component tests send (room-rent-simulator.test.tsx) plus the review's reproduction
FIXED_ROOM_RENT_REQUESTS: list[dict] = [
    {"hospital_bill": 400000, "sum_insured": 500000, "room_rent_rule": "PCT_SI_1", "availed_room_rent_per_day": 10000,
     "copay_rate": 0, "consumables_covered": False, "treatment_zone": "ZONE_1"},
    {"hospital_bill": 400000, "sum_insured": 500000, "room_rent_rule": "PCT_SI_1", "availed_room_rent_per_day": 3500,
     "copay_rate": 0, "consumables_covered": False, "treatment_zone": "ZONE_1"},
    {"hospital_bill": 400000, "sum_insured": 500000, "room_rent_rule": "PCT_SI_1", "availed_room_rent_per_day": 15000,
     "copay_rate": 0, "consumables_covered": False, "treatment_zone": "ZONE_1"},
    {"hospital_bill": 1500000, "sum_insured": 500000, "room_rent_rule": "NO_CAP", "availed_room_rent_per_day": 10000,
     "copay_rate": 0, "consumables_covered": False, "treatment_zone": "ZONE_1"},
    {"hospital_bill": 1500000, "sum_insured": 500000, "room_rent_rule": "NO_CAP", "availed_room_rent_per_day": 10000,
     "copay_rate": 0, "consumables_covered": False, "topup_sum_insured": 2500000, "topup_deductible": 500000,
     "treatment_zone": "ZONE_1"},
    {"hospital_bill": 1000000, "sum_insured": 500000, "room_rent_rule": "PCT_SI_1", "availed_room_rent_per_day": 10000,
     "copay_rate": 0, "consumables_covered": False, "topup_sum_insured": 2000000, "topup_deductible": 300000},
    {"hospital_bill": 400000, "sum_insured": 500000, "room_rent_rule": "SINGLE_PRIVATE_AC",
     "availed_room_rent_per_day": 6000},
]


def _room_rent_requests() -> list[dict]:
    rng = np.random.default_rng(5)
    reqs = [dict(r) for r in FIXED_ROOM_RENT_REQUESTS]
    for _ in range(60):
        si = int(rng.choice([300_000, 500_000, 750_000, 1_000_000, 1_500_000, 2_500_000, 5_000_000]))
        req: dict = {"hospital_bill": int(rng.integers(1, 121)) * 25_000, "sum_insured": si,
                     "room_rent_rule": str(rng.choice(["PCT_SI_1", "PCT_SI_2", "SINGLE_PRIVATE_AC", "NO_CAP"])),
                     "availed_room_rent_per_day": int(rng.integers(2, 51)) * 500,
                     "copay_rate": float(rng.choice([0.0, 0.1, 0.2, 0.25])),
                     "consumables_covered": bool(rng.random() < 0.4)}
        if rng.random() < 0.25:
            req["room_rent_cap_per_day"] = int(rng.integers(2, 41)) * 500
        if rng.random() < 0.5:
            req["topup_sum_insured"] = int(rng.choice([1_000_000, 2_000_000, 2_500_000, 5_000_000]))
            if rng.random() < 0.7:
                req["topup_deductible"] = int(rng.choice([si, si // 2, 300_000]))
        if rng.random() < 0.6:
            req["treatment_zone"] = str(rng.choice(["ZONE_1", "ZONE_2", "ZONE_3"]))
        reqs.append(req)
    return reqs


async def test_app05_room_rent_golden_vectors_are_current(client: httpx.AsyncClient) -> None:
    vectors = []
    for req in _room_rent_requests():
        r = await client.post("/api/v1/plans/india/room-rent-sim", json=req)
        assert r.status_code == 200, (req, r.text)
        vectors.append({"request": req, "response": r.json()})
    assert len(vectors) >= 50
    _check_golden(WEB_FIXTURES / "room_rent_golden.json",
                  {"source": "POST /api/v1/plans/india/room-rent-sim via apps/api/tests/test_review_maths.py",
                   "vectors": vectors})
    repro = next(v["response"] for v in vectors if v["request"].get("topup_deductible") == 300000
                 and v["request"]["hospital_bill"] == 1000000)
    assert repro["oop"] == pytest.approx(333_000)  # the browser used to show 1,33,000
