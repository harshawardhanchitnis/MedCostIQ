"""Benefit-engine edge cases (USBenefitEngine & IndiaBenefitEngine) — exact formulas from CONTRACTS.md §4."""

from __future__ import annotations

import numpy as np
import pytest

from medcostiq_api.modules.plans.engines import (
    CURVE_POINTS,
    HSA_LIMIT_SELF,
    IndiaBenefitEngine,
    PlanQuote,
    SpendPoints,
    USBenefitEngine,
    assign_badges,
)

US = USBenefitEngine()
IN = IndiaBenefitEngine()
US_RULES = {"deductible_individual": 2000.0, "deductible_family": 4000.0, "moop_individual": 9000.0,
            "moop_family": 18000.0, "coinsurance": 0.2, "hsa_eligible": True}


def us_quote(rules: dict | None = None, premium: float = 6000.0, code: str = "P1") -> PlanQuote:
    return PlanQuote(code, f"Plan {code}", "Issuer", "SILVER", "TX", rules or dict(US_RULES), premium)


# ---------------------------------------------------------------- US
def test_us_zero_spend_has_zero_oop() -> None:
    assert US.oop(0.0, 2000, 0.2, 9000)[()] == 0.0


def test_us_spend_exactly_at_deductible() -> None:
    assert US.oop(2000.0, 2000, 0.2, 9000)[()] == pytest.approx(2000.0)


def test_us_coinsurance_above_deductible() -> None:
    # 2000 + 0.2 * (12000 - 2000) = 4000
    assert US.oop(12000.0, 2000, 0.2, 9000)[()] == pytest.approx(4000.0)


def test_us_moop_caps_out_of_pocket() -> None:
    assert US.oop(1_000_000.0, 2000, 0.2, 9000)[()] == pytest.approx(9000.0)
    # the exact crossover spend: D + (MOOP - D)/c = 2000 + 7000/0.2 = 37000
    assert US.oop(37_000.0, 2000, 0.2, 9000)[()] == pytest.approx(9000.0)
    assert US.oop(36_999.0, 2000, 0.2, 9000)[()] < 9000.0


def test_us_negative_spend_is_clamped() -> None:
    assert US.oop(-50.0, 2000, 0.2, 9000)[()] == 0.0


def test_us_hsa_credit_on_and_off() -> None:
    assert US.hsa_credit(US_RULES, 3000, 0.22) == pytest.approx(660.0)
    assert US.hsa_credit(US_RULES, 99_999, 0.22) == pytest.approx(HSA_LIMIT_SELF * 0.22)
    assert US.hsa_credit({**US_RULES, "hsa_eligible": False}, 3000, 0.22) == 0.0
    assert US.hsa_credit(US_RULES, 3000, 0.22, family=True) == pytest.approx(660.0)


def test_us_evaluate_tco_and_curve() -> None:
    spend = SpendPoints(expected=5000, p50=1500, p80=12000, p90=60000)
    r = US.evaluate(us_quote(), spend, hsa_contribution=2000, marginal_tax_rate=0.24)
    credit = 2000 * 0.24
    assert r.oop == {"expected": pytest.approx(2600.0), "p50": pytest.approx(1500.0),
                     "p80": pytest.approx(4000.0), "p90": pytest.approx(9000.0)}
    assert r.tco["p90"] == pytest.approx(6000 + 9000 - credit)
    assert len(r.curve) == CURVE_POINTS and r.curve[0]["spend"] == 0 and r.curve[-1]["spend"] == 50000
    assert r.curve[-1]["oop"] == pytest.approx(9000.0)
    assert "HSA_ELIGIBLE" in r.badges
    assert any("out-of-pocket maximum" in w for w in r.warnings)
    d = r.as_dict()
    assert d["monthly_premium"] == pytest.approx(500.0)


def test_us_moop_never_below_deductible_and_defaults() -> None:
    ded, coins, moop = US.rules_tuple({"deductible_individual": 5000, "moop_individual": 3000, "coinsurance": None})
    assert (ded, coins, moop) == (5000, 0.0, 5000)


def test_us_family_embedded_deductible() -> None:
    draws = np.array([[3000.0, 0.0, 50_000.0], [3000.0, 0.0, 50_000.0], [3000.0, 0.0, 50_000.0]])
    fam = US.family_oop(draws, US_RULES)
    # draw 0: each pays 2000 ded (=6000 > family 4000 -> scaled to 4000) + 20% of the rest
    assert fam[1] == 0.0
    assert fam[0] == pytest.approx(4000 + 0.2 * (9000 - 4000))
    assert fam[2] == pytest.approx(18000.0)  # family MOOP cap


def test_assign_badges_best_expected_and_p90() -> None:
    cheap = US.evaluate(us_quote(premium=3000, code="BRONZE"), SpendPoints(500, 200, 3000, 40000))
    rich = US.evaluate(us_quote({**US_RULES, "deductible_individual": 0, "moop_individual": 2000}, premium=9000,
                                code="GOLD"), SpendPoints(500, 200, 3000, 40000))
    best = assign_badges([cheap, rich])
    assert best["expected"] == "BRONZE"
    assert "BEST_AT_EXPECTED" in cheap.badges
    assert assign_badges([]) == {"expected": None, "p90": None}


# ---------------------------------------------------------------- India
IN_RULES = {"policy_type": "RETAIL_INDIVIDUAL", "sum_insured": 500_000, "room_rent_rule": "PCT_SI_1",
            "room_rent_cap_per_day": None, "copay_rate": 0.0, "consumables_covered": False, "ped_waiting_months": 36}


def in_quote(rules: dict | None = None, premium: float = 12000.0, code: str = "B5L", tier: str = "BASE") -> PlanQuote:
    return PlanQuote(code, f"Plan {code}", "Representative Insurer", tier, "ZONE_1", rules or dict(IN_RULES), premium)


def test_india_room_rent_rho_and_exempt_costs() -> None:
    # 1% of 5L = 5,000/day cap; availed 10,000/day -> rho 0.5 on ASSOCIATED charges only
    r = IN.claim(200_000.0, IN_RULES, availed_room_rent=10_000)
    assert r["rho"][()] == pytest.approx(0.5)
    s_assoc, s_exempt = 0.55 * 200_000, 0.45 * 200_000
    expected_admissible = (0.5 * s_assoc + s_exempt) * (1 - 0.08)
    assert r["admissible"][()] == pytest.approx(expected_admissible)
    assert r["proportionate_deduction_penalty"][()] == pytest.approx(0.5 * s_assoc * 0.92)
    # ICU/medicines/implants/diagnostics (45%) are never proportionately reduced
    assert r["admissible"][()] > s_exempt * 0.92
    assert r["oop"][()] == pytest.approx(200_000 - expected_admissible)


def test_india_room_within_cap_and_no_cap_plans() -> None:
    within = IN.claim(100_000.0, IN_RULES, availed_room_rent=4_000)
    assert within["rho"][()] == 1.0
    no_cap = IN.claim(100_000.0, {**IN_RULES, "room_rent_rule": "NO_CAP"}, availed_room_rent=50_000)
    assert no_cap["rho"][()] == 1.0
    assert no_cap["proportionate_deduction_penalty"][()] == 0.0
    # APP-25: PCT_SI_2 is the IRDAI standard-product rule, 2 % of SI capped at INR 5,000/day (was 10,000 here)
    pct2 = IndiaBenefitEngine.room_cap({**IN_RULES, "room_rent_rule": "PCT_SI_2"})
    assert pct2 == pytest.approx(5_000)
    assert IndiaBenefitEngine.room_cap({**IN_RULES, "room_rent_rule": "PCT_SI_2", "sum_insured": 200_000}) == 4_000
    explicit = IndiaBenefitEngine.room_cap({**IN_RULES, "room_rent_rule": "SINGLE_PRIVATE_AC", "room_rent_cap_per_day": 6000})
    assert explicit == 6000


def test_india_consumables_and_copay() -> None:
    covered = {**IN_RULES, "consumables_covered": True, "room_rent_rule": "NO_CAP", "copay_rate": 0.2}
    r = IN.claim(100_000.0, covered, availed_room_rent=None)
    assert r["admissible"][()] == pytest.approx(100_000)
    assert r["base_payout"][()] == pytest.approx(80_000)
    assert r["copay"][()] == pytest.approx(20_000)


def test_india_senior_and_zone_upgrade_copay() -> None:
    rules = {**IN_RULES, "copay_rate": 0.1, "senior_copay_rate": 0.2, "senior_copay_age": 60, "zone_upgrade_copay_rate": 0.15}
    assert IndiaBenefitEngine.copay(rules, 45) == pytest.approx(0.1)
    assert IndiaBenefitEngine.copay(rules, 65) == pytest.approx(0.3)
    assert IndiaBenefitEngine.copay(rules, 65, treatment_zone="ZONE_1", plan_zone="ZONE_3") == pytest.approx(0.45)
    assert IndiaBenefitEngine.copay({"copay_rate": 2.0}, 30) == pytest.approx(0.9)


def test_india_sum_insured_overflow() -> None:
    rules = {**IN_RULES, "room_rent_rule": "NO_CAP", "consumables_covered": True}
    r = IN.claim(800_000.0, rules, availed_room_rent=None)
    assert r["base_payout"][()] == pytest.approx(500_000)
    assert r["sum_insured_overflow"][()] == pytest.approx(300_000)
    assert r["oop"][()] == pytest.approx(300_000)


def test_india_super_topup_deductible_boundary() -> None:
    base = {**IN_RULES, "room_rent_rule": "NO_CAP", "consumables_covered": True}
    topup = {"sum_insured": 2_000_000, "topup_deductible": 500_000}
    at = IN.claim(500_000.0, base, availed_room_rent=None, topup_rules=topup)
    assert at["topup_payout"][()] == 0.0 and at["oop"][()] == 0.0
    above = IN.claim(500_001.0, base, availed_room_rent=None, topup_rules=topup)
    assert above["topup_payout"][()] == pytest.approx(1.0)
    big = IN.claim(3_000_000.0, base, availed_room_rent=None, topup_rules=topup)
    assert big["topup_payout"][()] == pytest.approx(2_000_000)
    assert big["oop"][()] == pytest.approx(500_000)
    # indemnity guard: low top-up deductible can't pay more than the admissible claim
    low = IN.claim(400_000.0, base, availed_room_rent=None, topup_rules={"sum_insured": 1_000_000, "topup_deductible": 100_000})
    assert low["base_payout"][()] + low["topup_payout"][()] == pytest.approx(400_000)


def test_india_gst_retail_vs_gmc() -> None:
    assert IndiaBenefitEngine.gst_rate("RETAIL_INDIVIDUAL") == 0.0
    assert IndiaBenefitEngine.gst_rate("FAMILY_FLOATER") == 0.0
    assert IndiaBenefitEngine.gst_rate("SENIOR") == 0.0
    assert IndiaBenefitEngine.gst_rate("GMC") == 0.18
    spend = SpendPoints(50_000, 20_000, 80_000, 150_000)
    retail = IN.evaluate(in_quote(), spend, age=40, availed_room_rent=4000)
    gmc = IN.evaluate(in_quote({**IN_RULES, "policy_type": "GMC"}), spend, age=40, availed_room_rent=4000)
    assert retail.gst_amount == 0.0 and "GST_0_RETAIL" in retail.badges
    assert gmc.gst_amount == pytest.approx(12000 * 0.18) and "GST_18_CORPORATE" in gmc.badges
    assert gmc.tco["expected"] - retail.tco["expected"] == pytest.approx(12000 * 0.18)


def test_sec80d_old_regime_caps_including_seniors() -> None:
    credit, _ = IndiaBenefitEngine.sec80d_credit(40_000, enabled=True, marginal_tax_rate=0.3, eldest_age=40)
    assert credit == pytest.approx(25_000 * 0.3 * 1.04)
    senior, _ = IndiaBenefitEngine.sec80d_credit(40_000, enabled=True, marginal_tax_rate=0.3, eldest_age=62)
    assert senior == pytest.approx(40_000 * 0.3 * 1.04)
    with_parents, _ = IndiaBenefitEngine.sec80d_credit(20_000, enabled=True, marginal_tax_rate=0.2, eldest_age=35,
                                                       parents_premium=70_000, parents_senior=True)
    assert with_parents == pytest.approx((20_000 + 50_000) * 0.2 * 1.04)
    new, notes = IndiaBenefitEngine.sec80d_credit(40_000, enabled=True, regime="new")
    assert new == 0.0 and "new tax regime" in notes[0]
    off, _ = IndiaBenefitEngine.sec80d_credit(40_000, enabled=False)
    assert off == 0.0
    gmc, notes = IndiaBenefitEngine.sec80d_credit(40_000, enabled=True, policy_type="GMC")
    assert gmc == 0.0 and any("GMC" in n for n in notes)


def test_india_evaluate_warnings_and_bundle() -> None:
    spend = SpendPoints(300_000, 100_000, 600_000, 900_000)
    r = IN.evaluate(in_quote(), spend, age=40, availed_room_rent=10_000, has_ped=True,
                    sec80d={"enabled": True, "marginal_tax_rate": 0.3})
    assert r.india is not None and r.india["rho"] == pytest.approx(0.5)
    assert any("Room-rent trap" in w for w in r.warnings)
    assert any("36 months" in w for w in r.warnings)
    assert any("exceeds the sum insured" in w for w in r.warnings)
    assert r.tax_credit == pytest.approx(12000 * 0.3 * 1.04)
    assert len(r.curve) == CURVE_POINTS and r.curve[-1]["spend"] == 3_000_000
    top = in_quote({"policy_type": "RETAIL_INDIVIDUAL", "sum_insured": 2_000_000, "topup_deductible": 500_000},
                   premium=4000, code="ST20L", tier="SUPER_TOPUP")
    b = IN.evaluate(in_quote({**IN_RULES, "room_rent_rule": "NO_CAP"}), spend, age=40, availed_room_rent=None, topup=top)
    assert b.plan_code == "B5L+ST20L" and b.tier == "BUNDLE" and "BASE_PLUS_SUPER_TOPUP" in b.badges
    assert b.annual_premium == pytest.approx(16000)
    assert b.india["combined_sum_insured"] == 2_500_000
    assert b.oop["p90"] < r.oop["p90"]


def test_room_rent_simulator_explanations() -> None:
    out = IN.room_rent_sim(hospital_bill=300_000, sum_insured=500_000, room_rent_rule="PCT_SI_1",
                           room_rent_cap_per_day=None, availed_room_rent_per_day=10_000)
    assert out["rho"] == 0.5 and out["room_rent_cap_per_day"] == 5000
    assert out["proportionate_deduction_penalty_inr"] > 0
    assert any("exceeds" in e for e in out["explanation"])
    nocap = IN.room_rent_sim(hospital_bill=900_000, sum_insured=500_000, room_rent_rule="NO_CAP",
                             room_rent_cap_per_day=None, availed_room_rent_per_day=20_000, consumables_covered=True,
                             topup_sum_insured=1_000_000, topup_deductible=500_000)
    assert nocap["rho"] == 1.0 and nocap["topup_payout"] == pytest.approx(400_000)
    assert any("No room-rent cap" in e for e in nocap["explanation"])
    within = IN.room_rent_sim(hospital_bill=100_000, sum_insured=500_000, room_rent_rule="PCT_SI_1",
                              room_rent_cap_per_day=None, availed_room_rent_per_day=3000)
    assert any("within" in e for e in within["explanation"])
