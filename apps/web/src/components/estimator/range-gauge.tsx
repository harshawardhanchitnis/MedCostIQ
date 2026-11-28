"use client";

import type { Market, Quantiles } from "@/lib/api/types";
import { formatCurrency } from "@/lib/format";

const POINTS = [
  { key: "p10", label: "Low year", note: "P10" },
  { key: "p50", label: "Median", note: "P50" },
  { key: "p80", label: "High year", note: "P80" },
  { key: "p90", label: "Bad year", note: "P90" },
] as const;

/**
 * The likely range: a band from P10 to P90 on a cost scale, with median and P80 ticks and the
 * expected (mean) marker. Medical spend is right-skewed, so the mean usually sits right of the median.
 */
export function RangeGauge({ quantiles, expected, market }: { quantiles: Quantiles; expected: number; market: Market }) {
  const max = Math.max(quantiles.p90 * 1.1, expected * 1.1, 1);
  const pct = (v: number) => `${Math.max(0, Math.min(100, (v / max) * 100))}%`;
  const full = (v: number) => formatCurrency(v, market);
  const summary = `8 in 10 people with this profile spend between ${full(quantiles.p10)} and ${full(quantiles.p90)} a year. Median ${full(
    quantiles.p50,
  )}, average ${full(expected)}.`;

  return (
    <div className="@container space-y-3" data-testid="range-gauge">
      <p className="text-[15px] text-ink-2">
        8 in 10 people with this profile spend between <span className="fig font-semibold text-ink">{full(quantiles.p10)}</span> and{" "}
        <span className="fig font-semibold text-ink">{full(quantiles.p90)}</span> a year.
      </p>
      <div role="img" aria-label={summary} className="relative h-12">
        <div className="absolute inset-x-0 top-[22px] h-px bg-rule-strong" />
        <div
          className="absolute top-4 h-3.5 rounded-[3px] bg-ink/15 ring-1 ring-ink/25 ring-inset"
          style={{ left: pct(quantiles.p10), width: `calc(${pct(quantiles.p90)} - ${pct(quantiles.p10)})` }}
        />
        {(["p50", "p80"] as const).map((k) => (
          <div key={k} className="absolute top-2.5 h-[26px] w-[2px] -translate-x-1/2 bg-ink" style={{ left: pct(quantiles[k]) }} />
        ))}
        <div className="absolute top-[34px] -translate-x-1/2" style={{ left: pct(expected) }} title={`Average ${full(expected)}`}>
          <div className="mx-auto size-0 border-x-[6px] border-b-[8px] border-x-transparent border-b-ink" />
        </div>
      </div>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-3 @[34rem]:grid-cols-4">
        {POINTS.map((p) => (
          <div key={p.key} className="border-l-2 border-ink pl-2.5">
            <dt className="text-[13px] text-muted" title={p.note}>
              {p.label} <span className="fig whitespace-nowrap">({p.note})</span>
            </dt>
            <dd className="fig text-[1.05rem] font-semibold" data-testid={`q-${p.key}`}>
              {formatCurrency(quantiles[p.key], market, { compact: true })}
            </dd>
          </div>
        ))}
      </dl>
      <p className="flex items-center gap-2 text-[13px] text-muted">
        <span className="inline-block size-0 border-x-[5px] border-b-[7px] border-x-transparent border-b-ink" aria-hidden />
        Average year {full(expected)}. Ticks mark the median and P80; the shaded band runs from P10 to P90.
      </p>
    </div>
  );
}
