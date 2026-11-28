import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { TooltipProvider } from "@/components/ui/radix";
import { RoomRentSimulator } from "./room-rent-simulator";

function renderSim(props: Parameters<typeof RoomRentSimulator>[0] = {}) {
  return render(
    <TooltipProvider>
      <RoomRentSimulator {...props} />
    </TooltipProvider>,
  );
}

describe("<RoomRentSimulator />", () => {
  it("shows the proportionate deduction for a deluxe room on a 1%-of-SI cap", () => {
    // ₹4,00,000 bill, ₹5 L SI → eligible ₹5,000/day; ₹10,000/day room → ρ = 50%.
    renderSim();
    expect(screen.getByTestId("rr-rho")).toHaveTextContent("50.0%");
    // penalty = (1-ρ) × 55% × bill × (1 - 8% consumables) = 0.5 × 2,20,000 × 0.92
    expect(screen.getByTestId("rr-penalty")).toHaveTextContent("₹1,01,200");
    // admissible = (1,10,000 + 1,80,000) × 0.92 = 2,66,800 → insurer pays that, you pay the rest
    expect(screen.getByTestId("rr-insurer")).toHaveTextContent("₹2,66,800");
    expect(screen.getByTestId("rr-oop")).toHaveTextContent("₹1,33,200");
    expect(screen.getByText(/exempt from proportionate deduction/i)).toBeInTheDocument();
  });

  it("removes the penalty when the eligible room is chosen", async () => {
    const user = userEvent.setup();
    renderSim({ initialRoomRent: 3500 });
    expect(screen.getByTestId("rr-rho")).toHaveTextContent("100.0%");
    expect(screen.getByTestId("rr-penalty")).toHaveTextContent("₹0");
    await user.click(screen.getByTestId("rr-room-DELUXE_SUITE"));
    // ₹15,000 room vs ₹5,000 cap → ρ = 33.3%
    expect(screen.getByTestId("rr-rho")).toHaveTextContent("33.3%");
  });

  it("lets a super top-up absorb Sum Insured overflow", async () => {
    const user = userEvent.setup();
    renderSim({ initialBill: 1500000, initialRule: "NO_CAP" });
    expect(screen.getByTestId("rr-overflow").textContent).not.toBe("₹0");
    await user.click(screen.getByTestId("rr-topup"));
    expect(screen.getByTestId("rr-overflow")).toHaveTextContent("₹0");
  });
});
