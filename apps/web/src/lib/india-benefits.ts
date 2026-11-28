/**
 * Client-side mirror of the IRDAI benefit math in docs/CONTRACTS.md §4 so the room-rent
 * shock simulator responds instantly to slider drags. The API (/plans/optimize and
 * /plans/india/room-rent-sim) remains the authoritative engine.
 */
import type { RoomRentRule, RoomRentSimRequest, RoomRentSimResult } from "./api/types";

export const ASSOC_SHARE = 0.55; // surgeon, OT, nursing, room: subject to proportionate deduction
export const EXEMPT_SHARE = 0.45; // ICU, medicines, implants, diagnostics: IRDAI-exempt
export const CONSUMABLES_DEDUCTION = 0.08;

/** Typical per-day tariff of a single private AC room, used to resolve the SINGLE_PRIVATE_AC rule. */
// Mirrors DEFAULT_ROOM_RENT_BY_ZONE in apps/api/.../plans/engines.py.
export const SINGLE_PRIVATE_AC_REFERENCE: Record<string, number> = { ZONE_1: 7500, ZONE_2: 5000, ZONE_3: 3500 };

/** Room categories use the API's ROOM_CATEGORY_MULTIPLIER (0.35 / 0.6 / 1.0 / 2.0) on the zone tariff. */
export const ROOM_CATEGORY_MULTIPLIER = { GENERAL_WARD: 0.35, SHARED: 0.6, SINGLE_PRIVATE_AC: 1.0, DELUXE_SUITE: 2.0 } as const;
export type RoomCategory = keyof typeof ROOM_CATEGORY_MULTIPLIER;

const ROOM_CATEGORY_LABEL: Record<RoomCategory, string> = {
  GENERAL_WARD: "General ward",
  SHARED: "Twin sharing",
  SINGLE_PRIVATE_AC: "Single private AC",
  DELUXE_SUITE: "Deluxe / suite",
};

export function roomCategories(zone = "ZONE_1"): Array<{ key: RoomCategory; label: string; perDay: number }> {
  const base = SINGLE_PRIVATE_AC_REFERENCE[zone] ?? 7500;
  return (Object.keys(ROOM_CATEGORY_MULTIPLIER) as RoomCategory[]).map((key) => ({
    key,
    label: ROOM_CATEGORY_LABEL[key],
    perDay: Math.round(base * ROOM_CATEGORY_MULTIPLIER[key]),
  }));
}

/** Zone-1 categories (₹2,625 / ₹4,500 / ₹7,500 / ₹15,000 per day). */
export const ROOM_CATEGORIES = roomCategories("ZONE_1");

export const ROOM_RULE_LABEL: Record<RoomRentRule, string> = {
  PCT_SI_1: "1% of Sum Insured / day",
  PCT_SI_2: "2% of Sum Insured / day",
  SINGLE_PRIVATE_AC: "Single private AC room",
  NO_CAP: "No room-rent cap",
};

export function eligibleRoomCap(
  rule: RoomRentRule,
  sumInsured: number,
  explicitCap?: number | null,
  zone: string = "ZONE_1",
): number | null {
  if (rule === "NO_CAP") return null;
  if (explicitCap !== undefined && explicitCap !== null && explicitCap > 0) return explicitCap;
  switch (rule) {
    case "PCT_SI_1":
      return 0.01 * sumInsured;
    case "PCT_SI_2":
      return 0.02 * sumInsured;
    case "SINGLE_PRIVATE_AC":
      return SINGLE_PRIVATE_AC_REFERENCE[zone] ?? 7500;
  }
}

const inr = (v: number) => `₹${Math.round(v).toLocaleString("en-IN")}`;

export function simulateRoomRent(req: RoomRentSimRequest, zone = "ZONE_1"): RoomRentSimResult {
  const S = Math.max(0, req.hospital_bill);
  const sAssoc = ASSOC_SHARE * S;
  const sExempt = EXEMPT_SHARE * S;
  const cap = eligibleRoomCap(req.room_rent_rule, req.sum_insured, req.room_rent_cap_per_day, zone);
  const availed = Math.max(0, req.availed_room_rent_per_day);
  const rho = cap === null || availed <= cap || availed === 0 ? 1 : cap / availed;
  const cons = req.consumables_covered ? 0 : CONSUMABLES_DEDUCTION;
  const admissible = (rho * sAssoc + sExempt) * (1 - cons);
  const copayRate = req.copay_rate ?? 0;
  const afterCopay = admissible * (1 - copayRate);
  const basePayout = Math.min(req.sum_insured, afterCopay);
  const topupSI = req.topup_sum_insured ?? 0;
  const topupDed = req.topup_deductible ?? 0;
  const topupRaw = topupSI > 0 ? Math.min(topupSI, Math.max(0, admissible - topupDed)) : 0;
  // A top-up can never pay more than what remains of the bill after the base policy.
  const topupPayout = Math.min(topupRaw, Math.max(0, S - basePayout));
  const oop = Math.max(0, S - basePayout - topupPayout);
  const penalty = (1 - rho) * sAssoc * (1 - cons);
  const consumablesDeduction = (rho * sAssoc + sExempt) * cons;
  const copay = admissible * copayRate;
  const overflow = Math.max(0, afterCopay - req.sum_insured - topupPayout);

  const explanation: string[] = [];
  if (cap === null) explanation.push("No room-rent cap: associated hospital charges are paid in full.");
  else if (rho < 1)
    explanation.push(
      `Room availed at ${inr(availed)}/day exceeds the eligible ${inr(cap)}/day, so associated charges ` +
        `(surgeon, OT, nursing, room) are paid at ${(rho * 100).toFixed(1)}%.`,
    );
  else explanation.push("Room availed is within the eligible limit: no proportionate deduction.");
  explanation.push("ICU, medicines, implants and diagnostics are exempt from proportionate deduction under IRDAI rules.");
  if (cons > 0) explanation.push("Consumables (gloves, PPE, syringes) are not covered: about 8% of admissible charges are disallowed.");
  if (copayRate > 0) explanation.push(`A ${(copayRate * 100).toFixed(0)}% co-pay applies to the admissible claim.`);
  if (overflow > 0) explanation.push("The claim exceeds the Sum Insured: the balance falls on you.");
  if (topupPayout > 0) explanation.push("The Super Top-Up absorbs the admissible amount above its aggregate deductible.");

  return {
    rho,
    s_assoc: sAssoc,
    s_exempt: sExempt,
    admissible,
    proportionate_deduction_penalty_inr: penalty,
    consumables_deduction_inr: consumablesDeduction,
    copay_inr: copay,
    base_payout: basePayout,
    topup_payout: topupPayout,
    oop,
    sum_insured_overflow_inr: overflow,
    explanation,
  };
}

/** Section 80D credit (old regime): min(premium, limit) x marginal rate x 1.04 cess. */
export function sec80dCredit(opts: {
  premium: number;
  eldestAge: number;
  parentsPremium?: number;
  parentsSenior?: boolean;
  marginalRate: number;
}): number {
  const selfLimit = opts.eldestAge >= 60 ? 50000 : 25000;
  const parentsLimit = opts.parentsSenior ? 50000 : 25000;
  const deduction = Math.min(opts.premium, selfLimit) + Math.min(opts.parentsPremium ?? 0, parentsLimit);
  return deduction * opts.marginalRate * 1.04;
}
