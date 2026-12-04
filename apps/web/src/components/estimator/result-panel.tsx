"use client";

import type { ReactNode } from "react";
import { ProvenanceBadge, RiskTierBadge } from "@/components/common";
import { Note, Sheet } from "@/components/ui/primitives";
import type { ModeSpec, PredictionResult } from "@/lib/api/types";
import { formatCurrency, formatPercent } from "@/lib/format";
import { RangeGauge } from "./range-gauge";
import { ServiceBreakdown } from "./service-breakdown";
import { ShapWaterfall } from "./shap-waterfall";

function Part({ title, description, children }: { title: string; description?: ReactNode; children: ReactNode }) {
  return (
    <div className="border-t border-rule px-5 py-6 sm:px-7">
      <h3 className="text-[1.2rem] font-[650]">{title}</h3>
      {description ? <p className="mt-1 max-w-[40rem] text-sm text-muted">{description}</p> : null}
      <div className="mt-4">{children}</div>
    </div>
  );
}

/** The estimate, laid out as a statement: the total first, then the range, then the line items. */
export function ResultPanel({ result, spec, actions }: { result: PredictionResult; spec: ModeSpec; actions?: ReactNode }) {
  const market = result.market;
  const unit = market === "US" ? "dollar" : "rupee";
  return (
    <Sheet data-testid="estimate-result" className="overflow-hidden">
      <div className="px-5 pb-6 pt-5 sm:px-7">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-[15px] text-ink-2">{spec.target_label}</p>
          <div className="flex flex-wrap items-center gap-1.5">
            <RiskTierBadge tier={result.risk_tier} />
            <ProvenanceBadge provenance={result.data_provenance} />
          </div>
        </div>
        <div className="mt-3 flex flex-wrap items-baseline gap-x-4 gap-y-1" data-testid="expected-cost">
          <span className="fig-tight marked marked-in text-[3.25rem] font-[720] leading-[1.05] sm:text-[4.25rem]">
            {formatCurrency(result.expected_cost, market)}
          </span>
          {market === "IN" && result.expected_cost >= 1e5 ? (
            <span className="fig text-xl font-semibold text-muted">{formatCurrency(result.expected_cost, market, { compact: true })}</span>
          ) : null}
        </div>
        <p className="mt-2 text-sm text-muted">
          Average yearly cost. It is higher than the predicted cost for {formatPercent(result.risk_percentile, 0)} of people in the
          model&apos;s data, which is what the risk label describes. Calculated by the {result.algorithm.replace(/_/g, " ")} model.
        </p>
        {result.data_provenance === "CALIBRATED_FIXTURE" ? (
          <Note tone="warn" title="Illustrative only" className="mt-4">
            This model is trained on synthetic data generated to match published NSS 75th Round averages, not on survey records
            of real people. Treat the figures as a demonstration.
          </Note>
        ) : null}
        <div className="mt-6">
          <RangeGauge
            quantiles={result.quantiles}
            expected={result.expected_cost}
            market={market}
            zeroSpend={result.zero_spend_probability}
            spenders={result.spender_quantiles}
          />
        </div>
        {result.estimate_outside_band ? (
          <Note tone="info" title="The average sits outside the likely range" className="mt-4">
            A small chance of a very expensive year pulls the average above what most years cost. Plan around the range for a
            typical year and the average for budgeting over many years.
          </Note>
        ) : null}
      </div>

      {result.shap ? (
        <Part
          title="Why this amount"
          description={`Each line is an estimate of the ${unit} amount one factor adds to or takes off the typical person's cost, from ${
            result.shap.n_permutations ?? 8
          } sampled orderings of the factors. The lines add up exactly to your estimate.`}
        >
          <ShapWaterfall shap={result.shap} total={result.expected_cost} market={market} />
        </Part>
      ) : null}

      {result.service_breakdown.length > 0 ? (
        <Part
          title="Where the money goes"
          description={market === "US" ? "Split by type of care, from MEPS event files." : "Split by type of care, from NSS hospitalisation and outpatient records."}
        >
          <ServiceBreakdown items={result.service_breakdown} market={market} />
        </Part>
      ) : null}

      {actions ? <div className="flex flex-wrap items-center gap-2 border-t border-rule bg-sheet-2 px-5 py-4 sm:px-7">{actions}</div> : null}
    </Sheet>
  );
}
