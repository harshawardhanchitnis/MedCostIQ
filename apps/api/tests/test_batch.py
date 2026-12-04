from __future__ import annotations

import io
import json

import httpx
import numpy as np
import pandas as pd
import pytest

from conftest import FIXTURES
from medcostiq_api.modules.batch import analytics
from medcostiq_api.modules.batch.processing import coerce_rows

BOTH_DATABASES = True  # see conftest.pytest_generate_tests


def csv_bytes(df: pd.DataFrame) -> bytes:
    return df.to_csv(index=False).encode()


async def upload(client: httpx.AsyncClient, headers: dict[str, str], data: bytes, market: str, mode: str,
                 name: str = "census.csv") -> httpx.Response:
    return await client.post("/api/v1/batch/jobs", headers=headers, data={"market": market, "mode": mode},
                             files={"file": (name, data, "text/csv")})


async def test_us_employer_census_end_to_end(client: httpx.AsyncClient, actuary: dict[str, str]) -> None:
    data = (FIXTURES / "sample_us_employer_census.csv").read_bytes()
    r = await upload(client, actuary, data, "US", "US_CLINICAL_MEPS")
    assert r.status_code == 202, r.text
    job_id = r.json()["id"]
    job = (await client.get(f"/api/v1/batch/jobs/{job_id}", headers=actuary)).json()
    assert job["status"] == "COMPLETED", job
    s = job["cohort_summary"]
    assert s["members"] == 500 and s["currency"] == "USD"
    assert s["pmpm"] == pytest.approx(s["total_expected"] / 500 / 12, rel=1e-6)
    assert s["pepy"] == pytest.approx(s["total_expected"] / s["employees"], rel=1e-6)
    assert 0 < s["top5_share"] < 1 and len(s["lorenz"]) == 21
    assert s["stop_loss"]["attachment_point"] == 50000
    assert set(s["service_totals"]) == {"rx", "outpatient", "er", "inpatient", "other"}
    events = await client.get(f"/api/v1/batch/jobs/{job_id}/events", headers=actuary)
    assert events.status_code == 200 and events.headers["content-type"].startswith("text/event-stream")
    assert "event: done" in events.text and '"COMPLETED"' in events.text
    qtok = actuary["Authorization"].split()[1]
    ev2 = await client.get(f"/api/v1/batch/jobs/{job_id}/events", params={"access_token": qtok})
    assert ev2.status_code == 401  # tokens in URLs leak into logs: Authorization header only
    exp = await client.get(f"/api/v1/batch/jobs/{job_id}/export.csv", headers=actuary)
    assert exp.status_code == 200
    out = pd.read_csv(io.BytesIO(exp.content))
    assert len(out) == 500 and {"member_id", "expected_cost", "p90", "risk_tier"} <= set(out.columns)
    sl = await client.post(f"/api/v1/batch/jobs/{job_id}/stop-loss", headers=actuary, json={"attachment_point": 25000})
    sl_hi = await client.post(f"/api/v1/batch/jobs/{job_id}/stop-loss", headers=actuary, json={"attachment_point": 150000})
    assert sl.status_code == 200 and sl_hi.status_code == 200
    assert sl.json()["expected_excess_claims"] >= sl_hi.json()["expected_excess_claims"]
    bad = await client.post(f"/api/v1/batch/jobs/{job_id}/stop-loss", headers=actuary, json={"attachment_point": 5})
    assert bad.status_code == 422
    none = await client.post(f"/api/v1/batch/jobs/{job_id}/stop-loss", headers=actuary, json={})
    assert none.status_code == 422
    jobs = (await client.get("/api/v1/batch/jobs", params={"market": "US"}, headers=actuary)).json()
    assert jobs["items"][0]["id"] == job_id and jobs["total"] == 1


async def test_india_gmc_census_end_to_end(client: httpx.AsyncClient, actuary: dict[str, str]) -> None:
    data = (FIXTURES / "sample_in_corporate_gmc_census.csv").read_bytes()
    r = await upload(client, actuary, data, "IN", "IN_CLINICAL_NSS")
    assert r.status_code == 202, r.text
    job = (await client.get(f"/api/v1/batch/jobs/{r.json()['id']}", headers=actuary)).json()
    assert job["status"] == "COMPLETED", job
    gmc = job["cohort_summary"]["gmc"]
    assert gmc["gst_rate"] == 0.18
    assert gmc["gst_amount"] == pytest.approx(gmc["office_premium_ex_gst"] * 0.18, rel=1e-6)
    assert gmc["office_premium_ex_gst"] == pytest.approx(gmc["expected_claims"] / 0.85, rel=1e-6)
    sl = await client.post(f"/api/v1/batch/jobs/{job['id']}/stop-loss", headers=actuary,
                           json={"buffer_pct": 0.2, "topup_sum_insured": 2000000})
    assert sl.status_code == 200 and sl.json()["corporate_buffer_pct"] == 0.2 and sl.json()["currency"] == "INR"
    cross = await client.post(f"/api/v1/batch/jobs/{job['id']}/stop-loss", headers=actuary,
                              json={"attachment_point": 50000})
    assert cross.status_code == 422


async def test_pii_rejected_and_stripped(client: httpx.AsyncClient, actuary: dict[str, str], settings) -> None:
    df = pd.DataFrame({"member_id": ["E1", "E2"], "age": [30, 40], "Full Name": ["A B", "C D"], "Aadhaar": ["1", "2"]})
    r = await upload(client, actuary, csv_bytes(df), "IN", "IN_CLINICAL_NSS")
    assert r.status_code == 422 and r.json()["type"].endswith("pii-rejected")
    cols = {e["column"] for e in r.json()["errors"]}
    assert cols == {"Full Name", "Aadhaar"}
    hidden = pd.DataFrame({"member_id": ["E1"], "age": [30], "ref": ["ABCDE1234F"]})
    r2 = await upload(client, actuary, csv_bytes(hidden), "IN", "IN_CLINICAL_NSS")
    assert r2.status_code == 422 and "PAN" in r2.json()["detail"]
    ssn = pd.DataFrame({"member_id": ["E1"], "age": [30], "tag": ["123-45-6789"]})
    assert (await upload(client, actuary, csv_bytes(ssn), "US", "US_BENCHMARK_6F")).status_code == 422
    settings.pii_policy = "strip"
    r3 = await upload(client, actuary, csv_bytes(df), "IN", "IN_CLINICAL_NSS")
    assert r3.status_code == 202, r3.text
    assert any("Stripped PII" in n for n in r3.json()["upload_notes"])
    exp = await client.get(f"/api/v1/batch/jobs/{r3.json()['id']}/export.csv", headers=actuary)
    assert "Full Name" not in exp.text and "Aadhaar" not in exp.text


async def test_upload_validation_errors(client: httpx.AsyncClient, actuary: dict[str, str], member: dict[str, str]) -> None:
    good = csv_bytes(pd.DataFrame({"age": [30]}))
    assert (await upload(client, member, good, "US", "US_BENCHMARK_6F")).status_code == 403
    assert (await upload(client, actuary, b"", "US", "US_BENCHMARK_6F")).status_code == 422
    assert (await upload(client, actuary, good, "US", "US_BENCHMARK_6F", name="x.xlsx")).status_code == 415
    assert (await upload(client, actuary, csv_bytes(pd.DataFrame({"bmi": [30]})), "US", "US_BENCHMARK_6F")).status_code == 422
    assert (await upload(client, actuary, good, "US", "IN_CLINICAL_NSS")).status_code == 422
    assert (await upload(client, actuary, b"age\n", "US", "US_BENCHMARK_6F")).status_code == 422


async def test_job_fails_on_invalid_rows_and_export_blocked(client: httpx.AsyncClient, actuary: dict[str, str]) -> None:
    bad = csv_bytes(pd.DataFrame({"age": [500] * 20 + [30], "smoker": ["maybe"] * 21}))
    r = await upload(client, actuary, bad, "US", "US_BENCHMARK_6F")
    assert r.status_code == 202
    job = (await client.get(f"/api/v1/batch/jobs/{r.json()['id']}", headers=actuary)).json()
    assert job["status"] == "FAILED" and job["error_message"]
    assert (await client.get(f"/api/v1/batch/jobs/{job['id']}/export.csv", headers=actuary)).status_code == 409
    assert (await client.post(f"/api/v1/batch/jobs/{job['id']}/stop-loss", headers=actuary,
                              json={"attachment_point": 50000})).status_code == 409
    ev = await client.get(f"/api/v1/batch/jobs/{job['id']}/events", headers=actuary)
    assert '"FAILED"' in ev.text


async def test_export_carries_no_uploaded_text(client: httpx.AsyncClient, actuary: dict[str, str]) -> None:
    # member ids are pseudonymised before storage, so no uploaded string (formula or identifier) reaches the export;
    # the formula guard itself is covered in test_analytics_units
    df = pd.DataFrame({"member_id": ["=HYPERLINK(\"http://evil\")", "+1+1", "@SUM(A1)", "-2", "SAFE"],
                       "relationship": ["EMPLOYEE"] * 5, "age": [30, 31, 32, 33, 34]})
    r = await upload(client, actuary, csv_bytes(df), "US", "US_BENCHMARK_6F")
    exp = await client.get(f"/api/v1/batch/jobs/{r.json()['id']}/export.csv", headers=actuary)
    out = pd.read_csv(io.BytesIO(exp.content), dtype=str)
    assert all(m.startswith("M-") for m in out["member_id"]) and out["member_id"].nunique() == 5
    assert not any(tok in exp.text for tok in ("HYPERLINK", "+1+1", "@SUM", "SAFE"))


async def test_templates_and_rbac_on_other_jobs(client: httpx.AsyncClient, actuary: dict[str, str],
                                                admin: dict[str, str]) -> None:
    us = await client.get("/api/v1/batch/templates/US", headers=actuary)
    assert us.status_code == 200 and us.text.startswith("member_id,relationship,age")
    r = await upload(client, actuary, csv_bytes(pd.DataFrame({"age": [30, 40]})), "US", "US_BENCHMARK_6F")
    jid = r.json()["id"]
    assert (await client.get(f"/api/v1/batch/jobs/{jid}", headers=admin)).status_code == 200
    from conftest import login
    from test_review_batch import _second_actuary

    other = await _second_actuary(client, admin)
    assert (await client.get(f"/api/v1/batch/jobs/{jid}", headers=other)).status_code == 404
    member = await login(client, "member@medcostiq.dev")
    assert (await client.get(f"/api/v1/batch/jobs/{jid}/events", headers=member)).status_code == 403
    assert (await client.get(f"/api/v1/batch/jobs/{jid}/events")).status_code == 401


def test_analytics_units() -> None:
    assert analytics.sanitize_cell("=1+2") == "'=1+2"
    assert analytics.sanitize_cell("\tcmd") == "'\tcmd"
    for cell in ('=HYPERLINK("http://evil")', "+1+1", "@SUM(A1)", "-2", " =1+1", "\n=1+1"):
        assert analytics.sanitize_cell(cell) == "'" + cell
    assert analytics.sanitize_frame(pd.DataFrame({"=x": ["@y", "ok"]})).to_dict(orient="list") == {"'=x": ["'@y", "ok"]}
    assert analytics.sanitize_cell(-5) == -5
    assert analytics.sanitize_cell("ok") == "ok"
    costs = np.array([1.0] * 95 + [100.0] * 5)
    assert analytics.top_share(costs) == pytest.approx(500 / 595)
    lor = analytics.lorenz_points(costs)
    assert lor[0]["cost_share"] == 0 and lor[-1]["cost_share"] == pytest.approx(1.0)
    assert analytics.lorenz_points(np.array([]))[-1]["cost_share"] == 1.0
    assert analytics.top_share(np.array([])) == 0.0
    assert analytics.gini(np.ones(10)) == pytest.approx(0.0, abs=1e-9)
    assert analytics.gini(np.array([0.0] * 9 + [1.0])) == pytest.approx(0.9)
    assert analytics.gini(np.array([])) == 0.0
    assert analytics.detect_pii_columns(["DOB", "Phone Number", "age", "e-mail"]) == ["DOB", "Phone Number", "e-mail"]
    df = analytics.read_csv_bytes("age,é\n30,x\n".encode("latin-1"))
    assert list(df.columns) == ["age", "é"]


def test_coerce_rows_errors_and_relationships() -> None:
    df = pd.DataFrame({"age": ["30", "200", "45"], "relationship": ["spouse", "child", "alien"], "smoker": ["yes", "no", "no"]})
    feats, ids, errors = coerce_rows(df, "US_BENCHMARK_6F")
    assert len(feats) == 2 and len(errors) == 1 and errors[0]["row"] == 3
    assert list(ids["relationship"]) == ["SPOUSE", "OTHER"]
    assert bool(feats.iloc[0]["smoker"]) is True
    assert json.loads(json.dumps(errors))
