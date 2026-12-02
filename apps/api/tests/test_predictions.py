from __future__ import annotations

import httpx
import numpy as np
import pytest

from medcostiq_api.modules.predictions.service import auto_levers
from medcostiq_api.modules.predictions.simulation import inverse_cdf, sample_members, sample_spend, summarize

US_INPUTS = {"age": 52, "sex": "male", "bmi": 33.0, "smoker": True, "diabetes": True, "hypertension": True}
IN_INPUTS = {"age": 45, "sex": "female", "city_tier": "ZONE_1", "hospital_preference": "CORPORATE_TIER1",
             "bmi": 29.0, "tobacco_user": True, "diabetes": True}


async def test_estimate_anonymous_us(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/predictions/estimate", json={"market": "US", "mode": "US_CLINICAL_MEPS",
                                                                "inputs": US_INPUTS})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["currency"] == "USD" and b["prediction_run_id"] is None
    assert b["model_version"]["algorithm"] == "fake_gbm" and b["model_version"]["id"]
    total = b["shap"]["base_value"] + sum(c["contribution"] for c in b["shap"]["contributions"])
    assert total == pytest.approx(b["expected_cost"], abs=1e-2)
    assert "not medical advice" in b["disclaimer"]
    assert {s["key"] for s in b["service_breakdown"]} == {"rx", "outpatient", "er", "inpatient", "other"}


async def test_estimate_authenticated_persists_run(client: httpx.AsyncClient, member: dict[str, str]) -> None:
    r = await client.post("/api/v1/predictions/estimate", headers=member,
                          json={"market": "IN", "mode": "IN_CLINICAL_NSS", "currency": "INR", "inputs": IN_INPUTS})
    assert r.status_code == 200, r.text
    assert r.json()["prediction_run_id"] and r.json()["currency"] == "INR"


@pytest.mark.parametrize("payload", [
    {"market": "US", "mode": "IN_CLINICAL_NSS", "inputs": {}},
    {"market": "IN", "mode": "IN_BENCHMARK_10F", "currency": "USD", "inputs": {}},
    {"market": "US", "mode": "US_BENCHMARK_6F", "currency": "INR", "inputs": {}},
])
async def test_market_currency_mismatch_422(client: httpx.AsyncClient, payload: dict) -> None:
    r = await client.post("/api/v1/predictions/estimate", json=payload)
    assert r.status_code == 422
    assert r.json()["type"].endswith("market-mismatch")


async def test_invalid_inputs_422(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/predictions/estimate", json={"market": "US", "mode": "US_BENCHMARK_6F",
                                                                "inputs": {"age": 300}})
    assert r.status_code == 422 and "maximum" in r.json()["detail"]
    r = await client.post("/api/v1/predictions/estimate", json={"market": "US", "mode": "US_BENCHMARK_6F",
                                                                "inputs": {"region": "mars"}})
    assert r.status_code == 422
    r = await client.post("/api/v1/predictions/estimate", json={"market": "US", "mode": "NOPE", "inputs": {}})
    assert r.status_code == 422 and r.json()["title"] == "Validation failed"


async def test_estimate_scenario_ownership(client: httpx.AsyncClient, member: dict[str, str], actuary: dict[str, str]) -> None:
    sc = await client.post("/api/v1/scenarios", headers=member, json={
        "name": "Mine", "market": "US", "mode": "US_BENCHMARK_6F", "inputs": {"age": 30}, "run_estimate": False})
    sid = sc.json()["id"]
    full = {"age": 31, "sex": "male", "bmi": 27.0, "children": 0, "smoker": False, "region": "northeast"}
    ok = await client.post("/api/v1/predictions/estimate", headers=member,
                           json={"market": "US", "mode": "US_BENCHMARK_6F", "inputs": full, "scenario_id": sid})
    assert ok.status_code == 200
    other = await client.post("/api/v1/predictions/estimate", headers=actuary,
                              json={"market": "US", "mode": "US_BENCHMARK_6F", "inputs": {}, "scenario_id": sid})
    assert other.status_code == 404
    anon = await client.post("/api/v1/predictions/estimate",
                             json={"market": "US", "mode": "US_BENCHMARK_6F", "inputs": {}, "scenario_id": sid})
    assert anon.status_code == 401
    wrong_mode = await client.post("/api/v1/predictions/estimate", headers=member,
                                   json={"market": "US", "mode": "US_CLINICAL_MEPS", "inputs": {}, "scenario_id": sid})
    assert wrong_mode.status_code == 422


async def test_counterfactuals_auto_levers_us(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/predictions/counterfactuals",
                          json={"market": "US", "mode": "US_CLINICAL_MEPS",
                                "inputs": {**US_INPUTS, "physical_health_rating": 3}})
    assert r.status_code == 200, r.text
    b = r.json()
    keys = {s["key"] for s in b["scenarios"]}
    assert {"quit_tobacco", "bmi_25", "diabetes_controlled", "hypertension_controlled", "all_lifestyle"} <= keys
    quit_ = next(s for s in b["scenarios"] if s["key"] == "quit_tobacco")
    assert quit_["annual_savings"] > 0
    growth = sum(1.07 ** t for t in range(5))
    assert quit_["five_year_savings"] == pytest.approx(quit_["annual_savings"] * growth, rel=1e-3)
    assert b["trend_rate"] == 0.07
    assert b["scenarios"][0]["annual_savings"] >= b["scenarios"][-1]["annual_savings"]


async def test_counterfactuals_india_hospital_zone_and_custom(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/predictions/counterfactuals",
                          json={"market": "IN", "mode": "IN_CLINICAL_NSS", "inputs": IN_INPUTS})
    keys = {s["key"] for s in r.json()["scenarios"]}
    assert {"hospital_mid", "hospital_public", "zone_2", "zone_3", "quit_tobacco"} <= keys
    assert r.json()["trend_rate"] == 0.12
    custom = await client.post("/api/v1/predictions/counterfactuals", json={
        "market": "IN", "mode": "IN_CLINICAL_NSS", "inputs": IN_INPUTS,
        "changes": [{"key": "pub", "label": "Public hospital", "overrides": {"hospital_preference": "PUBLIC"}}]})
    assert [s["key"] for s in custom.json()["scenarios"]] == ["pub"]
    bad = await client.post("/api/v1/predictions/counterfactuals",
                            json={"market": "IN", "mode": "IN_CLINICAL_NSS", "inputs": {"age": -4}})
    assert bad.status_code == 422


def test_auto_levers_benchmarks() -> None:
    lv = auto_levers("IN_BENCHMARK_10F", {"age": 40, "height_cm": 170, "weight_kg": 95, "diabetes": True})
    assert lv[0]["key"] == "bmi_25" and lv[0]["overrides"]["weight_kg"] == 72
    lv6 = auto_levers("US_BENCHMARK_6F", {"age": 40, "bmi": 40.0, "smoker": True, "sex": "male", "children": 0,
                                          "region": "southeast"})
    assert {"quit_tobacco", "bmi_25", "bmi_minus_10", "all_lifestyle"} <= {x["key"] for x in lv6}
    assert auto_levers("US_BENCHMARK_6F", {"age": 30, "bmi": 22.0, "smoker": False}) == []


async def test_household_us_with_family_plan(client: httpx.AsyncClient) -> None:
    plans = await client.get("/api/v1/plans/search", params={"market": "US", "region": "TX", "limit": 1})
    code = plans.json()[0]["plan_code"]
    members = [{"relationship": "SELF", "inputs": {"age": 45, "smoker": True}},
               {"relationship": "SPOUSE", "inputs": {"age": 43}},
               {"relationship": "CHILD", "inputs": {"age": 12}}, {"relationship": "CHILD", "inputs": {"age": 10}},
               {"relationship": "CHILD", "inputs": {"age": 8}}, {"relationship": "CHILD", "inputs": {"age": 4}}]
    r = await client.post("/api/v1/predictions/household", json={"market": "US", "mode": "US_CLINICAL_MEPS",
                                                                 "members": members, "plan_code": code, "n_draws": 2000})
    assert r.status_code == 200, r.text
    b = r.json()
    assert len(b["members"]) == 6
    assert b["household"]["p90"] >= b["household"]["p50"]
    assert b["household"]["mean"] == pytest.approx(b["household"]["expected_sum"], rel=0.15)
    fam = b["plan"]["family_oop"]
    assert fam["p90"] <= float(b["plan"]["rules"]["moop_family"]) + 1e-6
    assert b["plan"]["annual_premium"] > 0


async def test_household_us_rejects_india_plan(client: httpx.AsyncClient) -> None:
    ip = (await client.get("/api/v1/plans/search", params={"market": "IN", "limit": 1})).json()[0]["plan_code"]
    r = await client.post("/api/v1/predictions/household", json={
        "market": "US", "mode": "US_BENCHMARK_6F", "members": [{"inputs": {"age": 40}}], "plan_code": ip})
    assert r.status_code == 422


async def test_household_india_floater_and_senior_split(client: httpx.AsyncClient) -> None:
    members = [{"relationship": "SELF", "inputs": {"age": 38, "city_tier": "ZONE_1"}},
               {"relationship": "SPOUSE", "inputs": {"age": 36, "city_tier": "ZONE_1"}},
               {"relationship": "PARENT", "inputs": {"age": 68, "city_tier": "ZONE_1", "diabetes": True}},
               {"relationship": "PARENT", "inputs": {"age": 65, "city_tier": "ZONE_1"}}]
    r = await client.post("/api/v1/predictions/household", json={"market": "IN", "mode": "IN_CLINICAL_NSS",
                                                                 "members": members})
    assert r.status_code == 200, r.text
    f = r.json()["floater"]
    assert f is not None and f["gst_rate"] == 0.0
    assert f["split_option"] is not None
    assert f["floater_premium"] > 0 and len(f["individual_premiums"]) == 4
    assert 0.0 <= f["si_exhaustion_probability"] <= 1.0
    assert "senior" in f["recommendation"].lower() or "floater" in f["recommendation"].lower()
    bad = await client.post("/api/v1/predictions/household", json={"market": "IN", "mode": "IN_BENCHMARK_10F",
                                                                   "members": [{"inputs": {"age": 30}}]})
    assert bad.status_code == 422


def test_simulation_sampler_properties() -> None:
    q = {"p10": 100.0, "p50": 2000.0, "p80": 8000.0, "p90": 15000.0}
    u = np.array([0.0, 0.1, 0.5, 0.8, 0.9, 0.99])
    x = inverse_cdf(u, q)
    # APP-04: the lower tail starts at a floor derived from P10 (P10 * (P10/P50)^0.25), not at zero
    assert x[0] == pytest.approx(100 * (100 / 2000) ** 0.25)
    assert x[1] == pytest.approx(100) and x[2] == pytest.approx(2000) and x[4] == pytest.approx(15000)
    assert x[5] > 15000
    rng = np.random.default_rng(0)
    s = sample_spend(q, 6000.0, 20000, rng)
    assert s.mean() == pytest.approx(6000.0, rel=0.1)
    zero_inflated = {"p10": 0.0, "p50": 0.0, "p80": 500.0, "p90": 4000.0}
    z = sample_spend(zero_inflated, 1500.0, 5000, rng)
    assert (z >= 0).all() and np.quantile(z, 0.5) == pytest.approx(0.0, abs=1e-6)
    tiny = sample_spend({"p10": 0, "p50": 0, "p80": 0, "p90": 0}, 0.0, 100, rng)
    assert tiny.max() >= 0
    assert sample_members([], 10, 1).shape == (0, 10)
    assert summarize(np.array([]))["mean"] == 0.0


async def test_estimate_requires_key_fields_and_reports_defaults(client: httpx.AsyncClient) -> None:
    """APP-22: an empty request is refused, wrong types are refused, and filled-in defaults are reported."""
    r = await client.post("/api/v1/predictions/estimate", json={"market": "US", "mode": "US_CLINICAL_MEPS", "inputs": {}})
    assert r.status_code == 422 and "Missing required" in r.json()["detail"]
    r = await client.post("/api/v1/predictions/estimate",
                          json={"market": "US", "mode": "US_CLINICAL_MEPS", "inputs": {"age": 40.6, "sex": "male"}})
    assert r.status_code == 422 and "whole number" in r.json()["detail"]
    r = await client.post("/api/v1/predictions/estimate",
                          json={"market": "US", "mode": "US_CLINICAL_MEPS",
                                "inputs": {"age": 40, "sex": "male", "diabetes": [1]}})
    assert r.status_code == 422
    r = await client.post("/api/v1/predictions/estimate",
                          json={"market": "US", "mode": "US_CLINICAL_MEPS", "inputs": {"age": 40, "sex": "male"}})
    assert r.status_code == 200
    body = r.json()
    assert "diabetes" in body["defaults_applied"] and "age" not in body["defaults_applied"]
