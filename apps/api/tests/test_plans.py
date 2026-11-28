from __future__ import annotations

import httpx
import pytest


async def test_regions_both_markets(client: httpx.AsyncClient) -> None:
    us = (await client.get("/api/v1/plans/regions", params={"market": "US"})).json()
    assert len(us) >= 10 and all(r["plan_count"] > 0 for r in us)
    assert any(r["label"] == "Texas" for r in us)
    ind = (await client.get("/api/v1/plans/regions", params={"market": "IN"})).json()
    assert {r["code"] for r in ind} == {"ZONE_1", "ZONE_2", "ZONE_3"}
    assert (await client.get("/api/v1/plans/regions", params={"market": "UK"})).status_code == 422


async def test_search_filters(client: httpx.AsyncClient) -> None:
    hsa = (await client.get("/api/v1/plans/search", params={"market": "US", "hsa_eligible": True, "limit": 200})).json()
    assert hsa and all(p["benefit_rules"]["hsa_eligible"] for p in hsa)
    assert all(p["currency"] == "USD" for p in hsa)
    gold = (await client.get("/api/v1/plans/search", params={"market": "US", "tier": "gold", "age": 30})).json()
    assert gold and {p["tier"] for p in gold} == {"GOLD"}
    prem = [p["annual_premium"] for p in gold]
    assert prem == sorted(prem)
    smoker = (await client.get("/api/v1/plans/search", params={"market": "US", "tier": "GOLD", "age": 30,
                                                               "tobacco": True})).json()
    assert sum(p["annual_premium"] for p in smoker) >= sum(prem)
    nocap = (await client.get("/api/v1/plans/search", params={"market": "IN", "region": "ZONE_1", "no_room_cap": True,
                                                              "consumables": True, "sum_insured": 1000000})).json()
    assert nocap and all(p["benefit_rules"]["room_rent_rule"] == "NO_CAP" for p in nocap)
    assert all(p["benefit_rules"]["sum_insured"] == 1000000 for p in nocap)
    gmc = (await client.get("/api/v1/plans/search", params={"market": "IN", "policy_type": "GMC"})).json()
    assert gmc and all(p["benefit_rules"]["policy_type"] == "GMC" for p in gmc)


async def test_optimize_us_with_spend_and_hsa(client: httpx.AsyncClient) -> None:
    body = {"market": "US", "region": "TX", "age": 40, "spend": {"expected": 6000, "p50": 2000, "p80": 9000, "p90": 25000},
            "us": {"hsa_contribution": 3000, "marginal_tax_rate": 0.24}}
    r = await client.post("/api/v1/plans/optimize", json=body)
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["currency"] == "USD" and b["bundles"] == []
    assert len(b["plans"]) >= 3
    tcos = [p["tco"]["expected"] for p in b["plans"]]
    assert tcos == sorted(tcos)
    assert b["best"]["expected"] == b["plans"][0]["plan_code"]
    assert "BEST_AT_EXPECTED" in b["plans"][0]["badges"]
    hsa = [p for p in b["plans"] if p["benefit_rules"].get("hsa_eligible")]
    for p in hsa:
        assert p["tax_credit"] == pytest.approx(3000 * 0.24)
    assert all(len(p["curve"]) == 25 for p in b["plans"])


async def test_optimize_us_from_prediction(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/plans/optimize", json={
        "market": "US", "region": "FL", "age": 52, "tobacco": True, "tier": "SILVER",
        "prediction": {"mode": "US_CLINICAL_MEPS", "inputs": {"age": 52, "smoker": True}}})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["prediction"]["mode"] == "US_CLINICAL_MEPS"
    assert {p["tier"] for p in b["plans"]} == {"SILVER"}


async def test_optimize_india_bundles_gst_80d_ped(client: httpx.AsyncClient) -> None:
    body = {"market": "IN", "region": "ZONE_1", "age": 40,
            "spend": {"expected": 150000, "p50": 40000, "p80": 300000, "p90": 900000},
            "in": {"room_category": "DELUXE_SUITE", "include_topups": True, "has_ped": True,
                   "sec80d": {"enabled": True, "marginal_tax_rate": 0.3}}}
    r = await client.post("/api/v1/plans/optimize", json=body)
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["currency"] == "INR" and b["plans"] and b["bundles"]
    assert b["assumptions"]["availed_room_rent_per_day"] == pytest.approx(15000)
    for p in b["plans"]:
        assert p["gst_amount"] == 0.0 and "GST_0_RETAIL" in p["badges"]
        assert p["tax_credit"] > 0
        assert "proportionate_deduction_penalty_inr" in p["india"]
    trapped = [p for p in b["plans"] if p["india"]["rho"] < 1]
    assert trapped and any("Room-rent trap" in w for w in trapped[0]["warnings"])
    assert any("36 months" in w for p in b["plans"] for w in p["warnings"])
    bundle = b["bundles"][0]
    assert "+" in bundle["plan_code"] and bundle["india"]["topup_plan_code"]
    assert b["best"]["p90"] is not None


async def test_optimize_india_gmc_and_prediction(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/plans/optimize", json={
        "market": "IN", "region": "ZONE_2", "age": 30, "in": {"policy_type": "GMC", "include_topups": False},
        "prediction": {"mode": "IN_CLINICAL_NSS", "inputs": {"age": 30, "city_tier": "ZONE_2"}}})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["plans"] and all(p["gst_amount"] > 0 and "GST_18_CORPORATE" in p["badges"] for p in b["plans"])
    # outpatient share removed from claimable spend
    assert b["spend_points"]["expected"] < b["prediction"]["expected_cost"]


async def test_optimize_validation_and_mismatch(client: httpx.AsyncClient) -> None:
    missing = await client.post("/api/v1/plans/optimize", json={"market": "US", "region": "TX", "age": 40})
    assert missing.status_code == 422
    wrong_region = await client.post("/api/v1/plans/optimize", json={
        "market": "US", "region": "ZONE_1", "age": 40, "spend": {"expected": 1, "p50": 1, "p80": 1, "p90": 1}})
    assert wrong_region.status_code == 422 and wrong_region.json()["type"].endswith("market-mismatch")
    nowhere = await client.post("/api/v1/plans/optimize", json={
        "market": "US", "region": "ZZ", "age": 40, "spend": {"expected": 1, "p50": 1, "p80": 1, "p90": 1}})
    assert nowhere.status_code == 404
    premium_mode = await client.post("/api/v1/plans/optimize", json={
        "market": "IN", "region": "ZONE_1", "age": 40, "prediction": {"mode": "IN_BENCHMARK_10F", "inputs": {}}})
    assert premium_mode.status_code == 422
    cross = await client.post("/api/v1/plans/optimize", json={
        "market": "IN", "region": "ZONE_1", "age": 40, "prediction": {"mode": "US_CLINICAL_MEPS", "inputs": {}}})
    assert cross.status_code == 422


async def test_room_rent_sim_endpoint(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/plans/india/room-rent-sim", json={
        "hospital_bill": 400000, "sum_insured": 500000, "room_rent_rule": "PCT_SI_1", "availed_room_rent_per_day": 10000})
    assert r.status_code == 200
    b = r.json()
    assert b["rho"] == 0.5 and b["s_exempt"] == pytest.approx(180000)
    assert b["oop"] == pytest.approx(400000 - b["base_payout"] - b["topup_payout"])
    bad = await client.post("/api/v1/plans/india/room-rent-sim", json={"hospital_bill": -1, "sum_insured": 1,
                                                                       "availed_room_rent_per_day": 1})
    assert bad.status_code == 422


async def test_procedures_lookup(client: httpx.AsyncClient) -> None:
    allp = (await client.get("/api/v1/plans/india/procedures", params={"limit": 500})).json()
    assert len(allp) >= 150
    first = allp[0]
    z3 = (await client.get("/api/v1/plans/india/procedures", params={"q": first["hbp_code"], "city_tier": "ZONE_3"})).json()
    assert z3 and z3[0]["public_rate_inr"] == first["tier3_public_inr"]
    assert z3[0]["est_private_inr"] == pytest.approx(first["tier3_public_inr"] * first["est_private_multiplier"], rel=1e-6)
    specs = (await client.get("/api/v1/plans/india/specialties")).json()
    assert len(specs) >= 5
    by_spec = (await client.get("/api/v1/plans/india/procedures", params={"specialty": specs[0]})).json()
    assert by_spec and all(p["specialty"] == specs[0] for p in by_spec)
