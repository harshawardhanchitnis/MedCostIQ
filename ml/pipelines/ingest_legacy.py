"""US-3: legacy ``insurance.csv`` (Brett Lantz / Kaggle "Medical Cost Personal Datasets").

Reads the byte-for-byte preserved ``legacy/insurance.csv``, removes the single exact duplicate row
(1,338 -> 1,337) and writes ``data/fixtures/us_legacy_clean.parquet``.

    python -m pipelines.ingest_legacy            # from ml/
"""

from __future__ import annotations

import pandas as pd

from medcostiq_ml.contracts import LEGACY_SCHEMA
from pipelines._common import FIXTURES_DIR, LEGACY_DIR, LICENCES, PipelineResult, base_parser, timed, write_parquet

OUTPUT = FIXTURES_DIR / "us_legacy_clean.parquet"


def load_raw(path=None) -> pd.DataFrame:
    path = path or (LEGACY_DIR / "insurance.csv")
    return pd.read_csv(path)


def clean(raw: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    df = raw.copy()
    df.columns = [c.strip().lower() for c in df.columns]
    before = len(df)
    df = df.drop_duplicates(keep="first").reset_index(drop=True)
    removed = before - len(df)
    df["sex"] = df["sex"].str.strip().str.lower()
    df["region"] = df["region"].str.strip().str.lower()
    df["smoker"] = df["smoker"].str.strip().str.lower().map({"yes": True, "no": False}).astype(bool)
    df["age"] = df["age"].astype("int64")
    df["children"] = df["children"].astype("int64")
    df["bmi"] = df["bmi"].astype("float64")
    df["charges"] = df["charges"].astype("float64")
    return LEGACY_SCHEMA.validate(df), removed


def run(source: str = "fixtures", input_dir=None, output_dir=None) -> PipelineResult:
    """Clean the legacy file into ``output_dir`` (default: the committed ``data/fixtures`` copy)."""
    raw_path = (input_dir / "insurance.csv") if input_dir else LEGACY_DIR / "insurance.csv"
    df, removed = clean(load_raw(raw_path))
    out = write_parquet(
        df, (output_dir / OUTPUT.name) if output_dir else OUTPUT, licence=LICENCES["legacy_insurance"], provenance="PUBLIC_DATASET",
        source="legacy/insurance.csv (Brett Lantz, Machine Learning with R; Kaggle 'Medical Cost Personal Datasets')",
        notes=f"exact duplicate rows removed: {removed}", inputs=[raw_path],
        extra={"duplicates_removed": removed, "rows_raw": int(len(df) + removed)},
    )
    return PipelineResult("ingest_legacy", out, len(df), "PUBLIC_DATASET", 0.0, {"duplicates_removed": removed})


def main() -> None:
    args = base_parser(__doc__ or "").parse_args()
    timed("ingest_legacy", lambda: run(args.source, args.input_dir, args.output_dir))


if __name__ == "__main__":
    main()
