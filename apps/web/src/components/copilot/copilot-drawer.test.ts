import { describe, expect, it } from "vitest";
import type { OptimizeResponse, PredictionResult } from "@/lib/api/types";
import { copilotRequest } from "./copilot-drawer";

const estimate = { expected_cost: 5000, prediction_run_id: "run-1" } as unknown as PredictionResult;
const anonymous = { expected_cost: 5000, prediction_run_id: null } as unknown as PredictionResult;
const plans = { plans: Array.from({ length: 8 }, (_, i) => ({ plan_code: `P${i}` })) } as unknown as OptimizeResponse;

describe("copilotRequest", () => {
  it("references a stored estimate by id instead of sending its figures", () => {
    const body = copilotRequest("US", "why?", estimate, plans);
    expect(body.prediction_run_id).toBe("run-1");
    expect(body.context.prediction).toBeUndefined();
    const sent = (body.context.plans as { plans: Array<Record<string, unknown>> }).plans;
    expect(sent).toHaveLength(5);
    expect(Object.keys(sent[0] ?? {})).not.toContain("curve");
  });

  it("sends the page's figures when there is no stored run, or nobody is signed in", () => {
    expect(copilotRequest("US", "why?", anonymous, null).context.prediction).toBe(anonymous);
    const signedOut = copilotRequest("US", "why?", estimate, null, false);
    expect(signedOut.prediction_run_id).toBeUndefined();
    expect(signedOut.context.prediction).toBe(estimate);
  });
});
