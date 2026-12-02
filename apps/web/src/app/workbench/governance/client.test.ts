import { describe, expect, it } from "vitest";
import type { DriftReport } from "@/lib/api/types";
import { DRIFT_SOURCES, driftSourceText } from "./client";

const report = (source: string, extra: Partial<DriftReport> = {}): DriftReport => ({ source, features: [], overall_status: "STABLE", ...extra });

describe("drift sources", () => {
  it("offers live traffic first and labels the synthetic sample as a demonstration", () => {
    expect(DRIFT_SOURCES.map((s) => s.value)).toEqual(["live", "batch_job", "synthetic"]);
    expect(DRIFT_SOURCES.find((s) => s.value === "synthetic")?.label).toMatch(/demo/i);
  });

  it("describes what a report was compared with", () => {
    expect(driftSourceText(report("LIVE_TRAFFIC", { days: 14 }))).toBe("estimates served in the last 14 days");
    expect(driftSourceText(report("BATCH_JOB"))).toBe("a group pricing run");
    expect(driftSourceText(report("SYNTHETIC_SHIFT"))).toContain("demonstration, not real data");
    expect(driftSourceText(report("REFERENCE"))).toContain("sanity check");
  });
});
