"""Ingest AB PM-JAY Health Benefit Package 2022 (HBP 2022) procedure rates.

Sources
-------
* ``--source live --input-dir data/raw/in_pmjay_hbp22_indiaspend`` parses the NHA HBP 2022
  Annexure-1 "Differential price (by type of city)" PDF (copy hosted at
  https://indiaspend.com/h-library/hbp-2022-1.pdf). Each row carries the National Reference
  Price (NRP) and the official Tier3 (Z) / Tier2 (Y) / Tier1 (X) city-category package rates,
  so tier rates are **read, not derived**.  If the Nagaland SHA CMHIS HBP 2022 schedule
  (``data/raw/in_pmjay_hbp22_nl2/*.pdf``, Tier3 (Z) column) is present it is used to
  cross-check the Z rates.
* ``--source fixtures`` (default) validates the committed sample
  ``data/fixtures/in_pmjay_hbp_sample.parquet`` and copies it to ``data/processed``.

Mapping to the MedCostIQ ``india_procedure_rates`` table:
``tier1_public_inr`` = Tier1 (X) rate, ``tier2_public_inr`` = Tier2 (Y), ``tier3_public_inr`` = Tier3 (Z).
``est_private_multiplier`` is a documented benchmark ASSUMPTION per specialty
(see ``india_calibration.PRIVATE_MULTIPLIER_BY_SPECIALTY_CODE``), not part of the NHA data.
"""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from pipelines import india_calibration as cal
from pipelines._common import (
    FIXTURES_DIR,
    LICENCES,
    PROCESSED_DIR,
    RAW_DIR,
    PipelineResult,
    base_parser,
    read_provenance,
    timed,
    write_parquet,
)

FIXTURE_PATH = FIXTURES_DIR / "in_pmjay_hbp_sample.parquet"
DEFAULT_INPUT_DIR = RAW_DIR / "in_pmjay_hbp22_indiaspend"
NAGALAND_DIR = RAW_DIR / "in_pmjay_hbp22_nl2"
COLUMNS = [
    "hbp_code", "specialty", "procedure_name", "tier1_public_inr", "tier2_public_inr",
    "tier3_public_inr", "est_private_multiplier", "source",
]
CODE_RE = re.compile(r"^[A-Z]{2}\d{3}[A-Z]$")
SOURCE_TEXT = (
    "NHA AB PM-JAY HBP 2022 Annexure-1 differential city-category rates (Tier1 X / Tier2 Y / Tier3 Z), "
    "parsed from official PDF; est_private_multiplier is a MedCostIQ benchmark assumption"
)

#: Common, recognisable procedures to make sure the committed sample is useful in the UI
COMMON_KEYWORDS = (
    "cataract", "caesarean", "lscs", "normal vaginal", "hysterectomy", "appendic", "cholecystectomy",
    "hernia", "ptca", "coronary angioplasty", "cabg", "coronary artery bypass", "valve replacement",
    "total knee", "total hip", "knee replacement", "hip replacement", "fracture", "dialysis",
    "chemotherapy", "radiotherapy", "mastectomy", "tonsillectomy", "septoplasty", "craniotomy",
    "laminectomy", "discectomy", "turp", "prostat", "lithotripsy", "ureteroscop", "pyelolithotomy",
    "pacemaker", "stroke", "pneumonia", "dengue", "malaria", "sepsis", "burns", "thyroidectomy",
    "haemorrhoid", "hemorrhoid", "fistula", "amputation", "skin graft",
)


def _num(text: str | None) -> float | None:
    if text is None:
        return None
    t = str(text).replace(",", "").replace("`", "").strip()
    m = re.search(r"\d+(?:\.\d+)?", t)
    return float(m.group(0)) if m else None


def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\n", " ")).strip()


def parse_hbp2022_annexure(pdf_path: Path) -> pd.DataFrame:
    """Parse every 15-column table row of the HBP 2022 Annexure-1 PDF."""
    import pdfplumber  # local import: only needed for --source live

    rows: list[dict] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            for table in page.extract_tables():
                for r in table:
                    if not r or len(r) < 11:
                        continue
                    code = _clean(r[5]).upper().replace(" ", "")
                    if not CODE_RE.match(code):
                        continue
                    nrp, z, y, x = (_num(r[i]) for i in (7, 8, 9, 10))
                    if z is None or y is None or x is None:
                        continue
                    rows.append(
                        {
                            "hbp_code": code,
                            "specialty": cal.SPECIALTY_NAMES.get(code[:2], _clean(r[1])),
                            "specialty_code": code[:2],
                            "package_code": _clean(r[3]).upper(),
                            "package_name": _clean(r[4]),
                            "procedure_name": _clean(r[6]) or _clean(r[4]),
                            "nrp_inr": nrp,
                            "tier3_public_inr": z,
                            "tier2_public_inr": y,
                            "tier1_public_inr": x,
                            "implant_mapped": _clean(r[11]) if len(r) > 11 else "",
                        }
                    )
    df = pd.DataFrame(rows).drop_duplicates("hbp_code", keep="first").reset_index(drop=True)
    return df


def parse_nagaland_tier3(pdf_path: Path) -> pd.DataFrame:
    """Parse (hbp_code, Tier3 (Z)) from the Nagaland SHA CMHIS HBP 2022 schedule (13-column tables)."""
    import pdfplumber

    rows = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            for table in page.extract_tables():
                for r in table:
                    if not r or len(r) < 6:
                        continue
                    code = _clean(r[3]).upper().replace(" ", "")
                    if CODE_RE.match(code):
                        z = _num(r[5])
                        if z is not None:
                            rows.append({"hbp_code": code, "tier3_nagaland_inr": z})
    return pd.DataFrame(rows).drop_duplicates("hbp_code")


def build_sample(full: pd.DataFrame, per_specialty: int = 8) -> pd.DataFrame:
    """Deterministic, specialty-stratified sample (always includes common procedures).

    Rows with token rates (< INR 500, e.g. per-unit add-ons) are excluded from the sample.
    """
    df = full[(full["tier3_public_inr"] >= 500) & (full["tier1_public_inr"] >= 500)].copy()
    name = (df["procedure_name"] + " " + df["package_name"]).str.lower()
    df["is_common"] = name.apply(lambda s: any(k in s for k in COMMON_KEYWORDS))
    picks = []
    for _, g in df.groupby("specialty_code", sort=True):
        common = g[g["is_common"]].head(per_specialty // 2)
        rest = g.drop(common.index)
        # spread the remainder across the rate distribution (quantile-spaced picks)
        need = max(0, per_specialty - len(common))
        if need and len(rest):
            rest = rest.sort_values("tier3_public_inr")
            idx = sorted({int(round(i)) for i in pd.Series(range(need)) * (len(rest) - 1) / max(need - 1, 1)})
            rest = rest.iloc[idx]
        picks.append(pd.concat([common, rest]))
    sample = pd.concat(picks).drop_duplicates("hbp_code").sort_values("hbp_code").reset_index(drop=True)
    return sample


def _display_name(package: str, procedure: str) -> str:
    """HBP procedure names are often bare variants ("Open", "Unilateral"); prefix the package name."""
    if package and package.lower() not in procedure.lower() and len(procedure) < 40:
        return f"{package}: {procedure}"
    return procedure


def to_contract(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["procedure_name"] = [_display_name(p, q) for p, q in zip(out["package_name"], out["procedure_name"], strict=True)]
    out["est_private_multiplier"] = out["specialty_code"].map(cal.PRIVATE_MULTIPLIER_BY_SPECIALTY_CODE).fillna(
        cal.DEFAULT_PRIVATE_MULTIPLIER
    )
    out["source"] = SOURCE_TEXT
    for c in ("tier1_public_inr", "tier2_public_inr", "tier3_public_inr", "est_private_multiplier"):
        out[c] = out[c].astype(float)
    return out[COLUMNS]


def run_live(input_dir: Path, output_dir: Path, write_fixture: bool = True) -> PipelineResult:
    pdfs = sorted(input_dir.glob("*.pdf"))
    if not pdfs:
        raise SystemExit(f"No HBP 2022 Annexure PDF found in {input_dir}")
    full = parse_hbp2022_annexure(pdfs[0])
    if full.empty:
        raise SystemExit(f"Could not parse any HBP 2022 rows from {pdfs[0]}")
    extra: dict = {
        "procedures_parsed": int(len(full)),
        "specialties_parsed": int(full["specialty_code"].nunique()),
        "median_ratio_tier2_over_tier3": round(float((full["tier2_public_inr"] / full["tier3_public_inr"]).median()), 4),
        "median_ratio_tier1_over_tier3": round(float((full["tier1_public_inr"] / full["tier3_public_inr"]).median()), 4),
    }
    nl = sorted(NAGALAND_DIR.glob("*.pdf"))
    inputs = [pdfs[0]]
    if nl:
        z = parse_nagaland_tier3(nl[0])
        m = full.merge(z, on="hbp_code", how="inner")
        extra["nagaland_crosscheck_matched_codes"] = int(len(m))
        ratio = (m["tier3_nagaland_inr"] / m["tier3_public_inr"]).where(m["tier3_public_inr"] > 0)
        extra["nagaland_crosscheck_tier3_exact_match_rate"] = round(float((ratio - 1.0).abs().lt(0.005).mean()), 4)
        # Nagaland (a North-Eastern state) applies a +10 % top-up on many packages
        extra["nagaland_crosscheck_exact_or_plus10pct_rate"] = round(
            float(((ratio - 1.0).abs().lt(0.005) | (ratio - 1.1).abs().lt(0.011)).mean()), 4
        )
        inputs.append(nl[0])
    full_out = full.copy()
    full_out["est_private_multiplier"] = full_out["specialty_code"].map(
        cal.PRIVATE_MULTIPLIER_BY_SPECIALTY_CODE
    ).fillna(cal.DEFAULT_PRIVATE_MULTIPLIER)
    full_out["source"] = SOURCE_TEXT
    out = write_parquet(
        full_out, output_dir / "in_pmjay_hbp_full.parquet", licence=LICENCES["pmjay"], provenance="OFFICIAL_SAMPLE",
        source="NHA HBP 2022 Annexure-1 (indiaspend.com/h-library/hbp-2022-1.pdf)",
        notes="All parsed HBP 2022 procedures with official X/Y/Z city-category rates.", inputs=inputs, extra=extra,
    )
    if write_fixture:
        sample = to_contract(build_sample(full))
        write_parquet(
            sample, FIXTURE_PATH, licence=LICENCES["pmjay"], provenance="OFFICIAL_SAMPLE",
            source="NHA HBP 2022 Annexure-1 (indiaspend.com/h-library/hbp-2022-1.pdf)",
            notes=(
                "Specialty-stratified sample of official HBP 2022 package rates. Tier rates are the official "
                "Tier1 (X) / Tier2 (Y) / Tier3 (Z) columns. est_private_multiplier is an assumption."
            ),
            inputs=inputs, extra={**extra, "sample_procedures": int(len(sample)),
                                  "sample_specialties": int(sample["specialty"].nunique())},
        )
        print(f"  fixture sample: {len(sample)} procedures, {sample['specialty'].nunique()} specialties")
    print(f"  parsed {extra['procedures_parsed']} procedures / {extra['specialties_parsed']} specialties; "
          f"median Y/Z={extra['median_ratio_tier2_over_tier3']}, X/Z={extra['median_ratio_tier1_over_tier3']}")
    if "nagaland_crosscheck_matched_codes" in extra:
        print(f"  Nagaland SHA Tier3 cross-check: {extra['nagaland_crosscheck_matched_codes']} codes, "
              f"exact match {extra['nagaland_crosscheck_tier3_exact_match_rate']:.1%}, exact-or-+10% "
              f"{extra['nagaland_crosscheck_exact_or_plus10pct_rate']:.1%}")
    return PipelineResult("in_pmjay", out, len(full_out), "OFFICIAL_SAMPLE", 0.0, extra)


def run_fixtures(output_dir: Path) -> PipelineResult:
    if not FIXTURE_PATH.exists():
        raise SystemExit(f"Missing fixture {FIXTURE_PATH}; run with --source live first")
    df = pd.read_parquet(FIXTURE_PATH)
    validate(df)
    prov = read_provenance(FIXTURE_PATH)
    provenance = prov.get("data_provenance", "OFFICIAL_SAMPLE")
    out = write_parquet(df, output_dir / "in_pmjay_hbp.parquet", licence=LICENCES["pmjay"], provenance=provenance,
                        source=f"fixture copy of {FIXTURE_PATH.name}", notes=prov.get("notes", ""))
    return PipelineResult("in_pmjay", out, len(df), provenance, 0.0, {})


def validate(df: pd.DataFrame) -> None:
    missing = set(COLUMNS) - set(df.columns)
    if missing:
        raise ValueError(f"PM-JAY fixture missing columns: {sorted(missing)}")
    if df["hbp_code"].duplicated().any():
        raise ValueError("duplicate hbp_code in PM-JAY fixture")
    if not ((df["tier1_public_inr"] >= df["tier2_public_inr"]) & (df["tier2_public_inr"] >= df["tier3_public_inr"])).all():
        raise ValueError("expected Tier1 (X) >= Tier2 (Y) >= Tier3 (Z) for every procedure")


def main(argv: list[str] | None = None) -> PipelineResult:
    p = base_parser(__doc__.splitlines()[0])
    p.add_argument("--no-fixture", action="store_true", help="(live) do not rewrite the committed fixture sample")
    a = p.parse_args(argv)
    out_dir: Path = a.output_dir or PROCESSED_DIR
    if a.source == "live":
        return timed("in_pmjay", lambda: run_live(a.input_dir or DEFAULT_INPUT_DIR, out_dir, not a.no_fixture))
    return timed("in_pmjay", lambda: run_fixtures(out_dir))


if __name__ == "__main__":
    main()
