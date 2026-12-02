/**
 * Static mirror of ml/medcostiq_ml/features.py (MODE_SPECS). The estimator prefers the live
 * schema from GET /api/v1/meta/modes and only falls back to this copy when the API is unreachable.
 * Do not invent fields here — change features.py first.
 */
import type { FeatureSpec, FeatureValue, Inputs, Market, ModeName, ModeSpec } from "./api/types";

type F = Partial<FeatureSpec> & Pick<FeatureSpec, "name" | "kind" | "label" | "default">;

function f(x: F): FeatureSpec {
  return {
    min: null,
    max: null,
    categories: null,
    category_labels: null,
    group: "demographic",
    modifiable: false,
    nullable: false,
    help: "",
    ...x,
  };
}

const b = (name: string, label: string, extra: Partial<FeatureSpec> = {}): FeatureSpec =>
  f({ name, kind: "boolean", label, default: false, group: "clinical", ...extra });

const SEX = f({
  name: "sex",
  kind: "categorical",
  label: "Sex",
  default: "female",
  categories: ["female", "male"],
  category_labels: ["Female", "Male"],
});

const IN_STATES = [
  "ANDHRA_PRADESH", "ASSAM", "BIHAR", "CHHATTISGARH", "DELHI", "GUJARAT", "HARYANA", "JHARKHAND",
  "KARNATAKA", "KERALA", "MADHYA_PRADESH", "MAHARASHTRA", "ODISHA", "PUNJAB", "RAJASTHAN",
  "TAMIL_NADU", "TELANGANA", "UTTAR_PRADESH", "UTTARAKHAND", "WEST_BENGAL", "OTHER",
];
const titleCase = (s: string) =>
  s
    .toLowerCase()
    .split("_")
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(" ");

export const STATIC_MODES: Record<ModeName, ModeSpec> = {
  US_BENCHMARK_6F: {
    mode: "US_BENCHMARK_6F",
    market: "US",
    currency: "USD",
    title: "US Quick Benchmark (6 features)",
    description:
      "Annual individual medical insurance charges from the original 6-feature insurance.csv benchmark (Brett Lantz, Machine Learning with R), deduplicated to 1,337 rows.",
    target: "charges",
    target_label: "Annual billed medical charges (USD)",
    features: [
      f({ name: "age", kind: "integer", label: "Age", default: 35, min: 18, max: 64 }),
      SEX,
      f({ name: "bmi", kind: "numeric", label: "Body-mass index", default: 28, min: 15, max: 55, group: "lifestyle", modifiable: true }),
      f({ name: "children", kind: "integer", label: "Dependent children", default: 0, min: 0, max: 5 }),
      f({ name: "smoker", kind: "boolean", label: "Tobacco smoker", default: false, group: "lifestyle", modifiable: true }),
      f({
        name: "region",
        kind: "categorical",
        label: "US region",
        default: "southeast",
        categories: ["northeast", "northwest", "southeast", "southwest"],
        category_labels: ["Northeast", "Northwest", "Southeast", "Southwest"],
      }),
    ],
    service_lines: [],
    zero_inflated: false,
    fairness_groups: ["sex", "age_band", "region"],
    cost_year: 2013,
  },
  US_CLINICAL_MEPS: {
    mode: "US_CLINICAL_MEPS",
    market: "US",
    currency: "USD",
    title: "US Clinical Spend (AHRQ MEPS)",
    description:
      "Total annual healthcare expenditure (all payers) learned from AHRQ MEPS Full-Year Consolidated files HC-243 (2022) and HC-251 (2023), re-based to 2026 USD with CPI-U Medical Care.",
    target: "total_expenditure",
    target_label: "Total annual medical expenditure, all payers (2026 USD)",
    features: [
      f({ name: "age", kind: "integer", label: "Age", default: 40, min: 0, max: 85, help: "MEPS top-codes age at 85" }),
      SEX,
      f({
        name: "region",
        kind: "categorical",
        label: "Census region",
        default: "SOUTH",
        categories: ["NORTHEAST", "MIDWEST", "SOUTH", "WEST"],
        category_labels: ["Northeast", "Midwest", "South", "West"],
      }),
      f({ name: "family_size", kind: "integer", label: "Family size", default: 2, min: 1, max: 10, group: "socioeconomic" }),
      f({
        name: "income_poverty_tier",
        kind: "categorical",
        label: "Income vs. federal poverty line",
        default: "MIDDLE",
        categories: ["POOR", "NEAR_POOR", "LOW", "MIDDLE", "HIGH"],
        category_labels: ["Poor (<100% FPL)", "Near poor (100-125%)", "Low (125-200%)", "Middle (200-400%)", "High (400%+)"],
        group: "socioeconomic",
      }),
      f({
        name: "insurance_coverage_type",
        kind: "categorical",
        label: "Current coverage",
        default: "PRIVATE",
        categories: ["PRIVATE", "PUBLIC", "UNINSURED"],
        category_labels: ["Any private", "Public only", "Uninsured"],
        group: "socioeconomic",
      }),
      f({ name: "employed", kind: "boolean", label: "Currently employed", default: true, group: "socioeconomic" }),
      f({
        name: "bmi",
        kind: "numeric",
        label: "Body-mass index",
        default: 28,
        min: 12,
        max: 60,
        group: "lifestyle",
        modifiable: true,
        nullable: true,
        help: "Adults only in MEPS; ignored for ages under 18",
      }),
      f({ name: "smoker", kind: "boolean", label: "Currently smokes", default: false, group: "lifestyle", modifiable: true }),
      b("diabetes", "Diabetes", { modifiable: true, help: "Toggle off to simulate well-controlled / remission" }),
      b("hypertension", "High blood pressure", { modifiable: true }),
      b("high_cholesterol", "High cholesterol", { modifiable: true }),
      b("heart_disease", "Coronary / other heart disease"),
      b("stroke", "Prior stroke"),
      b("copd", "Emphysema / COPD"),
      b("asthma", "Asthma"),
      b("cancer", "Cancer diagnosis (ever)"),
      b("arthritis", "Arthritis"),
      b("adl_limitation", "Needs help with daily activities (ADL/IADL)"),
      f({
        name: "physical_health_rating",
        kind: "integer",
        label: "Self-rated physical health (1 excellent - 5 poor)",
        default: 2,
        min: 1,
        max: 5,
        group: "health_status",
        modifiable: true,
      }),
      f({
        name: "mental_health_rating",
        kind: "integer",
        label: "Self-rated mental health (1 excellent - 5 poor)",
        default: 2,
        min: 1,
        max: 5,
        group: "health_status",
        modifiable: true,
      }),
    ],
    service_lines: [
      { key: "rx", label: "Prescription drugs" },
      { key: "outpatient", label: "Office & outpatient visits" },
      { key: "er", label: "Emergency room" },
      { key: "inpatient", label: "Inpatient hospital stays" },
      { key: "other", label: "Dental, vision, home health & other" },
    ],
    zero_inflated: true,
    fairness_groups: ["sex", "age_band", "region"],
    cost_year: 2026,
  },
  IN_BENCHMARK_10F: {
    mode: "IN_BENCHMARK_10F",
    market: "IN",
    currency: "INR",
    title: "India Retail Premium Benchmark (10 features)",
    description:
      "Annual retail health insurance premium (INR) learned from the public Kaggle Medicalpremium.csv dataset (986 Indian policy holders).",
    target: "premium_price",
    target_label: "Annual retail health insurance premium (INR)",
    features: [
      f({ name: "age", kind: "integer", label: "Age", default: 40, min: 18, max: 66 }),
      f({ name: "height_cm", kind: "integer", label: "Height (cm)", default: 168, min: 140, max: 200, group: "lifestyle" }),
      f({ name: "weight_kg", kind: "integer", label: "Weight (kg)", default: 75, min: 40, max: 140, group: "lifestyle", modifiable: true }),
      b("diabetes", "Diabetes"),
      b("blood_pressure_problems", "Blood pressure problems"),
      b("any_transplants", "Any organ transplant"),
      b("any_chronic_diseases", "Any chronic disease"),
      b("known_allergies", "Known allergies"),
      b("history_of_cancer_in_family", "Family history of cancer"),
      f({ name: "number_of_major_surgeries", kind: "integer", label: "Major surgeries", default: 0, min: 0, max: 3, group: "clinical" }),
    ],
    service_lines: [],
    zero_inflated: false,
    fairness_groups: ["age_band", "bmi_band"],
    cost_year: 2026,
  },
  IN_CLINICAL_NSS: {
    mode: "IN_CLINICAL_NSS",
    market: "IN",
    currency: "INR",
    title: "India Clinical Spend (NSS 75th Round + PM-JAY HBP)",
    description:
      "Annual medical & hospitalisation expenditure (INR) by city pricing zone, hospital class and comorbidity burden, calibrated to MoSPI NSS 75th Round (Schedule 25.0) key indicators and PM-JAY HBP 2022 package rates, re-based to 2026 INR with CPI (Health).",
    target: "total_expenditure",
    target_label: "Total annual medical & hospitalisation expenditure (2026 INR)",
    features: [
      f({ name: "age", kind: "integer", label: "Age", default: 40, min: 0, max: 90 }),
      SEX,
      f({
        name: "state",
        kind: "categorical",
        label: "State / UT",
        default: "MAHARASHTRA",
        categories: IN_STATES,
        category_labels: IN_STATES.map(titleCase),
      }),
      f({
        name: "city_tier",
        kind: "categorical",
        label: "City pricing zone",
        default: "ZONE_1",
        categories: ["ZONE_1", "ZONE_2", "ZONE_3"],
        category_labels: ["Zone 1 - Metro", "Zone 2 - Tier-2 city", "Zone 3 - Rest of India"],
        group: "geography",
        modifiable: true,
      }),
      f({
        name: "urban_rural",
        kind: "categorical",
        label: "Sector",
        default: "URBAN",
        categories: ["URBAN", "RURAL"],
        category_labels: ["Urban", "Rural"],
        group: "geography",
      }),
      f({
        name: "hospital_preference",
        kind: "categorical",
        label: "Preferred hospital class",
        default: "PRIVATE_MID",
        categories: ["PUBLIC", "PRIVATE_MID", "CORPORATE_TIER1"],
        category_labels: ["Public / government", "Mid-tier private", "Tier-1 corporate multi-specialty"],
        group: "care_choice",
        modifiable: true,
      }),
      f({
        name: "income_quintile",
        kind: "integer",
        label: "Household consumption quintile (1 lowest - 5 highest)",
        default: 3,
        min: 1,
        max: 5,
        group: "socioeconomic",
      }),
      f({ name: "bmi", kind: "numeric", label: "Body-mass index", default: 24.5, min: 13, max: 55, group: "lifestyle", modifiable: true }),
      f({
        name: "tobacco_user",
        kind: "boolean",
        label: "Tobacco user (smoked or chewed)",
        default: false,
        group: "lifestyle",
        modifiable: true,
      }),
      b("diabetes", "Diabetes", { modifiable: true }),
      b("hypertension", "Hypertension", { modifiable: true }),
      b("heart_disease", "Heart disease"),
      b("asthma", "Asthma / chronic respiratory"),
      b("cancer_history", "Cancer history"),
      f({ name: "major_surgeries", kind: "integer", label: "Major surgeries (lifetime)", default: 0, min: 0, max: 3, group: "clinical" }),
      f({
        name: "existing_cover",
        kind: "categorical",
        label: "Existing cover",
        default: "UNINSURED",
        categories: ["UNINSURED", "PMJAY", "EMPLOYER_GMC", "RETAIL_PRIVATE"],
        category_labels: ["Uninsured", "Ayushman Bharat PM-JAY", "Employer group (GMC)", "Retail private policy"],
        group: "socioeconomic",
      }),
    ],
    service_lines: [
      { key: "hospital_bed_surgery", label: "Hospital bed, surgery & doctor fees" },
      { key: "medicines", label: "Medicines" },
      { key: "diagnostics", label: "Diagnostics & tests" },
      { key: "outpatient", label: "Outpatient consultations" },
    ],
    zero_inflated: true,
    fairness_groups: ["sex", "age_band", "urban_rural", "city_tier"],
    cost_year: 2026,
  },
};

export const MODES_BY_MARKET: Record<Market, ModeName[]> = {
  US: ["US_CLINICAL_MEPS", "US_BENCHMARK_6F"],
  IN: ["IN_CLINICAL_NSS", "IN_BENCHMARK_10F"],
};

export function modeMarket(mode: ModeName): Market {
  return mode.startsWith("US_") ? "US" : "IN";
}

export function defaultInputs(spec: ModeSpec): Inputs {
  const out: Inputs = {};
  for (const feat of spec.features) out[feat.name] = feat.default as FeatureValue;
  return out;
}

export const GROUP_LABELS: Record<string, string> = {
  demographic: "Profile",
  socioeconomic: "Socioeconomic",
  lifestyle: "Lifestyle",
  clinical: "Clinical history",
  health_status: "Health status",
  geography: "Geography",
  care_choice: "Care choice",
};

export function groupFeatures(spec: ModeSpec): Array<{ group: string; features: FeatureSpec[] }> {
  const order = ["demographic", "geography", "socioeconomic", "lifestyle", "care_choice", "health_status", "clinical"];
  const buckets = new Map<string, FeatureSpec[]>();
  for (const feat of spec.features) {
    const list = buckets.get(feat.group) ?? [];
    list.push(feat);
    buckets.set(feat.group, list);
  }
  return [...buckets.entries()]
    .sort(([a], [b2]) => (order.indexOf(a) === -1 ? 99 : order.indexOf(a)) - (order.indexOf(b2) === -1 ? 99 : order.indexOf(b2)))
    .map(([group, features]) => ({ group, features }));
}

export function categoryLabel(feat: FeatureSpec, value: FeatureValue): string {
  if (feat.kind === "boolean") return value ? "Yes" : "No";
  if (feat.kind !== "categorical" || !feat.categories) return value === null ? "—" : String(value);
  const idx = feat.categories.indexOf(String(value));
  return idx >= 0 && feat.category_labels?.[idx] ? feat.category_labels[idx] : String(value);
}

/** Short, plain-language names for the four model suites (the API titles stay in the result header). */
export const MODE_LABEL: Record<ModeName, { short: string; detail: string }> = {
  US_CLINICAL_MEPS: { short: "Full health profile", detail: "Total spending, all payers. Trained on AHRQ MEPS 2022–2023." },
  US_BENCHMARK_6F: { short: "Quick check", detail: "Six questions. Billed charges, trained on the classic insurance.csv benchmark." },
  IN_CLINICAL_NSS: { short: "Full health profile", detail: "Illustrative: trained on synthetic data matched to NSS 75th Round averages, with PM-JAY package rates." },
  IN_BENCHMARK_10F: { short: "Premium check", detail: "Ten questions. Retail health-insurance premium, trained on Indian premium records." },
};
