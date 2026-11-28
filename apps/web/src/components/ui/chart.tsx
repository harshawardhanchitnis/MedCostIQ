"use client";

import type { ReactNode } from "react";

/** Categorical slots in fixed order (validated for colour-blind separation in both themes). */
export const SERIES = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)", "var(--series-5)", "var(--series-6)"];

/** Recessive chart chrome shared by every Recharts figure. */
export const AXIS_TICK = { fontSize: 12, fill: "var(--muted)", fontFamily: "var(--font-display)" } as const;
export const GRID_STROKE = "var(--grid)";
export const AXIS_STROKE = "var(--axis)";

export interface TooltipRow {
  key: string;
  label: ReactNode;
  value: ReactNode;
  color?: string;
}

/** Tooltip body: a small sheet with a title line and one row per series (swatch, label, value). */
export function ChartTooltipBox({ title, rows }: { title?: ReactNode; rows: TooltipRow[] }) {
  return (
    <div className="min-w-44 rounded-control border border-rule-strong/60 bg-sheet px-3 py-2 text-[13px] text-ink shadow-[0_10px_30px_-12px_rgb(0_0_0/0.35)]">
      {title ? <p className="mb-1 font-semibold">{title}</p> : null}
      <ul className="space-y-0.5">
        {rows.map((r) => (
          <li key={r.key} className="flex items-center justify-between gap-4">
            <span className="flex min-w-0 items-center gap-1.5 text-ink-2">
              {r.color ? <span className="size-2 shrink-0 rounded-[2px]" style={{ background: r.color }} aria-hidden /> : null}
              <span className="truncate">{r.label}</span>
            </span>
            <span className="fig font-semibold">{r.value}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Legend rendered as HTML under a chart, so series identity never relies on colour alone. */
export function ChartLegend({ items }: { items: Array<{ key: string; label: ReactNode; color: string; dashed?: boolean }> }) {
  return (
    <ul className="flex flex-wrap gap-x-5 gap-y-1.5 text-[13px] text-ink-2">
      {items.map((i) => (
        <li key={i.key} className="flex min-w-0 items-center gap-2">
          <span
            className="h-[3px] w-4 shrink-0 rounded-full"
            style={i.dashed ? { backgroundImage: `linear-gradient(90deg, ${i.color} 50%, transparent 50%)`, backgroundSize: "6px 3px" } : { background: i.color }}
            aria-hidden
          />
          <span className="truncate">{i.label}</span>
        </li>
      ))}
    </ul>
  );
}
