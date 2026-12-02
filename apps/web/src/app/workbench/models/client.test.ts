import { describe, expect, it } from "vitest";
import type { ModelVersion } from "@/lib/api/types";
import { championLabel, p90Coverage } from "./client";

const model = (over: Partial<ModelVersion>): ModelVersion => ({
  id: "m",
  market: "US",
  currency: "USD",
  mode: "US_CLINICAL_MEPS",
  name: "GLM",
  algorithm: "glm",
  version_tag: "v1",
  status: "CANDIDATE",
  data_provenance: "OFFICIAL_SAMPLE",
  metrics: {},
  ...over,
});

describe("models page helpers", () => {
  it("reads P90 coverage from both registry shapes", () => {
    expect(p90Coverage(model({ metrics: { coverage: { levels: { p90: { target: 0.9, coverage: 0.87, status: "PASS" } } } } }))).toBe(0.87);
    expect(p90Coverage(model({ metrics: { coverage: { p90: 0.91 } } }))).toBe(0.91);
    expect(p90Coverage(model({ metrics: {} }))).toBeNull();
  });

  it("labels a provisional champion", () => {
    expect(championLabel(model({ status: "CHAMPION" }))).toBe("Champion");
    expect(championLabel(model({ status: "CHAMPION", champion_gate: { status: "PROVISIONAL" } }))).toBe("Provisional champion");
    expect(championLabel(model({ status: "CANDIDATE", champion_gate: { status: "PROVISIONAL" } }))).toBeNull();
  });
});
