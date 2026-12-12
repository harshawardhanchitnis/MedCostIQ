"use client";

import { FileDown, FolderOpen, Plus, Trash2, Users } from "lucide-react";
import { useEffect, useState } from "react";
import { EmptyState, ErrorState, LoadingBlock, RiskTierBadge, RoleGate } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Figure, FigureRow, Input, Label, Note, PageHeader, Section, Sheet, Tag } from "@/components/ui/primitives";
import { Select, Switch, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/radix";
import { TBody, TD, TH, THead, TR, Table, TableWrap } from "@/components/ui/table";
import { apiPath, downloadFile } from "@/lib/api/client";
import { useCreateScenario, useDeleteScenario, useHousehold, usePlanSearch, useRegions, useScenarioPage } from "@/lib/api/hooks";
import type { HouseholdMember, HouseholdResponse, Inputs, Market, Relationship } from "@/lib/api/types";
import { useAuth } from "@/lib/auth";
import { formatCurrency, formatDate, formatPercent } from "@/lib/format";
import { useMarket } from "@/lib/market-context";
import { MODE_LABEL, STATIC_MODES, defaultInputs } from "@/lib/modes";
import { cn } from "@/lib/utils";

interface MemberDraft {
  id: number;
  name: string;
  relationship: Relationship;
  age: number;
  sex: string;
  tobacco: boolean;
  diabetes: boolean;
  hypertension: boolean;
}

const RELATIONSHIPS: Relationship[] = ["SELF", "SPOUSE", "CHILD", "PARENT", "OTHER"];
const REL_LABEL: Record<Relationship, string> = { SELF: "You", SPOUSE: "Spouse", CHILD: "Child", PARENT: "Parent", OTHER: "Other" };

function starterFamily(): MemberDraft[] {
  return [
    { id: 1, name: "You", relationship: "SELF", age: 38, sex: "male", tobacco: false, diabetes: false, hypertension: false },
    { id: 2, name: "Spouse", relationship: "SPOUSE", age: 35, sex: "female", tobacco: false, diabetes: false, hypertension: false },
    { id: 3, name: "Child", relationship: "CHILD", age: 8, sex: "female", tobacco: false, diabetes: false, hypertension: false },
    { id: 4, name: "Parent", relationship: "PARENT", age: 66, sex: "male", tobacco: false, diabetes: true, hypertension: true },
  ];
}

function toMember(market: Market, d: MemberDraft): HouseholdMember {
  const mode = market === "US" ? "US_CLINICAL_MEPS" : "IN_CLINICAL_NSS";
  const inputs: Inputs = { ...defaultInputs(STATIC_MODES[mode]), age: d.age, sex: d.sex, diabetes: d.diabetes, hypertension: d.hypertension };
  if (market === "US") {
    inputs.smoker = d.tobacco;
    inputs.family_size = 4;
    if (d.age < 18) inputs.bmi = null;
  } else {
    inputs.tobacco_user = d.tobacco;
  }
  return { relationship: d.relationship, name: d.name, inputs };
}

export const SCENARIO_PAGE_SIZE = 10;

function SavedScenarios() {
  const { market, config } = useMarket();
  const [page, setPage] = useState(0);
  const list = useScenarioPage(true, market, SCENARIO_PAGE_SIZE, page * SCENARIO_PAGE_SIZE);
  const del = useDeleteScenario();
  const [err, setErr] = useState<string | null>(null);
  const items = (list.data?.items ?? []).filter((s) => s.market === market);
  const total = list.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / SCENARIO_PAGE_SIZE));

  useEffect(() => setPage(0), [market]);
  useEffect(() => {
    if (page > 0 && page >= pages) setPage(pages - 1); // the last item of the last page was deleted
  }, [page, pages]);

  if (list.isLoading) return <LoadingBlock rows={4} />;
  if (list.isError) return <ErrorState error={list.error} onRetry={() => void list.refetch()} />;
  if (items.length === 0)
    return (
      <EmptyState icon={<FolderOpen />} title={`No saved ${config.label} estimates yet`}>
        Save an estimate from the Estimate page, or save a household from the Household tab.
      </EmptyState>
    );
  return (
    <div className="space-y-3">
      {err ? (
        <Note tone="bad" title="The PDF didn't download">
          {err}
        </Note>
      ) : null}
      <TableWrap>
        <Table>
          <THead>
            <TR>
              <TH>Name</TH>
              <TH>Type</TH>
              <TH className="text-right">Average year</TH>
              <TH>Saved</TH>
              <TH className="text-right">
                <span className="sr-only">Actions</span>
              </TH>
            </TR>
          </THead>
          <TBody>
            {items.map((s) => (
              <TR key={s.id} data-testid="scenario-row">
                <TD className="max-w-[260px] truncate font-semibold">{s.name}</TD>
                <TD className="text-ink-2">
                  {MODE_LABEL[s.mode]?.short ?? s.mode}
                  {s.members && s.members.length > 0 ? <Tag tone="outline" className="ml-2">{s.members.length} people</Tag> : null}
                </TD>
                <TD className="fig text-right">{formatCurrency(s.latest_prediction?.expected_cost ?? null, s.market)}</TD>
                <TD className="text-[13px] text-muted">{formatDate(s.created_at)}</TD>
                <TD className="text-right">
                  <div className="flex justify-end gap-1">
                    <Button
                      size="icon"
                      variant="ghost"
                      aria-label={`Download PDF for ${s.name}`}
                      title="Download PDF"
                      onClick={() => {
                        setErr(null);
                        downloadFile(apiPath`/scenarios/${s.id}/report.pdf`, `${s.name.replace(/[^\w-]+/g, "_")}.pdf`).catch((e: Error) => setErr(e.message));
                      }}
                    >
                      <FileDown />
                    </Button>
                    <Button size="icon" variant="ghost" aria-label={`Delete ${s.name}`} title="Delete" onClick={() => del.mutate(s.id)} disabled={del.isPending}>
                      <Trash2 />
                    </Button>
                  </div>
                </TD>
              </TR>
            ))}
          </TBody>
        </Table>
      </TableWrap>
      {pages > 1 ? (
        <div className="flex items-center justify-between gap-3 text-sm" data-testid="scenario-pager">
          <span className="text-muted">
            {page * SCENARIO_PAGE_SIZE + 1}–{Math.min(total, (page + 1) * SCENARIO_PAGE_SIZE)} of {total}
          </span>
          <span className="flex gap-2">
            <Button size="sm" variant="outline" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>
              Previous
            </Button>
            <Button size="sm" variant="outline" disabled={page + 1 >= pages || list.isPlaceholderData} onClick={() => setPage((p) => p + 1)}>
              Next
            </Button>
          </span>
        </div>
      ) : null}
    </div>
  );
}

function HouseholdResult({ data, market }: { data: HouseholdResponse; market: Market }) {
  const money = (v: number | null | undefined) => formatCurrency(v, market);
  const f = data.floater;
  const options = f
    ? [
        { key: "individual", label: "A separate policy for each person", value: f.individual_total, hint: undefined as string | undefined },
        {
          key: "floater",
          label: "One family floater for everyone",
          value: f.floater_premium,
          hint: f.floater_sum_insured ? `Shared Sum Insured ${formatCurrency(f.floater_sum_insured, "IN", { compact: true })}` : undefined,
        },
        {
          key: "split",
          label: "A floater for the younger members, plus a separate senior policy",
          value: f.split_option?.total ?? null,
          hint: f.split_option ? `Floater part ${money(f.split_option.young_floater_premium)}` : undefined,
        },
      ]
    : [];
  const cheapest = options.filter((o) => typeof o.value === "number").sort((a, b) => (a.value ?? 0) - (b.value ?? 0))[0]?.key;

  return (
    <div className="space-y-10" data-testid="household-result">
      <Section title="The household's year">
        <FigureRow>
          <Figure label="Average year" value={money(data.household.mean)} />
          <Figure label="Median year" value={money(data.household.p50)} />
          <Figure label="High year (P80)" value={money(data.household.p80 ?? null)} />
          <Figure label="Bad year (P90)" value={money(data.household.p90)} tone="warn" />
        </FigureRow>
        {data.household.inconsistent_quantiles ? (
          <Note tone="warn" title="Treat the spread with care">
            For {data.members.filter((m) => m.inconsistent_quantiles).map((m) => m.name || m.relationship).join(", ")}, the
            model&apos;s average cost does not fit its own low-to-high range. The simulation keeps the range, so the
            average year here can differ from the sum of the estimates.
          </Note>
        ) : null}
      </Section>

      {market === "US" && data.plan ? (
        <Section
          title="With the family deductible and maximum"
          description="1,000 simulated years of everyone's spending, run through the plan's family deductible and family out-of-pocket maximum."
        >
          <FigureRow>
            <Figure label="Family pays, average year" value={money(data.plan.family_oop?.mean)} />
            <Figure label="Family pays, bad year" value={money(data.plan.family_oop?.p90)} tone="warn" />
            <Figure label="Total with premiums, bad year" value={money(data.plan.family_tco?.p90)} />
          </FigureRow>
        </Section>
      ) : null}

      {market === "IN" && f ? (
        <Section
          data-testid="floater-analysis"
          title="Separate policies or a family floater?"
          description="A floater is priced off its eldest member, so one senior parent can raise the premium for everyone."
        >
          <ol className="border-t-2 border-ink">
            {options.map((o) => (
              <li key={o.key} className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-4 border-b border-rule py-3">
                <span className="text-[15px]">
                  {o.label}
                  {o.hint ? <span className="block text-[13px] text-muted">{o.hint}</span> : null}
                </span>
                <span className={cn("fig text-right text-[1.15rem] font-semibold", o.key === cheapest && "marked")}>{money(o.value)}</span>
              </li>
            ))}
          </ol>
          <Note tone="good" title="What we'd pick">
            {f.recommendation}
          </Note>
          {f.si_exhaustion_probability !== undefined ? (
            <p className="text-sm text-muted">
              Chance the shared Sum Insured runs out in a year: <span className="fig font-semibold text-ink">{formatPercent(f.si_exhaustion_probability)}</span>
            </p>
          ) : null}
        </Section>
      ) : null}

      <Section title="Each person">
        <TableWrap>
          <Table>
            <THead>
              <TR>
                <TH>Name</TH>
                <TH>Relationship</TH>
                <TH>Risk</TH>
                <TH className="text-right">Average year</TH>
                <TH className="text-right">Bad year</TH>
              </TR>
            </THead>
            <TBody>
              {data.members.map((m, i) => (
                <TR key={i}>
                  <TD className="font-semibold">{m.name ?? `Person ${i + 1}`}</TD>
                  <TD className="text-ink-2">{REL_LABEL[m.relationship as Relationship] ?? m.relationship}</TD>
                  <TD>
                    <RiskTierBadge tier={m.risk_tier} />
                  </TD>
                  <TD className="fig text-right">{money(m.expected_cost)}</TD>
                  <TD className="fig text-right">{money(m.quantiles?.p90 ?? null)}</TD>
                </TR>
              ))}
            </TBody>
          </Table>
        </TableWrap>
      </Section>
    </div>
  );
}

function HouseholdBundler() {
  const { market } = useMarket();
  const [members, setMembers] = useState<MemberDraft[]>(starterFamily);
  const [region, setRegion] = useState("");
  const [planCode, setPlanCode] = useState("");
  const [name, setName] = useState("My household");
  const household = useHousehold();
  const save = useCreateScenario();
  const regions = useRegions(market);
  const plans = usePlanSearch({ market, region, age: members[0]?.age ?? 40, limit: 40 }, market === "US" && !!region);
  const mode = market === "US" ? "US_CLINICAL_MEPS" : "IN_CLINICAL_NSS";

  useEffect(() => {
    household.reset();
    setRegion("");
    setPlanCode("");
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reset per market
  }, [market]);

  useEffect(() => {
    if (market === "US" && !region && regions.data?.length) setRegion(regions.data.find((r) => r.code === "TX")?.code ?? regions.data[0]?.code ?? "");
  }, [market, region, regions.data]);

  const update = (id: number, patch: Partial<MemberDraft>) => setMembers((ms) => ms.map((m) => (m.id === id ? { ...m, ...patch } : m)));
  const payload = members.map((m) => toMember(market, m));

  const run = () =>
    household.mutate({ market, mode, members: payload, plan_code: market === "US" && planCode ? planCode : undefined, n_draws: 1000, seed: 7 });

  return (
    <div className="grid gap-10 lg:grid-cols-[minmax(0,26rem)_minmax(0,1fr)]">
      <section aria-labelledby="who-h" className="h-fit space-y-5">
        <div>
          <h2 id="who-h" className="text-[1.375rem] font-[650]">
            Who&apos;s covered
          </h2>
          <p className="mt-1 text-sm text-muted">Each person is estimated with the {MODE_LABEL[mode].short.toLowerCase()} model, then added up.</p>
        </div>
        <ul className="border-t-2 border-ink">
          {members.map((m) => (
            <li key={m.id} className="space-y-2.5 border-b border-rule py-3.5" data-testid="member-row">
              <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,8rem)_4.5rem_auto] items-center gap-2">
                <Input value={m.name} onChange={(e) => update(m.id, { name: e.target.value })} aria-label="Name" />
                <Select
                  value={m.relationship}
                  onValueChange={(v) => update(m.id, { relationship: v as Relationship })}
                  ariaLabel="Relationship"
                  options={RELATIONSHIPS.map((r) => ({ value: r, label: REL_LABEL[r] }))}
                />
                <Input
                  type="number"
                  className="fig"
                  min={0}
                  max={market === "US" ? 85 : 90}
                  value={m.age}
                  onChange={(e) => update(m.id, { age: Math.max(0, Number(e.target.value) || 0) })}
                  aria-label="Age"
                />
                <Button variant="ghost" size="icon" aria-label={`Remove ${m.name}`} onClick={() => setMembers((ms) => ms.filter((x) => x.id !== m.id))} disabled={members.length <= 1}>
                  <Trash2 />
                </Button>
              </div>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
                <Select
                  value={m.sex}
                  onValueChange={(v) => update(m.id, { sex: v })}
                  ariaLabel="Sex"
                  className="h-8 w-28 text-sm"
                  options={[
                    { value: "female", label: "Female" },
                    { value: "male", label: "Male" },
                  ]}
                />
                {(
                  [
                    ["tobacco", market === "US" ? "Smokes" : "Uses tobacco"],
                    ["diabetes", "Diabetes"],
                    ["hypertension", "High blood pressure"],
                  ] as const
                ).map(([k, label]) => (
                  <label key={k} className="flex cursor-pointer items-center gap-1.5 text-ink-2">
                    <Switch checked={m[k]} onCheckedChange={(v) => update(m.id, { [k]: v })} aria-label={`${m.name}: ${label}`} />
                    {label}
                  </label>
                ))}
              </div>
            </li>
          ))}
        </ul>
        <Button
          variant="secondary"
          className="w-full"
          disabled={members.length >= 8}
          onClick={() =>
            setMembers((ms) => [
              ...ms,
              { id: Math.max(0, ...ms.map((x) => x.id)) + 1, name: `Person ${ms.length + 1}`, relationship: "CHILD", age: 10, sex: "male", tobacco: false, diabetes: false, hypertension: false },
            ])
          }
        >
          <Plus /> Add a person
        </Button>
        {market === "US" ? (
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label>State</Label>
              <Select value={region} onValueChange={(v) => { setRegion(v); setPlanCode(""); }} ariaLabel="State" options={(regions.data ?? []).map((r) => ({ value: r.code, label: r.label }))} />
            </div>
            <div className="space-y-1.5">
              <Label>Plan (optional)</Label>
              <Select
                value={planCode}
                onValueChange={setPlanCode}
                ariaLabel="Plan"
                placeholder={plans.isLoading ? "Loading…" : "Choose a plan"}
                options={(plans.data ?? []).map((p) => ({ value: p.plan_code, label: `${p.tier.charAt(0)}${p.tier.slice(1).toLowerCase()}: ${p.plan_name}`.slice(0, 60) }))}
              />
            </div>
          </div>
        ) : null}
        <Button className="w-full" size="lg" onClick={run} disabled={household.isPending} data-testid="household-run">
          {household.isPending ? "Working it out…" : market === "US" ? "Work out the family's costs" : "Compare floater options"}
        </Button>
      </section>
      <div className="min-w-0 space-y-6">
        {household.isError ? <ErrorState error={household.error} onRetry={run} /> : null}
        {household.data ? (
          <>
            <HouseholdResult data={household.data} market={market} />
            <Sheet className="flex flex-col gap-2 p-4 sm:flex-row sm:items-center">
              <Input value={name} onChange={(e) => setName(e.target.value)} aria-label="Household name" />
              <Button
                disabled={save.isPending || save.isSuccess}
                onClick={() => save.mutate({ name, market, mode, inputs: payload[0]?.inputs ?? {}, members: payload })}
              >
                {save.isSuccess ? "Saved" : "Save household"}
              </Button>
            </Sheet>
            {save.isError ? <ErrorState error={save.error} /> : null}
          </>
        ) : !household.isPending ? (
          <EmptyState icon={<Users />} title="Add the people you cover, then work out the cost">
            {market === "US"
              ? "You'll see how the family deductible and family out-of-pocket maximum absorb a bad year."
              : "You'll see whether one family floater, or a floater plus a separate policy for your parents, costs less."}
          </EmptyState>
        ) : (
          <LoadingBlock rows={5} />
        )}
      </div>
    </div>
  );
}

export function ScenariosClient() {
  const { status } = useAuth();
  return (
    <div>
      <PageHeader
        title="Household and saved estimates"
        description="Work out what a whole family's year could cost, and keep the estimates you want to come back to."
      />
      <RoleGate min="MEMBER" feature="household and saved estimates">
        {status === "authenticated" ? (
          <Tabs defaultValue="household">
            <TabsList>
              <TabsTrigger value="household">Household</TabsTrigger>
              <TabsTrigger value="saved">Saved estimates</TabsTrigger>
            </TabsList>
            <TabsContent value="household">
              <HouseholdBundler />
            </TabsContent>
            <TabsContent value="saved">
              <SavedScenarios />
            </TabsContent>
          </Tabs>
        ) : null}
      </RoleGate>
    </div>
  );
}
