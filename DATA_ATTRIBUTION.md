# Data Attribution & Provenance

MedCostIQ keeps every market's data strictly separate (US data is USD only, India data is INR only; nothing is
currency-converted). Each trained model records a `data_provenance` stamp that the UI always shows:

| Stamp | Meaning |
| --- | --- |
| `LIVE_OFFICIAL` | Trained on the full official government files, downloaded by the pipeline |
| `OFFICIAL_SAMPLE` | A committed subsample of official government data (for offline CI / Docker) |
| `PUBLIC_DATASET` | A community / educational public dataset (Kaggle origin) |
| `CALIBRATED_FIXTURE` | **Synthetic** records calibrated to published aggregate statistics — not microdata |

Raw downloads live in `data/raw/` (git-ignored). Every processed or fixture parquet has a
`*.provenance.json` sidecar with row counts, source description, and SHA-256 hashes of the input files.

## United States (USD)

### US-1 · AHRQ Medical Expenditure Panel Survey (MEPS), Full-Year Consolidated files
* **HC-243 (2022)** — `https://meps.ahrq.gov/data_files/pufs/h243/h243dta.zip`
* **HC-251 (2023)** — `https://meps.ahrq.gov/data_files/pufs/h251/h251dta.zip`
* Publisher: Agency for Healthcare Research and Quality, U.S. Department of Health & Human Services.
* License: U.S. Government work, public domain. AHRQ asks that users cite MEPS and not try to identify individuals.
  MedCostIQ uses no direct identifiers and never links records.
* Use: `US_CLINICAL_MEPS` model (40,210 persons with positive survey weight, 2022 + 2023 pooled).
  Expenditures are re-based to 2026 USD with BLS CPI-U Medical Care.
* Committed fixture: `data/fixtures/us_meps_sample.parquet` — a 4,000-person spend-stratified subsample (`OFFICIAL_SAMPLE`).
* Suggested citation: *Agency for Healthcare Research and Quality. Medical Expenditure Panel Survey, Full Year
  Consolidated Data Files HC-243 (2022) and HC-251 (2023). Rockville, MD.*

### US-2 · CMS Health Insurance Exchange Public Use Files (Plan Attributes PUF + Rate PUF), PY2026
* `https://download.cms.gov/marketplace-puf/2026/plan-attributes-puf.zip`
* `https://download.cms.gov/marketplace-puf/2026/rate-puf.zip`
* Publisher: Centers for Medicare & Medicaid Services (CCIIO). License: U.S. Government work, public domain.
* Use: real ACA Marketplace QHPs (HealthCare.gov states) — deductibles, coinsurance, MOOP, HSA eligibility, and
  age-rated premiums with tobacco loads for the `USBenefitEngine`.
* Committed fixtures: `us_cms_plans_sample.parquet` (133 plans, 14 states, all four metal tiers) and
  `us_cms_rates_sample.parquet` (`OFFICIAL_SAMPLE`). Premiums are list prices before any APTC subsidy.

### US-3 · Legacy `insurance.csv` (Medical Cost Personal Datasets)
* Origin: Brett Lantz, *Machine Learning with R* (Packt); redistributed on Kaggle as "Medical Cost Personal
  Datasets" (Miri Choi). It is simulated teaching data based on US Census demographics, not real claims.
  Licence (Kaggle dataset API, checked 2 December 2026): "Database: Open Database, Contents: Database Contents",
  i.e. the Open Database License (ODbL) 1.0 for the database and the Database Contents License for its contents.
  Redistribution is allowed with attribution and share-alike.
* Use: `US_BENCHMARK_6F`, plus the before/after benchmark against the original notebook.
* Preserved byte-for-byte in `legacy/insurance.csv`. Deduplicated copy (1,338 → 1,337 rows):
  `data/fixtures/us_legacy_clean.parquet` (`PUBLIC_DATASET`).

### Supporting series · BLS CPI-U Medical Care (CUUR0000SAM)
* `https://api.bls.gov/publicAPI/v1/timeseries/data/CUUR0000SAM` (public domain), used only to re-base MEPS
  dollars: 2022 = 546.553, 2023 = 549.084, 2026 (Jan–Oct mean) = 592.860.

## India (INR)

### IN-1 · MoSPI NSS 75th Round, Schedule 25.0 "Household Social Consumption: Health" (July 2017 – June 2018)
* Portal: `https://microdata.gov.in` (catalogue `DDI-IND-MOSPI-NSSO-75Rnd-Sch25.0-July2017-June2018`).
  Publisher: National Statistics Office, Ministry of Statistics & Programme Implementation, Government of India.
* Access: unit-level files need free registration on the portal, so **they are not downloaded automatically**.
  `ml/pipelines/ingest_in_nss.py --input-dir <folder>` harmonises the files once you download them yourself.
* Committed fixture `data/fixtures/in_nss_sample.parquet` is **synthetic** (`CALIBRATED_FIXTURE`). It was generated
  to match the published NSS 75th Round key indicators (hospitalisation rates, public vs. private cost per case,
  rural/urban split, insurance coverage) and inflated to 2026 INR. Every constant cites its Statement and page in
  the official report (MoSPI, *Key Indicators of Social Consumption in India: Health*, KI_Health_75th_Final.pdf);
  see `ml/pipelines/india_calibration.py` and the generated comparison in `docs/NSS_GENERATOR_VALIDATION.md`.
  It is **not** NSS microdata and makes no claim about individual households.

### IN-2 · Ayushman Bharat PM-JAY Health Benefit Package (HBP) rates
* Publisher: National Health Authority (NHA), Government of India; state copies are published by State Health Agencies.
* Copy used: the NHA HBP 2022 Annexure-1 as hosted by IndiaSpend (`indiaspend.com/h-library/hbp-2022-1.pdf`), with the
  Tier-3 column cross-checked against the Nagaland State Health Agency's published schedule. NHA's own file
  (`nha.gov.in/img/resources/HBP2022.pdf`) blocks automated download. To switch to it, download it in a browser into
  a folder and run `python -m pipelines.ingest_in_pmjay --source live --input-dir <folder>`; the parser was written
  for the Annexure-1 layout and has not yet been run on NHA's own file.
* Use: `data/fixtures/in_pmjay_hbp_sample.parquet` procedure reference (Tier-1/2/3 public package rates) and the
  `india_procedure_rates` table. Source files and parsing notes are recorded in the parquet's provenance sidecar.
  The private-hospital multipliers are documented benchmark assumptions, not NHA data.

### IN-3 · Kaggle "Medical Insurance Premium Prediction" (`Medicalpremium.csv`, Tejashvi)
* 986 Indian policy holders, 11 columns, premium in INR. Community / educational dataset.
* Kaggle needs a login to download, so the committed copy was retrieved from three independent public GitHub
  mirrors whose files were byte-identical (PanyiDong/InsurAutoML, kaiser1999/Financial-Data-Analytics,
  scmlewis/Medical-Insurance-Premium-Prediction).
* Licence (Kaggle dataset API, checked 2 December 2026): **CC0 1.0 Public Domain**, so the committed fixture may be
  redistributed. The pipeline also accepts your own download via `--input-csv`.

### IN-4 · Representative IRDAI retail health plan catalogue
* `data/fixtures/in_irdai_plans_sample.parquet` + `in_irdai_rates_sample.parquet` (`CALIBRATED_FIXTURE`).
* These are representative benchmark products from **fictional issuers**, built to follow IRDAI rules:
  Master Circular on Health Insurance Business (29 May 2024) with a 36-month maximum PED waiting period and a
  60-month moratorium; the Arogya Sanjeevani standard-product structure; and the GST exemption for individual
  health policies from 22 September 2025. They are **not live insurer quotes**.

### Proposed real data for the India clinical model (not implemented)
The best candidate to replace the synthetic IN-1 data is the **NSS 80th Round, Household Social Consumption: Health
(January to December 2025)**, published by MoSPI: `https://microdata.gov.in/NADA/index.php/catalog/290`.
* Content: 139,732 households (about 651,700 people, going by the file sizes). Medical spending is recorded per hospital stay (file `hhscsL4`) and per
  illness (`hhscsL5`), each linked to the person, so a yearly total per person can be added up.
* Access: free for non-commercial use, after registering on the portal and signing its undertaking. Commercial use needs
  a proposal and a fee.
* Terms (Revised Guidelines for Statistical Data Dissemination, Gazette of India, notified 27 April 2026): this is
  **registered-access, not openly licensed** data. It may not be shared without MoSPI's approval, nobody may be
  re-identified, and publications must cite the source.
* Consequence for this repository: neither the raw data nor any sample of it could be committed. The model files include a
  500-row reference sample today, which would have to be replaced by synthetic rows first.

A short search found no openly licensed Indian data set with person-level health spending.

### Supplemental references (documentation only, not ingested)
* IIPS **LASI Wave 1** (`https://iipsindia.ac.in/content/lasi-data`): chronic morbidity and OOP spending, age 45+.
* **NFHS-5** (`https://rchiips.org/nfhs/`, DHS Program): district-level diabetes and hypertension prevalence.

## Synthetic batch templates
`data/fixtures/sample_us_employer_census.csv` and `sample_in_corporate_gmc_census.csv` are synthetic
500-member censuses with opaque IDs and no personal data. They exist to demonstrate batch underwriting.

## Disclaimer
MedCostIQ is an educational and analytical tool. Its estimates are not medical advice, not an insurance quote,
and not a binding actuarial opinion.
