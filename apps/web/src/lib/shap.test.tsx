import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ShapWaterfall } from "@/components/estimator/shap-waterfall";
import type { ShapExplanation } from "./api/types";
import { additivityGap, buildWaterfall } from "./shap";

const shap: ShapExplanation = {
  base_value: 6000,
  link: "log",
  contributions: [
    { feature: "age", label: "Age", value: 52, contribution: 1200 },
    { feature: "smoker", label: "Currently smokes", value: true, contribution: 9000 },
    { feature: "bmi", label: "Body-mass index", value: 24.5, contribution: -800 },
    { feature: "region", label: "Census region", value: "SOUTH", contribution: 150 },
  ],
};
const total = 6000 + 1200 + 9000 - 800 + 150;

describe("buildWaterfall", () => {
  it("orders drivers by absolute impact and stays additive", () => {
    const steps = buildWaterfall(shap, total);
    expect(steps.map((s) => s.key)).toEqual(["__base", "smoker", "age", "bmi", "region", "__total"]);
    const lastDriver = steps[steps.length - 2];
    expect(lastDriver?.end).toBeCloseTo(total);
    expect(steps.find((s) => s.key === "bmi")?.kind).toBe("down");
    expect(additivityGap(shap, total)).toBeLessThan(1e-9);
  });

  it("folds the tail into an 'other factors' step without breaking additivity", () => {
    const steps = buildWaterfall(shap, total, 2);
    expect(steps.map((s) => s.key)).toEqual(["__base", "smoker", "age", "__other", "__total"]);
    const other = steps.find((s) => s.key === "__other");
    expect(other?.contribution).toBeCloseTo(-650);
    expect(other?.end).toBeCloseTo(total);
  });
});

describe("<ShapWaterfall />", () => {
  it("renders driver rows largest-first in local currency", () => {
    render(<ShapWaterfall shap={shap} total={total} market="IN" />);
    const rows = screen.getAllByTestId("shap-row");
    expect(rows.map((r) => within(r).getByText(/./, { selector: "span.truncate" }).textContent?.split("(")[0]?.trim())).toEqual([
      "Currently smokes",
      "Age",
      "Body-mass index",
      "Census region",
    ]);
    expect(rows[0]).toHaveTextContent("+₹9,000");
    expect(rows[2]).toHaveTextContent("-₹800");
    expect(screen.getByText(`= ₹${total.toLocaleString("en-IN")}`)).toBeInTheDocument();
  });
});
