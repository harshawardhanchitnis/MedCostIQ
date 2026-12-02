import { describe, expect, it } from "vitest";
import golden from "./__fixtures__/room_rent_golden.json";
import type { RoomRentSimRequest, RoomRentSimResult } from "./api/types";
import { eligibleRoomCap, sec80dCredit, simulateRoomRent } from "./india-benefits";

const NUMERIC_FIELDS = [
  "rho", "s_assoc", "s_exempt", "admissible", "proportionate_deduction_penalty_inr", "consumables_deduction_inr",
  "copay_inr", "copay_nominal_inr", "base_payout", "topup_payout", "oop", "sum_insured_overflow_inr",
  "room_rent_cap_per_day",
] as const;

describe("parity with the API engine (golden vectors from POST /plans/india/room-rent-sim)", () => {
  it("has at least 50 vectors", () => {
    expect(golden.vectors.length).toBeGreaterThanOrEqual(50);
  });

  it.each(golden.vectors.map((v, i) => [i, v.request as RoomRentSimRequest, v.response as RoomRentSimResult] as const))(
    "vector %i matches every numeric field to 0.01",
    (_i, request, server) => {
      const local = simulateRoomRent(request);
      for (const f of NUMERIC_FIELDS) {
        const want = server[f] ?? null;
        const got = local[f] ?? null;
        if (want === null) expect(got, f).toBeNull();
        else expect(Math.abs((got as number) - want), `${f}: ${got} vs ${want}`).toBeLessThanOrEqual(0.01);
      }
      // the itemised deductions add up to what the patient pays
      const items = local.proportionate_deduction_penalty_inr + local.consumables_deduction_inr + local.copay_inr + local.sum_insured_overflow_inr;
      expect(Math.abs(items - local.oop)).toBeLessThan(0.01);
    },
  );
});

describe("IRDAI room-rent proportionate deduction math", () => {
  const base = { hospital_bill: 400000, sum_insured: 500000, room_rent_rule: "PCT_SI_1" as const, availed_room_rent_per_day: 10000 };

  it("applies rho = cap / availed to associated charges only", () => {
    const r = simulateRoomRent({ ...base, consumables_covered: true });
    expect(eligibleRoomCap("PCT_SI_1", 500000)).toBe(5000);
    expect(r.rho).toBeCloseTo(0.5);
    expect(r.s_assoc).toBeCloseTo(220000);
    expect(r.s_exempt).toBeCloseTo(180000);
    // ICU / medicines / diagnostics (45%) stay fully admissible
    expect(r.admissible).toBeCloseTo(0.5 * 220000 + 180000);
    expect(r.proportionate_deduction_penalty_inr).toBeCloseTo(110000);
    expect(r.oop).toBeCloseTo(400000 - 290000);
  });

  it("review reproduction: a top-up pays only admissible charges, deductible defaults to the base SI", () => {
    const r = simulateRoomRent({ hospital_bill: 1000000, sum_insured: 500000, room_rent_rule: "PCT_SI_1", availed_room_rent_per_day: 10000,
      topup_sum_insured: 2000000, topup_deductible: 300000 });
    expect(r.oop).toBeCloseTo(333000); // the old mirror showed 1,33,000 (server 3,33,000)
    expect(simulateRoomRent({ ...base, topup_sum_insured: 2000000 }).topup_payout).toBe(0); // deductible = SI, not 0
  });

  it("resolves SINGLE_PRIVATE_AC to the zone tariff and caps PCT_SI_2 at 5,000", () => {
    expect(eligibleRoomCap("SINGLE_PRIVATE_AC", 500000, null, "ZONE_2")).toBe(5000);
    expect(eligibleRoomCap("PCT_SI_2", 5000000)).toBe(5000);
  });

  it("disallows 8% consumables when the rider is absent", () => {
    const r = simulateRoomRent({ ...base, consumables_covered: false });
    expect(r.admissible).toBeCloseTo((110000 + 180000) * 0.92);
    expect(r.proportionate_deduction_penalty_inr).toBeCloseTo(110000 * 0.92);
  });

  it("has no deduction when there is no cap or the room is within the cap", () => {
    expect(simulateRoomRent({ ...base, room_rent_rule: "NO_CAP", consumables_covered: true }).rho).toBe(1);
    expect(simulateRoomRent({ ...base, availed_room_rent_per_day: 4500, consumables_covered: true }).rho).toBe(1);
  });

  it("caps the base payout at the Sum Insured and lets a super top-up absorb the overflow", () => {
    const big = { hospital_bill: 1500000, sum_insured: 500000, room_rent_rule: "NO_CAP" as const, availed_room_rent_per_day: 8000, consumables_covered: true };
    const noTop = simulateRoomRent(big);
    expect(noTop.base_payout).toBe(500000);
    expect(noTop.sum_insured_overflow_inr).toBeCloseTo(1000000);
    expect(noTop.oop).toBeCloseTo(1000000);
    const withTop = simulateRoomRent({ ...big, topup_sum_insured: 2500000, topup_deductible: 500000 });
    expect(withTop.topup_payout).toBeCloseTo(1000000);
    expect(withTop.oop).toBeCloseTo(0);
    expect(withTop.sum_insured_overflow_inr).toBeCloseTo(0);
  });

  it("applies co-pay to the admissible claim", () => {
    const r = simulateRoomRent({ ...base, room_rent_rule: "NO_CAP", consumables_covered: true, copay_rate: 0.2 });
    expect(r.copay_inr).toBeCloseTo(80000);
    expect(r.base_payout).toBeCloseTo(320000);
  });
});

describe("Section 80D", () => {
  it("uses ₹25,000 / ₹50,000 senior limits with 4% cess", () => {
    expect(sec80dCredit({ premium: 30000, eldestAge: 40, marginalRate: 0.3 })).toBeCloseTo(25000 * 0.3 * 1.04);
    expect(sec80dCredit({ premium: 60000, eldestAge: 62, marginalRate: 0.2 })).toBeCloseTo(50000 * 0.2 * 1.04);
    expect(sec80dCredit({ premium: 20000, eldestAge: 40, parentsPremium: 70000, parentsSenior: true, marginalRate: 0.3 })).toBeCloseTo(
      (20000 + 50000) * 0.3 * 1.04,
    );
  });
});
