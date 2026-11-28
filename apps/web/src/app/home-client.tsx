"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ErrorState, RiskTierBadge } from "@/components/common";
import { RangeGauge } from "@/components/estimator/range-gauge";
import { Button } from "@/components/ui/button";
import { Input, Label, Sheet } from "@/components/ui/primitives";
import { Select, Switch } from "@/components/ui/radix";
import { useEstimate, useModes } from "@/lib/api/hooks";
import type { Inputs, Market } from "@/lib/api/types";
import { formatCurrency } from "@/lib/format";
import { useInsights } from "@/lib/insights";
import { MARKETS } from "@/lib/market";
import { useMarket, withMarket } from "@/lib/market-context";
import { MODE_LABEL, STATIC_MODES, defaultInputs } from "@/lib/modes";
import { cn } from "@/lib/utils";

function QuickCheck() {
  const { market, config } = useMarket();
  const mode = config.benchmarkMode;
  const estimate = useEstimate();
  const insights = useInsights();
  // Inputs are kept per mode so a market switch never renders one market's fields with the other's values.
  const [byMode, setByMode] = useState<Partial<Record<string, Inputs>>>({});
  const inputs = byMode[mode] ?? defaultInputs(STATIC_MODES[mode]);

  useEffect(() => {
    estimate.mutate({ market, mode, inputs: byMode[mode] ?? defaultInputs(STATIC_MODES[mode]), explain: false });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- re-run when market changes
  }, [market]);

  const set = (k: string, v: Inputs[string]) =>
    setByMode((s) => ({ ...s, [mode]: { ...(s[mode] ?? defaultInputs(STATIC_MODES[mode])), [k]: v } }));
  const run = () => estimate.mutate({ market, mode, inputs, explain: false }, { onSuccess: (r) => insights.setEstimate(market, r) });
  const r = estimate.data && estimate.data.market === market ? estimate.data : null;

  return (
    <Sheet className="overflow-hidden" data-testid="mini-estimator">
      <div className="border-b border-rule px-5 pb-4 pt-5">
        <h2 className="text-[1.25rem] font-[650]">{MODE_LABEL[mode].short}</h2>
        <p className="mt-0.5 text-sm text-muted">
          {market === "US" ? "Billed charges for a year, from four answers." : "A yearly retail premium, from four answers."}
        </p>
      </div>
      <div className="grid grid-cols-2 gap-x-4 gap-y-4 px-5 py-5">
        <div className="space-y-1.5">
          <Label htmlFor="mini-age">Age</Label>
          <Input id="mini-age" type="number" className="fig" min={18} max={market === "US" ? 64 : 66} value={Number(inputs.age)} onChange={(e) => set("age", Number(e.target.value))} />
        </div>
        {market === "US" ? (
          <>
            <div className="space-y-1.5">
              <Label htmlFor="mini-bmi">Body-mass index</Label>
              <Input id="mini-bmi" type="number" step={0.1} className="fig" value={Number(inputs.bmi)} onChange={(e) => set("bmi", Number(e.target.value))} />
            </div>
            <div className="space-y-1.5">
              <Label>Region</Label>
              <Select
                value={String(inputs.region)}
                onValueChange={(v) => set("region", v)}
                ariaLabel="Region"
                options={["northeast", "northwest", "southeast", "southwest"].map((v) => ({ value: v, label: v[0]?.toUpperCase() + v.slice(1) }))}
              />
            </div>
            <label className="flex items-end justify-between gap-2 border-b border-rule pb-2 text-[15px]">
              Smoker
              <Switch checked={Boolean(inputs.smoker)} onCheckedChange={(v) => set("smoker", v)} aria-label="Smoker" data-testid="mini-smoker" />
            </label>
          </>
        ) : (
          <>
            <div className="space-y-1.5">
              <Label htmlFor="mini-weight">Weight (kg)</Label>
              <Input id="mini-weight" type="number" className="fig" value={Number(inputs.weight_kg)} onChange={(e) => set("weight_kg", Number(e.target.value))} />
            </div>
            <label className="flex items-center justify-between gap-2 border-b border-rule py-2 text-[15px]">
              Diabetes
              <Switch checked={Boolean(inputs.diabetes)} onCheckedChange={(v) => set("diabetes", v)} aria-label="Diabetes" />
            </label>
            <label className="flex items-center justify-between gap-2 border-b border-rule py-2 text-[15px]">
              Blood pressure
              <Switch checked={Boolean(inputs.blood_pressure_problems)} onCheckedChange={(v) => set("blood_pressure_problems", v)} aria-label="Blood pressure problems" />
            </label>
          </>
        )}
        <Button className="col-span-2" onClick={run} disabled={estimate.isPending} data-testid="mini-run">
          {estimate.isPending ? "Estimating…" : "Estimate"}
        </Button>
        {estimate.isError ? <ErrorState error={estimate.error} onRetry={run} className="col-span-2" /> : null}
      </div>
      {r ? (
        <div className="space-y-5 border-t border-rule bg-sheet-2 px-5 pb-6 pt-5" data-testid="mini-result">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <p className="text-sm text-muted">{market === "US" ? "Expected charges a year" : "Expected premium a year"}</p>
              <p key={r.expected_cost} className="fig-tight marked marked-in mt-1 inline-block text-[2.75rem] font-[720] leading-[1.05]">
                {formatCurrency(r.expected_cost, market)}
              </p>
            </div>
            <RiskTierBadge tier={r.risk_tier} />
          </div>
          <RangeGauge quantiles={r.quantiles} expected={r.expected_cost} market={market} />
        </div>
      ) : null}
    </Sheet>
  );
}

const TOOLS: Array<{ href: string; name: string; question: Record<Market, string>; actuary?: boolean }> = [
  {
    href: "/estimator",
    name: "Estimate",
    question: {
      US: "What will I spend on healthcare in a normal year, and in a bad one?",
      IN: "What will I spend on treatment and hospital stays in a normal year, and in a bad one?",
    },
  },
  {
    href: "/simulator",
    name: "What-if",
    question: {
      US: "How much would quitting smoking or getting my BMI down save me over five years?",
      IN: "How much would better diabetes control, or a different hospital class, save me over five years?",
    },
  },
  {
    href: "/plans",
    name: "Compare plans",
    question: {
      US: "Which ACA plan costs least once the premium, deductible and coinsurance are added up?",
      IN: "Which policy costs least once room-rent caps, co-pay and Sum Insured limits are counted?",
    },
  },
  {
    href: "/scenarios",
    name: "Household & saved",
    question: {
      US: "How do a family deductible and family out-of-pocket maximum absorb a bad year?",
      IN: "Is one family floater cheaper than a floater plus a separate policy for my parents?",
    },
  },
  {
    href: "/workbench/batch",
    name: "Group pricing",
    actuary: true,
    question: {
      US: "What will this employer's census cost per member per month, and where should stop-loss attach?",
      IN: "What will this company's GMC census cost per employee, including 18% GST?",
    },
  },
];

const RULEBOOK: Array<{ topic: string; US: string; IN: string }> = [
  { topic: "Currency", US: "US dollars, written $14,250", IN: "Indian rupees, written ₹4,85,000 or ₹4.85 L" },
  { topic: "What caps the bill", US: "The out-of-pocket maximum caps what you pay", IN: "The Sum Insured caps what the insurer pays" },
  { topic: "How costs are shared", US: "Deductible, then coinsurance", IN: "Co-pay, room-rent proportionate deduction, consumables" },
  { topic: "What changes the price", US: "State and census region", IN: "City tier and hospital class" },
  { topic: "Families", US: "Family deductible and family maximum", IN: "Family floater, priced by the eldest member" },
  { topic: "Tax", US: "HSA contributions are pre-tax", IN: "0% GST on retail policies, 18% on group cover, Section 80D" },
  { topic: "Rules followed", US: "ACA marketplace (CMS), NAIC AI bulletin", IN: "IRDAI Master Circular 2024, PM-JAY package rates" },
];

export function HomeClient() {
  const { market, config } = useMarket();
  const modes = useModes(market);
  const champions = (modes.data ?? []).filter((m) => m.champion);
  const unit = market === "US" ? "dollar" : "rupee";

  return (
    <div className="space-y-20">
      <section className="grid items-start gap-10 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)] lg:gap-14">
        <div className="pt-2">
          <h1 className="max-w-[15ch] text-[2.75rem] font-[720] leading-[1.02] [font-stretch:82%] sm:text-[3.6rem] xl:text-[4.2rem]">
            What will your healthcare cost next year?
          </h1>
          <p className="mt-6 max-w-[34rem] text-[18px] leading-relaxed text-ink-2">
            MedCostIQ estimates your yearly medical spending, shows how high a bad year could go, explains every {unit} of it, and ranks
            health plans by what you would actually pay.
          </p>
          <div className="mt-8 flex flex-wrap gap-3">
            <Button asChild size="lg">
              <Link href={withMarket("/estimator", market)} data-testid="cta-estimator">
                Get my full estimate
              </Link>
            </Button>
            <Button asChild size="lg" variant="outline">
              <Link href={withMarket("/plans", market)}>Compare plans</Link>
            </Button>
          </div>
          <p className="mt-8 max-w-[34rem] text-sm text-muted">
            You&apos;re looking at {config.label}. The USA and India each have their own data, models and plan rules, and amounts are never
            converted from one currency to the other. Switch with the {market === "US" ? "₹" : "$"} button.
          </p>
        </div>
        <QuickCheck />
      </section>

      <section aria-labelledby="tools-h">
        <h2 id="tools-h" className="text-[1.75rem] font-[680]">
          Questions you can answer here
        </h2>
        <ul className="mt-6 border-t-2 border-ink">
          {TOOLS.map((t) => (
            <li key={t.href} className="border-b border-rule">
              <Link
                href={withMarket(t.href, market)}
                className="group grid gap-1 py-4 sm:grid-cols-[13rem_minmax(0,1fr)] sm:gap-6"
              >
                <span className="font-display text-[1.2rem] font-[650] [font-stretch:86%]">
                  <span className="group-hover:marked">{t.name}</span>
                  {t.actuary ? <span className="ml-2 align-middle text-[13px] font-normal text-muted [font-stretch:100%]">for actuaries</span> : null}
                </span>
                <span className="text-[16px] text-ink-2 group-hover:text-ink">{t.question[market]}</span>
              </Link>
            </li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="rules-h">
        <h2 id="rules-h" className="text-[1.75rem] font-[680]">
          Same question, two rulebooks
        </h2>
        <p className="mt-2 max-w-[42rem] text-ink-2">
          Health cover works differently in each country, so MedCostIQ keeps them apart instead of converting one into the other.
        </p>
        <div className="mt-6 overflow-x-auto">
          <table className="w-full min-w-[640px] border-collapse text-[15px]">
            <thead className="border-b-2 border-ink text-left">
              <tr>
                <th scope="col" className="w-[11rem] pb-2 pr-4 text-[13px] font-semibold text-muted">
                  Topic
                </th>
                {(["US", "IN"] as Market[]).map((m) => (
                  <th key={m} scope="col" className="pb-2 pr-4 font-display text-[1.1rem] font-[650] [font-stretch:86%]">
                    <span className={cn(m === market && "marked")}>{MARKETS[m].label}</span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {RULEBOOK.map((row) => (
                <tr key={row.topic} className="border-b border-rule align-top">
                  <th scope="row" className="py-3 pr-4 text-left font-semibold text-ink-2">
                    {row.topic}
                  </th>
                  <td className={cn("py-3 pr-4", market === "US" ? "text-ink" : "text-muted")}>{row.US}</td>
                  <td className={cn("py-3 pr-4", market === "IN" ? "text-ink" : "text-muted")}>{row.IN}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {champions.length > 0 ? (
          <p className="mt-4 text-sm text-muted">
            Models answering {config.label} questions right now:{" "}
            {champions.map((c, i) => (
              <span key={c.mode}>
                {i > 0 ? ", " : ""}
                {MODE_LABEL[c.mode].short.toLowerCase()} uses <span className="font-semibold text-ink-2">{c.champion?.algorithm.replace(/_/g, " ")}</span>
              </span>
            ))}
            .
          </p>
        ) : null}
      </section>
    </div>
  );
}
