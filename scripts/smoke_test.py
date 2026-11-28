"""End-to-end smoke test against a running MedCostIQ stack (docker compose up).

    python scripts/smoke_test.py [--api http://localhost:8000] [--web http://localhost:3000]

Exercises both markets end-to-end: estimates (4 modes), market isolation, counterfactuals, plan optimisation
(US ACA + India IRDAI incl. super top-up), room-rent simulator, PM-JAY lookup, async batch scoring via the ARQ
worker with SSE progress (US employer census + India GMC census), exports, governance PDF, drift, copilot, admin.
Exits non-zero on the first failed check.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "data" / "fixtures"
PASSWORD = "MedCostIQ!2026"
results: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    results.append((name, bool(cond), detail))
    mark = "PASS" if cond else "FAIL"
    print(f"[{mark}] {name}" + (f" - {detail}" if detail else ""))
    if not cond:
        summary()
        sys.exit(1)


def summary() -> None:
    ok = sum(1 for _, c, _ in results if c)
    print(f"\n{ok}/{len(results)} checks passed")


def login(c: httpx.Client, email: str) -> dict[str, str]:
    r = c.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    check(f"login {email}", r.status_code == 200, str(r.status_code))
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def wait_batch(c: httpx.Client, h: dict, job_id: str, timeout: float = 180) -> dict:
    # consume the SSE stream until `done` (proves the worker publishes progress), then fetch the job
    events = 0
    try:
        with c.stream("GET", f"/api/v1/batch/jobs/{job_id}/events", headers=h, timeout=timeout) as s:
            for line in s.iter_lines():
                if line.startswith("event:"):
                    events += 1
                    if "done" in line or "error" in line:
                        break
    except httpx.HTTPError as exc:
        print(f"  (SSE stream ended: {exc})")
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = c.get(f"/api/v1/batch/jobs/{job_id}", headers=h).json()
        if job["status"] in ("COMPLETED", "FAILED"):
            job["_sse_events"] = events
            return job
        time.sleep(1)
    raise TimeoutError(job_id)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--web", default="http://localhost:3000")
    a = ap.parse_args()
    c = httpx.Client(base_url=a.api, timeout=60)

    r = c.get("/api/v1/health/ready")
    check("health/ready", r.status_code == 200, r.text[:200])
    check("health/live", c.get("/api/v1/health/live").status_code == 200)
    r = c.get("/api/v1/health/ready")
    check("security headers", r.headers.get("x-frame-options") == "DENY"
          and r.headers.get("x-content-type-options") == "nosniff" and "x-request-id" in r.headers)

    modes = {m: c.get("/api/v1/meta/modes", params={"market": m}).json() for m in ("US", "IN")}
    check("meta/modes per market", {x["mode"] for x in modes["US"]} == {"US_BENCHMARK_6F", "US_CLINICAL_MEPS"}
          and {x["mode"] for x in modes["IN"]} == {"IN_BENCHMARK_10F", "IN_CLINICAL_NSS"})

    samples = {
        "US_BENCHMARK_6F": {"age": 30, "sex": "male", "bmi": 29.0, "children": 2, "smoker": True, "region": "southeast"},
        "US_CLINICAL_MEPS": {"age": 52, "sex": "female", "bmi": 31.5, "diabetes": True, "hypertension": True},
        "IN_BENCHMARK_10F": {"age": 45, "height_cm": 165, "weight_kg": 82, "diabetes": True},
        "IN_CLINICAL_NSS": {"age": 62, "city_tier": "ZONE_1", "hospital_preference": "CORPORATE_TIER1",
                            "diabetes": True, "hypertension": True},
    }
    est = {}
    for mode, inputs in samples.items():
        market = mode[:2]
        r = c.post("/api/v1/predictions/estimate", json={"market": market, "mode": mode, "inputs": inputs})
        ok = r.status_code == 200
        body = r.json() if ok else {}
        est[mode] = body
        shap_ok = ok and abs(body["shap"]["base_value"] + sum(x["contribution"] for x in body["shap"]["contributions"])
                             - body["expected_cost"]) < 1e-2
        check(f"estimate {mode}", ok and body["currency"] == ("USD" if market == "US" else "INR") and shap_ok,
              f"{body.get('currency')} {body.get('expected_cost')} P90={body.get('quantiles', {}).get('p90')}")

    r = c.post("/api/v1/predictions/estimate", json={"market": "US", "mode": "IN_CLINICAL_NSS", "inputs": {}})
    check("market/mode mismatch -> 422 problem+json", r.status_code == 422
          and r.headers.get("content-type", "").startswith("application/problem+json"))

    r = c.post("/api/v1/predictions/counterfactuals",
               json={"market": "US", "mode": "US_CLINICAL_MEPS", "inputs": {**samples["US_CLINICAL_MEPS"], "smoker": True}})
    check("counterfactuals US", r.status_code == 200 and len(r.json()["scenarios"]) >= 1)

    q = est["US_CLINICAL_MEPS"]["quantiles"]
    spend = {"expected": est["US_CLINICAL_MEPS"]["expected_cost"], "p50": q["p50"], "p80": q["p80"], "p90": q["p90"]}
    r = c.post("/api/v1/plans/optimize", json={"market": "US", "region": "TX", "age": 52, "spend": spend,
                                               "us": {"hsa_contribution": 3000, "marginal_tax_rate": 0.22}})
    body = r.json() if r.status_code == 200 else {}
    check("plans/optimize US (TX)", r.status_code == 200 and len(body.get("plans", [])) > 0
          and len(body["plans"][0]["curve"]) == 25, f"best={body.get('best')}")

    qi = est["IN_CLINICAL_NSS"]["quantiles"]
    spend_in = {"expected": est["IN_CLINICAL_NSS"]["expected_cost"], "p50": qi["p50"], "p80": qi["p80"], "p90": qi["p90"]}
    r = c.post("/api/v1/plans/optimize", json={"market": "IN", "region": "ZONE_1", "age": 62, "spend": spend_in,
                                               "in": {"include_topups": True, "room_rent_per_day": 9000,
                                                      "sec80d": {"enabled": True, "marginal_tax_rate": 0.3}}})
    body = r.json() if r.status_code == 200 else {}
    check("plans/optimize IN (ZONE_1, top-ups, 80D)", r.status_code == 200 and len(body.get("plans", [])) > 0,
          f"plans={len(body.get('plans', []))} bundles={len(body.get('bundles', []))}")

    r = c.post("/api/v1/plans/india/room-rent-sim", json={"hospital_bill": 400000, "sum_insured": 500000,
                                                          "room_rent_rule": "PCT_SI_1", "availed_room_rent_per_day": 10000})
    body = r.json() if r.status_code == 200 else {}
    check("room-rent sim rho=0.5", r.status_code == 200 and abs(body.get("rho", 0) - 0.5) < 1e-9,
          f"penalty={body.get('proportionate_deduction_penalty_inr')}")
    r = c.get("/api/v1/plans/india/procedures", params={"q": "cataract", "city_tier": "ZONE_1"})
    check("PM-JAY procedure lookup", r.status_code == 200 and len(r.json()) > 0)

    r = c.get("/api/v1/batch/jobs")
    check("batch requires auth (401)", r.status_code == 401)
    member = login(c, "member@medcostiq.dev")
    check("member forbidden from batch (403)", c.get("/api/v1/batch/jobs", headers=member).status_code == 403)
    act = login(c, "actuary@medcostiq.dev")
    for market, mode, fname in (("US", "US_CLINICAL_MEPS", "sample_us_employer_census.csv"),
                                ("IN", "IN_CLINICAL_NSS", "sample_in_corporate_gmc_census.csv")):
        with (FIX / fname).open("rb") as fh:
            r = c.post("/api/v1/batch/jobs", headers=act, data={"market": market, "mode": mode},
                       files={"file": (fname, fh, "text/csv")})
        check(f"batch upload {fname}", r.status_code in (200, 201, 202), r.text[:200])
        job = wait_batch(c, act, r.json()["id"])
        summ = job.get("cohort_summary") or {}
        check(f"batch {market} completed via worker + SSE", job["status"] == "COMPLETED" and job["processed_rows"] == 500
              and job["_sse_events"] > 0, f"sse_events={job['_sse_events']} keys={sorted(summ)[:8]}")
        exp = c.get(f"/api/v1/batch/jobs/{job['id']}/export.csv", headers=act)
        check(f"batch {market} export.csv", exp.status_code == 200 and exp.text.count("\n") >= 500)
        payload = {"attachment_point": 50000} if market == "US" else {"buffer_pct": 0.1, "topup_sum_insured": 1000000}
        r = c.post(f"/api/v1/batch/jobs/{job['id']}/stop-loss", headers=act, json=payload)
        check(f"batch {market} stop-loss / buffer", r.status_code == 200, r.text[:160])

    for market in ("US", "IN"):
        models = c.get("/api/v1/models", params={"market": market}, headers=act).json()
        champs = [m for m in models if m["status"] == "CHAMPION"]
        check(f"model registry {market}", len(champs) == 2 and all(m["market"] == market for m in models))
        bench = c.get("/api/v1/models/benchmarks", params={"market": market}, headers=act)
        check(f"benchmarks {market}", bench.status_code == 200)
        mid = champs[0]["id"]
        fair = c.get(f"/api/v1/governance/fairness/{mid}", headers=act)
        check(f"fairness {market}", fair.status_code == 200)
        pdf = c.get(f"/api/v1/governance/fairness/{mid}/card.pdf", headers=act)
        check(f"governance card PDF {market}", pdf.status_code == 200 and pdf.content[:4] == b"%PDF",
              f"{len(pdf.content):,} bytes")
        drift = c.post(f"/api/v1/governance/drift/{mid}/run", headers=act, json={"synthetic_shift": True})
        dj = drift.json() if drift.status_code == 200 else {}
        check(f"drift synthetic shift {market} (PSI>0.20)", drift.status_code == 200 and dj.get("max_psi", 0) > 0.20,
              f"max_psi={dj.get('max_psi')}")

    for market, mode in (("US", "US_CLINICAL_MEPS"), ("IN", "IN_CLINICAL_NSS")):
        r = c.post("/api/v1/copilot/explain", json={"market": market, "question": "What drives my cost and which plan?",
                                                    "context": {"prediction": est[mode]}})
        check(f"copilot {market}", r.status_code == 200 and len(r.json().get("answer", "")) > 40)

    admin = login(c, "admin@medcostiq.dev")
    check("admin audit log", c.get("/api/v1/admin/audit-logs", headers=admin).status_code == 200)
    check("admin users", c.get("/api/v1/admin/users", headers=admin).status_code == 200)
    m = c.get("/metrics")
    if m.status_code != 200:
        m = c.get("/api/v1/metrics")
    check("prometheus metrics", m.status_code == 200 and "medcostiq" in m.text)

    if a.web:
        w = httpx.Client(base_url=a.web, timeout=60)
        check("web /", w.get("/").status_code == 200)
        check("web -> api proxy", w.get("/api/v1/health/live").status_code == 200)
        for path in ("/estimator", "/plans", "/simulator", "/scenarios", "/login"):
            check(f"web {path}", w.get(path).status_code == 200)
    summary()
    print(json.dumps({"passed": sum(1 for _, ok, _ in results if ok), "total": len(results)}))


if __name__ == "__main__":
    main()
