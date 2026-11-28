import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { Money } from "@/components/common";
import { useMarket } from "@/lib/market-context";
import { MarketProvider } from "@/lib/market-context";
import { MarketSwitcher } from "./market-switcher";

function Probe() {
  const { market, config } = useMarket();
  return (
    <div>
      <p data-testid="market">{market}</p>
      <p data-testid="regulator">{config.regulator}</p>
      <p data-testid="cap">{config.terms.cap}</p>
      <Money value={485000} />
    </div>
  );
}

describe("<MarketSwitcher />", () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.history.replaceState(null, "", "/");
  });

  it("switches market, currency formatter, terminology and persists the choice", async () => {
    const user = userEvent.setup();
    render(
      <MarketProvider>
        <MarketSwitcher />
        <Probe />
      </MarketProvider>,
    );
    expect(screen.getByTestId("market")).toHaveTextContent("US");
    expect(screen.getByText("$485,000")).toBeInTheDocument();
    expect(screen.getByTestId("market-US")).toHaveAttribute("aria-checked", "true");

    await user.click(screen.getByTestId("market-IN"));

    expect(screen.getByTestId("market")).toHaveTextContent("IN");
    expect(screen.getByText("₹4,85,000")).toBeInTheDocument();
    expect(screen.getByTestId("regulator")).toHaveTextContent("IRDAI");
    expect(screen.getByTestId("cap")).toHaveTextContent("Sum Insured");
    expect(screen.getByTestId("market-IN")).toHaveAttribute("aria-checked", "true");
    expect(window.localStorage.getItem("medcostiq.market")).toBe("IN");
    expect(new URL(window.location.href).searchParams.get("market")).toBe("IN");
  });

  it("reads the initial market from the ?market= URL parameter", () => {
    window.history.replaceState(null, "", "/?market=IN");
    render(
      <MarketProvider>
        <Probe />
      </MarketProvider>,
    );
    expect(screen.getByTestId("market")).toHaveTextContent("IN");
  });
});
