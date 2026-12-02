import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TooltipProvider } from "@/components/ui/radix";
import golden from "@/lib/__fixtures__/room_rent_golden.json";
import type * as ClientModule from "@/lib/api/client";
import type { RoomRentSimRequest, RoomRentSimResult } from "@/lib/api/types";
import { RoomRentSimulator } from "./room-rent-simulator";

/**
 * Vitest runs without a server, so the API call is mocked with the API's own answers: room_rent_golden.json is
 * written by apps/api/tests/test_review_maths.py from POST /plans/india/room-rent-sim and includes every request these
 * tests make. `override` lets a test prove the panel shows the server's figures, not the local preview.
 */
const canonical = (o: object) =>
  JSON.stringify(
    Object.fromEntries(
      Object.entries(o)
        .filter(([, v]) => v !== null && v !== undefined)
        .sort(([a], [b]) => a.localeCompare(b)),
    ),
  );
const SERVER = new Map(golden.vectors.map((v) => [canonical(v.request), v.response as RoomRentSimResult]));
let override: ((r: RoomRentSimResult) => RoomRentSimResult) | null = null;
const apiCalls: RoomRentSimRequest[] = [];

vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof ClientModule>();
  return {
    ...actual,
    api: vi.fn(async (path: string, opts: { body: RoomRentSimRequest }) => {
      apiCalls.push(opts.body);
      const hit = SERVER.get(canonical(opts.body));
      if (path !== "/plans/india/room-rent-sim" || !hit) throw new Error(`no golden vector for ${canonical(opts.body)}`);
      return override ? override(hit) : hit;
    }),
  };
});

function renderSim(props: Parameters<typeof RoomRentSimulator>[0] = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <RoomRentSimulator {...props} />
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

const fromServer = () => waitFor(() => expect(screen.getByTestId("rr-source")).toHaveAttribute("data-source", "server"));

describe("<RoomRentSimulator />", () => {
  beforeEach(() => {
    override = null;
    apiCalls.length = 0;
  });

  it("shows the proportionate deduction for a deluxe room on a 1%-of-SI cap", async () => {
    // ₹4,00,000 bill, ₹5 L SI → eligible ₹5,000/day; ₹10,000/day room → ρ = 50%.
    renderSim();
    await fromServer();
    expect(screen.getByTestId("rr-rho")).toHaveTextContent("50.0%");
    // penalty = (1-ρ) × 55% × bill × (1 - 8% consumables) = 0.5 × 2,20,000 × 0.92: the extra cost of the bigger room
    expect(screen.getByTestId("rr-penalty")).toHaveTextContent("₹1,01,200");
    // admissible = (1,10,000 + 1,80,000) × 0.92 = 2,66,800 → insurer pays that, you pay the rest
    expect(screen.getByTestId("rr-insurer")).toHaveTextContent("₹2,66,800");
    // you pay = penalty 1,01,200 + consumables 8% of the bill 32,000 (the lines now add up to the total)
    expect(screen.getByTestId("rr-oop")).toHaveTextContent("₹1,33,200");
    expect(screen.getByText(/exempt from proportionate deduction/i)).toBeInTheDocument();
  });

  it("removes the penalty when the eligible room is chosen", async () => {
    const user = userEvent.setup();
    renderSim({ initialRoomRent: 3500 });
    await fromServer();
    expect(screen.getByTestId("rr-rho")).toHaveTextContent("100.0%");
    expect(screen.getByTestId("rr-penalty")).toHaveTextContent("₹0");
    await user.click(screen.getByTestId("rr-room-DELUXE_SUITE"));
    // ₹15,000 room vs ₹5,000 cap → ρ = 33.3% (shown at once from the preview, then confirmed by the server)
    expect(screen.getByTestId("rr-rho")).toHaveTextContent("33.3%");
    await fromServer();
    expect(screen.getByTestId("rr-rho")).toHaveTextContent("33.3%");
    expect(screen.getByTestId("rr-penalty")).not.toHaveTextContent("₹0");
    expect(apiCalls.at(-1)).toMatchObject({ availed_room_rent_per_day: 15000, treatment_zone: "ZONE_1" });
  });

  it("lets a super top-up absorb Sum Insured overflow", async () => {
    const user = userEvent.setup();
    renderSim({ initialBill: 1500000, initialRule: "NO_CAP" });
    await fromServer();
    expect(screen.getByTestId("rr-overflow").textContent).not.toBe("₹0");
    await user.click(screen.getByTestId("rr-topup"));
    await fromServer();
    expect(apiCalls.at(-1)).toMatchObject({ topup_sum_insured: 2500000, topup_deductible: 500000 });
    expect(screen.getByTestId("rr-overflow")).toHaveTextContent("₹0");
  });

  it("displays the server's figures, not the local preview, once the server answers", async () => {
    override = (r) => ({ ...r, oop: 123456, base_payout: r.base_payout - 1 });
    renderSim();
    expect(screen.getByTestId("rr-source")).toHaveAttribute("data-source", "preview");
    await fromServer();
    expect(screen.getByTestId("rr-oop")).toHaveTextContent("₹1,23,456");
  });
});
