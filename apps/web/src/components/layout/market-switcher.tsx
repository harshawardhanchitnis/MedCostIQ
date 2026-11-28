"use client";

import type { Market } from "@/lib/api/types";
import { MARKETS, MARKET_LIST } from "@/lib/market";
import { useMarket } from "@/lib/market-context";
import { cn } from "@/lib/utils";

const GLYPH: Record<Market, string> = { US: "$", IN: "₹" };
const CURRENCY_NAME: Record<Market, string> = { US: "US dollars", IN: "Indian rupees" };

/**
 * The market switch. Each market is its own rulebook (data, models, plans, currency), so the switch
 * is the most prominent control in the chrome: a large currency glyph per market.
 */
export function MarketSwitcher({ className, variant = "compact" }: { className?: string; variant?: "rail" | "compact" }) {
  const { market, setMarket } = useMarket();
  const rail = variant === "rail";
  return (
    <div
      role="radiogroup"
      aria-label="Market and currency"
      className={cn(
        rail ? "grid grid-cols-2 gap-1 rounded-sheet border border-rule-strong/70 bg-control p-1" : "inline-flex rounded-control border border-rule-strong/70 bg-control p-[3px]",
        className,
      )}
    >
      {MARKET_LIST.map((m) => {
        const cfg = MARKETS[m];
        const active = m === market;
        return (
          <button
            key={m}
            type="button"
            role="radio"
            aria-checked={active}
            data-testid={`market-${m}`}
            onClick={() => setMarket(m)}
            title={`${cfg.label}: ${CURRENCY_NAME[m]}`}
            className={cn(
              "relative text-left transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ink",
              active ? "bg-ink text-on-ink" : "text-ink-2 hover:bg-ink/[0.06] hover:text-ink",
              rail ? "flex flex-col rounded-[7px] px-3 pb-2.5 pt-1.5" : "flex items-baseline gap-1.5 rounded-[4px] px-2.5 py-1",
            )}
          >
            <span aria-hidden className={cn("fig-tight font-[700] leading-none", rail ? "text-[2.6rem]" : "text-[1.15rem]")}>
              {GLYPH[m]}
            </span>
            <span className={cn("font-semibold", rail ? "mt-1 text-[15px] leading-tight" : "text-[13px]")}>{cfg.label}</span>
            {rail ? (
              <span className={cn("text-[12px] leading-tight", active ? "text-on-ink/75" : "text-muted")}>{CURRENCY_NAME[m]}</span>
            ) : null}
          </button>
        );
      })}
    </div>
  );
}
