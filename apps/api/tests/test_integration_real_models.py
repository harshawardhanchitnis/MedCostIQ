"""Integration tests against the real trained bundles in ml/artifacts (skipped when artifacts are absent)."""

from __future__ import annotations

import io
import shutil
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import fakeredis
import httpx
import numpy as np
import pandas as pd
import pytest

from conftest import FIXTURES, login, make_settings
from medcostiq_api.core.config import REPO_ROOT
from medcostiq_api.main import create_app
from medcostiq_api.seed import load_registry_rows, seed_models

ARTIFACTS = REPO_ROOT / "ml" / "artifacts"
pytestmark = pytest.mark.skipif(not (ARTIFACTS / "registry.json").exists(), reason="trained artifacts not present")


def _champion_ready(mode: str) -> bool:
    """True when the registry champion's artifact for ``mode`` exists on disk (it may be mid-retrain)."""
    if not (ARTIFACTS / "registry.json").exists():
        return False
    rows = [r for r in load_registry_rows(ARTIFACTS) if r["mode"] == mode and r["status"] == "CHAMPION"]
    return bool(rows) and (ARTIFACTS / rows[0]["artifact_path"]).exists() and (ARTIFACTS / mode / "shared.joblib").exists()


def needs(mode: str) -> pytest.MarkDecorator:
    return pytest.mark.skipif(not _champion_ready(mode), reason=f"{mode} champion artifact not present")


@pytest.fixture
async def real_client(tmp_path: Path, template_db: Path) -> AsyncIterator[httpx.AsyncClient]:
    db = tmp_path / "real.db"
    shutil.copy(template_db, db)
    s = make_settings(tmp_path, db, artifacts_dir=ARTIFACTS)
    app = create_app(s, redis=fakeredis.FakeAsyncRedis(decode_responses=True))
    async with app.router.lifespan_context(app):
        from sqlalchemy import delete

        from medcostiq_api.db.models import FairnessAudit, ModelVersion

        async with app.state.sessionmaker() as session:  # replace fake registry rows by the real registry
            await session.execute(delete(FairnessAudit))
            await session.execute(delete(ModelVersion))
            await session.commit()
            await seed_models(session, load_registry_rows(ARTIFACTS))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            yield c


CASES = [
    pytest.param("US", "US_BENCHMARK_6F", {"age": 30, "sex": "male", "bmi": 29.0, "children": 2, "smoker": True,
                                           "region": "southeast"}, "USD", marks=needs("US_BENCHMARK_6F")),
    pytest.param("US", "US_CLINICAL_MEPS", {"age": 58, "sex": "female", "bmi": 34.0, "diabetes": True,
                                            "hypertension": True}, "USD", marks=needs("US_CLINICAL_MEPS")),
    pytest.param("IN", "IN_BENCHMARK_10F", {"age": 45, "height_cm": 170, "weight_kg": 82, "diabetes": True}, "INR",
                 marks=needs("IN_BENCHMARK_10F")),
    pytest.param("IN", "IN_CLINICAL_NSS", {"age": 62, "city_tier": "ZONE_1", "hospital_preference": "CORPORATE_TIER1",
                                           "diabetes": True, "hypertension": True}, "INR", marks=needs("IN_CLINICAL_NSS")),
]


@pytest.mark.parametrize(("market", "mode", "inputs", "currency"), CASES)
async def test_real_estimates_shap_additivity(real_client: httpx.AsyncClient, market: str, mode: str,
                                              inputs: dict[str, Any], currency: str) -> None:
    r = await real_client.post("/api/v1/predictions/estimate", json={"market": market, "mode": mode, "inputs": inputs})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["currency"] == currency and b["model_version"]["id"]
    q = b["quantiles"]
    assert q["p10"] <= q["p50"] <= q["p80"] <= q["p90"]
    total = b["shap"]["base_value"] + sum(c["contribution"] for c in b["shap"]["contributions"])
    assert abs(total - b["expected_cost"]) < 1e-2


@needs("US_BENCHMARK_6F")
async def test_real_estimate_latency_p95(real_client: httpx.AsyncClient) -> None:
    base = {"sex": "female", "bmi": 28.0, "children": 1, "smoker": False, "region": "southwest"}
    body = {"market": "US", "mode": "US_BENCHMARK_6F", "inputs": {"age": 40, **base}, "explain": False}
    await real_client.post("/api/v1/predictions/estimate", json=body)
    times = []
    for i in range(25):
        body["inputs"] = {"age": 20 + i, **base}
        t0 = time.perf_counter()
        assert (await real_client.post("/api/v1/predictions/estimate", json=body)).status_code == 200
        times.append(time.perf_counter() - t0)
    p95 = float(np.quantile(times, 0.95))
    print(f"\nUS_BENCHMARK_6F estimate (explain=false) in-process p95 = {p95 * 1000:.1f} ms")
    assert p95 < 1.0


@pytest.mark.parametrize(("market", "mode", "fname"), [
    pytest.param("US", "US_CLINICAL_MEPS", "sample_us_employer_census.csv", marks=needs("US_CLINICAL_MEPS")),
    pytest.param("IN", "IN_CLINICAL_NSS", "sample_in_corporate_gmc_census.csv", marks=needs("IN_CLINICAL_NSS")),
])
async def test_real_batch_census(real_client: httpx.AsyncClient, market: str, mode: str, fname: str) -> None:
    hdr = await login(real_client, "actuary@medcostiq.dev")
    data = (FIXTURES / fname).read_bytes()
    r = await real_client.post("/api/v1/batch/jobs", headers=hdr, data={"market": market, "mode": mode},
                               files={"file": (fname, data, "text/csv")})
    assert r.status_code == 202, r.text
    job = (await real_client.get(f"/api/v1/batch/jobs/{r.json()['id']}", headers=hdr)).json()
    assert job["status"] == "COMPLETED", job
    s = job["cohort_summary"]
    assert s["members"] == 500 and s["pmpm"] > 0 and s["total_expected"] > 0
    ev = await real_client.get(f"/api/v1/batch/jobs/{job['id']}/events", headers=hdr)
    assert "event: done" in ev.text
    out = pd.read_csv(io.BytesIO((await real_client.get(f"/api/v1/batch/jobs/{job['id']}/export.csv", headers=hdr)).content))
    assert len(out) == 500
    if market == "IN":
        assert s["gmc"]["gst_rate"] == 0.18
    else:
        assert s["stop_loss"]["expected_excess_claims"] >= 0


@pytest.mark.parametrize("mode", [pytest.param(m, marks=needs(m)) for m in
                                  ("US_BENCHMARK_6F", "US_CLINICAL_MEPS", "IN_BENCHMARK_10F", "IN_CLINICAL_NSS")])
async def test_real_drift_and_governance(real_client: httpx.AsyncClient, mode: str) -> None:
    hdr = await login(real_client, "actuary@medcostiq.dev")
    rows = (await real_client.get("/api/v1/models", headers=hdr)).json()
    champ = next(r for r in rows if r["mode"] == mode and r["status"] == "CHAMPION")
    d = (await real_client.post(f"/api/v1/governance/drift/{champ['id']}/run", headers=hdr,
                                json={"synthetic_shift": True})).json()
    assert d["max_psi"] > 0.20, d
    card = await real_client.get(f"/api/v1/governance/fairness/{champ['id']}/card.pdf", headers=hdr)
    assert card.content.startswith(b"%PDF")
    fair = (await real_client.get(f"/api/v1/governance/fairness/{champ['id']}", headers=hdr)).json()
    assert fair["rows"]
