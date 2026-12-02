import type { Market, ModeName, Provenance } from "./api/types";

export interface MarketConfig {
  market: Market;
  currency: "USD" | "INR";
  locale: string;
  flag: string;
  label: string;
  pill: string;
  regulator: "NAIC" | "IRDAI";
  regulatorLong: string;
  governanceCard: string;
  /** Annual medical trend used to project 5-year savings (mirrors API defaults). */
  trendRate: number;
  benchmarkMode: ModeName;
  clinicalMode: ModeName;
  censusTemplate: string;
  censusLabel: string;
  terms: {
    cap: string;
    capHelp: string;
    costShare: string;
    tax: string;
    family: string;
    planTiers: string;
    region: string;
    batch: string;
    perMember: string;
  };
  sources: Array<{ name: string; detail: string; provenance: Provenance; href: string }>;
}

export const MARKETS: Record<Market, MarketConfig> = {
  US: {
    market: "US",
    currency: "USD",
    locale: "en-US",
    flag: "🇺🇸",
    label: "USA",
    pill: "USA (USD $)",
    regulator: "NAIC",
    regulatorLong: "NAIC Model Bulletin on the Use of AI Systems by Insurers",
    governanceCard: "NAIC AI Governance Card",
    trendRate: 0.07,
    benchmarkMode: "US_BENCHMARK_6F",
    clinicalMode: "US_CLINICAL_MEPS",
    censusTemplate: "/templates/sample_us_employer_census.csv",
    censusLabel: "US self-funded employer census (USD)",
    terms: {
      cap: "Max out-of-pocket (MOOP)",
      capHelp: "Under the ACA, your yearly cost-sharing stops at the MOOP; the plan pays 100% beyond it.",
      costShare: "Deductible + coinsurance",
      tax: "HSA tax credit",
      family: "Family deductible & MOOP",
      planTiers: "ACA metal tier",
      region: "State",
      batch: "Self-funded employer census",
      perMember: "PMPM",
    },
    sources: [
      {
        name: "AHRQ MEPS HC-243 / HC-251",
        detail: "Full-Year Consolidated 2022–2023 microdata",
        provenance: "LIVE_OFFICIAL",
        href: "https://meps.ahrq.gov/mepsweb/data_stats/download_data_files.jsp",
      },
      {
        name: "CMS Exchange PUFs PY2026",
        detail: "Plan Attributes + Rate public use files",
        provenance: "LIVE_OFFICIAL",
        href: "https://www.cms.gov/marketplace/resources/data/public-use-files",
      },
      {
        name: "insurance.csv (legacy)",
        detail: "Brett Lantz benchmark, 1,337 deduplicated rows",
        provenance: "PUBLIC_DATASET",
        href: "https://github.com/stedy/Machine-Learning-with-R-datasets",
      },
    ],
  },
  IN: {
    market: "IN",
    currency: "INR",
    locale: "en-IN",
    flag: "🇮🇳",
    label: "India",
    pill: "India (INR ₹)",
    regulator: "IRDAI",
    regulatorLong: "IRDAI Master Circular on Health Insurance Business (May 2024)",
    governanceCard: "IRDAI Responsible AI & Policy Card",
    trendRate: 0.12,
    benchmarkMode: "IN_BENCHMARK_10F",
    clinicalMode: "IN_CLINICAL_NSS",
    censusTemplate: "/templates/sample_in_corporate_gmc_census.csv",
    censusLabel: "India corporate GMC census (INR)",
    terms: {
      cap: "Sum Insured (SI)",
      capHelp: "In India the Sum Insured caps the insurer's payout; you pay 100% above it unless a Super Top-Up kicks in.",
      costShare: "Co-pay + room-rent proportionate deduction",
      tax: "Section 80D deduction (old regime)",
      family: "Family floater vs individual policies",
      planTiers: "Sum Insured tier",
      region: "City pricing zone",
      batch: "Corporate Group Medical Cover (GMC)",
      perMember: "PEPY",
    },
    sources: [
      {
        name: "MoSPI NSS 75th Round (Sch. 25.0)",
        detail: "Published health indicators; the India clinical model trains on synthetic data matched to them",
        provenance: "CALIBRATED_FIXTURE",
        href: "https://microdata.gov.in",
      },
      {
        name: "AB PM-JAY HBP 2022",
        detail: "Health Benefit Package procedure rates (copies of the NHA annexure)",
        provenance: "OFFICIAL_SAMPLE",
        href: "https://pmjay.gov.in",
      },
      {
        name: "Medicalpremium.csv",
        detail: "986 Indian retail premium records",
        provenance: "PUBLIC_DATASET",
        href: "https://www.kaggle.com/datasets/tejashvi14/medical-insurance-premium-prediction",
      },
    ],
  },
};

export const MARKET_LIST: Market[] = ["US", "IN"];

export function isMarket(v: unknown): v is Market {
  return v === "US" || v === "IN";
}

export const PROVENANCE_LABEL: Record<Provenance, { label: string; tone: "good" | "info" | "neutral" | "warn" }> = {
  LIVE_OFFICIAL: { label: "Official data", tone: "good" },
  OFFICIAL_SAMPLE: { label: "Official sample", tone: "info" },
  PUBLIC_DATASET: { label: "Public dataset", tone: "neutral" },
  CALIBRATED_FIXTURE: { label: "Synthetic, calibrated", tone: "warn" },
};

export const DISCLAIMER =
  "MedCostIQ produces statistical estimates for education and financial planning. It is not medical advice, " +
  "not an insurance quote and not a binding offer of coverage. Consult a licensed advisor and the official policy " +
  "wording before purchasing.";

export const IN_SUM_INSURED_TIERS = [500000, 1000000, 1500000, 2500000, 5000000, 10000000] as const;

export const US_METAL_TIERS = ["BRONZE", "SILVER", "GOLD", "PLATINUM"] as const;
