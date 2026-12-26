import { afterEach, describe, expect, it, vi } from "vitest";
import { buildModeDefaults } from "@/test/helpers";
import { buildSchema } from "@/components/estimator/mode-form";
import { STATIC_MODES } from "../modes";
import { parseCsv } from "../utils";
import { apiPath, buildUrl, parseSSEChunk, problemMessage, rawFetch, setAccessToken } from "./client";

describe("buildUrl", () => {
  it("prefixes the same-origin API base and drops empty params", () => {
    expect(buildUrl("/plans/search", { market: "IN", region: "ZONE_1", tier: undefined, q: "" })).toBe(
      "/api/v1/plans/search?market=IN&region=ZONE_1",
    );
    expect(buildUrl("/api/v1/models")).toBe("/api/v1/models");
    expect(buildUrl("/api/v1x")).toBe("/api/v1/api/v1x");
  });

  it.each(["https://evil.example/steal", "http://evil.example", "//evil.example/x", "/\\evil.example", "/\tx", "models"])(
    "refuses %j, which is not a same-site API path",
    (path) => {
      expect(() => buildUrl(path)).toThrow(/non-API URL/);
    },
  );
});

describe("apiPath", () => {
  it("percent-encodes every interpolated value", () => {
    expect(apiPath`/scenarios/${"a/../../admin"}/report.pdf`).toBe("/scenarios/a%2F..%2F..%2Fadmin/report.pdf");
    expect(apiPath`/batch/jobs/${"x?y=1#z"}`).toBe("/batch/jobs/x%3Fy%3D1%23z");
    expect(apiPath`/batch/templates/${"IN"}`).toBe("/batch/templates/IN");
  });
});

describe("rawFetch", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    setAccessToken(null);
  });

  it("never sends the bearer token to another origin", async () => {
    const fetchMock = vi.fn(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    setAccessToken("secret-access-token");
    await expect(rawFetch("https://evil.example/collect")).rejects.toThrow(/non-API URL/);
    expect(fetchMock).not.toHaveBeenCalled();
    await rawFetch("/models");
    expect(fetchMock).toHaveBeenCalledWith("/api/v1/models", expect.objectContaining({ credentials: "same-origin" }));
  });
});

describe("parseSSEChunk", () => {
  it("parses complete events and keeps the partial remainder", () => {
    const { events, rest } = parseSSEChunk(
      'event: progress\ndata: {"processed_rows":10,"total_rows":500}\n\n: keep-alive\n\nevent: done\ndata: {}\n\nevent: progr',
    );
    expect(events).toEqual([
      { event: "progress", data: '{"processed_rows":10,"total_rows":500}' },
      { event: "done", data: "{}" },
    ]);
    expect(rest).toBe("event: progr");
  });
});

describe("problemMessage", () => {
  it("prefers field errors from RFC 7807 problem documents", () => {
    expect(problemMessage({ title: "Unprocessable", errors: [{ loc: ["body", "inputs", "age"], msg: "too high" }] }, "x")).toBe(
      "inputs.age: too high",
    );
    expect(problemMessage({ detail: "Market mismatch" }, "x")).toBe("Market mismatch");
    expect(problemMessage(null, "fallback")).toBe("fallback");
  });
});

describe("parseCsv", () => {
  it("handles quotes, escaped quotes and CRLF", () => {
    const { header, rows } = parseCsv('a,b\r\n"x, y","he said ""hi"""\r\n1,2\r\n');
    expect(header).toEqual(["a", "b"]);
    expect(rows).toEqual([
      ["x, y", 'he said "hi"'],
      ["1", "2"],
    ]);
  });
});

describe("mode schemas", () => {
  it("validate defaults and reject out-of-range inputs", () => {
    for (const spec of Object.values(STATIC_MODES)) {
      const schema = buildSchema(spec);
      expect(schema.safeParse(buildModeDefaults(spec)).success).toBe(true);
    }
    const us = buildSchema(STATIC_MODES.US_BENCHMARK_6F);
    expect(us.safeParse({ ...buildModeDefaults(STATIC_MODES.US_BENCHMARK_6F), age: 70 }).success).toBe(false);
    expect(us.safeParse({ ...buildModeDefaults(STATIC_MODES.US_BENCHMARK_6F), region: "midwest" }).success).toBe(false);
  });

  it("keep US and India schemas isolated", () => {
    const usNames = STATIC_MODES.US_CLINICAL_MEPS.features.map((f) => f.name);
    const inNames = STATIC_MODES.IN_CLINICAL_NSS.features.map((f) => f.name);
    expect(usNames).toContain("insurance_coverage_type");
    expect(inNames).toContain("hospital_preference");
    expect(inNames).not.toContain("insurance_coverage_type");
    expect(STATIC_MODES.US_CLINICAL_MEPS.currency).toBe("USD");
    expect(STATIC_MODES.IN_CLINICAL_NSS.currency).toBe("INR");
  });
});
