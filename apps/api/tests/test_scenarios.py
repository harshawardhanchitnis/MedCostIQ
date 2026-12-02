from __future__ import annotations

import httpx


async def test_scenario_crud_and_pdf(client: httpx.AsyncClient, member: dict[str, str], actuary: dict[str, str],
                                     admin: dict[str, str]) -> None:
    body = {"name": "Family plan 2026", "market": "IN", "mode": "IN_CLINICAL_NSS",
            "inputs": {"age": 40, "city_tier": "ZONE_1", "diabetes": True},
            "members": [{"relationship": "SPOUSE", "name": "A", "inputs": {"age": 38}},
                        {"relationship": "PARENT", "inputs": {"age": 66}}], "notes": "test"}
    r = await client.post("/api/v1/scenarios", json=body, headers=member)
    assert r.status_code == 201, r.text
    sc = r.json()
    assert sc["currency"] == "INR" and len(sc["members"]) == 2
    assert sc["latest_prediction"] and sc["latest_prediction"]["expected_cost"] > 0
    sid = sc["id"]
    lst = (await client.get("/api/v1/scenarios", headers=member)).json()
    assert [s["id"] for s in lst["items"]] == [sid] and lst["total"] == 1
    assert lst["items"][0]["latest_prediction"]["expected_cost"] == sc["latest_prediction"]["expected_cost"]
    assert (await client.get("/api/v1/scenarios", params={"market": "US"}, headers=member)).json()["items"] == []
    got = await client.get(f"/api/v1/scenarios/{sid}", headers=member)
    assert got.status_code == 200 and got.json()["name"] == "Family plan 2026"
    assert (await client.get(f"/api/v1/scenarios/{sid}", headers=actuary)).status_code == 404
    assert (await client.get(f"/api/v1/scenarios/{sid}", headers=admin)).status_code == 200
    pdf = await client.get(f"/api/v1/scenarios/{sid}/report.pdf", headers=member)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["x-pdf-engine"] in {"weasyprint", "fpdf2"}
    dl = await client.delete(f"/api/v1/scenarios/{sid}", headers=member)
    assert dl.status_code == 204
    assert (await client.get(f"/api/v1/scenarios/{sid}", headers=member)).status_code == 404
    logs = (await client.get("/api/v1/admin/audit-logs", params={"q": sid}, headers=admin)).json()["items"]
    assert {i["action"] for i in logs} == {"scenario.create", "scenario.delete"}


async def test_scenario_us_pdf_and_validation(client: httpx.AsyncClient, member: dict[str, str]) -> None:
    r = await client.post("/api/v1/scenarios", headers=member, json={
        "name": "US smoker", "market": "US", "mode": "US_BENCHMARK_6F", "inputs": {"age": 50, "smoker": True}})
    assert r.status_code == 201
    pdf = await client.get(f"/api/v1/scenarios/{r.json()['id']}/report.pdf", headers=member)
    assert pdf.content[:4] == b"%PDF"
    bad = await client.post("/api/v1/scenarios", headers=member, json={
        "name": "x", "market": "US", "mode": "US_BENCHMARK_6F", "inputs": {"bmi": 999}})
    assert bad.status_code == 422
    mismatch = await client.post("/api/v1/scenarios", headers=member, json={
        "name": "x", "market": "US", "currency": "INR", "mode": "US_BENCHMARK_6F", "inputs": {}})
    assert mismatch.status_code == 422
    assert (await client.get("/api/v1/scenarios")).status_code == 401
