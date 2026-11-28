"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import type { Market, OptimizeResponse, PredictionResult } from "./api/types";
import { safeSessionGet, safeSessionSet } from "./utils";

/**
 * Session-scoped store for the latest estimate & plan comparison per market. It lets the plan
 * optimizer reuse the estimator's P50/P90 and grounds the Copilot drawer in what the user is seeing.
 */
interface InsightsState {
  estimate: Partial<Record<Market, PredictionResult>>;
  plans: Partial<Record<Market, OptimizeResponse>>;
}

interface InsightsContextValue extends InsightsState {
  setEstimate: (market: Market, r: PredictionResult) => void;
  setPlans: (market: Market, r: OptimizeResponse) => void;
}

const KEY = "medcostiq.insights.v1";
const InsightsContext = createContext<InsightsContextValue | null>(null);

export function InsightsProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<InsightsState>({ estimate: {}, plans: {} });

  useEffect(() => {
    const raw = safeSessionGet(KEY);
    if (!raw) return;
    try {
      setState(JSON.parse(raw) as InsightsState);
    } catch {
      /* corrupt session cache: ignore */
    }
  }, []);

  const persist = useCallback((next: InsightsState) => {
    safeSessionSet(KEY, JSON.stringify(next));
    return next;
  }, []);

  const setEstimate = useCallback(
    (market: Market, r: PredictionResult) =>
      setState((s) => persist({ ...s, estimate: { ...s.estimate, [market]: r } })),
    [persist],
  );
  const setPlans = useCallback(
    (market: Market, r: OptimizeResponse) => setState((s) => persist({ ...s, plans: { ...s.plans, [market]: r } })),
    [persist],
  );

  const value = useMemo(() => ({ ...state, setEstimate, setPlans }), [state, setEstimate, setPlans]);
  return <InsightsContext.Provider value={value}>{children}</InsightsContext.Provider>;
}

export function useInsights(): InsightsContextValue {
  const ctx = useContext(InsightsContext);
  if (!ctx) throw new Error("useInsights must be used inside <InsightsProvider>");
  return ctx;
}
