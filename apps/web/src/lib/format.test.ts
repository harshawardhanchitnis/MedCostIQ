import { describe, expect, it } from "vitest";
import shared from "./__fixtures__/money_format_vectors.json";
import { formatCurrency, formatINRCompact, formatNumber, formatPercent, parseMoney, roundHalfUp } from "./format";

describe("server parity (core/money.py vectors written by apps/api/tests/test_review_maths.py)", () => {
  it("covers 200 values", () => {
    expect(shared.vectors).toHaveLength(200);
  });
  it.each(shared.vectors.map((v) => [v.value, v] as const))("%d formats exactly like the server", (value, v) => {
    expect(formatCurrency(value, "US")).toBe(v.US);
    expect(formatCurrency(value, "IN")).toBe(v.IN);
    expect(formatCurrency(value, "US", { decimals: 2 })).toBe(v.US_2dp);
    expect(formatCurrency(value, "IN", { decimals: 2 })).toBe(v.IN_2dp);
    if ("IN_compact" in v) expect(formatINRCompact(value)).toBe(v.IN_compact);
  });
  it("rounds half up on the decimal form and picks the unit after rounding", () => {
    expect(roundHalfUp(1.005, 2)).toBe(1.01);
    expect(roundHalfUp(-2.5, 0)).toBe(-3);
    expect(formatINRCompact(9999999.6)).toBe("₹1 Cr");
    expect(formatINRCompact(99999.6)).toBe("₹1 L");
    expect(formatCurrency(999960, "US", { compact: true })).toBe("$1M");
  });
});

describe("formatCurrency", () => {
  it("formats USD with en-US grouping and no FX conversion", () => {
    expect(formatCurrency(14250, "US")).toBe("$14,250");
    expect(formatCurrency(1234567.891, "US", { decimals: 2 })).toBe("$1,234,567.89");
  });

  it("formats INR with Indian lakh/crore digit grouping", () => {
    expect(formatCurrency(485000, "IN")).toBe("₹4,85,000");
    expect(formatCurrency(12345678, "IN")).toBe("₹1,23,45,678");
    expect(formatCurrency(999, "IN")).toBe("₹999");
  });

  it("never converts between markets: the same number renders in its own currency", () => {
    expect(formatCurrency(1000, "US")).toBe("$1,000");
    expect(formatCurrency(1000, "IN")).toBe("₹1,000");
  });

  it("supports compact notation per market", () => {
    expect(formatCurrency(485000, "IN", { compact: true })).toBe("₹4.85 L");
    expect(formatCurrency(12000000, "IN", { compact: true })).toBe("₹1.2 Cr");
    expect(formatCurrency(14250, "US", { compact: true })).toBe("$14.3K");
    // values that round up to a thousand switch unit instead of printing "₹1000"
    expect(formatCurrency(999.6, "IN", { compact: true })).toBe("₹1K");
    expect(formatCurrency(999.6, "US", { compact: true })).toBe("$1K");
    expect(formatCurrency(999.4, "IN", { compact: true })).toBe("₹999");
  });

  it("handles signs, nulls and non-finite values", () => {
    expect(formatCurrency(-2500, "US")).toBe("-$2,500");
    expect(formatCurrency(2500, "IN", { signed: true })).toBe("+₹2,500");
    expect(formatCurrency(null, "US")).toBe("—");
    expect(formatCurrency(Number.NaN, "IN")).toBe("—");
  });
});

describe("formatINRCompact", () => {
  it.each([
    [500000, "₹5 L"],
    [1000000, "₹10 L"],
    [2500000, "₹25 L"],
    [10000000, "₹1 Cr"],
    [15500000, "₹1.55 Cr"],
    [45000, "₹45K"],
    [850, "₹850"],
    [-300000, "-₹3 L"],
  ])("%d -> %s", (v, out) => {
    expect(formatINRCompact(v)).toBe(out);
  });
});

describe("number helpers", () => {
  it("groups plain numbers by locale", () => {
    expect(formatNumber(485000, "IN")).toBe("4,85,000");
    expect(formatNumber(485000, "US")).toBe("485,000");
  });
  it("formats percentages", () => {
    expect(formatPercent(0.1234)).toBe("12.3%");
    expect(formatPercent(undefined)).toBe("—");
  });
  it("parses typed money including lakh/crore shorthand", () => {
    expect(parseMoney("₹4,85,000")).toBe(485000);
    expect(parseMoney("5L")).toBe(500000);
    expect(parseMoney("1.2 cr")).toBe(12000000);
    expect(parseMoney("$12.5k")).toBe(12500);
    expect(parseMoney("abc")).toBeNull();
  });
});
