"""The real ARQ worker against real PostgreSQL and Redis (``pytest -m postgres``): upload, queue, score, read back."""

from __future__ import annotations

import os
import signal
from pathlib import Path
from typing import Any

import httpx
import pytest
from arq.connections import RedisSettings
from arq.worker import Worker

from conftest import FIXTURES, login, make_settings
from fakes import FakeRegistry
from medcostiq_api import worker as worker_module
from medcostiq_api.main import create_app
from medcostiq_api.modules.predictions.model_service import ModelService


@pytest.mark.postgres
async def test_arq_worker_scores_an_uploaded_census(tmp_path: Path, pg_url: str, pg_redis: Any, registry: FakeRegistry,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    settings = make_settings(tmp_path, tmp_path / "unused.db", database_url=pg_url, batch_inline=False,
                             redis_url=os.environ["TEST_REDIS_URL"], redis_required=True)
    app = create_app(settings, registry=registry)
    async with app.router.lifespan_context(app):
        assert app.state.arq is not None  # jobs are queued, not scored in the API process
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            headers = await login(client, "actuary@medcostiq.dev")
            census = (FIXTURES / "sample_us_employer_census.csv").read_bytes()
            r = await client.post("/api/v1/batch/jobs", headers=headers, files={"file": ("c.csv", census, "text/csv")},
                                  data={"market": "US", "mode": "US_CLINICAL_MEPS"})
            assert r.status_code == 202, r.text
            url = f"/api/v1/batch/jobs/{r.json()['id']}"
            assert (await client.get(url, headers=headers)).json()["status"] == "QUEUED"

            if not hasattr(signal, "SIGUSR1"):  # arq's close() names it even when it handles no signals (Windows)
                monkeypatch.setattr(signal, "SIGUSR1", signal.SIGTERM, raising=False)
            # the production worker functions and start-up hooks, with this test's settings and stand-in models
            monkeypatch.setattr(worker_module, "get_settings", lambda: settings)
            monkeypatch.setattr(worker_module, "ModelService", lambda path: ModelService(path, registry=registry))
            worker = Worker(functions=worker_module.WorkerSettings.functions, burst=True, poll_delay=0.1,
                            redis_settings=RedisSettings.from_dsn(settings.redis_url), handle_signals=False,
                            on_startup=worker_module.startup, on_shutdown=worker_module.shutdown)
            try:
                await worker.async_run()
            finally:
                await worker.close()
            job = (await client.get(url, headers=headers)).json()
            assert job["status"] == "COMPLETED" and job["cohort_summary"]["members"] == 500, job
            assert worker.jobs_complete == 1 and worker.jobs_failed == 0
