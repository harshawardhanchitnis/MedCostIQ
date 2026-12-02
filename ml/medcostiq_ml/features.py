"""Single source of truth for the four isolated MedCostIQ model suites.

Every market (US / IN) owns its own feature schema, target, currency and
data provenance.  Nothing here converts currencies: a US model only ever sees
USD inputs/targets and an India model only ever sees INR inputs/targets.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

import numpy as np

Market = Literal["US", "IN"]
Currency = Literal["USD", "INR"]
ModeName = Literal["US_BENCHMARK_6F", "US_CLINICAL_MEPS", "IN_BENCHMARK_10F", "IN_CLINICAL_NSS"]
FeatureKind = Literal["numeric", "integer", "boolean", "categorical"]

#: Allowed provenance stamps (stored on every model version).
#: LIVE_OFFICIAL      - trained on full official government files downloaded by the pipeline
#: OFFICIAL_SAMPLE    - trained on a committed subsample of official government microdata
#: PUBLIC_DATASET     - trained on a community/educational public dataset (Kaggle-origin CSV)
#: CALIBRATED_FIXTURE - trained on a synthetic fixture calibrated to published aggregate statistics
DATA_PROVENANCE = ("LIVE_OFFICIAL", "OFFICIAL_SAMPLE", "PUBLIC_DATASET", "CALIBRATED_FIXTURE")

MODES: tuple[str, ...] = ("US_BENCHMARK_6F", "US_CLINICAL_MEPS", "IN_BENCHMARK_10F", "IN_CLINICAL_NSS")


@dataclass(frozen=True)
class Feature:
    name: str
    kind: FeatureKind
    label: str
    default: Any
    min: float | None = None
    max: float | None = None
    categories: tuple[str, ...] | None = None
    category_labels: tuple[str, ...] | None = None
    group: str = "demographic"
    modifiable: bool = False  # exposed as a what-if lever in the counterfactual simulator
    nullable: bool = False
    help: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["categories"] = list(self.categories) if self.categories else None
        d["category_labels"] = list(self.category_labels) if self.category_labels else None
        return d


@dataclass(frozen=True)
class ServiceLine:
    key: str
    label: str


@dataclass(frozen=True)
class ModeSpec:
    mode: str
    market: Market
    currency: Currency
    title: str
    description: str
    target: str
    target_label: str
    features: tuple[Feature, ...]
    service_lines: tuple[ServiceLine, ...] = field(default_factory=tuple)
    zero_inflated: bool = False
    #: Ordered subgroup columns (derived in fairness.py) audited for parity
    fairness_groups: tuple[str, ...] = ()
    cost_year: int = 2026
    #: Fields an API caller must send; every other field may fall back to its documented default
    required_fields: tuple[str, ...] = ()

    @property
    def feature_names(self) -> list[str]:
        return [f.name for f in self.features]

    def feature(self, name: str) -> Feature:
        for f in self.features:
            if f.name == name:
                return f
        raise KeyError(name)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "market": self.market,
            "currency": self.currency,
            "title": self.title,
            "description": self.description,
            "target": self.target,
            "target_label": self.target_label,
            "features": [f.to_dict() for f in self.features],
            "service_lines": [asdict(s) for s in self.service_lines],
            "zero_inflated": self.zero_inflated,
            "fairness_groups": list(self.fairness_groups),
            "cost_year": self.cost_year,
            "required_fields": list(self.required_fields),
        }


def _b(name: str, label: str, group: str = "clinical", modifiable: bool = False, help: str = "") -> Feature:
    return Feature(name, "boolean", label, False, group=group, modifiable=modifiable, help=help)


SEX = Feature("sex", "categorical", "Sex", "female", categories=("female", "male"), category_labels=("Female", "Male"))

# --------------------------------------------------------------------------------------
# United States
# --------------------------------------------------------------------------------------
US_BENCHMARK_6F = ModeSpec(
    mode="US_BENCHMARK_6F",
    market="US",
    currency="USD",
    title="US Quick Benchmark (6 features)",
    description=(
        "Annual individual medical insurance charges from the original 6-feature "
        "insurance.csv benchmark (Brett Lantz, Machine Learning with R), deduplicated to 1,337 rows."
    ),
    target="charges",
    target_label="Annual billed medical charges (USD)",
    features=(
        Feature("age", "integer", "Age", 35, 18, 64),
        SEX,
        Feature("bmi", "numeric", "Body-mass index", 28.0, 15.0, 55.0, group="lifestyle", modifiable=True),
        Feature("children", "integer", "Dependent children", 0, 0, 5),
        Feature("smoker", "boolean", "Tobacco smoker", False, group="lifestyle", modifiable=True),
        Feature(
            "region",
            "categorical",
            "US region",
            "southeast",
            categories=("northeast", "northwest", "southeast", "southwest"),
            category_labels=("Northeast", "Northwest", "Southeast", "Southwest"),
        ),
    ),
    fairness_groups=("sex", "age_band", "region"),
    required_fields=("age", "sex", "bmi", "children", "smoker", "region"),
    cost_year=2013,  # insurance.csv is a historical teaching dataset; charges are not re-based
)

US_CLINICAL_MEPS = ModeSpec(
    mode="US_CLINICAL_MEPS",
    market="US",
    currency="USD",
    title="US Clinical Spend (AHRQ MEPS)",
    description=(
        "Total annual healthcare expenditure (all payers) learned from AHRQ MEPS Full-Year "
        "Consolidated files HC-243 (2022) and HC-251 (2023), re-based to 2026 USD with CPI-U Medical Care."
    ),
    target="total_expenditure",
    target_label="Total annual medical expenditure, all payers (2026 USD)",
    features=(
        Feature("age", "integer", "Age", 40, 0, 85, help="MEPS top-codes age at 85"),
        SEX,
        Feature(
            "region",
            "categorical",
            "Census region",
            "SOUTH",
            categories=("NORTHEAST", "MIDWEST", "SOUTH", "WEST"),
            category_labels=("Northeast", "Midwest", "South", "West"),
        ),
        Feature("family_size", "integer", "Family size", 2, 1, 10, group="socioeconomic"),
        Feature(
            "income_poverty_tier",
            "categorical",
            "Income vs. federal poverty line",
            "MIDDLE",
            categories=("POOR", "NEAR_POOR", "LOW", "MIDDLE", "HIGH"),
            category_labels=("Poor (<100% FPL)", "Near poor (100-125%)", "Low (125-200%)", "Middle (200-400%)", "High (400%+)"),
            group="socioeconomic",
        ),
        Feature(
            "insurance_coverage_type",
            "categorical",
            "Current coverage",
            "PRIVATE",
            categories=("PRIVATE", "PUBLIC", "UNINSURED"),
            category_labels=("Any private", "Public only", "Uninsured"),
            group="socioeconomic",
        ),
        Feature("employed", "boolean", "Currently employed", True, group="socioeconomic"),
        Feature("bmi", "numeric", "Body-mass index", 28.0, 12.0, 60.0, group="lifestyle", modifiable=True, nullable=True,
                help="Adults only in MEPS; ignored for ages under 18"),
        Feature("smoker", "boolean", "Currently smokes", False, group="lifestyle", modifiable=True),
        _b("diabetes", "Diabetes", modifiable=True, help="Toggle off to simulate well-controlled / remission"),
        _b("hypertension", "High blood pressure", modifiable=True),
        _b("high_cholesterol", "High cholesterol", modifiable=True),
        _b("heart_disease", "Coronary / other heart disease"),
        _b("stroke", "Prior stroke"),
        _b("copd", "Emphysema / COPD"),
        _b("asthma", "Asthma"),
        _b("cancer", "Cancer diagnosis (ever)"),
        _b("arthritis", "Arthritis"),
        _b("adl_limitation", "Needs help with daily activities (ADL/IADL)"),
        Feature("physical_health_rating", "integer", "Self-rated physical health (1 excellent - 5 poor)", 2, 1, 5,
                group="health_status", modifiable=True),
        Feature("mental_health_rating", "integer", "Self-rated mental health (1 excellent - 5 poor)", 2, 1, 5,
                group="health_status", modifiable=True),
    ),
    service_lines=(
        ServiceLine("rx", "Prescription drugs"),
        ServiceLine("outpatient", "Office & outpatient visits"),
        ServiceLine("er", "Emergency room"),
        ServiceLine("inpatient", "Inpatient hospital stays"),
        ServiceLine("other", "Dental, vision, home health & other"),
    ),
    zero_inflated=True,
    fairness_groups=("sex", "age_band", "region"),
    required_fields=("age", "sex"),
)

# --------------------------------------------------------------------------------------
# India
# --------------------------------------------------------------------------------------
IN_BENCHMARK_10F = ModeSpec(
    mode="IN_BENCHMARK_10F",
    market="IN",
    currency="INR",
    title="India Retail Premium Benchmark (10 features)",
    description=(
        "Annual retail health insurance premium (INR) learned from the public Kaggle "
        "Medicalpremium.csv dataset (986 Indian policy holders)."
    ),
    target="premium_price",
    target_label="Annual retail health insurance premium (INR)",
    features=(
        Feature("age", "integer", "Age", 40, 18, 66),
        Feature("height_cm", "integer", "Height (cm)", 168, 140, 200, group="lifestyle"),
        Feature("weight_kg", "integer", "Weight (kg)", 75, 40, 140, group="lifestyle", modifiable=True),
        _b("diabetes", "Diabetes"),
        _b("blood_pressure_problems", "Blood pressure problems"),
        _b("any_transplants", "Any organ transplant"),
        _b("any_chronic_diseases", "Any chronic disease"),
        _b("known_allergies", "Known allergies"),
        _b("history_of_cancer_in_family", "Family history of cancer"),
        Feature("number_of_major_surgeries", "integer", "Major surgeries", 0, 0, 3, group="clinical"),
    ),
    fairness_groups=("age_band", "bmi_band"),
    required_fields=("age", "height_cm", "weight_kg"),
)

IN_STATES = (
    "ANDHRA_PRADESH", "ASSAM", "BIHAR", "CHHATTISGARH", "DELHI", "GUJARAT", "HARYANA", "JHARKHAND",
    "KARNATAKA", "KERALA", "MADHYA_PRADESH", "MAHARASHTRA", "ODISHA", "PUNJAB", "RAJASTHAN",
    "TAMIL_NADU", "TELANGANA", "UTTAR_PRADESH", "UTTARAKHAND", "WEST_BENGAL", "OTHER",
)

IN_CLINICAL_NSS = ModeSpec(
    mode="IN_CLINICAL_NSS",
    market="IN",
    currency="INR",
    title="India Clinical Spend (NSS 75th Round + PM-JAY HBP)",
    description=(
        "Annual medical & hospitalisation expenditure (INR) by city pricing zone, hospital class and "
        "comorbidity burden, calibrated to MoSPI NSS 75th Round (Schedule 25.0) key indicators and "
        "PM-JAY HBP 2022 package rates, re-based to 2026 INR with CPI (Health)."
    ),
    target="total_expenditure",
    target_label="Total annual medical & hospitalisation expenditure (2026 INR)",
    features=(
        Feature("age", "integer", "Age", 40, 0, 90),
        SEX,
        Feature("state", "categorical", "State / UT", "MAHARASHTRA", categories=IN_STATES,
                category_labels=tuple(s.replace("_", " ").title() for s in IN_STATES)),
        Feature("city_tier", "categorical", "City pricing zone", "ZONE_1",
                categories=("ZONE_1", "ZONE_2", "ZONE_3"),
                category_labels=("Zone 1 - Metro", "Zone 2 - Tier-2 city", "Zone 3 - Rest of India"),
                group="geography", modifiable=True),
        Feature("urban_rural", "categorical", "Sector", "URBAN", categories=("URBAN", "RURAL"),
                category_labels=("Urban", "Rural"), group="geography"),
        Feature("hospital_preference", "categorical", "Preferred hospital class", "PRIVATE_MID",
                categories=("PUBLIC", "PRIVATE_MID", "CORPORATE_TIER1"),
                category_labels=("Public / government", "Mid-tier private", "Tier-1 corporate multi-specialty"),
                group="care_choice", modifiable=True),
        Feature("income_quintile", "integer", "Household consumption quintile (1 lowest - 5 highest)", 3, 1, 5,
                group="socioeconomic"),
        Feature("bmi", "numeric", "Body-mass index", 24.5, 13.0, 55.0, group="lifestyle", modifiable=True),
        Feature("tobacco_user", "boolean", "Tobacco user (smoked or chewed)", False, group="lifestyle", modifiable=True),
        _b("diabetes", "Diabetes", modifiable=True),
        _b("hypertension", "Hypertension", modifiable=True),
        _b("heart_disease", "Heart disease"),
        _b("asthma", "Asthma / chronic respiratory"),
        _b("cancer_history", "Cancer history"),
        Feature("major_surgeries", "integer", "Major surgeries (lifetime)", 0, 0, 3, group="clinical"),
        Feature("existing_cover", "categorical", "Existing cover", "UNINSURED",
                categories=("UNINSURED", "PMJAY", "EMPLOYER_GMC", "RETAIL_PRIVATE"),
                category_labels=("Uninsured", "Ayushman Bharat PM-JAY", "Employer group (GMC)", "Retail private policy"),
                group="socioeconomic"),
    ),
    service_lines=(
        ServiceLine("hospital_bed_surgery", "Hospital bed, surgery & doctor fees"),
        ServiceLine("medicines", "Medicines"),
        ServiceLine("diagnostics", "Diagnostics & tests"),
        ServiceLine("outpatient", "Outpatient consultations"),
    ),
    zero_inflated=True,
    fairness_groups=("sex", "age_band", "urban_rural", "city_tier"),
    required_fields=("age", "city_tier"),
)

MODE_SPECS: dict[str, ModeSpec] = {
    s.mode: s for s in (US_BENCHMARK_6F, US_CLINICAL_MEPS, IN_BENCHMARK_10F, IN_CLINICAL_NSS)
}

MARKET_CURRENCY: dict[str, str] = {"US": "USD", "IN": "INR"}


def get_spec(mode: str) -> ModeSpec:
    try:
        return MODE_SPECS[mode]
    except KeyError as exc:  # pragma: no cover - defensive
        raise ValueError(f"Unknown mode {mode!r}; expected one of {sorted(MODE_SPECS)}") from exc


def modes_for_market(market: str) -> list[ModeSpec]:
    return [s for s in MODE_SPECS.values() if s.market == market]


def coerce_payload(spec: ModeSpec, payload: dict[str, Any], *, strict: bool = True) -> dict[str, Any]:
    """Validate a raw input payload against the mode schema, applying defaults (see ``coerce_payload_report``)."""
    return coerce_payload_report(spec, payload, strict=strict)[0]


def coerce_payload_report(spec: ModeSpec, payload: dict[str, Any], *, strict: bool = True,
                          require: bool = False) -> tuple[dict[str, Any], list[str]]:
    """Validate a raw input payload against the mode schema.

    Returns ``(clean, defaults_applied)``. Raises ``ValueError`` with a precise message on unknown fields,
    out-of-range numbers or invalid categories.

    * ``strict`` (API JSON): booleans must be real booleans, integers must be whole numbers, numbers must be
      numbers (a list or a bool is never coerced).
    * not strict (CSV batch rows): "yes"/"1"/"true" strings are accepted for booleans and whole-number floats
      such as ``3.0`` for integers.
    * ``require``: the mode's ``required_fields`` must be present (an empty request is not silently priced with
      every default).
    """
    unknown = set(payload) - set(spec.feature_names)
    if strict and unknown:
        raise ValueError(f"Unknown field(s) for {spec.mode}: {sorted(unknown)}")
    out: dict[str, Any] = {}
    defaults: list[str] = []
    for f in spec.features:
        if f.name not in payload:
            defaults.append(f.name)
        v = payload.get(f.name, f.default)
        if isinstance(v, float) and v != v and f.nullable:  # NaN from a dataframe row
            v = None
        if v is None:
            if f.nullable:
                out[f.name] = None
                continue
            v = f.default
        if f.kind == "boolean":
            out[f.name] = _coerce_bool(f, v, strict)
        elif f.kind in ("numeric", "integer"):
            out[f.name] = _coerce_number(f, v, strict)
        else:
            if isinstance(v, list | tuple | dict | bool):
                raise ValueError(f"{f.name}: expected one of {list(f.categories or ())}, got {v!r}")
            sv = str(v).strip()
            assert f.categories is not None
            match = next((c for c in f.categories if c.lower() == sv.lower()), None)
            if match is None:
                raise ValueError(f"{f.name}: {sv!r} not in {list(f.categories)}")
            out[f.name] = match
    if require:  # checked after the values that were sent, so a bad value is reported first
        missing = [n for n in spec.required_fields if payload.get(n) is None]
        if missing:
            raise ValueError(f"Missing required field(s) for {spec.mode}: {missing}")
    return out, defaults


def _coerce_bool(f: Feature, v: Any, strict: bool) -> bool:
    if isinstance(v, bool | np.bool_):
        return bool(v)
    if strict:
        raise ValueError(f"{f.name}: expected true or false, got {v!r}")
    if isinstance(v, str):
        lv = v.strip().lower()
        if lv in {"1", "true", "yes", "y"}:
            return True
        if lv in {"0", "false", "no", "n", ""}:
            return False
    if isinstance(v, int | float | np.integer | np.floating) and float(v) in (0.0, 1.0):
        return bool(v)
    raise ValueError(f"{f.name}: expected boolean, got {v!r}")


def _coerce_number(f: Feature, v: Any, strict: bool) -> float | int:
    if isinstance(v, bool | np.bool_ | list | tuple | dict) or (strict and isinstance(v, str)):
        raise ValueError(f"{f.name}: expected number, got {v!r}")
    try:
        num = float(v)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{f.name}: expected number, got {v!r}") from exc
    if num != num or num in (float("inf"), float("-inf")):
        raise ValueError(f"{f.name}: must be a finite number")
    if f.kind == "integer" and num != int(num):
        raise ValueError(f"{f.name}: expected a whole number, got {v!r}")
    if f.min is not None and num < f.min:
        raise ValueError(f"{f.name}: {num} is below minimum {f.min}")
    if f.max is not None and num > f.max:
        raise ValueError(f"{f.name}: {num} is above maximum {f.max}")
    return int(num) if f.kind == "integer" else float(num)
