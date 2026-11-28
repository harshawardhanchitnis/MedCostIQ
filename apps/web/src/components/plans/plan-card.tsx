"use client";

import { TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";
import { Tag, type TagTone } from "@/components/ui/primitives";
import type { Market, PlanTCO, SpendPoints } from "@/lib/api/types";
import { formatCurrency, formatPercent } from "@/lib/format";
import { ROOM_RULE_LABEL } from "@/lib/india-benefits";
import { cn } from "@/lib/utils";

const TIER_LABEL: Record<string, string> = {
  BRONZE: "Bronze",
  SILVER: "Silver",
  GOLD: "Gold",
  PLATINUM: "Platinum",
  CATASTROPHIC: "Catastrophic",
  BASE: "Base policy",
  SUPER_TOPUP: "Super top-up",
  BUNDLE: "Base + top-up",
};

/** Badge codes emitted by the API benefit engines. Best-at badges are rendered separately. */
const BADGE_LABEL: Record<string, string> = {
  LOWEST_PREMIUM: "Lowest premium",
  HSA_ELIGIBLE: "HSA-eligible",
  DEDUCTIBLE_LIKELY_UNMET: "Deductible likely unmet",
  GST_0_RETAIL: "0% GST (retail)",
  GST_18_CORPORATE: "18% GST (group)",
  NO_ROOM_RENT_CAP: "No room-rent cap",
  CONSUMABLES_COVERED: "Consumables covered",
  RESTORATION: "Restores Sum Insured",
  IRDAI_STANDARD_PRODUCT: "IRDAI standard product",
  BASE_PLUS_SUPER_TOPUP: "Base + super top-up",
};
const HIDDEN_BADGES = new Set(["BEST_AT_EXPECTED", "BEST_AT_P90"]);
const BADGE_TONE: Record<string, TagTone> = { DEDUCTIBLE_LIKELY_UNMET: "warn", GST_18_CORPORATE: "warn", LOWEST_PREMIUM: "neutral" };

export function badgeLabel(code: string): string {
  return BADGE_LABEL[code] ?? code.replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase());
}

/** India penalty/overflow arrive per spend point from /plans/optimize; accept a scalar too. */
export function atSpendPoint(v: SpendPoints | number | null | undefined, k: keyof SpendPoints = "p90"): number {
  if (v === null || v === undefined) return 0;
  return typeof v === "number" ? v : (v[k] ?? 0);
}

function Term({ label, children, tone }: { label: string; children: ReactNode; tone?: "bad" | "good" }) {
  return (
    <div className="min-w-0">
      <dt className="text-[13px] text-muted">{label}</dt>
      <dd className={cn("fig font-semibold", tone === "bad" && "text-up", tone === "good" && "text-down")}>{children}</dd>
    </div>
  );
}

/** One plan as a line in a ranked schedule: what it costs you, then the terms that produce that cost. */
export function PlanCard({ plan, rank, market, bestExpected, bestP90 }: { plan: PlanTCO; rank: number; market: Market; bestExpected?: boolean; bestP90?: boolean }) {
  const r = plan.benefit_rules;
  const money = (v: number | null | undefined, compact = false) => formatCurrency(v, market, { compact });
  const penalty = atSpendPoint(plan.india?.proportionate_deduction_penalty_inr);
  const overflow = atSpendPoint(plan.india?.sum_insured_overflow_inr);
  const badges = plan.badges.filter((b) => !HIDDEN_BADGES.has(b));

  return (
    <article className="grid grid-cols-[2.25rem_minmax(0,1fr)] gap-x-3 border-b border-rule py-5 sm:grid-cols-[2.75rem_minmax(0,1fr)]" data-testid="plan-card">
      <p className="fig-tight pt-0.5 text-[1.6rem] font-[700] leading-none text-muted" aria-label={`Rank ${rank}`}>
        {rank}
      </p>
      <div className="min-w-0 space-y-4">
        <div className="grid gap-x-6 gap-y-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-start">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5">
              <Tag tone="outline">{TIER_LABEL[plan.tier] ?? plan.tier.replace(/_/g, " ").toLowerCase()}</Tag>
              {bestExpected ? <Tag tone="mark">Cheapest in an average year</Tag> : null}
              {bestP90 ? <Tag tone="ink">Cheapest in a bad year</Tag> : null}
            </div>
            <h3 className="mt-2 text-[1.15rem] font-[650] leading-snug">{plan.plan_name}</h3>
            <p className="mt-0.5 text-sm text-muted">
              {plan.issuer_name}, plan <span className="fig">{plan.plan_code}</span>
            </p>
          </div>
          <div className="text-left sm:text-right">
            <p className="text-[13px] text-muted">Your total, average year</p>
            <p className="fig-tight text-[1.9rem] font-[700] leading-tight">
              <span className={cn(bestExpected && "marked")}>{money(plan.tco.expected)}</span>
            </p>
            <p className="text-sm text-ink-2">
              Bad year (P90) <span className="fig font-semibold">{money(plan.tco.p90)}</span>
            </p>
          </div>
        </div>

        <dl className="grid grid-cols-2 gap-x-5 gap-y-3 sm:grid-cols-3 xl:grid-cols-6">
          <Term label="Premium a year">{money(plan.annual_premium)}</Term>
          {market === "US" ? (
            <>
              <Term label="Deductible">{money(r.deductible_individual)}</Term>
              <Term label="Coinsurance">{formatPercent(r.coinsurance ?? 0, 0)}</Term>
              <Term label="MOOP (out-of-pocket max)">{money(r.moop_individual)}</Term>
              <Term label="You pay, bad year">{money(plan.oop.p90)}</Term>
              <Term label="HSA tax saving" tone={plan.tax_credit > 0 ? "good" : undefined}>
                {plan.tax_credit > 0 ? `−${money(plan.tax_credit)}` : money(0)}
              </Term>
            </>
          ) : (
            <>
              <Term label="Sum Insured">{money(r.sum_insured, true)}</Term>
              <Term label="Room rent">
                <span className="font-sans text-[15px] font-semibold">{r.room_rent_rule ? ROOM_RULE_LABEL[r.room_rent_rule] : "Not stated"}</span>
              </Term>
              <Term label="Co-pay, PED wait">
                {formatPercent(r.copay_rate ?? 0, 0)}, {r.ped_waiting_months ?? "–"} mo
              </Term>
              <Term label="You pay, bad year">{money(plan.oop.p90)}</Term>
              <Term label="Section 80D saving" tone={plan.tax_credit > 0 ? "good" : undefined}>
                {plan.tax_credit > 0 ? `−${money(plan.tax_credit)}` : money(0)}
              </Term>
            </>
          )}
        </dl>

        {market === "IN" && (penalty > 0 || overflow > 0 || plan.gst_amount > 0) ? (
          <dl className="grid grid-cols-2 gap-x-5 gap-y-3 sm:grid-cols-3">
            <Term label="GST">{plan.gst_amount > 0 ? money(plan.gst_amount) : "0% (retail)"}</Term>
            <Term label="Room-rent deduction, bad year" tone={penalty > 0 ? "bad" : undefined}>
              {money(penalty)}
            </Term>
            <Term label="Above Sum Insured, bad year" tone={overflow > 0 ? "bad" : undefined}>
              {money(overflow)}
            </Term>
          </dl>
        ) : null}

        {plan.india?.topup_plan_code ? (
          <p className="text-sm text-ink-2">
            Paired with super top-up <span className="fig">{plan.india.topup_plan_code}</span>
            {plan.india.topup_annual_premium ? (
              <>
                {" "}
                (premium <span className="fig">{money(plan.india.topup_annual_premium)}</span>)
              </>
            ) : null}
            {plan.india.combined_sum_insured ? (
              <>
                , total cover <span className="fig">{money(plan.india.combined_sum_insured, true)}</span>
              </>
            ) : null}
            .
          </p>
        ) : null}

        {badges.length > 0 ? (
          <div className="flex flex-wrap gap-1.5">
            {badges.map((b) => (
              <Tag key={b} tone={BADGE_TONE[b] ?? "good"}>
                {badgeLabel(b)}
              </Tag>
            ))}
          </div>
        ) : null}
        {plan.warnings.length > 0 ? (
          <ul className="space-y-1">
            {plan.warnings.map((w) => (
              <li key={w} className="flex gap-1.5 text-sm text-warn">
                <TriangleAlert className="mt-[3px] size-3.5 shrink-0" aria-hidden /> {w}
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    </article>
  );
}
