from __future__ import annotations

import httpx
import pandas as pd

from conftest import FIXTURES
from medcostiq_api.modules.governance import drift
from medcostiq_api.modules.governance.service import ae_status, overall

BOTH_DATABASES = True  # see conftest.pytest_generate_tests


async def _champion(client: httpx.AsyncClient, headers: dict[str, str], mode: str) -> dict:
    rows = (await client.get("/api/v1/models", headers=headers)).json()
    return next(r for r in rows if r["mode"] == mode and r["status"] == "CHAMPION")


async def test_list_and_benchmarks(client: httpx.AsyncClient, actuary: dict[str, str]) -> None:
    us = (await client.get("/api/v1/models", params={"market": "US"}, headers=actuary)).json()
    assert us and {r["market"] for r in us} == {"US"}
    assert sum(r["status"] == "CHAMPION" for r in us) == 2
    b = (await client.get("/api/v1/models/benchmarks", params={"market": "US"}, headers=actuary)).json()
    assert set(b["modes"]) == {"US_BENCHMARK_6F", "US_CLINICAL_MEPS"}
    six = b["modes"]["US_BENCHMARK_6F"]
    assert six["rows"][0]["status"] == "CHAMPION"
    assert six["rows"][0]["lift_vs_baseline"]["r2_delta"] > 0
    assert len(six["calibration_deciles"]) == 10
    assert b["legacy_notebook_baseline"]["models"]["random_forest_regressor"]["r2"] == 0.8380
    ind = (await client.get("/api/v1/models/benchmarks", params={"market": "IN"}, headers=actuary)).json()
    assert "legacy_notebook_baseline" not in ind
    one = await client.get(f"/api/v1/models/{us[0]['id']}", headers=actuary)
    assert one.status_code == 200 and "feature_schema" in one.json()
    assert (await client.get("/api/v1/models/00000000-0000-0000-0000-000000000000", headers=actuary)).status_code == 404


async def test_promote_admin_only_and_swaps_champion(client: httpx.AsyncClient, actuary: dict[str, str],
                                                     admin: dict[str, str]) -> None:
    rows = (await client.get("/api/v1/models", params={"market": "IN"}, headers=admin)).json()
    cand = next(r for r in rows if r["mode"] == "IN_CLINICAL_NSS" and r["algorithm"] == "fake_glm")
    old = next(r for r in rows if r["mode"] == "IN_CLINICAL_NSS" and r["status"] == "CHAMPION")
    assert (await client.post(f"/api/v1/models/{cand['id']}/promote", headers=actuary)).status_code == 403
    # the candidate's hold-out R² is 0.03 below the champion's: the gate refuses it without an override
    gated = await client.post(f"/api/v1/models/{cand['id']}/promote", headers=admin)
    assert gated.status_code == 409 and gated.json()["type"].endswith("promotion-gate-failed")
    assert [e["gate"] for e in gated.json()["errors"]] == ["metrics-regression"]
    r = await client.post(f"/api/v1/models/{cand['id']}/promote", headers=admin,
                          json={"force": True, "reason": "Simpler GLM preferred for filing; R2 loss accepted"})
    assert r.status_code == 200 and r.json()["status"] == "CHAMPION"
    rows = (await client.get("/api/v1/models", params={"market": "IN"}, headers=admin)).json()
    champs = [x for x in rows if x["mode"] == "IN_CLINICAL_NSS" and x["status"] == "CHAMPION"]
    assert [c["id"] for c in champs] == [cand["id"]]
    assert next(x for x in rows if x["id"] == old["id"])["status"] == "CANDIDATE"
    # predictions now served by the promoted champion
    est = await client.post("/api/v1/predictions/estimate", json={"market": "IN", "mode": "IN_CLINICAL_NSS",
                                                                  "inputs": {"age": 40, "city_tier": "ZONE_2"}})
    assert est.json()["model_version"]["algorithm"] == "fake_glm"
    again = await client.post(f"/api/v1/models/{cand['id']}/promote", headers=admin)
    assert again.json()["status"] == "CHAMPION"
    logs = (await client.get("/api/v1/admin/audit-logs", params={"action": "model.promote"}, headers=admin)).json()
    assert logs["total"] == 1
    details = logs["items"][0]["details"]
    assert details["forced"] is True and details["overridden_gates"] == ["metrics-regression"]
    assert details["reason"].startswith("Simpler GLM") and details["metric_deltas"]["r2_delta"] == -0.03
    assert (await client.post("/api/v1/models/00000000-0000-0000-0000-000000000000/promote",
                              headers=admin)).status_code == 404


async def test_meta_modes_expose_champions(client: httpx.AsyncClient) -> None:
    modes = (await client.get("/api/v1/meta/modes", params={"market": "IN"})).json()
    assert {m["mode"] for m in modes} == {"IN_BENCHMARK_10F", "IN_CLINICAL_NSS"}
    assert all(m["champion"]["data_provenance"] for m in modes)
    markets = (await client.get("/api/v1/meta/markets")).json()
    assert {m["currency"] for m in markets} == {"USD", "INR"}


async def test_fairness_and_cards(client: httpx.AsyncClient, actuary: dict[str, str]) -> None:
    us = await _champion(client, actuary, "US_CLINICAL_MEPS")
    f = (await client.get(f"/api/v1/governance/fairness/{us['id']}", headers=actuary)).json()
    assert f["regime"] == "NAIC" and f["rows"] and f["overall_status"] == "WARN"
    assert {"sex", "age_band", "region"} <= set(f["groups"])
    card = await client.get(f"/api/v1/governance/fairness/{us['id']}/card.pdf", headers=actuary)
    assert card.status_code == 200 and card.content.startswith(b"%PDF")
    ind = await _champion(client, actuary, "IN_CLINICAL_NSS")
    fi = (await client.get(f"/api/v1/governance/fairness/{ind['id']}", headers=actuary)).json()
    assert fi["regime"] == "IRDAI" and {"urban_rural", "city_tier"} <= set(fi["groups"])
    card2 = await client.get(f"/api/v1/governance/fairness/{ind['id']}/card.pdf", headers=actuary)
    assert card2.content.startswith(b"%PDF") and "irdai" in card2.headers["content-disposition"]
    assert (await client.get("/api/v1/governance/fairness/00000000-0000-0000-0000-000000000000",
                             headers=actuary)).status_code == 404


async def test_drift_synthetic_shift_flags_psi(client: httpx.AsyncClient, actuary: dict[str, str]) -> None:
    us = await _champion(client, actuary, "US_CLINICAL_MEPS")
    before = (await client.get(f"/api/v1/governance/drift/{us['id']}", headers=actuary)).json()
    assert before["overall_status"] == "NOT_RUN"
    live = await client.post(f"/api/v1/governance/drift/{us['id']}/run", headers=actuary, json={})
    assert live.status_code == 200 and live.json()["source"] == "LIVE_TRAFFIC"
    assert live.json()["overall_status"] == "NO_DATA"  # no served estimates yet; nothing stored
    ref = await client.post(f"/api/v1/governance/drift/{us['id']}/run", headers=actuary, json={"source": "reference"})
    assert ref.status_code == 200 and ref.json()["source"] == "REFERENCE"
    shifted = await client.post(f"/api/v1/governance/drift/{us['id']}/run", headers=actuary, json={"synthetic_shift": True})
    b = shifted.json()
    assert b["source"] == "SYNTHETIC_SHIFT" and b["overall_status"] == "DRIFT" and b["max_psi"] > 0.20
    assert b["demonstration"] is True
    age = next(x for x in b["features"] if x["feature"] == "age")
    assert age["psi"] > 0.2 and age["ks_stat"] is not None
    latest = (await client.get(f"/api/v1/governance/drift/{us['id']}", headers=actuary)).json()
    assert latest["id"] == b["id"]


async def test_drift_from_batch_job(client: httpx.AsyncClient, actuary: dict[str, str]) -> None:
    data = (FIXTURES / "sample_in_corporate_gmc_census.csv").read_bytes()
    job = (await client.post("/api/v1/batch/jobs", headers=actuary, data={"market": "IN", "mode": "IN_CLINICAL_NSS"},
                             files={"file": ("gmc.csv", data, "text/csv")})).json()
    ind = await _champion(client, actuary, "IN_CLINICAL_NSS")
    r = await client.post(f"/api/v1/governance/drift/{ind['id']}/run", headers=actuary, json={"batch_job_id": job["id"]})
    assert r.status_code == 200 and r.json()["source"] == "BATCH_JOB" and r.json()["features"]
    us = await _champion(client, actuary, "US_CLINICAL_MEPS")
    cross = await client.post(f"/api/v1/governance/drift/{us['id']}/run", headers=actuary, json={"batch_job_id": job["id"]})
    assert cross.status_code == 422
    missing = await client.post(f"/api/v1/governance/drift/{ind['id']}/run", headers=actuary,
                                json={"batch_job_id": "00000000-0000-0000-0000-000000000000"})
    assert missing.status_code == 404


def test_drift_engine_units() -> None:
    assert drift.psi([0.5, 0.5], [0.5, 0.5]) == 0.0
    assert drift.status_for(0.25) == "DRIFT" and drift.status_for(0.15) == "WARN" and drift.status_for(0.01) == "STABLE"
    ref = {"sex": {"kind": "categorical", "probs": {"female": 0.5, "male": 0.5}},
           "smoker": {"kind": "categorical", "probs": {"false": 0.9, "true": 0.1}},
           "age": {"kind": "numeric", "edges": [0, 50, 100], "probs": [0.5, 0.5]}}
    df = pd.DataFrame({"sex": ["female"] * 90 + ["male"] * 10, "smoker": [True] * 50 + [False] * 50,
                       "age": [10] * 100})
    out = drift.local_compute_drift(ref, df)
    assert out["overall_status"] == "DRIFT" and out["n_rows"] == 100
    assert {r["feature"] for r in out["features"]} == {"sex", "smoker", "age"}
    frame = drift.reference_frame("IN_CLINICAL_NSS", {}, n=50)
    assert len(frame) == 50 and set(frame.columns) >= {"age", "city_tier", "diabetes"}
    shifted = drift.local_synthetic_shift(frame, "IN_CLINICAL_NSS")
    assert shifted["age"].mean() > frame["age"].mean()


def test_ae_status_thresholds() -> None:
    assert ae_status(1.0) == "PASS" and ae_status(1.12) == "WARN" and ae_status(0.8) == "FAIL" and ae_status(None) == "WARN"
    assert overall([{"status": "PASS"}, {"status": "FAIL"}]) == "FAIL"
    assert overall([{"status": "PASS"}]) == "PASS"
