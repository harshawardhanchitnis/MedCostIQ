"""Published India constants used to calibrate MedCostIQ India fixtures.

Everything in this module is either (a) a figure transcribed from an official Government of India
publication, with the citation next to it, or (b) an explicitly labelled MODELLING ASSUMPTION.
Nothing here is raw unit-level microdata.

Sources
-------
[NSS75]  MoSPI, NSS 75th Round (July 2017 - June 2018), "Key Indicators of Social Consumption in
         India: Health" (Schedule 25.0). Survey covered 113,823 households (64,552 rural, 49,271 urban).
         Every figure below cites its Statement and PDF page in the official report
         (mospi.gov.in/sites/default/files/publication_reports/KI_Health_75th_Final.pdf, 127 pages), checked
         against the PDF on 2 December 2026. Two earlier values did not match the report and were corrected
         (hospitalisation rate, outpatient spend per spell); see docs/NSS_GENERATOR_VALIDATION.md.
[CPI]    MoSPI / PIB monthly CPI press releases, All-India CPI (Base 2012=100), sub-group 6.1.02 "Health",
         Combined (rural+urban). Values read from the official release PDFs downloaded to data/raw/in_cpi_*:
           - PR December 2017 (mospi.gov.in): Nov-2017 final 132.6, Dec-2017 provisional 133.2
           - CPI_PR_12Jun25 (mospi.gov.in):   Apr-2025 final 201.1, May-2025 provisional 201.9
           - PIB release Jan-2026 (last 2012=100 release): Nov-2025 final 204.4, Dec-2025 provisional 204.8,
             YoY Health inflation Dec-2025 = 3.43 %
[HBP22]  National Health Authority, AB PM-JAY Health Benefit Package 2022, Annexure-1 "Differential price
         (by type of city)": National Reference Price (NRP) and Tier3 (Z) / Tier2 (Y) / Tier1 (X) rates.
         Copy hosted at indiaspend.com/h-library/hbp-2022-1.pdf; Tier3 (Z) column cross-checked against the
         Nagaland State Health Agency (CMHIS) HBP 2022 schedule (cmhis.nagaland.gov.in/storage/pageFiles/).
[IRDAI]  IRDAI Master Circular on Health Insurance Business, 29-May-2024 (IRDAI/HLT/CIR/MISC/115/05/2024):
         maximum pre-existing-disease waiting period 36 months; moratorium 60 months; proportionate
         deduction not applicable to ICU, medicines, implants/consumables-at-cost and diagnostics.
[GST]    GST Council, 56th meeting (Sept 2025): individual health insurance policies (incl. family
         floater and senior citizen) exempt from GST w.e.f. 22-Sep-2025; group/corporate cover remains 18 %.
"""

from __future__ import annotations

# --------------------------------------------------------------------------------------------
# Inflation: 2017-18 INR -> 2026 INR  [CPI]
# --------------------------------------------------------------------------------------------
CPI_HEALTH_NSS75_MIDPOINT = 133.2  # Dec-2017 (provisional), midpoint of the Jul-2017..Jun-2018 survey year
CPI_HEALTH_DEC_2025 = 204.8  # Dec-2025 (provisional), last release on base 2012=100
HEALTH_INFLATION_YOY_DEC_2025 = 0.0343
#: MODELLING ASSUMPTION: mid-2026 level = Dec-2025 level grown for 6 months at the Dec-2025 YoY rate.
#: (The 2012=100 series ended Dec-2025; the 2024=100 series is not chained here.)
CPI_HEALTH_MID_2026 = round(CPI_HEALTH_DEC_2025 * (1 + HEALTH_INFLATION_YOY_DEC_2025) ** 0.5, 1)
INFLATION_FACTOR_2017_18_TO_2026 = CPI_HEALTH_MID_2026 / CPI_HEALTH_NSS75_MIDPOINT  # ~1.56

# --------------------------------------------------------------------------------------------
# NSS 75th Round key indicators (2017-18 prices)  [NSS75]
# --------------------------------------------------------------------------------------------
#: cases of hospitalisation in 365 days per 1,000 population, all ages  [NSS75 Statement 3.7, p.20]
HOSP_RATE_PER_1000 = {"RURAL": 26.0, "URBAN": 34.0}
#: average medical expenditure per hospitalisation case, INR 2017-18  [NSS75 Statement 3.15, p.26]
AVG_EXP_PER_CASE = {
    ("RURAL", "PUBLIC"): 4290.0,
    ("URBAN", "PUBLIC"): 4837.0,
    ("RURAL", "PRIVATE"): 27347.0,
    ("URBAN", "PRIVATE"): 38822.0,
}
#: share of hospitalisation cases in government/public hospitals  [NSS75 Statement 3.10, p.22: 45.7 / 35.3]
PUBLIC_SHARE_OF_CASES = {"RURAL": 0.457, "URBAN": 0.353}
#: proportion of persons reporting ailment (PPRA) in the last 15 days  [NSS75 Statement 3.2, p.17]
PAP_15_DAYS = {"RURAL": 0.068, "URBAN": 0.091}
#: average medical expenditure per spell of ailment treated, all providers  [NSS75 Statement 3.20, p.30]
AVG_OP_EXP_PER_SPELL = {"RURAL": 592.0, "URBAN": 710.0}
#: share of persons covered by any health-expenditure support scheme  [NSS75 Statement 3.14, p.25:
#: not covered 85.9% rural, 80.9% urban]
INSURANCE_COVERAGE = {"RURAL": 0.141, "URBAN": 0.191}
#: MODELLING ASSUMPTION: split of coverage across scheme types (govt-funded vs employer vs retail)
COVER_MIX = {
    "RURAL": {"PMJAY": 0.12, "EMPLOYER_GMC": 0.012, "RETAIL_PRIVATE": 0.009},
    "URBAN": {"PMJAY": 0.09, "EMPLOYER_GMC": 0.056, "RETAIL_PRIVATE": 0.045},
}

# --------------------------------------------------------------------------------------------
# MODELLING ASSUMPTIONS for the synthetic generator (documented, not data)
# --------------------------------------------------------------------------------------------
#: Tier-1 corporate multi-specialty cost relative to mid-tier private (brief: 1.6-2.2x)
CORPORATE_VS_MID_PRIVATE = 1.9
#: share of private cases in corporate Tier-1 hospitals, by sector
CORPORATE_SHARE_OF_PRIVATE = {"RURAL": 0.10, "URBAN": 0.22}
#: city pricing-zone severity multipliers (normalised away by calibration within sector x facility)
ZONE_SEVERITY = {"ZONE_1": 1.25, "ZONE_2": 1.0, "ZONE_3": 0.82}
#: PM-JAY cashless package pricing reduces billed cost per case vs. market rate
PMJAY_SEVERITY = 0.70
#: service-line shares of a hospitalisation bill by facility class (bed+surgery+doctor / medicines / diagnostics)
INPATIENT_SHARES = {
    "PUBLIC": (0.30, 0.48, 0.22),
    "PRIVATE_MID": (0.55, 0.30, 0.15),
    "CORPORATE_TIER1": (0.60, 0.26, 0.14),
}
#: Gamma shape for per-case severity (CV = 1/sqrt(k) ~ 1.25) and per-spell OP severity
SEVERITY_SHAPE_IP = 0.65
SEVERITY_SHAPE_OP = 1.1

# --------------------------------------------------------------------------------------------
# PM-JAY private-market benchmark multipliers (MODELLING ASSUMPTION)
# --------------------------------------------------------------------------------------------
#: Typical Tier-1 private / corporate hospital price relative to the PM-JAY Tier1(X) package rate.
#: Benchmarks used to communicate "what this might cost privately"; they are NOT data.
PRIVATE_MULTIPLIER_BY_SPECIALTY_CODE = {
    "BM": 2.5,  # Burns management
    "MC": 2.6,  # Cardiology
    "SV": 2.8,  # Cardio-thoracic & vascular surgery
    "ER": 3.0,  # Emergency room packages
    "SG": 3.0,  # General surgery
    "MG": 3.5,  # General medicine (per-day packages are far below private ward rates)
    "IN": 2.5,  # Interventional neuroradiology
    "MM": 2.5,  # Mental disorders
    "MO": 2.2,  # Medical oncology
    "MN": 3.0,  # Neonatal care
    "SN": 3.5,  # Neurosurgery
    "SO": 3.2,  # Obstetrics & gynaecology
    "SE": 2.8,  # Ophthalmology
    "SB": 3.0,  # Orthopaedics
    "SL": 3.0,  # ENT / otorhinolaryngology
    "MP": 3.0,  # Paediatric medical management
    "SS": 3.0,  # Paediatric surgery
    "SP": 3.5,  # Plastic & reconstructive surgery
    "ST": 3.0,  # Polytrauma
    "MR": 2.2,  # Radiation oncology
    "SC": 3.0,  # Surgical oncology
    "SU": 3.0,  # Urology
    "ID": 3.0,  # Infectious diseases
    "PM": 2.0,  # Palliative medicine
    "SM": 3.0,  # Oral & maxillofacial surgery
    "OT": 2.5,  # Organ & tissue transplant
}

#: Canonical specialty names keyed by the 2-letter HBP 2022 procedure-code prefix
SPECIALTY_NAMES = {
    "BM": "Burns Management", "ER": "Emergency Room Packages", "ID": "Infectious Diseases",
    "IN": "Interventional Neuroradiology", "MC": "Cardiology", "MG": "General Medicine",
    "MM": "Mental Disorders", "MN": "Neonatal Care", "MO": "Medical Oncology",
    "MP": "Paediatric Medical Management", "MR": "Radiation Oncology", "OT": "Organ & Tissue Transplant",
    "PM": "Palliative Medicine", "SB": "Orthopaedics", "SC": "Surgical Oncology", "SE": "Ophthalmology",
    "SG": "General Surgery", "SL": "ENT (Otorhinolaryngology)", "SM": "Oral & Maxillofacial Surgery",
    "SN": "Neurosurgery", "SO": "Obstetrics & Gynaecology", "SP": "Plastic & Reconstructive Surgery",
    "SS": "Paediatric Surgery", "ST": "Polytrauma", "SU": "Urology", "SV": "Cardio-thoracic & Vascular Surgery",
}
DEFAULT_PRIVATE_MULTIPLIER = 3.0

# --------------------------------------------------------------------------------------------
# Regulatory constants  [IRDAI] [GST]
# --------------------------------------------------------------------------------------------
MAX_PED_WAITING_MONTHS = 36
MORATORIUM_MONTHS = 60
GST_RETAIL = 0.0
GST_GROUP = 0.18
