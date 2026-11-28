"""Shared helpers for MedCostIQ ETL pipelines.

Every pipeline supports two sources:

* ``--source live`` / ``--input-dir``: ingest official/public files downloaded to ``data/raw/``.
* ``--source fixtures``: copy/validate the compact committed fixtures in ``data/fixtures/``
  so CI and Docker work fully offline.

Every output parquet gets a ``<name>.provenance.json`` sidecar describing exactly where the rows came from.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
FIXTURES_DIR = DATA_DIR / "fixtures"
PROCESSED_DIR = DATA_DIR / "processed"
LEGACY_DIR = REPO_ROOT / "legacy"

PROVENANCE_VALUES = ("LIVE_OFFICIAL", "OFFICIAL_SAMPLE", "PUBLIC_DATASET", "CALIBRATED_FIXTURE")


@dataclass
class PipelineResult:
    name: str
    output: Path
    rows: int
    provenance: str
    seconds: float
    extra: dict[str, Any]


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(chunk):
            h.update(block)
    return h.hexdigest()


def write_parquet(df: pd.DataFrame, path: Path, *, provenance: str, source: str, notes: str = "",
                  inputs: list[Path] | None = None, extra: dict[str, Any] | None = None) -> Path:
    if provenance not in PROVENANCE_VALUES:
        raise ValueError(f"invalid provenance {provenance!r}")
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False)
    meta = {
        "dataset": path.stem,
        "rows": int(len(df)),
        "columns": list(map(str, df.columns)),
        "data_provenance": provenance,
        "source": source,
        "notes": notes,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "inputs": [{"file": p.name, "sha256": sha256_file(p)} for p in (inputs or []) if p.exists()],
    }
    if extra:
        meta.update(extra)
    path.with_suffix(".provenance.json").write_text(json.dumps(meta, indent=2, default=str), encoding="utf-8")
    return path


def read_provenance(path: Path) -> dict[str, Any]:
    side = path.with_suffix(".provenance.json")
    if side.exists():
        return json.loads(side.read_text(encoding="utf-8"))
    return {}


def base_parser(description: str) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=description)
    p.add_argument("--source", choices=("live", "fixtures"), default="fixtures",
                   help="live = ingest downloaded official files; fixtures = use committed offline fixtures")
    p.add_argument("--input-dir", type=Path, default=None, help="directory holding downloaded source files")
    p.add_argument("--output-dir", type=Path, default=PROCESSED_DIR, help="where processed parquet is written")
    return p


def timed(name: str, fn: Callable[[], PipelineResult]) -> PipelineResult:
    t0 = time.perf_counter()
    res = fn()
    res.seconds = round(time.perf_counter() - t0, 3)
    try:
        shown = res.output.relative_to(REPO_ROOT)
    except ValueError:
        shown = res.output
    print(f"[{name}] {res.rows:,} rows -> {shown} "
          f"({res.provenance}, {res.seconds:.2f}s)")
    return res
