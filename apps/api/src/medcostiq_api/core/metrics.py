"""Prometheus metrics (module-level singletons so repeated app creation in tests is safe)."""

from __future__ import annotations

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

HTTP_REQUESTS = Counter(
    "medcostiq_http_requests_total", "HTTP requests", ["method", "route", "status"]
)
HTTP_LATENCY = Histogram(
    "medcostiq_http_request_duration_seconds",
    "HTTP request latency",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.15, 0.25, 0.5, 1.0, 2.5, 5.0),
)
PREDICTIONS = Counter("medcostiq_predictions_total", "Model predictions served", ["market", "mode", "kind"])
PREDICTION_LATENCY = Histogram(
    "medcostiq_prediction_duration_seconds",
    "Model inference latency",
    ["market", "mode"],
    buckets=(0.002, 0.005, 0.01, 0.025, 0.05, 0.1, 0.15, 0.25, 0.5, 1.0),
)
BATCH_ROWS = Counter("medcostiq_batch_rows_scored_total", "Census rows scored by batch jobs", ["market", "mode"])
BATCH_JOBS = Counter("medcostiq_batch_jobs_total", "Batch jobs by terminal status", ["market", "status"])
COPILOT_REQUESTS = Counter("medcostiq_copilot_requests_total", "Copilot requests", ["market", "provider"])


def render_metrics() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST
