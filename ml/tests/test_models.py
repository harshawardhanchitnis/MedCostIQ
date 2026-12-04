"""Model gates for the four suites.

Most tests recompute numbers from committed models and data instead of only reading registry.json, so a stale or
hand-edited registry fails the build.
"""

from __future__ import annotations

import gzip
import hashlib
import os
import shutil
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ML_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ML_DIR))

from medcostiq_ml.drift import compute_drift, frame_from_reference, synthetic_shift  # noqa: E402
from medcostiq_ml.engineering import engineer, inputs_frame  # noqa: E402
from medcostiq_ml.evaluation import ae_status, one_se_choice, regression_metrics  # noqa: E402
from medcostiq_ml.explain import permutation_shap  # noqa: E402
from medcostiq_ml.features import MODES, coerce_payload, get_spec  # noqa: E402
from medcostiq_ml.modeling import COMPLEXITY  # noqa: E402
from medcostiq_ml.serving import (  # noqa: E402
    DEFAULT_ARTIFACTS,
    ArtifactIntegrityError,
    ModelBundle,
    ModelRegistry,
    risk_tier,
    sample_reference_frame,
)

pytestmark = pytest.mark.skipif(not (DEFAULT_ARTIFACTS / "registry.json").exists(), reason="run train.py first")

CLINICAL = ("US_CLINICAL_MEPS", "IN_CLINICAL_NSS")
FIXTURE_SUITES = ("US_BENCHMARK_6F", "IN_BENCHMARK_10F", "IN_CLINICAL_NSS")  # all data committed in the repo


@pytest.fixture(scope="module")
def registry() -> ModelRegistry:
    return ModelRegistry()


def _hold(row):
    return row["metrics"]["holdout"]


def _by_algo(registry, mode):
    return {r["algorithm"]: r for r in registry.versions(mode)}


# ------------------------------------------------------------------------------------------- registry shape
def test_every_mode_has_exactly_one_champion(registry):
    for mode in MODES:
        champs = [r for r in registry.versions(mode) if r["status"] == "CHAMPION"]
        assert len(champs) == 1, mode
        assert champs[0]["market"] == get_spec(mode).market
        assert champs[0]["currency"] == get_spec(mode).currency
        assert champs[0]["data_provenance"] in ("LIVE_OFFICIAL", "OFFICIAL_SAMPLE", "PUBLIC_DATASET",
                                                "CALIBRATED_FIXTURE")


def test_champion_follows_documented_rule(registry):
    """Simplest model within one SE of the best nested-CV score, among versions whose OOF audit is not FAIL."""
    from train import SUITES

    for mode in MODES:
        rows = _by_algo(registry, mode)
        metric = SUITES[mode]["select"]
        selectable = [a for a in SUITES[mode]["algorithms"] if not a.startswith("legacy_") and a != "linear_baseline"]
        eligible = [a for a in selectable if rows[a]["fairness_oof"]["overall_status"] != "FAIL"] or selectable
        scores = {a: [f[metric] for f in rows[a]["metrics"]["cv_nested"]["per_fold"]] for a in eligible}
        expected, _ = one_se_choice(scores, COMPLEXITY)
        assert rows[expected]["status"] == "CHAMPION", (mode, expected)


def test_no_champion_fails_its_audit_silently(registry):
    for mode in MODES:
        champ = registry.champion(mode)
        gate = champ["champion_gate"]
        if champ["fairness_oof"]["overall_status"] == "FAIL":
            assert gate["status"] == "PROVISIONAL" and gate["failing_subgroups"], mode
        else:
            assert gate["status"] == "ELIGIBLE", mode
        for r in registry.versions(mode):
            if r["fairness_oof"]["overall_status"] == "FAIL" and r["status"] != "CHAMPION" and \
                    r["champion_gate"]["status"] != "NOT_SELECTABLE":
                assert r["champion_gate"]["status"] == "EXCLUDED"


def test_one_se_rule_prefers_simpler_model_within_noise():
    # blend is best (mean 9.97, SE 0.12); the GLM (10.03) is within one SE and simpler, so it wins
    scores = {"tweedie_glm": [10.0, 10.2, 9.9], "lightgbm": [10.0, 10.3, 9.9], "blend": [9.9, 10.2, 9.8]}
    choice, info = one_se_choice(scores, COMPLEXITY)
    assert info["best"] == "blend" and choice == "tweedie_glm"
    clear = {"tweedie_glm": [12.0, 12.1, 12.2], "lightgbm": [10.0, 10.05, 9.95]}
    assert one_se_choice(clear, COMPLEXITY)[0] == "lightgbm"


# ------------------------------------------------------------------------------------------- ML-01 grouping
def test_meps_splits_never_share_a_respondent():
    from train import assert_groups_disjoint, calibration_mask, cv_splits, holdout_split, load_suite

    d = load_suite("US_CLINICAL_MEPS", "fixtures")
    assert d.groups is not None and len(pd.unique(d.groups)) < len(d.y)  # some respondents appear twice
    tr, te = holdout_split(d.y, d.groups)
    assert not set(d.groups[tr]) & set(d.groups[te])
    g_tr = d.groups[tr]
    folds = cv_splits(d.y[tr], g_tr, 5)
    owner: dict[str, int] = {}
    for k, (_, va) in enumerate(folds):
        for g in set(g_tr[va]):
            assert owner.setdefault(g, k) == k, f"respondent {g} in two CV folds"
    cal = calibration_mask(len(tr), g_tr)
    assert not set(g_tr[cal]) & set(g_tr[~cal])
    with pytest.raises(AssertionError):
        assert_groups_disjoint(np.array(["a", "a", "b"]), train=np.array([0]), test=np.array([1, 2]))


def test_meps_counts_person_years_and_respondents(registry):
    extra = registry.champion("US_CLINICAL_MEPS")["metrics"]["data_extra"]
    assert extra["person_years"] >= extra["distinct_respondents"] > 0


# ------------------------------------------------------------------------------------------- ML-09 recompute
def _holdout_rows(mode):
    from train import holdout_split, legacy_benchmark_split, load_suite

    spec = get_spec(mode)
    if mode == "US_BENCHMARK_6F":
        X, y, tr, te = legacy_benchmark_split(spec)
    else:
        d = load_suite(mode, "fixtures")
        X, y = inputs_frame(spec, d.X.reset_index(drop=True)), d.y
        tr, te = holdout_split(y, d.groups)
    return X.iloc[te].reset_index(drop=True), y[te], y[tr]


@pytest.mark.parametrize("mode", FIXTURE_SUITES)
def test_holdout_metrics_recompute_from_committed_models(registry, mode):
    X_te, y_te, y_tr = _holdout_rows(mode)
    for r in registry.versions(mode):
        pred = registry.load(r["id"]).model.predict(X_te)
        m = regression_metrics(y_te, pred, None, null_mean=float(y_tr.mean()))
        for k in ("r2", "mae", "rmse", "gini"):
            assert m[k] == pytest.approx(_hold(r)[k], rel=1e-6, abs=1e-9), (mode, r["algorithm"], k)


def test_meps_holdout_predictions_file_reproduces_registry(registry):
    champ = registry.champion("US_CLINICAL_MEPS")
    info = champ["metrics"]["holdout_predictions"]
    path = DEFAULT_ARTIFACTS / info["path"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == info["sha256"]
    with gzip.open(path, "rt") as fh:
        df = pd.read_csv(fh)
    for r in registry.versions("US_CLINICAL_MEPS"):
        m = regression_metrics(df["actual"].to_numpy(), df[f"pred_{r['algorithm']}"].to_numpy())
        assert m["mae"] == pytest.approx(_hold(r)["mae"], rel=1e-4), r["algorithm"]
        assert m["r2"] == pytest.approx(_hold(r)["r2"], abs=1e-4), r["algorithm"]


def test_reproducibility_metadata_recorded(registry):
    for r in registry.versions():
        rep = r["reproducibility"]
        assert {"numpy", "scikit-learn", "lightgbm", "xgboost"} <= set(rep["library_versions"])
        assert rep["data_file"]["sha256"] and rep["seeds"]["split"] == 42
        assert "commit" in rep["git"]


# ------------------------------------------------------------------------------------------- ML-03 baselines
def test_reference_predictors_and_lift_baseline(registry):
    from train import SUITES

    for r in registry.versions():
        refs = r["metrics"]["reference_predictors"]
        assert {"constant_mean", "constant_median"} <= set(refs)
        lift = r["metrics"]["lift_vs_baseline"]
        assert lift["baseline"] == SUITES[r["mode"]]["baseline"]
        base = _hold(_by_algo(registry, r["mode"])[lift["baseline"]])
        assert lift["r2_delta"] == pytest.approx(_hold(r)["r2"] - base["r2"], abs=1e-4)


def test_deviance_is_never_computed_on_non_positive_predictions(registry):
    for r in registry.versions():
        h = _hold(r)
        if h["nonpositive_pred_share"] > 0:
            assert h["tweedie_deviance"] is None, r["id"]


@pytest.mark.parametrize("mode", CLINICAL)
def test_clinical_champion_beats_constant_mean_on_deviance_and_ranks(registry, mode):
    champ = _hold(registry.champion(mode))
    assert champ["deviance_skill"] > 0.05, champ["deviance_skill"]
    assert champ["gini"] > 0.2
    assert 0.8 < champ["mean_bias_ratio"] < 1.2


def test_us_benchmark_beats_legacy(registry):
    champ = _hold(registry.champion("US_BENCHMARK_6F"))
    legacy = _by_algo(registry, "US_BENCHMARK_6F")
    assert champ["r2"] >= 0.86
    assert champ["rmse"] < _hold(legacy["legacy_rfr"])["rmse"] * 0.92
    assert champ["mae"] < _hold(legacy["legacy_rfr"])["mae"]


def test_legacy_reproduction_matches_notebook(registry):
    rep = registry.champion("US_BENCHMARK_6F")["metrics"]["legacy_reproduction"]
    assert rep["rows"] == 1338
    assert rep["legacy_mlr"]["r2"] == pytest.approx(0.7447, abs=0.002)
    assert rep["legacy_mlr"]["rmse"] == pytest.approx(6191.69, rel=0.002)
    assert rep["legacy_rfr"]["r2"] == pytest.approx(0.8380, abs=0.01)


# ------------------------------------------------------------------------------------------- ML-08 uncertainty
def test_every_metric_has_an_interval_and_nested_cv(registry):
    for r in registry.versions():
        ci = r["metrics"]["holdout_ci95"]
        for k in ("r2", "mae", "rmse", "gini", "mean_bias_ratio"):
            lo, hi = ci[k]
            assert lo <= hi, (r["id"], k)
        if _hold(r)["tweedie_deviance"] is not None:
            assert "tweedie_deviance" in ci
        nested = r["metrics"]["cv_nested"]
        assert nested["folds"] >= 3 and len(nested["per_fold"]) == nested["folds"]


# ------------------------------------------------------------------------------------------- ML-05 bands
@pytest.mark.parametrize("mode", ["US_CLINICAL_MEPS", "IN_CLINICAL_NSS"])
def test_range_for_people_who_spend_covers_the_holdout(registry, mode):
    cov = registry.champion(mode)["metrics"]["coverage"]["spenders"]
    assert set(cov["levels"]) == {"p10", "p50", "p90"} and cov["n"] > 1000
    assert all(v["status"] == "PASS" for v in cov["levels"].values()), cov["levels"]
    assert 0.75 <= cov["interval_p10_p90"] <= 0.85


@pytest.mark.parametrize("mode", MODES)
def test_band_coverage_at_every_identified_level(registry, mode):
    cov = registry.champion(mode)["metrics"]["coverage"]
    for name, lv in cov["levels"].items():
        if lv["identified"]:
            assert lv["status"] == "PASS", (name, lv)
    if get_spec(mode).zero_inflated:
        assert cov["levels"]["p10"]["status"] == "NOT_IDENTIFIED"
        assert cov["zero_spend"]["status"] == "PASS", cov["zero_spend"]


# ------------------------------------------------------------------------------------------- ML-12 consistency
@pytest.mark.parametrize("mode", ["US_BENCHMARK_6F", "IN_BENCHMARK_10F"])
def test_point_estimate_inside_band_for_symmetric_suites(registry, mode):
    cons = registry.champion(mode)["metrics"]["consistency"]
    for part in ("holdout", "reference"):
        assert cons[part]["above_p90"] <= 0.01 and cons[part]["below_p10"] <= 0.01, (part, cons[part])


def test_outside_band_flag_is_set(registry):
    class _LowHeads:  # quantiles far below any estimate
        def predict(self, X, M=None):
            return pd.DataFrame({"p10": 1.0, "p50": 2.0, "p80": 3.0, "p90": 4.0}, index=X.index)

    b = registry.load_champion("US_CLINICAL_MEPS")
    forced = ModelBundle({**b.row, "band_rule": "heads"}, b.model, {**b.shared, "quantiles": _LowHeads()})
    out = forced.predict({"age": 60, "sex": "female", "diabetes": True}, explain=False)
    assert out["estimate_outside_band"] is True
    clipped = ModelBundle({**b.row, "band_rule": "heads_clipped_to_estimate"}, b.model,
                          {**b.shared, "quantiles": _LowHeads()})
    assert clipped.predict({"age": 60, "sex": "female", "diabetes": True}, explain=False)["estimate_outside_band"] is False


# ------------------------------------------------------------------------------------------- ML-04 tiers
@pytest.mark.parametrize("mode", MODES)
def test_risk_tiers_follow_the_prediction_distribution(registry, mode):
    b = registry.load_champion(mode)
    pred = b._f(b.shared["reference_sample"])
    shares = pd.Series([risk_tier(v, b.prediction_quantiles) for v in pred]).value_counts(normalize=True)
    for tier, target in (("LOW", 0.50), ("MODERATE", 0.30), ("HIGH", 0.15), ("CATASTROPHIC", 0.05)):
        assert abs(shares.get(tier, 0.0) - target) <= 0.05, (tier, shares.to_dict())
    assert b.percentile(float(np.median(pred))) == pytest.approx(0.5, abs=0.06)


# ------------------------------------------------------------------------------------------- ML-06 SHAP
@pytest.mark.parametrize("mode", MODES)
def test_prediction_contract_and_shap(registry, mode):
    bundle = registry.load_champion(mode)
    spec = bundle.spec
    rows = sample_reference_frame(bundle, n=4, seed=1).to_dict(orient="records")
    ref_mean = float(bundle._f(bundle.shared["reference_sample"]).mean())
    for raw in rows:
        payload = {k: (None if isinstance(v, float) and np.isnan(v) else v) for k, v in raw.items()}
        if spec.mode == "US_CLINICAL_MEPS" and payload["age"] < 18:
            payload["bmi"] = None
        out = bundle.predict(payload)
        assert out["market"] == spec.market and out["currency"] == spec.currency
        q = out["quantiles"]
        assert q["p10"] <= q["p50"] <= q["p80"] <= q["p90"]
        assert out["risk_tier"] in ("LOW", "MODERATE", "HIGH", "CATASTROPHIC")
        assert (out["zero_spend_probability"] is not None) == spec.zero_inflated
        assert (out["spender_quantiles"] is not None) == spec.zero_inflated
        if spec.zero_inflated:  # people who spend anything: a real low end, unlike the P10 of everyone
            sq = out["spender_quantiles"]
            assert 0 < sq["p10"] <= sq["p50"] <= sq["p90"]
        shap = out["shap"]
        assert shap["method"] == "permutation_shap_estimate"
        assert abs(shap["base_value"] / ref_mean - 1) < 0.02, (shap["base_value"], ref_mean)
        total = shap["base_value"] + sum(c["contribution"] for c in shap["contributions"])
        assert abs(total - out["expected_cost"]) < 1e-2, (total, out["expected_cost"])
        assert all(c["std_error"] >= 0 for c in shap["contributions"])
        if spec.service_lines:
            assert abs(sum(b["amount"] for b in out["service_breakdown"]) - out["expected_cost"]) < 0.02


@pytest.mark.parametrize("mode", MODES)
def test_shap_estimates_agree_across_seeds(registry, mode):
    b = registry.load_champion(mode)
    X = inputs_frame(b.spec, [coerce_payload(b.spec, sample_reference_frame(b, n=1, seed=5).iloc[0].to_dict(),
                                             strict=False)])
    # 32 orderings = 16 antithetic pairs, so each standard error rests on 15 degrees of freedom. At the serving
    # default (8 orderings, 4 pairs, 3 degrees of freedom) the standard error itself is too noisy for a tight bound.
    _, p0, s0 = permutation_shap(b._f, b.spec, X, b.background, 32, 0, b.background_weights)
    _, p1, s1 = permutation_shap(b._f, b.spec, X, b.background, 32, 1, b.background_weights)
    scale = max(float(np.abs(p0).max()), 1.0)
    assert np.all(np.abs(p0 - p1) <= 5 * np.sqrt(s0**2 + s1**2) + 0.02 * scale)


# ------------------------------------------------------------------------------------------- ML-11 integrity
def test_committed_artifacts_match_their_hashes(registry):
    assert registry.verify_all() == []


def test_tampered_artifact_is_refused(tmp_path):
    shutil.copytree(DEFAULT_ARTIFACTS / "IN_BENCHMARK_10F", tmp_path / "IN_BENCHMARK_10F")
    shutil.copy(DEFAULT_ARTIFACTS / "registry.json", tmp_path / "registry.json")
    reg = ModelRegistry(tmp_path)
    row = reg.champion("IN_BENCHMARK_10F")
    with (tmp_path / row["artifact_path"]).open("ab") as fh:
        fh.write(b"tampered")
    with pytest.raises(ArtifactIntegrityError):
        reg.load(row["id"])


# ------------------------------------------------------------------------------------------- behaviour
def test_market_isolation_rejects_foreign_fields(registry):
    us = registry.load_champion("US_BENCHMARK_6F")
    with pytest.raises(ValueError):
        us.predict({"age": 40, "city_tier": "ZONE_1"})
    ind = registry.load_champion("IN_CLINICAL_NSS")
    with pytest.raises(ValueError):
        ind.predict({"age": 40, "region": "southeast"})


def test_smoking_increases_us_benchmark_cost(registry):
    b = registry.load_champion("US_BENCHMARK_6F")
    base = {"age": 45, "sex": "male", "bmi": 32.0, "children": 1, "smoker": False, "region": "southeast"}
    assert b.predict({**base, "smoker": True}, explain=False)["expected_cost"] > \
        b.predict(base, explain=False)["expected_cost"] * 2


def test_engineering_is_stateless_no_leakage():
    for mode in MODES:
        spec = get_spec(mode)
        ref = ModelRegistry().champion(mode)["reference_stats"]
        X = frame_from_reference(spec, ref, n=30, seed=4)
        full = engineer(spec, X)
        single = pd.concat([engineer(spec, X.iloc[[i]]) for i in range(len(X))])
        pd.testing.assert_frame_equal(full, single, check_categorical=False)


def test_drift_flags_synthetic_shift(registry):
    for mode in MODES:
        bundle = registry.load_champion(mode)
        ref = bundle.row["reference_stats"]
        base = frame_from_reference(bundle.spec, ref, n=1500, seed=9)
        stable = compute_drift(ref, base)
        shifted = compute_drift(ref, synthetic_shift(base, bundle.spec, seed=9))
        age_psi = next(f for f in shifted["features"] if f["feature"] == "age")["psi"]
        assert age_psi > 0.20 and shifted["overall_status"] == "DRIFT", mode
        assert next(f for f in stable["features"] if f["feature"] == "age")["psi"] < 0.10


def test_subgroup_calibration_thresholds():
    assert ae_status(1.0) == "PASS" and ae_status(0.90) == "PASS" and ae_status(1.10) == "PASS"
    assert ae_status(0.87) == "WARN" and ae_status(1.14) == "WARN"
    assert ae_status(0.80) == "FAIL" and ae_status(None) == "FAIL"
    # with an interval, a point estimate outside the band only fails when the whole interval is outside
    assert ae_status(0.80, (0.70, 0.95)) == "WARN"
    assert ae_status(0.80, (0.72, 0.84)) == "FAIL"


def test_subgroup_audit_present_for_every_version(registry):
    for r in registry.versions():
        for key in ("fairness", "fairness_oof"):
            f = r[key]
            assert f["audit"] == "subgroup_calibration"
            assert f["regime"] == ("NAIC" if r["market"] == "US" else "IRDAI")
            assert set(get_spec(r["mode"]).fairness_groups) <= {row["group"] for row in f["rows"]}
            assert all(row["ae_ci95"] is not None for row in f["rows"] if row["ae_ratio"] is not None)


def test_batch_frame_prediction(registry):
    b = registry.load_champion("US_CLINICAL_MEPS")
    df = sample_reference_frame(b, n=50)
    out = b.predict_frame(df)
    assert len(out) == 50 and (out.expected_cost >= 0).all()
    assert out["zero_spend_probability"].between(0, 1).all()
    svc = [c for c in out.columns if c.startswith("svc_")]
    assert np.allclose(out[svc].sum(axis=1), out.expected_cost, rtol=1e-6)


#: p95 budget for one estimate with SHAP. 150 ms is the product target on a workstation; CI's shared runners set a
#: looser MEDCOSTIQ_LATENCY_BUDGET_MS so timing noise there does not fail the build.
LATENCY_BUDGET_S = float(os.environ.get("MEDCOSTIQ_LATENCY_BUDGET_MS", "150")) / 1000


@pytest.mark.parametrize("mode", MODES)
def test_single_estimate_latency_p95_under_150ms(registry, mode):
    b = registry.load_champion(mode)
    frame = sample_reference_frame(b, n=121, seed=2)
    payloads = [coerce_payload(b.spec, frame.iloc[i].to_dict(), strict=False) for i in range(len(frame))]
    b.predict(payloads[0])  # warm-up
    # Three passes of 40 distinct inputs each (so the explanation cache never helps). The best pass's p95 is gated:
    # a laptop's scheduler and power management can slow a whole pass, which says nothing about the code.
    p95s = []
    for k in range(3):
        times = []
        for p in payloads[1 + 40 * k: 41 + 40 * k]:
            t = time.perf_counter()
            b.predict(p)
            times.append(time.perf_counter() - t)
        p95s.append(float(np.percentile(times, 95)))
    assert min(p95s) < LATENCY_BUDGET_S, p95s


def test_explanations_are_cached_per_input(registry):
    b = registry.load_champion("IN_BENCHMARK_10F")
    p = {"age": 41, "height_cm": 170, "weight_kg": 70}
    first = b.predict(p)
    t = time.perf_counter()
    second = b.predict(p)
    assert time.perf_counter() - t < 0.01
    assert first == second


@pytest.mark.parametrize("mode,line", [("US_CLINICAL_MEPS", "inpatient"), ("IN_CLINICAL_NSS", "hospital_bed_surgery")])
def test_service_line_shares_are_plausible(registry, mode, line):
    """Guards against sparse service lines collapsing to ~0 share (tree over-fit regression)."""
    b = registry.load_champion(mode)
    out = b.predict_frame(sample_reference_frame(b, n=200, seed=3))
    svc = out[[c for c in out.columns if c.startswith("svc_")]]
    shares = svc.sum() / svc.to_numpy().sum()
    assert (shares > 0.01).all(), shares.to_dict()
    assert shares[f"svc_{line}"] > 0.08, shares.to_dict()
