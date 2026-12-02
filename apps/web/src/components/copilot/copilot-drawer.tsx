"use client";

import { ArrowUp } from "lucide-react";
import { useState, type FormEvent } from "react";
import { ErrorState } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input, Tag } from "@/components/ui/primitives";
import { Dialog, DialogContent } from "@/components/ui/radix";
import { ApiError } from "@/lib/api/client";
import { useCopilot } from "@/lib/api/hooks";
import type { CopilotResponse, Market, OptimizeResponse, PredictionResult } from "@/lib/api/types";
import { useAuth } from "@/lib/auth";
import { useCopilotUi } from "@/lib/copilot-context";
import { useInsights } from "@/lib/insights";
import { DISCLAIMER } from "@/lib/market";
import { useMarket } from "@/lib/market-context";

const SUGGESTIONS = {
  US: [
    "What is driving my estimate the most?",
    "Should I pick Bronze or Gold if I have a bad year?",
    "How much does an HSA actually save me?",
  ],
  IN: [
    "Why does a 1% room-rent cap matter for me?",
    "Is a base policy plus a super top-up better than one big policy?",
    "What do the 36-month waiting period and Section 80D mean for me?",
  ],
} as const;

/**
 * Request body for the copilot. A signed-in user's estimate is referenced by its stored run id, so the server reads the
 * figures itself; the page's numbers are sent only as (strictly validated) context for what is not stored.
 */
export function copilotRequest(
  market: Market,
  question: string,
  estimate: PredictionResult | null | undefined,
  plans: OptimizeResponse | null | undefined,
  signedIn = true,
): { market: Market; question: string; prediction_run_id?: string; context: Record<string, unknown> } {
  const context: Record<string, unknown> = {};
  const runId = signedIn ? (estimate?.prediction_run_id ?? undefined) : undefined;
  if (estimate && !runId) context.prediction = estimate;
  // only the fields the copilot restates (the request body is capped at 64 KB)
  if (plans)
    context.plans = {
      plans: plans.plans.slice(0, 5).map((p) => ({
        plan_code: p.plan_code,
        plan_name: p.plan_name,
        annual_premium: p.annual_premium,
        tco: p.tco,
        badges: p.badges,
        india: p.india ? { proportionate_deduction_penalty_inr: p.india.proportionate_deduction_penalty_inr } : undefined,
      })),
    };
  return runId ? { market, question, prediction_run_id: runId, context } : { market, question, context };
}

/** Side panel that answers questions using only the numbers computed on this page. */
export function CopilotDrawer() {
  const ui = useCopilotUi();
  const { market, config, money } = useMarket();
  const insights = useInsights();
  const copilot = useCopilot();
  const { status } = useAuth();
  const [q, setQ] = useState("");
  const [history, setHistory] = useState<Array<{ q: string; r: CopilotResponse }>>([]);

  if (!ui.available) return null;

  const estimate = insights.estimate[market];
  const plans = insights.plans[market];

  const ask = (question: string) => {
    if (!question.trim()) return;
    copilot.mutate(
      copilotRequest(market, question, estimate, plans, status === "authenticated"),
      {
        onSuccess: (r) => {
          setHistory((h) => [...h, { q: question, r }]);
          setQ("");
        },
      },
    );
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    ask(q);
  };

  return (
    <Dialog open={ui.open} onOpenChange={ui.setOpen}>
      <DialogContent
        side="right"
        title="Ask about my numbers"
        description={`Answers use your latest ${config.label} estimate and plan comparison, and quote only figures MedCostIQ computed.`}
      >
        <div className="flex flex-wrap gap-2">
          <Tag tone={estimate ? "good" : "neutral"}>{estimate ? `Estimate ${money(estimate.expected_cost)}` : "No estimate yet"}</Tag>
          <Tag tone={plans ? "good" : "neutral"}>{plans ? `${plans.plans.length} plans compared` : "No plan comparison yet"}</Tag>
        </div>

        <div className="-mx-1 flex-1 space-y-5 overflow-y-auto px-1" aria-live="polite">
          {history.length === 0 ? (
            <div>
              <p className="text-sm text-muted">Start with one of these</p>
              <ul className="mt-2 divide-y divide-rule border-y border-rule">
                {SUGGESTIONS[market].map((s) => (
                  <li key={s}>
                    <button type="button" onClick={() => ask(s)} className="w-full py-2.5 text-left text-[15px] text-ink-2 hover:text-ink">
                      {s}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {history.map(({ q: question, r }, i) => (
            <div key={i} className="space-y-2" data-testid="copilot-answer">
              <p className="text-[15px] font-semibold">{question}</p>
              <div className="border-l-[3px] border-ink pl-3 text-[15px]">
                <p className="whitespace-pre-line">{r.answer}</p>
                {r.grounded_facts.length > 0 ? (
                  <ul className="mt-2 list-disc space-y-0.5 pl-4 text-[13px] text-muted">
                    {r.grounded_facts.map((f, j) => (
                      <li key={j}>{f}</li>
                    ))}
                  </ul>
                ) : null}
                <p className="mt-2 text-[12px] text-muted">Answered by {r.provider}</p>
              </div>
            </div>
          ))}
          {copilot.isPending ? <p className="text-sm text-muted">Working from your numbers…</p> : null}
          {copilot.isError && copilot.error instanceof ApiError && copilot.error.status === 401 ? (
            <p className="text-sm text-muted" data-testid="copilot-sign-in">
              Sign in to ask the copilot. It is connected to a language model on this server, which is available to signed-in users only.
            </p>
          ) : copilot.isError ? (
            <ErrorState error={copilot.error} />
          ) : null}
        </div>

        <form onSubmit={onSubmit} className="flex gap-2">
          <Input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Ask about your estimate or plans"
            aria-label="Question about your numbers"
            maxLength={500}
          />
          <Button type="submit" size="icon" className="size-10" aria-label="Send question" disabled={copilot.isPending}>
            <ArrowUp />
          </Button>
        </form>
        <p className="text-[12px] leading-snug text-muted">{DISCLAIMER}</p>
      </DialogContent>
    </Dialog>
  );
}
