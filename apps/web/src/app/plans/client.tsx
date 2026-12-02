"use client";

import { Info, ReceiptIndianRupee, Scale, ShieldAlert } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { EmptyState, ErrorState, LoadingBlock } from "@/components/common";
import { PlanCard } from "@/components/plans/plan-card";
import { RoomRentSimulator } from "@/components/plans/room-rent-simulator";
import { TcoChart } from "@/components/plans/tco-chart";
import { Button } from "@/components/ui/button";
import { Input, Label, Note, PageHeader, Section, Sheet, Tag, ToggleRow } from "@/components/ui/primitives";
import { Segmented, Select, Switch } from "@/components/ui/radix";
import { useOptimize, useRegions } from "@/lib/api/hooks";
import type { IndiaPolicyType, Market, OptimizeRequest, OptimizeResponse, PlanTCO, SpendPoints } from "@/lib/api/types";
import { formatCurrency, parseMoney } from "@/lib/format";
import { useInsights } from "@/lib/insights";
import { IN_SUM_INSURED_TIERS, US_METAL_TIERS } from "@/lib/market";
import { useMarket } from "@/lib/market-context";

const DEFAULT_SPEND: Record<Market, SpendPoints> = {
  US: { expected: 8500, p50: 2800, p80: 9500, p90: 21000 },
  IN: { expected: 48000, p50: 6000, p80: 40000, p90: 260000 },
};

const US_TAX_RATES = [0.1, 0.12, 0.22, 0.24, 0.32, 0.35, 0.37];
const IN_TAX_RATES = [0.05, 0.2, 0.3];

const SPEND_LABEL: Record<keyof SpendPoints, string> = { expected: "Average", p50: "Median", p80: "High (P80)", p90: "Bad (P90)" };

function SpendEditor({ market, value, onChange, fromEstimate }: { market: Market; value: SpendPoints; onChange: (v: SpendPoints) => void; fromEstimate: boolean }) {
  return (
    <fieldset className="space-y-3">
      <legend className="flex w-full items-center justify-between gap-2">
        <span className="font-display text-[1.05rem] font-[650] [font-stretch:88%]">Medical spending to test</span>
        {fromEstimate ? <Tag tone="good">From your estimate</Tag> : <Tag tone="outline">Typical values</Tag>}
      </legend>
      <div className="grid grid-cols-2 gap-3">
        {(["expected", "p50", "p80", "p90"] as const).map((k) => (
          <div key={k} className="space-y-1">
            <Label htmlFor={`spend-${k}`} className="text-[13px] font-normal text-muted">
              {SPEND_LABEL[k]} year
            </Label>
            <Input
              id={`spend-${k}`}
              className="fig"
              defaultValue={String(Math.round(value[k]))}
              key={`${k}-${Math.round(value[k])}`}
              onBlur={(e) => {
                const n = parseMoney(e.target.value);
                if (n !== null && n >= 0) onChange({ ...value, [k]: n });
              }}
            />
            <span className="fig block text-[12px] text-muted">{formatCurrency(value[k], market, { compact: true })}</span>
          </div>
        ))}
      </div>
    </fieldset>
  );
}

const SHOWN_ON_PHONES = 3;

function Results({ data, market, filter }: { data: OptimizeResponse; market: Market; filter: (p: PlanTCO) => boolean }) {
  const [metric, setMetric] = useState<"tco" | "oop">("tco");
  // On phones every card is tall, so only the first few are shown until asked (APP-34).
  const [showAll, setShowAll] = useState(false);
  const collapsed = (i: number) => (!showAll && i >= SHOWN_ON_PHONES ? "hidden sm:block" : undefined);
  const plans = data.plans.filter(filter);
  const bundles = (data.bundles ?? []).filter(filter);
  const bestAvg = data.plans.find((p) => p.plan_code === data.best.expected);
  const bestBad = data.plans.find((p) => p.plan_code === data.best.p90);
  const word = market === "US" ? "plan" : "policy";
  const notPriced = data.assumptions?.not_priced as Record<string, string> | undefined;

  return (
    <div className="space-y-12" data-testid="optimize-result">
      {notPriced && Object.keys(notPriced).length > 0 ? (
        <Note tone="info" title="What this ranking does not price">
          <ul className="list-disc space-y-1 pl-5" data-testid="not-priced">
            {Object.entries(notPriced).map(([key, text]) => (
              <li key={key}>{text}</li>
            ))}
          </ul>
        </Note>
      ) : null}
      {bestAvg ? (
        <div className="space-y-1.5 border-l-[3px] border-ink pl-4">
          <p className="text-[17px]">
            In an average year, <span className="font-semibold">{bestAvg.plan_name}</span> costs you least:{" "}
            <span className="fig marked font-bold">{formatCurrency(bestAvg.tco.expected, market)}</span> all in.
          </p>
          {bestBad && bestBad.plan_code !== bestAvg.plan_code ? (
            <p className="text-[15px] text-ink-2">
              In a bad year the best {word} is <span className="font-semibold">{bestBad.plan_name}</span>, at{" "}
              <span className="fig font-semibold">{formatCurrency(bestBad.tco.p90, market)}</span>.
            </p>
          ) : (
            <p className="text-[15px] text-ink-2">It is also the cheapest {word} in a bad year.</p>
          )}
        </div>
      ) : null}

      <Section
        title="How your cost grows with medical spending"
        description={
          market === "US"
            ? "Cheap premiums win in quiet years. Once a bad year hits, the out-of-pocket maximum makes richer plans cheaper."
            : "Above the Sum Insured every rupee is yours, unless a super top-up takes over."
        }
        actions={
          <Segmented
            ariaLabel="Chart shows"
            size="sm"
            value={metric}
            onChange={setMetric}
            options={[
              { value: "tco", label: "Total cost" },
              { value: "oop", label: "Out of pocket only" },
            ]}
          />
        }
      >
        <Sheet className="p-4 sm:p-5">
          {plans.length > 0 ? <TcoChart plans={[...bundles.slice(0, 2), ...plans]} market={market} metric={metric} spend={data.spend_points} /> : null}
        </Sheet>
      </Section>

      {bundles.length > 0 ? (
        <Section title="Base policy plus super top-up" description="A smaller base policy with a top-up that starts paying where the base stops.">
          <div className="border-t-2 border-ink">
            {bundles.map((p, i) => (
              <div key={`b-${p.plan_code}-${p.india?.topup_plan_code ?? i}`} className={collapsed(i)}>
                <PlanCard plan={p} rank={i + 1} market={market} />
              </div>
            ))}
          </div>
        </Section>
      ) : null}

      <Section title={`${plans.length} ${word === "plan" ? "plans" : "policies"}, cheapest first`} description="Ranked by your total cost in an average year.">
        {plans.length === 0 ? (
          <EmptyState title={`No ${word === "plan" ? "plans" : "policies"} match these filters`}>Turn off a filter on the left to see more.</EmptyState>
        ) : (
          <div className="border-t-2 border-ink">
            {plans.map((p, i) => (
              <div key={p.plan_code} className={collapsed(i)}>
                <PlanCard
                  plan={p}
                  rank={i + 1}
                  market={market}
                  bestExpected={data.best.expected === p.plan_code}
                  bestP90={data.best.p90 === p.plan_code}
                />
              </div>
            ))}
          </div>
        )}
        {!showAll && (plans.length > SHOWN_ON_PHONES || bundles.length > SHOWN_ON_PHONES) ? (
          <Button variant="outline" className="w-full sm:hidden" onClick={() => setShowAll(true)} data-testid="show-all-plans">
            Show all {plans.length + bundles.length} {word === "plan" ? "plans" : "policies"}
          </Button>
        ) : null}
      </Section>
    </div>
  );
}

export function PlansClient() {
  const { market, config } = useMarket();
  const insights = useInsights();
  const regions = useRegions(market);
  const optimize = useOptimize();
  const est = insights.estimate[market];
  const estSpend: SpendPoints | null = est ? { expected: est.expected_cost, ...est.quantiles } : null;

  const [region, setRegion] = useState("");
  const [age, setAge] = useState(40);
  const [tobacco, setTobacco] = useState(false);
  const [spend, setSpend] = useState<SpendPoints>(estSpend ?? DEFAULT_SPEND[market]);
  // US
  const [tier, setTier] = useState<string>("ALL");
  const [useHsa, setUseHsa] = useState(false);
  const [hsaOnly, setHsaOnly] = useState(false);
  const [usTax, setUsTax] = useState(0.22);
  // India
  const [policyType, setPolicyType] = useState<IndiaPolicyType>("RETAIL_INDIVIDUAL");
  const [siFilter, setSiFilter] = useState<number | "ALL">("ALL");
  const [noRoomCap, setNoRoomCap] = useState(false);
  const [consumables, setConsumables] = useState(false);
  const [includeTopups, setIncludeTopups] = useState(true);
  const [roomRent, setRoomRent] = useState(6000);
  const [sec80d, setSec80d] = useState(true);
  const [inTax, setInTax] = useState(0.2);
  const [parentsPremium, setParentsPremium] = useState(0);
  const [hasPed, setHasPed] = useState(false);

  useEffect(() => {
    setSpend(estSpend ?? DEFAULT_SPEND[market]);
    setRegion("");
    optimize.reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reset per market
  }, [market]);

  useEffect(() => {
    if (!region && regions.data && regions.data.length > 0) {
      const preferred = market === "US" ? regions.data.find((r) => r.code === "TX") : regions.data.find((r) => r.code === "ZONE_1");
      setRegion((preferred ?? regions.data[0])?.code ?? "");
    }
  }, [regions.data, region, market]);

  const run = () => {
    if (!region) return;
    const body: OptimizeRequest = { market, region, age, tobacco, spend, limit: 12 };
    if (market === "US") {
      body.us = { hsa_contribution: useHsa ? 4400 : 0, marginal_tax_rate: usTax };
      if (tier !== "ALL") body.tier = tier;
    } else {
      body.in = {
        room_rent_per_day: roomRent,
        policy_type: policyType,
        include_topups: includeTopups,
        sec80d: { enabled: sec80d, marginal_tax_rate: inTax, eldest_age: age, parents_premium: parentsPremium, parents_senior: true },
        has_ped: hasPed,
      };
      body.tier = "BASE";
    }
    optimize.mutate(body, { onSuccess: (r) => insights.setPlans(market, r) });
  };

  const filter = useMemo(() => {
    return (p: PlanTCO) => {
      const r = p.benefit_rules;
      if (market === "US") return !hsaOnly || r.hsa_eligible === true;
      if (siFilter !== "ALL" && r.sum_insured !== siFilter && p.tier !== "SUPER_TOPUP" && !p.india?.topup_plan_code) return false;
      if (noRoomCap && r.room_rent_rule !== "NO_CAP") return false;
      if (consumables && !r.consumables_covered) return false;
      return true;
    };
  }, [market, hsaOnly, siFilter, noRoomCap, consumables]);

  const regionOptions = (regions.data ?? []).map((r) => ({ value: r.code, label: `${r.label} (${r.plan_count})` }));

  return (
    <div>
      <PageHeader
        title={market === "US" ? "Compare health plans" : "Compare health policies"}
        description={
          market === "US"
            ? "Plans are ranked by what a year would really cost you: premium, plus your deductible and coinsurance up to the out-of-pocket maximum, less any HSA tax saving."
            : "Policies are ranked by what a year would really cost you: premium, plus what you pay after Sum Insured limits, co-pay, room-rent deductions and consumables, less your Section 80D saving."
        }
      >
        <p className="mt-3 text-sm text-muted">
          {market === "US" ? "CMS ACA marketplace plans for plan year 2026." : "Representative policies built to IRDAI rules. Insurer names are illustrative."}
        </p>
      </PageHeader>

      <div className="grid gap-10 lg:grid-cols-[minmax(0,21rem)_minmax(0,1fr)] xl:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
        <section aria-labelledby="situation-h" className="h-fit space-y-7">
          <h2 id="situation-h" className="text-[1.375rem] font-[650]">
            Your situation
          </h2>
          <div className="grid grid-cols-2 gap-3">
            <div className="col-span-2 space-y-1.5 sm:col-span-1">
              <Label>{config.terms.region}</Label>
              {regions.isLoading ? (
                <div className="h-10 animate-pulse rounded-control bg-ink/[0.07]" />
              ) : (
                <Select value={region} onValueChange={setRegion} options={regionOptions} ariaLabel={config.terms.region} testId="plan-region" placeholder="Choose" />
              )}
            </div>
            <div className="col-span-2 space-y-1.5 sm:col-span-1">
              <Label htmlFor="plan-age">{market === "IN" ? "Age of eldest" : "Age"}</Label>
              <Input id="plan-age" type="number" min={0} max={99} className="fig" value={age} onChange={(e) => setAge(Number(e.target.value) || 0)} />
            </div>
          </div>
          {regions.isError ? <ErrorState error={regions.error} onRetry={() => void regions.refetch()} /> : null}

          <div>
            <ToggleRow>
              Uses tobacco
              <Switch checked={tobacco} onCheckedChange={setTobacco} aria-label="Uses tobacco" />
            </ToggleRow>
            {market === "US" ? (
              <>
                <ToggleRow>
                  <span>
                    Put $4,400 in an HSA <span className="block text-[13px] text-muted">2026 self-only limit</span>
                  </span>
                  <Switch checked={useHsa} onCheckedChange={setUseHsa} aria-label="Contribute to an HSA" data-testid="hsa-toggle" />
                </ToggleRow>
                <ToggleRow>
                  Only HSA-eligible plans
                  <Switch checked={hsaOnly} onCheckedChange={setHsaOnly} aria-label="Only HSA-eligible plans" />
                </ToggleRow>
              </>
            ) : (
              <>
                <ToggleRow>
                  Include base + super top-up pairs
                  <Switch checked={includeTopups} onCheckedChange={setIncludeTopups} aria-label="Include super top-up bundles" data-testid="topup-toggle" />
                </ToggleRow>
                <ToggleRow>
                  Only policies with no room-rent cap
                  <Switch checked={noRoomCap} onCheckedChange={setNoRoomCap} aria-label="No room rent cap only" />
                </ToggleRow>
                <ToggleRow>
                  Only policies that cover consumables
                  <Switch checked={consumables} onCheckedChange={setConsumables} aria-label="Consumables covered only" />
                </ToggleRow>
                <ToggleRow>
                  I have a pre-existing condition
                  <Switch checked={hasPed} onCheckedChange={setHasPed} aria-label="Has pre-existing disease" data-testid="ped-toggle" />
                </ToggleRow>
              </>
            )}
          </div>

          {market === "US" ? (
            <>
              <div className="space-y-1.5">
                <Label>Metal tier</Label>
                <Segmented
                  ariaLabel="Metal tier"
                  size="sm"
                  value={tier}
                  onChange={setTier}
                  options={[{ value: "ALL", label: "All" }, ...US_METAL_TIERS.map((t) => ({ value: t, label: t.charAt(0) + t.slice(1).toLowerCase() }))]}
                />
              </div>
              <div className="space-y-1.5">
                <Label>Federal tax rate</Label>
                <Select
                  value={String(usTax)}
                  onValueChange={(v) => setUsTax(Number(v))}
                  ariaLabel="Marginal tax rate"
                  options={US_TAX_RATES.map((r) => ({ value: String(r), label: `${Math.round(r * 100)}% bracket` }))}
                />
              </div>
            </>
          ) : (
            <>
              <p className="flex items-center gap-2 text-sm text-ink-2">
                <ReceiptIndianRupee className="size-4 shrink-0 text-down" aria-hidden />
                <span>
                  <span className="font-semibold text-down">0% GST on retail health policies</span>. Group cover from an employer carries 18%.
                </span>
              </p>
              <div className="space-y-1.5">
                <Label>Policy type</Label>
                <Segmented
                  ariaLabel="Policy type"
                  size="sm"
                  value={policyType}
                  onChange={setPolicyType}
                  options={[
                    { value: "RETAIL_INDIVIDUAL", label: "Individual" },
                    { value: "FAMILY_FLOATER", label: "Family floater" },
                    { value: "SENIOR", label: "Senior" },
                  ]}
                />
              </div>
              <div className="space-y-1.5">
                <Label>Sum Insured</Label>
                <Segmented
                  ariaLabel="Sum insured filter"
                  size="sm"
                  value={String(siFilter)}
                  onChange={(v) => setSiFilter(v === "ALL" ? "ALL" : Number(v))}
                  options={[{ value: "ALL", label: "All" }, ...IN_SUM_INSURED_TIERS.map((t) => ({ value: String(t), label: formatCurrency(t, "IN", { compact: true }) }))]}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="room-rent">Hospital room you would pick (₹ a day)</Label>
                <Input id="room-rent" className="fig" type="number" min={500} step={500} value={roomRent} onChange={(e) => setRoomRent(Number(e.target.value) || 0)} />
              </div>
              <div className="space-y-3">
                <ToggleRow className="border-b-0">
                  Claim Section 80D (old tax regime)
                  <Switch checked={sec80d} onCheckedChange={setSec80d} aria-label="Apply Section 80D" data-testid="sec80d-toggle" />
                </ToggleRow>
                {sec80d ? (
                  <div className="grid grid-cols-2 gap-2">
                    <Select
                      value={String(inTax)}
                      onValueChange={(v) => setInTax(Number(v))}
                      ariaLabel="Income tax slab"
                      options={IN_TAX_RATES.map((r) => ({ value: String(r), label: `${Math.round(r * 100)}% slab` }))}
                    />
                    <Input
                      className="fig"
                      type="number"
                      min={0}
                      value={parentsPremium}
                      onChange={(e) => setParentsPremium(Number(e.target.value) || 0)}
                      aria-label="Parents' premium (senior) per year"
                      placeholder="Parents' premium"
                    />
                  </div>
                ) : null}
                <p className="text-[13px] text-muted">Limits: ₹25,000 for you and family (₹50,000 if 60+), ₹50,000 for senior parents, plus 4% cess.</p>
              </div>
            </>
          )}
          <SpendEditor market={market} value={spend} onChange={setSpend} fromEstimate={!!estSpend && spend.expected === estSpend.expected} />
          <Button className="w-full" size="lg" onClick={run} disabled={!region || optimize.isPending} data-testid="optimize">
            {optimize.isPending ? "Comparing…" : market === "US" ? "Compare plans" : "Compare policies"}
          </Button>
        </section>

        <div className="min-w-0 space-y-8">
          {market === "IN" && hasPed ? (
            <Note tone="warn" icon={<ShieldAlert />} title="Waiting period for pre-existing conditions">
              IRDAI&apos;s Master Circular (May 2024) caps PED waiting periods at 36 months. A hospital stay for a declared condition inside that
              window is yours to pay. After 60 months of continuous cover, a claim can&apos;t be refused for non-disclosure, except for fraud.
            </Note>
          ) : null}
          {market === "US" ? (
            <Note tone="info" icon={<Info />} title="Premiums are before subsidies">
              These are unsubsidised CMS 2026 rates for the age you entered. Premium tax credits and cost-sharing reductions are not applied.
            </Note>
          ) : null}
          {optimize.isError ? <ErrorState error={optimize.error} onRetry={run} /> : null}
          {optimize.isPending ? <LoadingBlock rows={6} /> : null}
          {optimize.data && optimize.data.market === market ? (
            <Results data={optimize.data} market={market} filter={filter} />
          ) : !optimize.isPending ? (
            <EmptyState icon={<Scale />} title={market === "US" ? "Compare plans at your own risk level" : "Compare policies at your own risk level"}>
              {market === "US"
                ? "Pick your state and press Compare plans. Bronze, Silver, Gold and Platinum plans are costed at an average year and a bad one."
                : "Pick your city zone and press Compare policies. Each policy is costed at an average year and a bad one, including room-rent traps."}
            </EmptyState>
          ) : null}
        </div>
      </div>
      {market === "IN" ? (
        <div className="mt-14">
          <RoomRentSimulator zone={region || "ZONE_1"} />
        </div>
      ) : null}
    </div>
  );
}
