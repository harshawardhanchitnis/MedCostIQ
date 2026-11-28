import type { ShapContribution, ShapExplanation } from "./api/types";

export interface WaterfallStep {
  key: string;
  label: string;
  value: ShapContribution["value"] | null;
  contribution: number;
  start: number;
  end: number;
  kind: "base" | "up" | "down" | "total" | "other";
}

/**
 * Turn SHAP contributions into waterfall steps ordered by absolute impact (largest first).
 * Contributions beyond `maxSteps` are folded into a single "other factors" step so the chart
 * stays readable while remaining exactly additive: base + sum(steps) === total.
 */
export function buildWaterfall(shap: ShapExplanation, total: number, maxSteps = 8): WaterfallStep[] {
  const sorted = [...shap.contributions].sort((a, b) => Math.abs(b.contribution) - Math.abs(a.contribution));
  const head = sorted.slice(0, maxSteps);
  const tail = sorted.slice(maxSteps);
  const steps: WaterfallStep[] = [
    {
      key: "__base",
      label: "Population baseline",
      value: null,
      contribution: shap.base_value,
      start: 0,
      end: shap.base_value,
      kind: "base",
    },
  ];
  let running = shap.base_value;
  for (const c of head) {
    const start = running;
    running += c.contribution;
    steps.push({
      key: c.feature,
      label: c.label,
      value: c.value,
      contribution: c.contribution,
      start,
      end: running,
      kind: c.contribution >= 0 ? "up" : "down",
    });
  }
  if (tail.length > 0) {
    const sum = tail.reduce((acc, c) => acc + c.contribution, 0);
    const start = running;
    running += sum;
    steps.push({
      key: "__other",
      label: `${tail.length} other factors`,
      value: null,
      contribution: sum,
      start,
      end: running,
      kind: "other",
    });
  }
  steps.push({ key: "__total", label: "Your estimate", value: null, contribution: total, start: 0, end: total, kind: "total" });
  return steps;
}

export function additivityGap(shap: ShapExplanation, total: number): number {
  const sum = shap.contributions.reduce((acc, c) => acc + c.contribution, shap.base_value);
  return Math.abs(sum - total);
}
