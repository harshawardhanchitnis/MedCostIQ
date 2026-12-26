"""Unit tests for the review fixes that need no trained artefacts (licences, weights, metrics, validation)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ML_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ML_DIR))

from medcostiq_ml.engineering import inputs_frame  # noqa: E402
from medcostiq_ml.evaluation import (  # noqa: E402
    coverage_report,
    gini,
    reference_predictors,
    regression_metrics,
    tweedie_deviance_or_none,
)
from medcostiq_ml.explain import stratified_background  # noqa: E402
from medcostiq_ml.features import coerce_payload, coerce_payload_report, get_spec  # noqa: E402
from medcostiq_ml.modeling import MedModel  # noqa: E402
from pipelines._common import FIXTURES_DIR, write_parquet  # noqa: E402

FIXTURE = FIXTURES_DIR / "us_legacy_clean.parquet"


# ---------------------------------------------------------------------------------------- ML-13 licences
def test_every_fixture_sidecar_records_a_licence():
    sidecars = sorted(FIXTURES_DIR.glob("*.provenance.json"))
    assert sidecars
    for p in sidecars:
        meta = json.loads(p.read_text(encoding="utf-8"))
        assert meta.get("licence", "").strip(), p.name


def test_write_parquet_requires_a_licence(tmp_path):
    with pytest.raises(ValueError, match="licence"):
        write_parquet(pd.DataFrame({"a": [1]}), tmp_path / "x.parquet", provenance="PUBLIC_DATASET", source="t",
                      licence=" ")


# ---------------------------------------------------------------------------------------- ML-02 weights
def _legacy():
    spec = get_spec("US_BENCHMARK_6F")
    df = pd.read_parquet(FIXTURE)
    return inputs_frame(spec, df[spec.feature_names]), df["charges"].to_numpy(float)


@pytest.mark.parametrize("algo,params", [("tweedie_glm", {"power": 1.5, "alpha": 0.01}),
                                         ("lightgbm", {"objective": "regression", "n_estimators": 60}),
                                         ("linear_baseline", {})])
def test_uniform_weights_reproduce_the_unweighted_fit(algo, params):
    X, y = _legacy()
    a = MedModel("US_BENCHMARK_6F", algo, dict(params)).fit(X, y)
    b = MedModel("US_BENCHMARK_6F", algo, dict(params)).fit(X, y, np.ones(len(y)))
    assert np.allclose(a.predict(X[:100]), b.predict(X[:100]), rtol=1e-6)


def test_weights_change_the_fitted_mean():
    X, y = _legacy()
    w = np.where(X["smoker"].to_numpy(bool), 10.0, 1.0)  # a population with many more smokers
    flat = MedModel("US_BENCHMARK_6F", "tweedie_glm", {"power": 1.5, "alpha": 0.01}).fit(X, y)
    weighted = MedModel("US_BENCHMARK_6F", "tweedie_glm", {"power": 1.5, "alpha": 0.01}).fit(X, y, w)
    nonsmokers = X[~X["smoker"].to_numpy(bool)]
    # weights shift the fit toward the smokers' cost structure, so the two fits disagree
    assert not np.allclose(flat.predict(nonsmokers), weighted.predict(nonsmokers), rtol=1e-3)
    assert np.average(weighted.predict(X), weights=w) == pytest.approx(np.average(y, weights=w), rel=0.05)


# ---------------------------------------------------------------------------------------- ML-03 metrics
def test_deviance_is_not_applicable_for_non_positive_predictions():
    y = np.array([0.0, 10.0, 100.0])
    assert tweedie_deviance_or_none(y, np.array([1.0, -5.0, 90.0])) is None
    assert tweedie_deviance_or_none(y, np.array([0.0, 5.0, 90.0])) is None
    assert tweedie_deviance_or_none(y, np.array([1.0, 5.0, 90.0])) > 0


def test_gini_and_deviance_skill():
    rng = np.random.default_rng(0)
    y = rng.gamma(0.5, 1000, 2000)
    assert gini(y, y) == pytest.approx(1.0)
    assert abs(gini(y, rng.permutation(y))) < 0.1
    m = regression_metrics(y, np.full(len(y), y.mean()), null_mean=float(y.mean()))
    assert m["deviance_skill"] == pytest.approx(0.0, abs=1e-12)
    assert m["mean_bias_ratio"] == pytest.approx(1.0)


def test_reference_predictors_are_constant_mean_and_median():
    y_tr = np.array([0, 0, 0, 10, 1000.0])
    refs = reference_predictors(y_tr, np.array([0, 5, 2000.0]))
    assert refs["constant_mean"]["value"] == pytest.approx(202.0)
    assert refs["constant_median"]["value"] == pytest.approx(0.0)


# ---------------------------------------------------------------------------------------- ML-05 coverage
def test_p10_is_not_identified_when_most_people_spend_nothing():
    y = np.r_[np.zeros(400), np.arange(1, 601, dtype=float)]
    q = pd.DataFrame({"p10": 0.0, "p50": np.median(y), "p80": np.quantile(y, 0.8), "p90": np.quantile(y, 0.9)},
                     index=range(len(y)))
    rep = coverage_report(y, q, zero_inflated=True, p_zero=np.full(len(y), 0.4))
    assert rep["levels"]["p10"]["status"] == "NOT_IDENTIFIED"
    assert rep["levels"]["p90"]["status"] == "PASS"
    assert rep["zero_spend"]["status"] == "PASS"


# ---------------------------------------------------------------------------------------- ML-06 SHAP base
def test_stratified_background_reproduces_the_reference_mean():
    pred = np.random.default_rng(3).lognormal(8, 1.4, 500)  # heavy right tail
    bg = stratified_background(pred, n_strata=16)
    w = np.asarray(bg["weights"])
    assert w.sum() == pytest.approx(1.0) and (w >= 0).all()
    assert float(np.dot(w, pred[bg["indices"]])) == pytest.approx(pred.mean(), rel=1e-9)


# ---------------------------------------------------------------------------------------- APP-22 validation
def test_api_payloads_must_be_complete_and_correctly_typed():
    spec = get_spec("US_BENCHMARK_6F")
    full = {"age": 40, "sex": "male", "bmi": 30.0, "children": 1, "smoker": True, "region": "southeast"}
    with pytest.raises(ValueError, match="Missing required"):
        coerce_payload_report(spec, {}, require=True)
    with pytest.raises(ValueError, match="whole number"):
        coerce_payload_report(spec, {**full, "age": 40.6}, require=True)
    with pytest.raises(ValueError, match="true or false"):
        coerce_payload_report(spec, {**full, "smoker": [1]}, require=True)
    with pytest.raises(ValueError, match="true or false"):
        coerce_payload_report(spec, {**full, "smoker": "yes"}, require=True)
    with pytest.raises(ValueError, match="number"):
        coerce_payload_report(spec, {**full, "bmi": True}, require=True)
    clean, defaults = coerce_payload_report(get_spec("US_CLINICAL_MEPS"), {"age": 50, "sex": "female"}, require=True)
    assert "diabetes" in defaults and "age" not in defaults and clean["age"] == 50


def test_batch_rows_stay_lenient():
    spec = get_spec("US_BENCHMARK_6F")
    row = coerce_payload(spec, {"age": 40.0, "sex": "male", "bmi": "30", "children": 1.0, "smoker": "yes",
                                "region": "southeast"}, strict=False)
    assert row["age"] == 40 and row["smoker"] is True and row["bmi"] == 30.0


# ---------------------------------------------------------------------------------------- ML-10 NSS harmoniser
def test_live_nss_harmoniser_on_a_hand_made_layout(tmp_path):
    """Two households, three persons, in the documented Level03/04/06/07/09 layout (column names from
    NSS_LIVE_MAPPING). Checks keys, sector mapping, expense aggregation, inflation and annualisation."""
    from pipelines import india_calibration as cal
    from pipelines.ingest_in_nss import COLUMNS, NSS_LIVE_MAPPING, harmonise_live, validate

    hh = {"FSU_Serial_No": [1, 2], "Hamlet_Group_Sub_Block_No": [1, 1], "Second_Stage_Stratum_No": [1, 1],
          "Sample_Hhld_No": [1, 1]}
    key = {k: [1, 1, 2] for k in ("FSU_Serial_No",)} | {k: [1, 1, 1] for k in list(hh)[1:]}
    pd.DataFrame({**hh, "Sector": [1, 2], "State": [27, 9], "Usual_Monthly_Consumer_Expenditure": [9000, 30000]}
                 ).to_csv(tmp_path / "Level03.csv", index=False)
    pd.DataFrame({**key, "Person_Serial_No": [1, 2, 1], "Age": [44, 70, 30], "Sex": [1, 2, 1],
                  "Coverage_Under_Scheme": [1, 1, 1]}).to_csv(tmp_path / "Level04.csv", index=False)
    case_key = {"FSU_Serial_No": [1], "Hamlet_Group_Sub_Block_No": [1], "Second_Stage_Stratum_No": [1],
                "Sample_Hhld_No": [1], "Person_Serial_No": [2], "Hospitalisation_Case_Srl_No": [1]}
    pd.DataFrame({**case_key, "Type_Of_Hospital": [2]}).to_csv(tmp_path / "Level06.csv", index=False)
    pd.DataFrame({**case_key, "Package_Component": [0], "Doctor_Surgeon_Fee": [3000], "Medicines": [2000],
                  "Diagnostic_Tests": [500], "Bed_Charges": [1500], "Other_Medical_Expenses": [0]}
                 ).to_csv(tmp_path / "Level07.csv", index=False)
    pd.DataFrame({"FSU_Serial_No": [2], "Hamlet_Group_Sub_Block_No": [1], "Second_Stage_Stratum_No": [1],
                  "Sample_Hhld_No": [1], "Person_Serial_No": [1], "Total_Medical_Expenditure": [150]}
                 ).to_csv(tmp_path / "Level09.csv", index=False)

    df = harmonise_live(tmp_path)
    assert list(df.columns) == list(COLUMNS) and len(df) == 3
    f = cal.INFLATION_FACTOR_2017_18_TO_2026
    patient = df[(df["age"] == 70)].iloc[0]
    assert patient["urban_rural"] == "RURAL" and bool(patient["hospitalized"]) and patient["n_hospitalizations"] == 1
    assert patient["hospital_bed_surgery_exp"] == pytest.approx(4500 * f)
    assert patient["medicines_exp"] == pytest.approx(2000 * f)
    outpatient = df[(df["age"] == 30)].iloc[0]
    assert outpatient["urban_rural"] == "URBAN" and not bool(outpatient["hospitalized"])
    assert outpatient["outpatient_exp"] == pytest.approx(150 * NSS_LIVE_MAPPING["annualise_op_factor"] * f)
    assert patient["state"] == "MAHARASHTRA" and outpatient["state"] == "UTTAR_PRADESH"
    validate(df)


def test_live_nss_harmoniser_counts_each_case_once(tmp_path):
    """Re-check: Block 7 expenses were joined to Block 6 cases on the person key only, so a person with k
    hospitalisations had every bill counted k times. Join on the case serial number instead."""
    from pipelines import india_calibration as cal
    from pipelines.ingest_in_nss import harmonise_live, nss_state, validate

    hh = {"FSU_Serial_No": [1], "Hamlet_Group_Sub_Block_No": [1], "Second_Stage_Stratum_No": [1],
          "Sample_Hhld_No": [1]}
    pd.DataFrame({**hh, "Sector": [2], "State": [292], "Usual_Monthly_Consumer_Expenditure": [12000]}
                 ).to_csv(tmp_path / "Level03.csv", index=False)
    pd.DataFrame({k: v * 2 for k, v in hh.items()} | {"Person_Serial_No": [1, 2], "Age": [55, 20], "Sex": [2, 1],
                                                      "Coverage_Under_Scheme": [1, 1]}
                 ).to_csv(tmp_path / "Level04.csv", index=False)
    three = {k: v * 3 for k, v in hh.items()} | {"Person_Serial_No": [1, 1, 1], "Hospitalisation_Case_Srl_No": [1, 2, 3]}
    pd.DataFrame({**three, "Type_Of_Hospital": [1, 2, 2]}).to_csv(tmp_path / "Level06.csv", index=False)
    pd.DataFrame({**three, "Package_Component": [0, 0, 0], "Doctor_Surgeon_Fee": [1000, 2000, 3000],
                  "Medicines": [100, 200, 300], "Diagnostic_Tests": [10, 20, 30], "Bed_Charges": [0, 0, 0],
                  "Other_Medical_Expenses": [0, 0, 0]}).to_csv(tmp_path / "Level07.csv", index=False)
    pd.DataFrame({**hh, "Person_Serial_No": [2], "Total_Medical_Expenditure": [0]}).to_csv(tmp_path / "Level09.csv",
                                                                                            index=False)
    df = harmonise_live(tmp_path)
    f = cal.INFLATION_FACTOR_2017_18_TO_2026
    patient = df[df["age"] == 55].iloc[0]
    assert patient["n_hospitalizations"] == 3
    assert patient["hospital_bed_surgery_exp"] == pytest.approx(6000 * f)  # 9x before the fix (3 cases x 3 bills)
    assert patient["medicines_exp"] == pytest.approx(600 * f)
    assert patient["diagnostics_exp"] == pytest.approx(60 * f)
    assert patient["state"] == "KARNATAKA"  # 3-digit NSS region 292 -> state 29
    assert not bool(df[df["age"] == 20].iloc[0]["hospitalized"])
    validate(df)
    assert nss_state(36) == "TELANGANA" and nss_state(1) == "OTHER" and nss_state(None) == "OTHER"
    assert nss_state("27") == "MAHARASHTRA" and nss_state(float("nan")) == "OTHER"
