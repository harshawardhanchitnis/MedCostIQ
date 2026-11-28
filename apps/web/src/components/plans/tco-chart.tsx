"use client";

import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { AXIS_STROKE, AXIS_TICK, ChartLegend, ChartTooltipBox, GRID_STROKE, SERIES } from "@/components/ui/chart";
import type { Market, PlanTCO, SpendPoints } from "@/lib/api/types";
import { formatCurrency } from "@/lib/format";

/** Spend-vs-cost crossover chart: each line is a plan's total cost (or out-of-pocket) as yearly medical spending grows. */
export function TcoChart({
  plans,
  market,
  metric,
  spend,
}: {
  plans: PlanTCO[];
  market: Market;
  metric: "tco" | "oop";
  spend?: SpendPoints;
}) {
  const shown = plans.slice(0, 6);
  const colorOf = new Map(shown.map((p, i) => [p.plan_code, SERIES[i] ?? SERIES[0]!]));
  const spendPoints = shown[0]?.curve.map((c) => c.spend) ?? [];
  const data = spendPoints.map((s, i) => {
    const row: Record<string, number> = { spend: s };
    for (const p of shown) row[p.plan_code] = p.curve[i]?.[metric] ?? Number.NaN;
    return row;
  });
  const fmt = (v: number) => formatCurrency(v, market, { compact: true });
  const nameOf = (code: string) => shown.find((x) => x.plan_code === code)?.plan_name ?? code;

  return (
    <div className="space-y-3">
      <div className="h-[340px] w-full" data-testid="tco-chart" role="img" aria-label={`${metric === "tco" ? "Total cost" : "Out-of-pocket cost"} by yearly medical spending for ${shown.length} plans`}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 18, right: 12, bottom: 4, left: 4 }}>
            <CartesianGrid stroke={GRID_STROKE} vertical={false} />
            <XAxis
              dataKey="spend"
              type="number"
              domain={["dataMin", "dataMax"]}
              tickFormatter={fmt}
              tick={AXIS_TICK}
              stroke={AXIS_STROKE}
              tickLine={false}
              height={28}
            />
            <YAxis tickFormatter={fmt} width={64} tick={AXIS_TICK} stroke="transparent" tickLine={false} />
            <Tooltip
              cursor={{ stroke: "var(--ink)", strokeWidth: 1, strokeDasharray: "3 3" }}
              content={({ active, payload, label }) =>
                active && payload?.length ? (
                  <ChartTooltipBox
                    title={`Medical spending ${formatCurrency(Number(label), market)}`}
                    rows={[...payload]
                      .sort((a, b) => Number(a.value) - Number(b.value))
                      .map((p) => ({
                        key: String(p.dataKey),
                        label: nameOf(String(p.dataKey)),
                        value: formatCurrency(Number(p.value), market),
                        color: colorOf.get(String(p.dataKey)),
                      }))}
                  />
                ) : null
              }
            />
            {spend ? (
              <>
                <ReferenceLine
                  x={spend.expected}
                  stroke="var(--ink)"
                  strokeDasharray="4 4"
                  label={{ value: "Average year", position: "top", fontSize: 12, fill: "var(--ink-2)" }}
                />
                <ReferenceLine
                  x={spend.p90}
                  stroke="var(--ink)"
                  strokeDasharray="4 4"
                  label={{ value: "Bad year", position: "top", fontSize: 12, fill: "var(--ink-2)" }}
                />
              </>
            ) : null}
            {shown.map((p) => (
              <Line
                key={p.plan_code}
                type="monotone"
                dataKey={p.plan_code}
                stroke={colorOf.get(p.plan_code)}
                strokeWidth={2}
                dot={false}
                activeDot={{ r: 4, strokeWidth: 2, stroke: "var(--sheet)" }}
                isAnimationActive={false}
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
      <ChartLegend items={shown.map((p) => ({ key: p.plan_code, label: p.plan_name, color: colorOf.get(p.plan_code)! }))} />
    </div>
  );
}
