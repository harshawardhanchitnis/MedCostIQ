"use client";

import type { Market, Quantiles } from "@/lib/api/types";
import { formatCurrency, formatPercent } from "@/lib/format";

const POINTS = [
  { key: "p10", label: "Low year", note: "P10" },
  { key: "p50", label: "Median", note: "P50" },
  { key: "p80", label: "High year", note: "P80" },
  { key: "p90", label: "Bad year", note: "P90" },
] as const;

/**
 * The likely range on a cost scale, with median and P80 ticks and the expected (mean) marker. Medical spend is
 * right-skewed, so the mean usually sits right of the median.
 *
 * When many people spend nothing (the clinical suites), the 10th percentile is simply zero, so instead of a "low
 * year" figure the gauge shows the calibrated chance of no spend and the band runs from zero to P90.
 */
export function RangeGauge({
  quantiles,
  expected,
  market,
  zeroSpend,
  spenders,
}: {
  quantiles: Quantiles;
  expected: number;
  market: Market;
  zeroSpend?: number | null;
  spenders?: { p10: number; p50: number; p90: number } | null;
}) {
  const zeroInflated = zeroSpend !== null && zeroSpend !== undefined;
  const lower = zeroInflated ? 0 : quantiles.p10;
  const max = Math.max(quantiles.p90 * 1.1, expected * 1.1, 1);
  const pct = (v: number) => `${Math.max(0, Math.min(100, (v / max) * 100))}%`;
  const full = (v: number) => formatCurrency(v, market);
  const summary = zeroInflated
    ? `${formatPercent(zeroSpend, 0)} chance of no medical spending in a year. 9 in 10 people with this profile spend less than ${full(
        quantiles.p90,
      )}; half spend less than ${full(quantiles.p50)}. Average ${full(expected)}.`
    : `8 in 10 people with this profile spend between ${full(quantiles.p10)} and ${full(quantiles.p90)} a year. Median ${full(
        quantiles.p50,
      )}, average ${full(expected)}.`;

  return (
    <div className="@container space-y-3" data-testid="range-gauge">
      {zeroInflated ? (
        <p className="text-[15px] text-ink-2">
          There&apos;s a <span className="fig font-semibold text-ink">{formatPercent(zeroSpend, 0)}</span> chance of no medical
          spending this year. 9 in 10 people with this profile spend less than{" "}
          <span className="fig font-semibold text-ink">{full(quantiles.p90)}</span>.
          {spenders ? (
            <span data-testid="spender-range">
              {" "}
              Of those who do have spending, 8 in 10 spend between{" "}
              <span className="fig font-semibold text-ink">{full(spenders.p10)}</span> and{" "}
              <span className="fig font-semibold text-ink">{full(spenders.p90)}</span>.
            </span>
          ) : null}
        </p>
      ) : (
        <p className="text-[15px] text-ink-2">
          8 in 10 people with this profile spend between <span className="fig font-semibold text-ink">{full(quantiles.p10)}</span> and{" "}
          <span className="fig font-semibold text-ink">{full(quantiles.p90)}</span> a year.
        </p>
      )}
      <div role="img" aria-label={summary} className="relative h-12">
        <div className="absolute inset-x-0 top-[22px] h-px bg-rule-strong" />
        <div
          className="absolute top-4 h-3.5 rounded-[3px] bg-ink/15 ring-1 ring-ink/25 ring-inset"
          style={{ left: pct(lower), width: `calc(${pct(quantiles.p90)} - ${pct(lower)})` }}
        />
        {(["p50", "p80"] as const).map((k) => (
          <div key={k} className="absolute top-2.5 h-[26px] w-[2px] -translate-x-1/2 bg-ink" style={{ left: pct(quantiles[k]) }} />
        ))}
        <div className="absolute top-[34px] -translate-x-1/2" style={{ left: pct(expected) }} title={`Average ${full(expected)}`}>
          <div className="mx-auto size-0 border-x-[6px] border-b-[8px] border-x-transparent border-b-ink" />
        </div>
      </div>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-3 @[34rem]:grid-cols-4">
        {POINTS.map((p) =>
          p.key === "p10" && zeroInflated ? (
            <div key="zero" className="border-l-2 border-ink pl-2.5">
              <dt className="text-[13px] text-muted">Chance of no spend</dt>
              <dd className="fig text-[1.05rem] font-semibold" data-testid="q-zero">
                {formatPercent(zeroSpend, 0)}
              </dd>
            </div>
          ) : (
            <div key={p.key} className="border-l-2 border-ink pl-2.5">
              <dt className="text-[13px] text-muted" title={p.note}>
                {p.label} <span className="fig whitespace-nowrap">({p.note})</span>
              </dt>
              <dd className="fig text-[1.05rem] font-semibold" data-testid={`q-${p.key}`}>
                {formatCurrency(quantiles[p.key], market, { compact: true })}
              </dd>
            </div>
          ),
        )}
      </dl>
      <p className="flex items-center gap-2 text-[13px] text-muted">
        <span className="inline-block size-0 border-x-[5px] border-b-[7px] border-x-transparent border-b-ink" aria-hidden />
        Average year {full(expected)}. Ticks mark the median and P80; the shaded band runs from{" "}
        {zeroInflated ? "zero" : "P10"} to P90.
      </p>
    </div>
  );
}
