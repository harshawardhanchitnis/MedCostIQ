import { describe, expect, it } from "vitest";
import { eligibleRoomCap, sec80dCredit, simulateRoomRent } from "./india-benefits";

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
