"use client";

import { TrendingDown } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { EmptyState, ErrorState } from "@/components/common";
import { ModeForm, normaliseInputs } from "@/components/estimator/mode-form";
import { Button } from "@/components/ui/button";
import { Figure, FigureRow, Label, PageHeader, Section, Sheet } from "@/components/ui/primitives";
import { Segmented, Select, Slider, Switch } from "@/components/ui/radix";
import { useCounterfactuals, useModeSpec } from "@/lib/api/hooks";
import type { FeatureSpec, FeatureValue, Inputs, ModeName } from "@/lib/api/types";
import { formatCurrency, formatPercent } from "@/lib/format";
import { useMarket } from "@/lib/market-context";
import { MODE_LABEL, MODES_BY_MARKET, STATIC_MODES, categoryLabel, defaultInputs } from "@/lib/modes";
import { cn } from "@/lib/utils";

/** The "healthier" target a boolean lever flips to (quit smoking, control diabetes...). */
function leverTarget(feat: FeatureSpec, baseline: FeatureValue): FeatureValue {
  if (feat.kind === "boolean") return !baseline;
  return baseline;
}

export function SimulatorClient() {
  const { market, config } = useMarket();
  const [mode, setMode] = useState<ModeName>(config.clinicalMode);
  const { spec } = useModeSpec(market, mode);
  const [baseline, setBaseline] = useState<Inputs>(() => defaultInputs(STATIC_MODES[config.clinicalMode]));
  const [targets, setTargets] = useState<Inputs>({});
  const [formVersion, setFormVersion] = useState(0);
  const cf = useCounterfactuals();

  useEffect(() => {
    if (!MODES_BY_MARKET[market].includes(mode)) {
      setMode(config.clinicalMode);
    }
  }, [market, mode, config.clinicalMode]);

  useEffect(() => {
    // A realistic starting profile that has something to improve.
    const d = defaultInputs(STATIC_MODES[mode]);
    if ("smoker" in d) d.smoker = true;
    if ("tobacco_user" in d) d.tobacco_user = true;
    if ("bmi" in d) d.bmi = 32;
    if ("diabetes" in d) d.diabetes = true;
    if ("weight_kg" in d) d.weight_kg = 92;
    if (mode === "IN_CLINICAL_NSS") d.hospital_preference = "CORPORATE_TIER1";
    setBaseline(d);
    setTargets({});
    setFormVersion((v) => v + 1);
    cf.reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reset when the mode changes
  }, [mode]);

  const levers = useMemo(() => spec.features.filter((f) => f.modifiable), [spec]);

  const targetOf = (f: FeatureSpec): FeatureValue => (f.name in targets ? (targets[f.name] ?? null) : leverTarget(f, baseline[f.name] ?? f.default));

  const changes = useMemo(() => {
    const list: Array<{ key: string; label: string; overrides: Inputs }> = [];
    const combined: Inputs = {};
    for (const f of levers) {
      const base = baseline[f.name];
      const t = f.name in targets ? targets[f.name] : f.kind === "boolean" && base === true ? false : undefined;
      if (t === undefined || t === base || t === null) continue;
      combined[f.name] = t;
      const label =
        f.kind === "boolean"
          ? `${f.label}: ${base ? "yes" : "no"} to ${base ? "no" : "yes"}`
          : `${f.label}: ${categoryLabel(f, base ?? null)} to ${categoryLabel(f, t)}`;
      list.push({ key: f.name, label, overrides: { [f.name]: t } });
    }
    if (list.length > 1) list.push({ key: "combined", label: "All of these together", overrides: combined });
    return list;
  }, [levers, baseline, targets]);

  const run = () => {
    cf.mutate({ market, mode, inputs: baseline, changes: changes.length > 0 ? changes : undefined });
  };

  const scenarios = cf.data?.scenarios ?? [];
  const best = scenarios.reduce<(typeof scenarios)[number] | null>((acc, s) => (!acc || s.five_year_savings > acc.five_year_savings ? s : acc), null);
  const biggest = Math.max(...scenarios.map((s) => Math.abs(s.five_year_savings)), 1);
  const money = (v: number, signed = false) => formatCurrency(v, market, { signed });

  return (
    <div>
      <PageHeader
        title="What if you changed something?"
        description={
          market === "IN"
            ? "Pick changes like controlling diabetes, a different hospital class or another city zone, and see what each would save in rupees this year and over five years."
            : "Pick changes like quitting smoking or bringing your BMI down, and see what each would save in dollars this year and over five years."
        }
      />
      <div className="mb-8">
        <Segmented
          ariaLabel="Estimate type"
          value={mode}
          onChange={setMode}
          options={MODES_BY_MARKET[market].map((m) => ({ value: m, label: MODE_LABEL[m].short }))}
        />
      </div>
      <div className="grid gap-10 lg:grid-cols-[minmax(0,21rem)_minmax(0,1fr)] xl:grid-cols-[minmax(0,23rem)_minmax(0,1fr)]">
        <section aria-labelledby="today-h" className="h-fit">
          <h2 id="today-h" className="text-[1.375rem] font-[650]">
            You today
          </h2>
          <p className="mb-6 mt-1 text-sm text-muted">Savings are measured against this profile.</p>
          <ModeForm
            key={`${mode}-${formVersion}`}
            spec={spec}
            defaultValues={baseline}
            submitLabel="Use these details"
            onSubmit={(v) => {
              setBaseline(normaliseInputs(spec, v));
              setTargets({});
            }}
          />
        </section>

        <div className="min-w-0 space-y-10">
          <Section title="Changes to try" description="Only things you can change are listed. Each is re-scored on its own, then all together.">
            <div className="border-t-2 border-ink">
              {levers.map((f) => {
                const base = baseline[f.name] ?? f.default;
                const t = targetOf(f);
                if (f.kind === "boolean") {
                  const active = f.name in targets ? targets[f.name] !== base : base === true;
                  return (
                    <label key={f.name} className="flex cursor-pointer items-center justify-between gap-4 border-b border-rule py-3">
                      <span>
                        <span className="block text-[15px] font-semibold">{f.label}</span>
                        <span className="text-[13px] text-muted">
                          Today {base ? "yes" : "no"}
                          {active ? `, try ${base ? "no" : "yes"}` : ", unchanged"}
                        </span>
                      </span>
                      <Switch
                        checked={active}
                        aria-label={`Try changing ${f.label}`}
                        data-testid={`lever-${f.name}`}
                        onCheckedChange={(on) => setTargets((s) => ({ ...s, [f.name]: on ? !base : base }))}
                      />
                    </label>
                  );
                }
                if (f.kind === "categorical") {
                  const options = (f.categories ?? []).map((c, i) => ({ value: c, label: f.category_labels?.[i] ?? c }));
                  return (
                    <div key={f.name} className="grid items-center gap-2 border-b border-rule py-3 sm:grid-cols-[minmax(0,1fr)_16rem]">
                      <div>
                        <Label className="text-[15px] text-ink">{f.label}</Label>
                        <p className="text-[13px] text-muted">Today {categoryLabel(f, base)}</p>
                      </div>
                      <Select
                        value={String(t ?? base)}
                        onValueChange={(v) => setTargets((s) => ({ ...s, [f.name]: v }))}
                        options={options}
                        ariaLabel={`Try ${f.label}`}
                        testId={`lever-${f.name}`}
                      />
                    </div>
                  );
                }
                const num = typeof t === "number" ? t : Number(base ?? f.min ?? 0);
                return (
                  <div key={f.name} className="grid items-center gap-2 border-b border-rule py-3 sm:grid-cols-[minmax(0,1fr)_16rem]">
                    <div>
                      <Label className="text-[15px] text-ink">{f.label}</Label>
                      <p className="text-[13px] text-muted">
                        Today {String(base)}, try <span className="fig font-semibold text-ink">{num.toFixed(f.kind === "integer" ? 0 : 1)}</span>
                      </p>
                    </div>
                    <Slider
                      min={f.min ?? 0}
                      max={f.max ?? 100}
                      step={f.kind === "integer" ? 1 : 0.5}
                      value={[num]}
                      thumbLabel={`Try ${f.label}`}
                      onValueChange={([v]) => setTargets((s) => ({ ...s, [f.name]: v ?? num }))}
                    />
                  </div>
                );
              })}
            </div>
            <div className="flex flex-wrap items-center gap-3 pt-1">
              <Button onClick={run} disabled={cf.isPending} data-testid="simulate">
                <TrendingDown /> {cf.isPending ? "Working it out…" : "Work out the savings"}
              </Button>
              <span className="text-sm text-muted">
                {changes.length === 0 ? "Nothing picked yet, so we'll try the usual changes." : `${changes.length} ${changes.length === 1 ? "scenario" : "scenarios"} to compare`}
              </span>
            </div>
          </Section>

          {cf.isError ? <ErrorState error={cf.error} onRetry={run} /> : null}

          {cf.data ? (
            <Sheet data-testid="simulation-result" className="overflow-hidden">
              <div className="space-y-6 px-5 py-6 sm:px-7">
                <div>
                  <h2 className="text-[1.375rem] font-[650]">What each change saves</h2>
                  <p className="mt-1 text-sm text-muted">
                    Five-year figures grow each year&apos;s saving with {formatPercent(cf.data.trend_rate, 0)} medical inflation.
                  </p>
                </div>
                <FigureRow>
                  <Figure label="You today, average year" value={money(cf.data.baseline.expected_cost)} />
                  <Figure label="You today, bad year (P90)" value={money(cf.data.baseline.p90)} />
                  <Figure
                    label="Biggest five-year saving"
                    tone={best && best.five_year_savings > 0 ? "good" : undefined}
                    value={best ? money(best.five_year_savings) : "–"}
                    hint={best?.label}
                    testId="best-saving"
                  />
                </FigureRow>
              </div>
              <div className="border-t border-rule px-5 pb-6 pt-4 sm:px-7">
                <div className="grid grid-cols-[minmax(0,1fr)_7rem] gap-x-4 border-b-2 border-ink pb-2 text-[13px] text-muted sm:grid-cols-[minmax(0,1fr)_6.5rem_7rem]">
                  <span>Change</span>
                  <span className="hidden text-right sm:block">This year</span>
                  <span className="text-right">Five years</span>
                </div>
                <ol>
                  {scenarios.map((s) => {
                    const good = s.five_year_savings >= 0;
                    return (
                      <li key={s.key} className="grid grid-cols-[minmax(0,1fr)_7rem] items-start gap-x-4 border-b border-rule py-3 sm:grid-cols-[minmax(0,1fr)_6.5rem_7rem]">
                        <span className="min-w-0">
                          <span className="block text-[15px]">{s.label}</span>
                          <span className="mt-0.5 block text-[13px] text-muted">
                            Average year <span className="fig">{money(s.expected_cost)}</span>, bad year <span className="fig">{money(s.p90)}</span>
                          </span>
                          <span className="mt-2 block h-2.5 w-full max-w-[22rem]" aria-hidden>
                            <span
                              className={cn("block h-full rounded-r-[2px]", good ? "bg-down" : "bg-up")}
                              style={{ width: `${Math.max(1.5, (Math.abs(s.five_year_savings) / biggest) * 100)}%` }}
                            />
                          </span>
                        </span>
                        <span className={cn("fig hidden text-right sm:block", s.annual_savings >= 0 ? "text-down" : "text-up")}>
                          {money(s.annual_savings, true)}
                        </span>
                        <span className={cn("fig text-right font-bold", good ? "text-down" : "text-up")}>{money(s.five_year_savings, true)}</span>
                      </li>
                    );
                  })}
                </ol>
              </div>
            </Sheet>
          ) : !cf.isPending ? (
            <EmptyState icon={<TrendingDown />} title="Pick some changes, then work out the savings">
              Savings come from re-scoring your own profile with the model. They aren&apos;t guarantees, and health decisions belong with your
              clinician.
            </EmptyState>
          ) : null}
        </div>
      </div>
    </div>
  );
}
