"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import type { Market } from "./api/types";
import { formatCurrency, type MoneyOptions } from "./format";
import { MARKETS, type MarketConfig, isMarket } from "./market";
import { safeStorageGet, safeStorageSet } from "./utils";

const STORAGE_KEY = "medcostiq.market";

interface MarketContextValue {
  market: Market;
  config: MarketConfig;
  setMarket: (m: Market) => void;
  money: (value: number | null | undefined, opts?: MoneyOptions) => string;
}

const MarketContext = createContext<MarketContextValue | null>(null);

function readInitialMarket(): Market | null {
  if (typeof window === "undefined") return null;
  const fromUrl = new URLSearchParams(window.location.search).get("market")?.toUpperCase();
  if (isMarket(fromUrl)) return fromUrl;
  const stored = safeStorageGet(STORAGE_KEY);
  return isMarket(stored) ? stored : null;
}

/**
 * Global market context. Source of truth order: `?market=` URL param → localStorage → "US".
 * We read the URL directly (not useSearchParams) so every page can stay statically renderable.
 */
export function MarketProvider({ children, initialMarket = "US" }: { children: ReactNode; initialMarket?: Market }) {
  const [market, setMarketState] = useState<Market>(initialMarket);

  useEffect(() => {
    const m = readInitialMarket();
    if (m) setMarketState(m);
    const onPop = () => {
      const p = readInitialMarket();
      if (p) setMarketState(p);
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const setMarket = useCallback((m: Market) => {
    setMarketState(m);
    safeStorageSet(STORAGE_KEY, m);
    try {
      const url = new URL(window.location.href);
      url.searchParams.set("market", m);
      window.history.replaceState(window.history.state, "", url.toString());
    } catch {
      /* non-browser environment */
    }
  }, []);

  useEffect(() => {
    document.documentElement.dataset.market = market;
    document.documentElement.lang = market === "IN" ? "en-IN" : "en-US";
  }, [market]);

  const value = useMemo<MarketContextValue>(
    () => ({
      market,
      config: MARKETS[market],
      setMarket,
      money: (v, opts) => formatCurrency(v, market, opts),
    }),
    [market, setMarket],
  );

  return <MarketContext.Provider value={value}>{children}</MarketContext.Provider>;
}

export function useMarket(): MarketContextValue {
  const ctx = useContext(MarketContext);
  if (!ctx) throw new Error("useMarket must be used inside <MarketProvider>");
  return ctx;
}

/** Append the active market to an internal href so links keep the market context. */
export function withMarket(href: string, market: Market): string {
  const [path, query = ""] = href.split("?");
  const qs = new URLSearchParams(query);
  qs.set("market", market);
  return `${path}?${qs.toString()}`;
}
