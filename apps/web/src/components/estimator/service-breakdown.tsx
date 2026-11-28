"use client";

import type { Market, ServiceBreakdownItem } from "@/lib/api/types";
import { formatCurrency, formatPercent } from "@/lib/format";

/** Categorical slots in fixed order; the same service line always gets the same slot. */
const SERIES = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)", "var(--series-5)", "var(--series-6)"];

export function ServiceBreakdown({ items, market }: { items: ServiceBreakdownItem[]; market: Market }) {
  if (items.length === 0) return null;
  const total = items.reduce((a, i) => a + i.amount, 0) || 1;
  const label = items.map((it) => `${it.label} ${formatPercent(it.share ?? it.amount / total, 0)}`).join(", ");
  return (
    <div className="space-y-4" data-testid="service-breakdown">
      <div className="flex h-4 w-full gap-[2px]" role="img" aria-label={`Share of expected cost: ${label}`}>
        {items.map((it, i) => (
          <div
            key={it.key}
            className="h-full first:rounded-l-[3px] last:rounded-r-[3px]"
            style={{ flexGrow: Math.max(it.amount, total * 0.004), flexBasis: 0, background: SERIES[i % SERIES.length] }}
            title={`${it.label}: ${formatCurrency(it.amount, market)}`}
          />
        ))}
      </div>
      <ul className="grid gap-x-8 sm:grid-cols-2">
        {items.map((it, i) => (
          <li key={it.key} className="flex items-baseline justify-between gap-3 border-b border-rule py-2 text-[15px]">
            <span className="flex min-w-0 items-center gap-2">
              <span className="size-2.5 shrink-0 translate-y-[-1px] rounded-[2px]" style={{ background: SERIES[i % SERIES.length] }} aria-hidden />
              <span className="truncate">{it.label}</span>
            </span>
            <span className="shrink-0 text-right">
              <span className="fig font-semibold">{formatCurrency(it.amount, market)}</span>
              <span className="fig ml-2 inline-block w-9 text-[13px] text-muted">{formatPercent(it.share ?? it.amount / total, 0)}</span>
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
