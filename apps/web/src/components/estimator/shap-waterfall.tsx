"use client";

import type { Market, ShapExplanation } from "@/lib/api/types";
import { formatCurrency } from "@/lib/format";
import { buildWaterfall, type WaterfallStep } from "@/lib/shap";
import { cn } from "@/lib/utils";

function displayValue(v: WaterfallStep["value"]): string {
  if (v === null || v === undefined) return "";
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : v.toFixed(1);
  return String(v).replace(/_/g, " ").toLowerCase();
}

const ROW = "grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,10rem)_7.5rem]";

/**
 * The estimate as an itemised statement. SHAP contributions are exactly additive, so they read like a
 * bill: start from the typical person, add or remove each factor's amount, arrive at the estimate.
 * Each line carries a bar from a centre rule: right and red adds cost, left and green removes it,
 * length relative to the largest line.
 */
export function ShapWaterfall({ shap, total, market, maxSteps = 8 }: { shap: ShapExplanation; total: number; market: Market; maxSteps?: number }) {
  const steps = buildWaterfall(shap, total, maxSteps);
  const drivers = steps.filter((s) => s.kind !== "base" && s.kind !== "total");
  const biggest = Math.max(...drivers.map((s) => Math.abs(s.contribution)), 1);
  const money = (v: number) => formatCurrency(v, market);

  return (
    <ol className="text-[15px]" aria-label="Cost drivers, largest first">
      <li className={cn(ROW, "border-b border-rule pb-2.5")}>
        <span className="text-ink-2">Typical person in the data</span>
        <span className="hidden text-center text-[12px] text-muted sm:block" aria-hidden>
          takes off &larr; | &rarr; adds
        </span>
        <span className="fig text-right">{money(shap.base_value)}</span>
      </li>
      {drivers.map((s) => {
        const up = s.contribution >= 0;
        const half = Math.max(1.5, (Math.abs(s.contribution) / biggest) * 50);
        return (
          <li key={s.key} className={cn(ROW, "gap-y-1.5 border-b border-rule py-2.5")} data-testid="shap-row">
            <span className="min-w-0 truncate">
              {s.label}
              {displayValue(s.value) ? <span className="ml-1.5 text-muted">({displayValue(s.value)})</span> : null}
            </span>
            <span className="col-span-2 row-start-2 sm:col-span-1 sm:row-start-auto" aria-hidden>
              <span className="relative block h-3">
                <span className="absolute inset-y-[-3px] left-1/2 w-px bg-rule-strong" />
                <span
                  className={cn("absolute inset-y-0", s.kind === "other" ? "bg-ink/35" : up ? "bg-up" : "bg-down", up ? "rounded-r-[2px]" : "rounded-l-[2px]")}
                  style={up ? { left: "50%", width: `${half}%` } : { right: "50%", width: `${half}%` }}
                />
              </span>
            </span>
            <span className={cn("fig col-start-2 row-start-1 text-right font-semibold sm:col-start-auto sm:row-start-auto", up ? "text-up" : "text-down")}>
              {formatCurrency(s.contribution, market, { signed: true })}
            </span>
          </li>
        );
      })}
      <li className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-4 border-t-2 border-ink pt-2.5 sm:grid-cols-[minmax(0,1fr)_7.5rem]">
        <span className="text-[13px] text-muted">
          Typical person {money(shap.base_value)}, plus the {drivers.length} lines above
        </span>
        <span className="fig text-right text-[1.05rem] font-bold">= {money(total)}</span>
      </li>
    </ol>
  );
}
