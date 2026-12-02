"""Country-native benefit engines (Strategy pattern).

* ``USBenefitEngine``  — ACA deductible / coinsurance / MOOP / HSA (USD).
* ``IndiaBenefitEngine`` — IRDAI sum-insured caps, room-rent proportionate deduction, consumables,
  co-pay, super top-up, 0 % retail vs 18 % GMC GST and Section 80D (INR).

All formulas follow docs/CONTRACTS.md §4 exactly and are vectorised over spend arrays.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, ClassVar

import numpy as np

CURVE_POINTS = 25
SPEND_KEYS = ("expected", "p50", "p80", "p90")

# 2026 IRS HSA contribution limits (Rev. Proc. 2025-19)
HSA_LIMIT_SELF = 4_400.0
HSA_LIMIT_FAMILY = 8_750.0
# Highest combined marginal rate an HSA deduction can save: 37 % federal + 13.3 % top state (California) ~ 50 %.
MAX_MARGINAL_TAX_RATE = 0.5

# Section 80D (Income-tax Act, old regime) limits
SEC80D_LIMIT_NON_SENIOR = 25_000.0
SEC80D_LIMIT_SENIOR = 50_000.0
HEALTH_EDU_CESS = 0.04

# Default availed single-private-AC room rent per day by treatment zone (INR, representative 2026 levels)
DEFAULT_ROOM_RENT_BY_ZONE = {"ZONE_1": 7_500.0, "ZONE_2": 5_000.0, "ZONE_3": 3_500.0}
ROOM_CATEGORY_MULTIPLIER = {"GENERAL_WARD": 0.35, "SHARED": 0.6, "SINGLE_PRIVATE_AC": 1.0, "DELUXE_SUITE": 2.0}
# IRDAI standard product (Arogya Sanjeevani): room rent 2 % of sum insured per day, at most INR 5,000.
PCT_SI_2_MAX_PER_DAY = 5_000.0


def validate_benefit_rules(market: str, rules: dict[str, Any]) -> None:
    """Reject catalogue rules the engines would otherwise silently clamp. Raises ``ValueError``."""
    if market == "US":
        coins = rules.get("coinsurance")
        if coins is not None and not 0.0 <= float(coins) <= 1.0:
            raise ValueError(f"coinsurance must be a fraction between 0 and 1, got {coins}")
    else:
        cap = rules.get("room_rent_cap_per_day")
        if cap is not None and float(cap) <= 0:
            raise ValueError(f"room_rent_cap_per_day must be positive or null, got {cap}")
        copay = float(rules.get("copay_rate") or 0.0)
        if not 0.0 <= copay <= 1.0:
            raise ValueError(f"copay_rate must be a fraction between 0 and 1, got {copay}")


@dataclass
class SpendPoints:
    expected: float
    p50: float
    p80: float
    p90: float

    def as_dict(self) -> dict[str, float]:
        return {k: float(getattr(self, k)) for k in SPEND_KEYS}

    def array(self) -> np.ndarray:
        return np.array([self.expected, self.p50, self.p80, self.p90], dtype=float)


@dataclass
class PlanQuote:
    """A plan with its premium already resolved for the applicant (pre-tax annual premium)."""

    plan_code: str
    plan_name: str
    issuer_name: str
    tier: str
    region_code: str
    benefit_rules: dict[str, Any]
    annual_premium: float
    plan_type: str | None = None


@dataclass
class EvalResult:
    plan_code: str
    plan_name: str
    issuer_name: str
    tier: str
    benefit_rules: dict[str, Any]
    annual_premium: float
    gst_amount: float
    tax_credit: float
    oop: dict[str, float]
    tco: dict[str, float]
    curve: list[dict[str, float]]
    badges: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    india: dict[str, Any] | None = None
    plan_type: str | None = None

    def as_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "plan_code": self.plan_code,
            "plan_name": self.plan_name,
            "issuer_name": self.issuer_name,
            "tier": self.tier,
            "plan_type": self.plan_type,
            "benefit_rules": self.benefit_rules,
            "annual_premium": round(self.annual_premium, 2),
            "monthly_premium": round(self.annual_premium / 12.0, 2),
            "gst_amount": round(self.gst_amount, 2),
            "tax_credit": round(self.tax_credit, 2),
            "oop": {k: round(v, 2) for k, v in self.oop.items()},
            "tco": {k: round(v, 2) for k, v in self.tco.items()},
            "curve": self.curve,
            "badges": self.badges,
            "warnings": self.warnings,
        }
        if self.india is not None:
            d["india"] = self.india
        return d


def _f(v: Any, default: float = 0.0) -> float:
    try:
        if v is None:
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def assign_badges(results: list[EvalResult], extra: dict[str, list[str]] | None = None) -> dict[str, str | None]:
    """Mark best plans at expected and P90 spend and the cheapest premium. Returns ``best`` mapping."""
    if not results:
        return {"expected": None, "p90": None}
    best_exp = min(results, key=lambda r: r.tco["expected"])
    best_p90 = min(results, key=lambda r: r.tco["p90"])
    cheapest = min(results, key=lambda r: r.annual_premium + r.gst_amount)
    best_exp.badges.insert(0, "BEST_AT_EXPECTED")
    best_p90.badges.insert(0, "BEST_AT_P90")
    if cheapest is not best_exp:
        cheapest.badges.append("LOWEST_PREMIUM")
    return {"expected": best_exp.plan_code, "p90": best_p90.plan_code}


class BenefitEngine:
    market: ClassVar[str]
    currency: ClassVar[str]
    curve_max: ClassVar[float]

    def curve_grid(self) -> np.ndarray:
        return np.linspace(0.0, self.curve_max, CURVE_POINTS)


# --------------------------------------------------------------------------------------
# United States
# --------------------------------------------------------------------------------------
class USBenefitEngine(BenefitEngine):
    market = "US"
    currency = "USD"
    curve_max = 50_000.0

    @staticmethod
    def oop(spend: np.ndarray | float, deductible: float, coinsurance: float, moop: float) -> np.ndarray:
        """OOP(S) = min(MOOP, min(S, D) + c·max(0, S − D))."""
        s = np.maximum(np.asarray(spend, dtype=float), 0.0)
        d = max(0.0, deductible)
        if not 0.0 <= coinsurance <= 1.0:  # a percent-vs-fraction mistake (20 for 20 %) must not become 100 %
            raise ValueError(f"coinsurance must be a fraction between 0 and 1, got {coinsurance}")
        c = coinsurance
        raw = np.minimum(s, d) + c * np.maximum(0.0, s - d)
        return np.minimum(max(moop, 0.0), raw)

    @staticmethod
    def hsa_credit(rules: dict[str, Any], contribution: float, marginal_rate: float, *, family: bool = False) -> float:
        if not rules.get("hsa_eligible"):
            return 0.0
        limit = HSA_LIMIT_FAMILY if family else HSA_LIMIT_SELF
        contrib = min(max(contribution, 0.0), limit)
        return contrib * min(max(marginal_rate, 0.0), MAX_MARGINAL_TAX_RATE)

    @staticmethod
    def rules_tuple(rules: dict[str, Any], *, family: bool = False) -> tuple[float, float, float]:
        if family:
            ded = _f(rules.get("deductible_family"), 2 * _f(rules.get("deductible_individual")))
            moop = _f(rules.get("moop_family"), 2 * _f(rules.get("moop_individual"), 10_600))
        else:
            ded = _f(rules.get("deductible_individual"))
            moop = _f(rules.get("moop_individual"), 10_600)
        coins = _f(rules.get("coinsurance"), 0.0)
        if not 0.0 <= coins <= 1.0:
            raise ValueError(f"coinsurance must be a fraction between 0 and 1, got {coins}")
        return ded, coins, max(moop, ded)

    def evaluate(self, quote: PlanQuote, spend: SpendPoints, *, hsa_contribution: float = 0.0,
                 marginal_tax_rate: float = 0.22) -> EvalResult:
        rules = quote.benefit_rules
        ded, coins, moop = self.rules_tuple(rules)
        credit = self.hsa_credit(rules, hsa_contribution, marginal_tax_rate)
        pts = self.oop(spend.array(), ded, coins, moop)
        oop = dict(zip(SPEND_KEYS, map(float, pts), strict=True))
        # the HSA tax saving is its own line (tax_credit); total cost of ownership is floored at zero
        tco = {k: max(0.0, quote.annual_premium + v - credit) for k, v in oop.items()}
        grid = self.curve_grid()
        g_oop = self.oop(grid, ded, coins, moop)
        curve = [
            {"spend": round(float(s), 2), "oop": round(float(o), 2),
             "tco": round(max(0.0, float(quote.annual_premium + o - credit)), 2)}
            for s, o in zip(grid, g_oop, strict=True)
        ]
        badges: list[str] = []
        warnings: list[str] = []
        if rules.get("hsa_eligible"):
            badges.append("HSA_ELIGIBLE")
        if credit > quote.annual_premium + oop["expected"]:
            warnings.append(f"The HSA tax saving (${credit:,.0f}) exceeds premium plus expected out-of-pocket; "
                            "total cost is shown as $0, not negative.")
        if oop["p90"] >= moop - 1e-6:
            warnings.append(f"At your P90 spend you would hit the ${moop:,.0f} out-of-pocket maximum.")
        if spend.expected < ded:
            badges.append("DEDUCTIBLE_LIKELY_UNMET")
        return EvalResult(
            plan_code=quote.plan_code, plan_name=quote.plan_name, issuer_name=quote.issuer_name, tier=quote.tier,
            benefit_rules=rules, annual_premium=quote.annual_premium, gst_amount=0.0, tax_credit=credit,
            oop=oop, tco=tco, curve=curve, badges=badges, warnings=warnings, plan_type=quote.plan_type,
        )

    def family_oop(self, draws: np.ndarray, rules: dict[str, Any]) -> np.ndarray:
        """Embedded-deductible family OOP.  ``draws`` shape: (members, n_draws). Returns (n_draws,)."""
        d_ind, coins, moop_ind = self.rules_tuple(rules)
        d_fam, _, moop_fam = self.rules_tuple(rules, family=True)
        s = np.maximum(draws, 0.0)
        ded_paid = np.minimum(s, d_ind)
        tot_ded = ded_paid.sum(axis=0)
        scale = np.where(tot_ded > d_fam, d_fam / np.maximum(tot_ded, 1e-9), 1.0)
        ded_paid = ded_paid * scale
        member = np.minimum(moop_ind, ded_paid + coins * np.maximum(0.0, s - ded_paid))
        return np.minimum(moop_fam, member.sum(axis=0))


# --------------------------------------------------------------------------------------
# India
# --------------------------------------------------------------------------------------
class IndiaBenefitEngine(BenefitEngine):
    market = "IN"
    currency = "INR"
    curve_max = 3_000_000.0
    ASSOC_SHARE = 0.55
    EXEMPT_SHARE = 0.45
    CONSUMABLES_DEDUCTION = 0.08

    @staticmethod
    def gst_rate(policy_type: str | None) -> float:
        """0 % GST on retail individual/floater/senior policies (exempt from 22-Sep-2025); 18 % on corporate GMC."""
        return 0.18 if (policy_type or "").upper() == "GMC" else 0.0

    @staticmethod
    def room_cap(rules: dict[str, Any], zone: str | None = None) -> float | None:
        """Eligible room rent per day.

        * ``NO_CAP`` -> no cap.
        * an explicit ``room_rent_cap_per_day`` wins; zero or negative is invalid (``ValueError``).
        * ``SINGLE_PRIVATE_AC`` without a cap -> the zone's single-private-AC tariff (``DEFAULT_ROOM_RENT_BY_ZONE``,
          Zone 1 when the zone is unknown), the same tariff the room categories are priced from, so choosing a
          single private AC room is never penalised.
        * ``PCT_SI_1`` -> 1 % of sum insured; ``PCT_SI_2`` (the IRDAI standard product) -> 2 %, at most INR 5,000.
        """
        rule = str(rules.get("room_rent_rule") or "NO_CAP").upper()
        if rule == "NO_CAP":
            return None
        explicit = rules.get("room_rent_cap_per_day")
        if explicit is not None:
            cap = _f(explicit, -1.0)
            if cap <= 0:
                raise ValueError(f"room_rent_cap_per_day must be positive or null, got {explicit}")
            return cap
        if rule == "SINGLE_PRIVATE_AC":
            return DEFAULT_ROOM_RENT_BY_ZONE.get(str(zone or "ZONE_1").upper(), DEFAULT_ROOM_RENT_BY_ZONE["ZONE_1"])
        si = _f(rules.get("sum_insured"))
        if rule == "PCT_SI_2":
            return min(0.02 * si, PCT_SI_2_MAX_PER_DAY)
        return 0.01 * si

    @classmethod
    def rho(cls, rules: dict[str, Any], availed_room_rent: float | None, zone: str | None = None) -> float:
        cap = cls.room_cap(rules, zone)
        if cap is None or availed_room_rent is None or availed_room_rent <= cap:
            return 1.0
        return cap / availed_room_rent

    @staticmethod
    def copay(rules: dict[str, Any], age: int | None, *, treatment_zone: str | None = None,
              plan_zone: str | None = None) -> float:
        g = _f(rules.get("copay_rate"))
        if age is not None and age >= int(_f(rules.get("senior_copay_age"), 60)):
            g += _f(rules.get("senior_copay_rate"))
        if treatment_zone and plan_zone and treatment_zone < plan_zone:  # e.g. ZONE_1 < ZONE_3: treated in a costlier zone
            g += _f(rules.get("zone_upgrade_copay_rate"))
        return min(max(g, 0.0), 0.9)

    def claim(self, spend: np.ndarray | float, rules: dict[str, Any], *, availed_room_rent: float | None,
              age: int | None = None, topup_rules: dict[str, Any] | None = None,
              treatment_zone: str | None = None, plan_zone: str | None = None) -> dict[str, np.ndarray]:
        """One claim waterfall. Every rupee of the bill ``S`` lands in exactly one bucket:

        ``S = base_payout + topup_payout + penalty + consumables + copay_paid + sum_insured_overflow`` and
        ``oop = penalty + consumables + copay_paid + sum_insured_overflow`` (all non-negative), where

        * ``consumables = delta * S``: non-payable consumables (8 % of the bill) when there is no rider;
        * ``penalty = (1 - rho) * S_assoc * (1 - delta)``: what the room above the cap costs on top of that
          (proportionate deduction of the associated charges);
        * ``admissible = S - penalty - consumables = (rho * S_assoc + S_exempt)(1 - delta)``;
        * the base policy pays ``min(SI, admissible * (1 - gamma))``; a super top-up pays
          ``min(SI_top, admissible - D_top)``, never more than the admissible amount left after the base policy;
        * what is admissible but unpaid is co-pay first (``copay_paid = min(gamma * admissible, unpaid)``, so a co-pay
          a top-up absorbs is not reported as paid) and the rest is ``sum_insured_overflow``.
        """
        s = np.maximum(np.asarray(spend, dtype=float), 0.0)
        s_assoc = self.ASSOC_SHARE * s
        s_exempt = self.EXEMPT_SHARE * s
        rho = self.rho(rules, availed_room_rent, treatment_zone or plan_zone)
        delta = 0.0 if rules.get("consumables_covered") else self.CONSUMABLES_DEDUCTION
        consumables = delta * s
        penalty = (1.0 - rho) * s_assoc * (1.0 - delta)
        admissible = (rho * s_assoc + s_exempt) * (1.0 - delta)
        gamma = self.copay(rules, age, treatment_zone=treatment_zone, plan_zone=plan_zone)
        si_base = _f(rules.get("sum_insured"))
        pay_base = np.minimum(si_base, admissible * (1.0 - gamma))
        if topup_rules is not None:
            si_top = _f(topup_rules.get("sum_insured"))
            d_top = _f(topup_rules.get("topup_deductible"), si_base)
            pay_topup = np.minimum(si_top, np.maximum(0.0, admissible - d_top))
            # indemnity guard: combined payout can never exceed the admissible claim
            pay_topup = np.minimum(pay_topup, np.maximum(0.0, admissible - pay_base))
        else:
            pay_topup = np.zeros_like(s)
        unpaid = np.maximum(0.0, admissible - pay_base - pay_topup)
        copay_paid = np.minimum(gamma * admissible, unpaid)
        overflow = unpaid - copay_paid
        oop = penalty + consumables + copay_paid + overflow
        return {
            "s_assoc": s_assoc, "s_exempt": s_exempt, "rho": np.full_like(s, rho), "admissible": admissible,
            "copay": copay_paid, "copay_nominal": gamma * admissible, "base_payout": pay_base,
            "topup_payout": pay_topup, "oop": oop, "proportionate_deduction_penalty": penalty,
            "consumables_deduction": consumables, "sum_insured_overflow": overflow, "gamma": np.full_like(s, gamma),
        }

    @staticmethod
    def sec80d_credit(premium_incl_gst: float, *, enabled: bool, regime: str = "old", marginal_tax_rate: float = 0.3,
                      eldest_age: int | None = None, parents_premium: float = 0.0, parents_senior: bool = False,
                      policy_type: str | None = None) -> tuple[float, list[str]]:
        notes: list[str] = []
        if not enabled:
            return 0.0, notes
        if regime.lower() != "old":
            notes.append("Section 80D deduction is not available under the new tax regime.")
            return 0.0, notes
        if (policy_type or "").upper() == "GMC":
            notes.append("Employer-paid group (GMC) premium is not deductible by the employee under Section 80D.")
            premium_incl_gst = 0.0
        rate = min(max(marginal_tax_rate, 0.0), 0.3)
        limit_self = SEC80D_LIMIT_SENIOR if (eldest_age or 0) >= 60 else SEC80D_LIMIT_NON_SENIOR
        limit_par = SEC80D_LIMIT_SENIOR if parents_senior else SEC80D_LIMIT_NON_SENIOR
        ded_self = min(max(premium_incl_gst, 0.0), limit_self)
        ded_par = min(max(parents_premium, 0.0), limit_par)
        credit = (ded_self + ded_par) * rate * (1.0 + HEALTH_EDU_CESS)
        notes.append(f"Sec 80D deduction ₹{ded_self + ded_par:,.0f} at {rate:.0%} slab + 4% cess (old regime).")
        return credit, notes

    def evaluate(self, quote: PlanQuote, spend: SpendPoints, *, age: int, availed_room_rent: float | None,
                 sec80d: dict[str, Any] | None = None, has_ped: bool = False,
                 topup: PlanQuote | None = None, treatment_zone: str | None = None) -> EvalResult:
        rules = quote.benefit_rules
        policy_type = rules.get("policy_type")
        gst_rate = self.gst_rate(policy_type)
        premium = quote.annual_premium + (topup.annual_premium if topup else 0.0)
        gst = premium * gst_rate
        s80 = sec80d or {}
        credit, notes = self.sec80d_credit(
            premium + gst, enabled=bool(s80.get("enabled")), regime=str(s80.get("regime", "old")),
            marginal_tax_rate=_f(s80.get("marginal_tax_rate"), 0.3), eldest_age=s80.get("eldest_age") or age,
            parents_premium=_f(s80.get("parents_premium")), parents_senior=bool(s80.get("parents_senior")),
            policy_type=policy_type,
        )
        topup_rules = topup.benefit_rules if topup else None
        kw: dict[str, Any] = {"availed_room_rent": availed_room_rent, "age": age, "topup_rules": topup_rules,
                              "treatment_zone": treatment_zone, "plan_zone": quote.region_code}
        pts = self.claim(spend.array(), rules, **kw)
        oop = dict(zip(SPEND_KEYS, map(float, pts["oop"]), strict=True))
        tco = {k: max(0.0, premium + gst + v - credit) for k, v in oop.items()}
        grid = self.curve_grid()
        g = self.claim(grid, rules, **kw)
        curve = [
            {"spend": round(float(s), 2), "oop": round(float(o), 2),
             "tco": round(max(0.0, float(premium + gst + o - credit)), 2)}
            for s, o in zip(grid, g["oop"], strict=True)
        ]
        badges: list[str] = []
        warnings: list[str] = list(notes)
        if gst_rate == 0.0:
            badges.append("GST_0_RETAIL")
        else:
            badges.append("GST_18_CORPORATE")
        if str(rules.get("room_rent_rule", "")).upper() == "NO_CAP":
            badges.append("NO_ROOM_RENT_CAP")
        if rules.get("consumables_covered"):
            badges.append("CONSUMABLES_COVERED")
        if rules.get("restoration"):
            badges.append("RESTORATION")
        if rules.get("is_standard_product"):
            badges.append("IRDAI_STANDARD_PRODUCT")
        if topup:
            badges.append("BASE_PLUS_SUPER_TOPUP")
        rho = float(pts["rho"][0])
        zone = treatment_zone or quote.region_code
        if rho < 1.0:
            cap = self.room_cap(rules, zone) or 0.0
            warnings.append(
                f"Room-rent trap: availing ₹{availed_room_rent:,.0f}/day vs a ₹{cap:,.0f}/day cap cuts associated "
                f"hospital charges by {(1 - rho):.0%} (ICU, medicines, implants & diagnostics stay exempt)."
            )
        ped = int(_f(rules.get("ped_waiting_months")))
        if has_ped and ped > 0:
            warnings.append(
                f"Pre-existing disease waiting period: {ped} months before PED-related claims are payable "
                "(IRDAI caps PED waiting at 36 months; 60-month moratorium on non-fraud claim contestation)."
            )
        overflow_p90 = float(pts["sum_insured_overflow"][3])
        if overflow_p90 > 0:
            warnings.append(f"At P90 spend the claim exceeds the sum insured by ₹{overflow_p90:,.0f}.")
        india = {
            "rho": round(rho, 4),
            "gst_rate": gst_rate,
            "proportionate_deduction_penalty_inr": {k: round(float(v), 2) for k, v in
                                                    zip(SPEND_KEYS, pts["proportionate_deduction_penalty"], strict=True)},
            "sum_insured_overflow_inr": {k: round(float(v), 2) for k, v in
                                         zip(SPEND_KEYS, pts["sum_insured_overflow"], strict=True)},
            "availed_room_rent_per_day": availed_room_rent,
            "room_rent_cap_per_day": self.room_cap(rules, zone),
            "copay_rate": round(float(pts["gamma"][0]), 4),
            "base_plan_code": quote.plan_code,
            "topup_plan_code": topup.plan_code if topup else None,
            "topup_annual_premium": round(topup.annual_premium, 2) if topup else None,
            "combined_sum_insured": _f(rules.get("sum_insured")) + (_f(topup_rules.get("sum_insured")) if topup_rules else 0.0),
        }
        code = quote.plan_code if topup is None else f"{quote.plan_code}+{topup.plan_code}"
        name = quote.plan_name if topup is None else f"{quote.plan_name} + {topup.plan_name}"
        return EvalResult(
            plan_code=code, plan_name=name, issuer_name=quote.issuer_name, tier=quote.tier if topup is None else "BUNDLE",
            benefit_rules=rules, annual_premium=premium, gst_amount=gst, tax_credit=credit, oop=oop, tco=tco,
            curve=curve, badges=badges, warnings=warnings, india=india, plan_type=quote.plan_type,
        )

    def room_rent_sim(self, *, hospital_bill: float, sum_insured: float, room_rent_rule: str,
                      room_rent_cap_per_day: float | None, availed_room_rent_per_day: float, copay_rate: float = 0.0,
                      consumables_covered: bool = False, topup_sum_insured: float | None = None,
                      topup_deductible: float | None = None, treatment_zone: str | None = None) -> dict[str, Any]:
        rules = {"sum_insured": sum_insured, "room_rent_rule": room_rent_rule,
                 "room_rent_cap_per_day": room_rent_cap_per_day, "copay_rate": copay_rate,
                 "consumables_covered": consumables_covered}
        topup = None
        if topup_sum_insured:
            topup = {"sum_insured": topup_sum_insured,
                     "topup_deductible": topup_deductible if topup_deductible is not None else sum_insured}
        r = self.claim(hospital_bill, rules, availed_room_rent=availed_room_rent_per_day, topup_rules=topup,
                       treatment_zone=treatment_zone)
        raw = {k: float(np.asarray(v).reshape(-1)[0]) for k, v in r.items()}
        out = {k: round(v, 2) for k, v in raw.items()}
        rho = raw["rho"]
        cap = self.room_cap(rules, treatment_zone)
        explanation = [
            f"Bill split: associated charges (room, nursing, surgeon, OT) ₹{out['s_assoc']:,.0f} (55%) and "
            f"IRDAI-exempt charges (ICU, medicines, implants, diagnostics) ₹{out['s_exempt']:,.0f} (45%).",
            "ICU, medicines, implants and diagnostics are exempt from proportionate deduction under IRDAI rules.",
        ]
        if cap is None:
            explanation.append("No room-rent cap: no proportionate deduction applies.")
        elif rho < 1:
            explanation.append(
                f"Room availed ₹{availed_room_rent_per_day:,.0f}/day exceeds the ₹{cap:,.0f}/day cap, so only "
                f"{rho:.0%} of associated charges are admissible (proportionate deduction ₹"
                f"{out['proportionate_deduction_penalty']:,.0f})."
            )
        else:
            explanation.append(f"Room within the ₹{cap:,.0f}/day cap: no proportionate deduction.")
        if not consumables_covered:
            explanation.append(f"Consumables (gloves, PPE, syringes) are not covered: about 8% of the bill, "
                               f"₹{out['consumables_deduction']:,.0f}.")
        if out["copay"] > 0:
            explanation.append(f"Co-pay of {copay_rate:.0%} on the admissible claim: you pay ₹{out['copay']:,.0f}.")
        if out["sum_insured_overflow"] > 0:
            explanation.append(f"Claim exceeds the sum insured by ₹{out['sum_insured_overflow']:,.0f} (you pay this).")
        if topup:
            explanation.append(f"Super top-up pays ₹{out['topup_payout']:,.0f} above its ₹{topup['topup_deductible']:,.0f} deductible.")
        return {
            "rho": round(rho, 6),
            "s_assoc": out["s_assoc"],
            "s_exempt": out["s_exempt"],
            "admissible": out["admissible"],
            "proportionate_deduction_penalty_inr": out["proportionate_deduction_penalty"],
            "consumables_deduction_inr": out["consumables_deduction"],
            "copay_inr": out["copay"],
            "copay_nominal_inr": out["copay_nominal"],
            "base_payout": out["base_payout"],
            "topup_payout": out["topup_payout"],
            "oop": out["oop"],
            "sum_insured_overflow_inr": out["sum_insured_overflow"],
            "room_rent_cap_per_day": cap,
            "explanation": explanation,
        }


ENGINES: dict[str, BenefitEngine] = {"US": USBenefitEngine(), "IN": IndiaBenefitEngine()}
