"""IN-3: Kaggle "Medical Insurance Premium Prediction" (``Medicalpremium.csv``, 986 Indian policy holders, INR).

The original Kaggle download requires a (free) Kaggle login, so the pipeline accepts ``--input-csv``.
The copy used to build the committed fixture was retrieved from three independent public GitHub mirrors
(PanyiDong/InsurAutoML, kaiser1999/Financial-Data-Analytics, scmlewis/Medical-Insurance-Premium-Prediction)
whose files were byte-identical (986 rows x 11 columns) and is stored as ``data/fixtures/in_benchmark_sample.parquet``.

    python -m pipelines.ingest_in_benchmark --input-csv ../data/raw/in_medicalpremium_m1/Medicalpremium.csv
    python -m pipelines.ingest_in_benchmark                 # validates the committed fixture
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from medcostiq_ml.contracts import IN_BENCHMARK_SCHEMA
from pipelines._common import (
    FIXTURES_DIR,
    LICENCES,
    PROCESSED_DIR,
    RAW_DIR,
    PipelineResult,
    base_parser,
    timed,
    write_parquet,
)

RENAME = {
    "Age": "age", "Diabetes": "diabetes", "BloodPressureProblems": "blood_pressure_problems",
    "AnyTransplants": "any_transplants", "AnyChronicDiseases": "any_chronic_diseases", "Height": "height_cm",
    "Weight": "weight_kg", "KnownAllergies": "known_allergies", "HistoryOfCancerInFamily": "history_of_cancer_in_family",
    "NumberOfMajorSurgeries": "number_of_major_surgeries", "PremiumPrice": "premium_price",
}
BOOLS = ["diabetes", "blood_pressure_problems", "any_transplants", "any_chronic_diseases", "known_allergies",
         "history_of_cancer_in_family"]
FIXTURE = FIXTURES_DIR / "in_benchmark_sample.parquet"
DEFAULT_RAW = RAW_DIR / "in_medicalpremium_m1" / "Medicalpremium.csv"


def clean(raw: pd.DataFrame) -> pd.DataFrame:
    missing = set(RENAME) - set(raw.columns)
    if missing:
        raise ValueError(f"Medicalpremium.csv is missing columns {sorted(missing)}")
    df = raw[list(RENAME)].rename(columns=RENAME).copy()
    for c in BOOLS:
        df[c] = df[c].astype(int).astype(bool)
    for c in ("age", "height_cm", "weight_kg", "number_of_major_surgeries"):
        df[c] = df[c].astype("int64")
    df["premium_price"] = df["premium_price"].astype("float64")
    return IN_BENCHMARK_SCHEMA.validate(df.reset_index(drop=True))


def run(source: str = "fixtures", input_csv: Path | None = None, output_dir: Path | None = None) -> PipelineResult:
    output_dir = output_dir or PROCESSED_DIR
    if input_csv or source == "live":
        path = input_csv or DEFAULT_RAW
        df = clean(pd.read_csv(path))
        src = "Kaggle 'Medical Insurance Premium Prediction' (Medicalpremium.csv, Tejashvi) via public GitHub mirrors"
        write_parquet(df, FIXTURE, licence=LICENCES["medicalpremium"], provenance="PUBLIC_DATASET", source=src, inputs=[path],
                      notes="Byte-identical across 3 independent mirrors (sha256 of LF-normalised CSV 9e864bb3c30f7905...)")
    else:
        df = IN_BENCHMARK_SCHEMA.validate(pd.read_parquet(FIXTURE))
        src = "committed fixture"
    out = write_parquet(df, output_dir / "in_benchmark_clean.parquet", licence=LICENCES["medicalpremium"], provenance="PUBLIC_DATASET", source=src,
                        inputs=[FIXTURE])
    return PipelineResult("ingest_in_benchmark", out, len(df), "PUBLIC_DATASET", 0.0, {})


def main() -> None:
    p = base_parser(__doc__ or "")
    p.add_argument("--input-csv", type=Path, default=None)
    a = p.parse_args()
    timed("ingest_in_benchmark", lambda: run(a.source, a.input_csv, a.output_dir))


if __name__ == "__main__":
    main()
