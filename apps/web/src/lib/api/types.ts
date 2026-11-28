/* Types mirroring docs/CONTRACTS.md §1–§5. Keep in sync with the API. */

export type Market = "US" | "IN";
export type Currency = "USD" | "INR";
export type ModeName = "US_BENCHMARK_6F" | "US_CLINICAL_MEPS" | "IN_BENCHMARK_10F" | "IN_CLINICAL_NSS";
export type Role = "MEMBER" | "ACTUARY" | "ADMIN";
export type Provenance = "LIVE_OFFICIAL" | "OFFICIAL_SAMPLE" | "PUBLIC_DATASET" | "CALIBRATED_FIXTURE";
export type RiskTier = "LOW" | "MODERATE" | "HIGH" | "CATASTROPHIC";
export type FeatureKind = "numeric" | "integer" | "boolean" | "categorical";
export type FeatureValue = number | boolean | string | null;
export type Inputs = Record<string, FeatureValue>;
export type Relationship = "SELF" | "SPOUSE" | "CHILD" | "PARENT" | "OTHER";

export interface User {
  id: string;
  email: string;
  full_name: string | null;
  role: Role;
  preferred_market?: Market | null;
  is_active?: boolean;
  created_at?: string;
  last_login_at?: string | null;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: User;
}

export interface FeatureSpec {
  name: string;
  kind: FeatureKind;
  label: string;
  default: FeatureValue;
  min?: number | null;
  max?: number | null;
  categories?: string[] | null;
  category_labels?: string[] | null;
  group: string;
  modifiable: boolean;
  nullable: boolean;
  help: string;
}

export interface ServiceLineSpec {
  key: string;
  label: string;
}

export interface HoldoutMetrics {
  r2?: number;
  mae?: number;
  rmse?: number;
  tweedie_deviance?: number;
  n?: number;
}

export interface ChampionSummary {
  id: string | null;
  registry_key?: string;
  name: string;
  algorithm: string;
  version_tag?: string;
  data_provenance: Provenance;
  /** API returns the holdout metrics dict directly. */
  metrics?: HoldoutMetrics | null;
}

export interface ModelVersionRef {
  id: string | null;
  registry_key?: string;
  name: string;
  algorithm: string;
  version_tag: string;
  data_provenance: Provenance;
}

export interface ModeSpec {
  mode: ModeName;
  market: Market;
  currency: Currency;
  title: string;
  description: string;
  target: string;
  target_label: string;
  features: FeatureSpec[];
  service_lines: ServiceLineSpec[];
  zero_inflated: boolean;
  fairness_groups: string[];
  cost_year: number;
  champion?: ChampionSummary | null;
}

export interface Quantiles {
  p10: number;
  p50: number;
  p80: number;
  p90: number;
}

export interface ServiceBreakdownItem {
  key: string;
  label: string;
  amount: number;
  share: number;
}

export interface ShapContribution {
  feature: string;
  label: string;
  value: FeatureValue;
  contribution: number;
}

export interface ShapExplanation {
  base_value: number;
  link: "log" | "identity";
  contributions: ShapContribution[];
}

export interface PredictionResult {
  mode: ModeName;
  market: Market;
  currency: Currency;
  target: string;
  target_label: string;
  inputs: Inputs;
  expected_cost: number;
  quantiles: Quantiles;
  risk_tier: RiskTier;
  risk_percentile: number;
  service_breakdown: ServiceBreakdownItem[];
  shap?: ShapExplanation | null;
  algorithm: string;
  version_tag: string;
  data_provenance: Provenance;
  prediction_run_id?: string | null;
  model_version_id?: string | null;
  model_version?: ModelVersionRef;
  disclaimer?: string;
}

export interface CounterfactualScenario {
  key: string;
  label: string;
  overrides: Inputs;
  expected_cost: number;
  p50: number;
  p90: number;
  annual_savings: number;
  five_year_savings: number;
}

export interface CounterfactualResponse {
  market?: Market;
  currency?: Currency;
  mode?: ModeName;
  baseline: { expected_cost: number; p50: number; p90: number; inputs?: Inputs };
  trend_rate: number;
  scenarios: CounterfactualScenario[];
  model_version?: ModelVersionRef;
  disclaimer?: string;
}

export interface HouseholdMember {
  relationship: Relationship;
  name?: string;
  inputs: Inputs;
}

export interface Distribution {
  mean: number;
  p50: number;
  p80?: number;
  p90: number;
  p95?: number;
  expected_sum?: number;
}

export interface HouseholdMemberResult {
  relationship?: Relationship;
  name?: string | null;
  age?: number;
  service_breakdown?: ServiceBreakdownItem[];
  expected_cost: number;
  quantiles?: Quantiles;
  risk_tier?: RiskTier;
  inputs?: Inputs;
}

export interface FloaterAnalysis {
  plan_code?: string;
  plan_name?: string;
  gst_rate?: number;
  individual_premiums: number[];
  individual_total: number;
  floater_premium: number;
  floater_sum_insured?: number;
  split_option?: { young_floater_premium: number; senior_premiums: number | number[]; total: number } | null;
  recommendation: string;
  savings?: number;
  si_exhaustion_probability?: number;
}

export interface HouseholdResponse {
  members: HouseholdMemberResult[];
  household: Distribution;
  plan?: {
    plan_code?: string;
    plan_name?: string;
    annual_premium?: number;
    family_oop?: Distribution;
    family_tco?: Distribution;
    [k: string]: unknown;
  } | null;
  floater?: FloaterAnalysis | null;
  n_draws?: number;
  disclaimer?: string;
}

export interface Region {
  code: string;
  label: string;
  plan_count: number;
}

export interface USBenefitRules {
  deductible_individual: number;
  deductible_family?: number;
  moop_individual: number;
  moop_family?: number;
  coinsurance: number;
  hsa_eligible: boolean;
  actuarial_value?: number;
  csr_variant?: string;
}

export type RoomRentRule = "PCT_SI_1" | "PCT_SI_2" | "SINGLE_PRIVATE_AC" | "NO_CAP";
export type IndiaPolicyType = "RETAIL_INDIVIDUAL" | "FAMILY_FLOATER" | "SENIOR" | "GMC";

export interface INBenefitRules {
  policy_type: IndiaPolicyType;
  sum_insured: number;
  room_rent_rule: RoomRentRule;
  room_rent_cap_per_day?: number | null;
  copay_rate: number;
  senior_copay_rate?: number;
  zone_upgrade_copay_rate?: number;
  consumables_covered: boolean;
  ncb_pct_per_year?: number;
  ncb_max_pct?: number;
  restoration?: boolean;
  ped_waiting_months: number;
  initial_waiting_days?: number;
  specific_illness_waiting_months?: number;
  moratorium_months?: number;
  topup_deductible?: number | null;
  is_standard_product?: boolean;
}

export type BenefitRules = Partial<USBenefitRules> & Partial<INBenefitRules> & Record<string, unknown>;

export interface PlanSummary {
  plan_code: string;
  issuer_name: string;
  plan_name: string;
  tier: string;
  plan_type?: string | null;
  region_code: string;
  benefit_rules: BenefitRules;
  annual_premium: number;
  monthly_premium: number;
}

export interface SpendPoints {
  expected: number;
  p50: number;
  p80: number;
  p90: number;
}

export interface CurvePoint {
  spend: number;
  oop: number;
  tco: number;
}

export interface PlanTCO {
  plan_code: string;
  plan_name: string;
  issuer_name: string;
  tier: string;
  benefit_rules: BenefitRules;
  annual_premium: number;
  gst_amount: number;
  tax_credit: number;
  oop: SpendPoints;
  tco: SpendPoints;
  curve: CurvePoint[];
  badges: string[];
  warnings: string[];
  plan_type?: string | null;
  monthly_premium?: number;
  india?: {
    rho: number;
    gst_rate?: number;
    /** Per spend point (expected/p50/p80/p90) from the plan optimizer; scalar tolerated. */
    proportionate_deduction_penalty_inr: SpendPoints | number;
    sum_insured_overflow_inr: SpendPoints | number;
    availed_room_rent_per_day?: number | null;
    room_rent_cap_per_day?: number | null;
    copay_rate?: number;
    base_plan_code?: string;
    topup_plan_code?: string | null;
    topup_annual_premium?: number | null;
    combined_sum_insured?: number;
  } | null;
}

export interface OptimizeRequest {
  market: Market;
  region: string;
  age: number;
  tobacco?: boolean;
  spend?: SpendPoints;
  prediction?: { mode: ModeName; inputs: Inputs };
  us?: { hsa_contribution: number; marginal_tax_rate: number };
  in?: {
    room_rent_per_day: number;
    policy_type: IndiaPolicyType;
    include_topups: boolean;
    room_category?: "GENERAL_WARD" | "SHARED" | "SINGLE_PRIVATE_AC" | "DELUXE_SUITE";
    treatment_zone?: "ZONE_1" | "ZONE_2" | "ZONE_3";
    sec80d: {
      enabled: boolean;
      regime?: "old" | "new";
      marginal_tax_rate: number;
      eldest_age: number;
      parents_premium?: number;
      parents_senior?: boolean;
    };
    has_ped?: boolean;
  };
  tier?: string;
  limit?: number;
}

export interface OptimizeResponse {
  market: Market;
  currency: Currency;
  region?: string;
  spend_points: SpendPoints;
  plans: PlanTCO[];
  bundles?: PlanTCO[];
  best: { expected: string | null; p90: string | null };
  assumptions?: Record<string, unknown>;
  prediction?: { expected_cost: number; quantiles: Quantiles; mode: ModeName } | null;
}

export interface RoomRentSimRequest {
  hospital_bill: number;
  sum_insured: number;
  room_rent_rule: RoomRentRule;
  room_rent_cap_per_day?: number | null;
  availed_room_rent_per_day: number;
  copay_rate?: number;
  consumables_covered?: boolean;
  topup_sum_insured?: number | null;
  topup_deductible?: number | null;
}

export interface RoomRentSimResult {
  rho: number;
  s_assoc: number;
  s_exempt: number;
  admissible: number;
  proportionate_deduction_penalty_inr: number;
  consumables_deduction_inr: number;
  copay_inr: number;
  base_payout: number;
  topup_payout: number;
  oop: number;
  sum_insured_overflow_inr: number;
  room_rent_cap_per_day?: number | null;
  explanation: string[];
}

export interface Procedure {
  hbp_code: string;
  specialty: string;
  procedure_name: string;
  tier1_public_inr: number;
  tier2_public_inr: number;
  tier3_public_inr: number;
  est_private_multiplier: number;
  est_private_inr?: number;
  public_rate_inr?: number;
  city_tier?: string;
  source?: string;
}

export interface Scenario {
  id: string;
  name: string;
  market: Market;
  currency: Currency;
  mode: ModeName;
  inputs: Inputs;
  members?: HouseholdMember[];
  notes?: string | null;
  created_at: string;
  latest_prediction?: Partial<PredictionResult> | null;
}

export type BatchStatus = "QUEUED" | "PENDING" | "RUNNING" | "COMPLETED" | "FAILED";

export interface CohortSummary {
  market?: Market;
  currency?: Currency;
  members?: number;
  employees?: number;
  p90_member?: number;
  gini?: number;
  service_totals?: Record<string, number>;
  gmc?: Record<string, unknown> | null;
  total_expected?: number;
  pmpm?: number;
  pepy?: number;
  mean?: number;
  median?: number;
  p90?: number;
  top5_share?: number;
  lorenz?: Array<{ pop_share: number; cost_share: number }>;
  risk_tier_counts?: Record<string, number>;
  by_relationship?: Record<string, { count?: number; total?: number; mean?: number } | number>;
  gst?: { rate?: number; amount?: number; gross_premium?: number; net_premium?: number } | number;
  stop_loss?: Record<string, unknown> | null;
  [k: string]: unknown;
}

export interface BatchJob {
  id: string;
  market: Market;
  currency: Currency;
  mode: ModeName;
  filename: string;
  status: BatchStatus;
  total_rows: number | null;
  processed_rows: number | null;
  error_message?: string | null;
  cohort_summary?: CohortSummary | null;
  model_version_id?: string | null;
  has_export?: boolean;
  upload_notes?: unknown;
  created_at: string;
  completed_at?: string | null;
}

export interface StopLossResult {
  [k: string]: unknown;
}

export interface CalibrationDecile {
  decile: number;
  mean_pred: number;
  mean_actual: number;
  ae_ratio: number;
}

export interface ModelMetrics {
  holdout?: HoldoutMetrics;
  cv?: {
    r2_mean?: number;
    r2_std?: number;
    mae_mean?: number;
    rmse_mean?: number;
    deviance_mean?: number;
    folds?: number;
  };
  coverage?: Partial<Record<"p10" | "p50" | "p80" | "p90" | "interval_80", number>>;
  calibration_deciles?: CalibrationDecile[];
  residuals?: { bins?: number[]; counts?: number[] };
  lift_vs_baseline?: {
    r2?: number;
    rmse_pct?: number;
    mae_pct?: number;
    r2_delta?: number;
    rmse_pct_change?: number;
    mae_pct_change?: number;
  } | null;
}

export interface ModelVersion {
  id: string;
  market: Market;
  currency: Currency;
  mode: ModeName;
  name: string;
  algorithm: string;
  version_tag: string;
  status: "CHAMPION" | "CANDIDATE" | "ARCHIVED";
  is_baseline?: boolean;
  registry_key?: string;
  data_provenance: Provenance;
  metrics: ModelMetrics;
  trained_at?: string | null;
  promoted_at?: string | null;
}

export type ParityStatus = "PASS" | "WARN" | "FAIL";

export interface FairnessRow {
  group: string;
  subgroup: string;
  n: number;
  mae: number;
  rmse: number;
  mean_bias: number;
  ae_ratio: number;
  status: ParityStatus;
}

export interface FairnessAudit {
  model_id?: string;
  model?: { id: string; name: string; mode: ModeName; market: Market; algorithm: string; data_provenance: Provenance; status: string };
  regime: "NAIC" | "IRDAI";
  rows: FairnessRow[];
  overall_status?: ParityStatus;
  created_at?: string;
}

export interface DriftFeature {
  feature: string;
  kind?: string;
  psi: number;
  ks_stat?: number | null;
  ks_pvalue?: number | null;
  status: "OK" | "STABLE" | "WARN" | "DRIFT";
}

export interface DriftReport {
  id?: string;
  model_version_id?: string;
  source?: string;
  batch_job_id?: string | null;
  features: DriftFeature[];
  /** STABLE | WARN | DRIFT | NOT_RUN */
  overall_status: string;
  max_psi?: number | null;
  n_rows?: number;
  created_at?: string;
}

export interface CopilotResponse {
  answer: string;
  provider: string;
  grounded_facts: string[];
  disclaimer: string;
  market?: Market;
}

export interface AuditLog {
  id: string;
  created_at: string;
  actor_email?: string | null;
  action: string;
  resource_type?: string | null;
  resource_id?: string | null;
  market?: Market | null;
  details?: unknown;
  ip?: string | null;
  request_id?: string | null;
}

export interface Paginated<T> {
  items: T[];
  total: number;
  limit?: number;
  offset?: number;
}

export interface ProblemDetail {
  type?: string;
  title?: string;
  status?: number;
  detail?: string;
  instance?: string;
  errors?: Array<{ loc?: Array<string | number>; msg?: string; field?: string; message?: string }>;
}

export interface MarketInfo {
  market: Market;
  currency: Currency;
  locale: string;
  label: string;
  flag: string;
  regulator: string;
}
