import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { RangeGauge } from "./range-gauge";

const quantiles = { p10: 0, p50: 2800, p80: 8200, p90: 13200 };

describe("RangeGauge", () => {
  it("shows the range for people who do have spending beside the chance of no spend", () => {
    render(
      <RangeGauge quantiles={quantiles} expected={8500} market="US" zeroSpend={0.05} spenders={{ p10: 300, p50: 3100, p90: 14000 }} />,
    );
    expect(screen.getByTestId("q-zero")).toHaveTextContent("5%");
    expect(screen.getByTestId("spender-range")).toHaveTextContent("8 in 10 spend between $300 and $14,000");
  });

  it("leaves it out when the model has no such range", () => {
    render(<RangeGauge quantiles={quantiles} expected={8500} market="US" zeroSpend={0.05} />);
    expect(screen.queryByTestId("spender-range")).toBeNull();
  });
});
