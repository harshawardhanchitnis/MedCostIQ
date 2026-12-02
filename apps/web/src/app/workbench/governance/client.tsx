"use client";

import { Activity, FileBadge2, ShieldCheck, TriangleAlert } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { EmptyState, ErrorState, LoadingBlock, ParityChip, RoleGate } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Label, Note, PageHeader, Section, Tag, type TagTone } from "@/components/ui/primitives";
import { Segmented, Select } from "@/components/ui/radix";
import { TBody, TD, TH, THead, TR, Table, TableWrap } from "@/components/ui/table";
import { downloadFile } from "@/lib/api/client";
import { useBatchJobs, useDrift, useFairness, useModels, useRunDrift } from "@/lib/api/hooks";
import type { DriftFeature, DriftReport, FairnessRow, Market } from "@/lib/api/types";
import { useAuth } from "@/lib/auth";
import { formatCurrency, formatDate, formatRatio } from "@/lib/format";
import { useMarket } from "@/lib/market-context";
import { MODE_LABEL } from "@/lib/modes";
import { cn } from "@/lib/utils";

const GROUP_LABEL: Record<string, string> = {
  sex: "Sex",
  age_band: "Age band",
  region: "US census region",
  urban_rural: "Urban or rural",
  city_tier: "City tier",
  bmi_band: "BMI band",
};

const DRIFT_STATUS: Record<string, { label: string; tone: TagTone }> = {
  DRIFT: { label: "Drifted", tone: "bad" },
  WARN: { label: "Watch", tone: "warn" },
  OK: { label: "Stable", tone: "good" },
  STABLE: { label: "Stable", tone: "good" },
  NO_DATA: { label: "Not enough data", tone: "neutral" },
};

type DriftSource = "live" | "batch_job" | "synthetic";
export const DRIFT_SOURCES: Array<{ value: DriftSource; label: string }> = [
  { value: "live", label: "Live estimates" },
  { value: "batch_job", label: "A pricing run" },
  { value: "synthetic", label: "Shifted sample (demo)" },
];

/** What a drift report was compared with, in words; the synthetic sample is flagged as a demonstration. */
export function driftSourceText(r: DriftReport): string {
  switch (r.source) {
    case "LIVE_TRAFFIC":
      return `estimates served in the last ${r.days ?? 30} days`;
    case "BATCH_JOB":
      return "a group pricing run";
    case "SYNTHETIC_SHIFT":
      return "a deliberately shifted sample (demonstration, not real data)";
    case "REFERENCE":
      return "the model's own reference sample (sanity check)";
    default:
      return (r.source ?? "").replace(/_/g, " ").toLowerCase();
  }
}
const driftStatus = (s: string) => DRIFT_STATUS[s] ?? { label: s.charAt(0) + s.slice(1).toLowerCase(), tone: "neutral" as TagTone };

function FairnessMatrix({ rows, market }: { rows: FairnessRow[]; market: Market }) {
  const groups = useMemo(() => {
    const m = new Map<string, FairnessRow[]>();
    for (const r of rows) m.set(r.group, [...(m.get(r.group) ?? []), r]);
    return [...m.entries()];
  }, [rows]);
  const withCi = rows.some((r) => Array.isArray(r.ae_ci95));
  return (
    <TableWrap>
      <Table data-testid="fairness-matrix">
        <THead>
          <TR>
            <TH>Group</TH>
            <TH className="text-right">People</TH>
            <TH className="text-right">MAE</TH>
            <TH className="text-right">RMSE</TH>
            <TH className="text-right">Mean bias</TH>
            <TH className="text-right">Actual ÷ expected</TH>
            {withCi ? <TH className="text-right">95% interval</TH> : null}
            <TH>Status</TH>
          </TR>
        </THead>
        {groups.map(([g, list]) => (
          <TBody key={g}>
            <TR>
              <TD colSpan={withCi ? 8 : 7} className="pb-1 pt-4 font-display text-[1.02rem] font-[650] [font-stretch:88%]">
                {GROUP_LABEL[g] ?? g}
              </TD>
            </TR>
            {list.map((r) => (
              <TR key={`${g}-${r.subgroup}`}>
                <TD className="pl-3 text-ink-2">{r.subgroup}</TD>
                <TD className="fig text-right">{r.n}</TD>
                <TD className="fig text-right">{formatCurrency(r.mae, market)}</TD>
                <TD className="fig text-right">{formatCurrency(r.rmse, market)}</TD>
                <TD className={cn("fig text-right", r.mean_bias > 0 ? "text-warn" : "text-ink")}>{formatCurrency(r.mean_bias, market, { signed: true })}</TD>
                <TD className="fig text-right font-semibold">{formatRatio(r.ae_ratio, 3)}</TD>
                {withCi ? (
                  <TD className="fig text-right text-muted">{r.ae_ci95 ? `${formatRatio(r.ae_ci95[0], 2)}–${formatRatio(r.ae_ci95[1], 2)}` : "–"}</TD>
                ) : null}
                <TD>
                  <ParityChip status={r.status} />
                </TD>
              </TR>
            ))}
          </TBody>
        ))}
      </Table>
    </TableWrap>
  );
}

/** One feature's drift as a row: a PSI bar against the 0.10 and 0.20 thresholds. */
function DriftRow({ f }: { f: DriftFeature }) {
  const st = driftStatus(f.status);
  const width = Math.min(100, (f.psi / 0.4) * 100);
  return (
    <li className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1.5 border-b border-rule py-3 sm:grid-cols-[minmax(0,12rem)_minmax(0,1fr)_6rem_6.5rem]" data-testid="drift-card">
      <span className="min-w-0 truncate font-semibold">{f.feature.replace(/_/g, " ")}</span>
      <span className="col-span-2 row-start-2 sm:col-span-1 sm:row-start-auto" aria-hidden>
        <span className="relative block h-3 rounded-[2px] bg-ink/[0.06]">
          <span className={cn("absolute inset-y-0 left-0 rounded-[2px]", st.tone === "bad" ? "bg-up" : st.tone === "warn" ? "bg-warn" : "bg-down")} style={{ width: `${width}%` }} />
          <span className="absolute -inset-y-1 left-1/4 w-px bg-ink/40" />
          <span className="absolute -inset-y-1 left-1/2 w-px bg-ink" />
        </span>
      </span>
      <span className="fig text-right text-sm">
        PSI {formatRatio(f.psi, 3)}
        <span className="block text-[12px] text-muted">
          {f.ks_stat !== null && f.ks_stat !== undefined ? `KS ${formatRatio(f.ks_stat, 2)}` : "categorical"}
        </span>
      </span>
      <span className="col-start-2 row-start-1 text-right sm:col-start-auto sm:row-start-auto">
        <Tag tone={st.tone}>{st.label}</Tag>
      </span>
    </li>
  );
}

export function GovernanceClient() {
  const { market, config } = useMarket();
  const { status, hasRole } = useAuth();
  const enabled = status === "authenticated" && hasRole("ACTUARY");
  const models = useModels(market, enabled);
  const [modelId, setModelId] = useState<string | null>(null);
  const fairness = useFairness(modelId);
  const drift = useDrift(modelId);
  const runDrift = useRunDrift();
  const [pdfErr, setPdfErr] = useState<string | null>(null);
  const [source, setSource] = useState<DriftSource>("live");
  const [jobId, setJobId] = useState<string>("");
  const jobs = useBatchJobs(market, enabled);

  const champions = useMemo(() => (models.data ?? []).filter((m) => m.status === "CHAMPION"), [models.data]);
  const options = (models.data ?? []).map((m) => ({
    value: m.id,
    label: `${MODE_LABEL[m.mode]?.short ?? m.mode}: ${m.name}${m.status === "CHAMPION" ? " (champion)" : ""}`,
  }));

  useEffect(() => {
    setModelId(null);
  }, [market]);

  useEffect(() => {
    if (!modelId && champions.length > 0) setModelId(champions[0]?.id ?? null);
  }, [modelId, champions]);

  const fairRows = fairness.data?.rows ?? [];
  const counts = { PASS: 0, WARN: 0, FAIL: 0 } as Record<string, number>;
  for (const r of fairRows) counts[r.status] = (counts[r.status] ?? 0) + 1;
  const selectedModel = (models.data ?? []).find((m) => m.id === modelId);
  const jobOptions = (jobs.data ?? [])
    .filter((j) => j.status === "COMPLETED" && j.mode === selectedModel?.mode && j.has_export !== false)
    .map((j) => ({ value: j.id, label: `${j.filename} (${formatDate(j.created_at)})` }));
  // a live check with too little traffic is shown but not stored, so it does not replace the latest stored report
  const noData = runDrift.data?.overall_status === "NO_DATA" && runDrift.variables?.modelId === modelId ? runDrift.data : null;
  const report = noData ?? drift.data ?? null;
  const overall = report ? driftStatus(report.overall_status) : null;
  const run = () => {
    if (!modelId) return;
    if (source === "batch_job") runDrift.mutate({ modelId, source, batch_job_id: jobId });
    else runDrift.mutate({ modelId, source });
  };

  return (
    <div>
      <PageHeader
        title="Calibration and drift"
        description={`Checks that each model is calibrated across groups and that incoming data still looks like its training data, following the ${config.regulatorLong}.`}
        actions={
          modelId ? (
            <Button
              variant="outline"
              data-testid="governance-card"
              onClick={() => {
                setPdfErr(null);
                downloadFile(`/governance/fairness/${encodeURIComponent(modelId)}/card.pdf`, `${config.regulator}-governance-card.pdf`).catch((e: Error) => setPdfErr(e.message));
              }}
            >
              <FileBadge2 /> Download {config.governanceCard}
            </Button>
          ) : null
        }
      />
      <RoleGate min="ACTUARY" feature="calibration and drift checks">
        {models.isLoading ? (
          <LoadingBlock rows={5} />
        ) : models.isError ? (
          <ErrorState error={models.error} onRetry={() => void models.refetch()} />
        ) : (
          <div className="space-y-12">
            <div className="max-w-xl space-y-1.5">
              <Label>Model</Label>
              <Select value={modelId ?? ""} onValueChange={setModelId} options={options} ariaLabel="Model version" placeholder="Choose a model" testId="governance-model" />
            </div>
            {pdfErr ? (
              <Note tone="bad" title="The card didn't download">
                {pdfErr}
              </Note>
            ) : null}

            <Section
              title="Subgroup calibration (A/E)"
              description={`Held-out errors and actual-to-expected ratio by ${market === "US" ? "sex, age band and US census region" : "sex, age band (including 60+), urban or rural, and city tier"}. Pass is 0.90 to 1.10, watch is 0.85 to 1.15. This checks calibration by group; it is not a complete fairness assessment.`}
              actions={
                <span className="flex gap-1.5">
                  <Tag tone="good">
                    <ShieldCheck aria-hidden /> {counts.PASS} pass
                  </Tag>
                  <Tag tone="warn">
                    <TriangleAlert aria-hidden /> {counts.WARN} watch
                  </Tag>
                  <Tag tone="bad">{counts.FAIL} fail</Tag>
                </span>
              }
            >
              {!modelId ? (
                <EmptyState title="Choose a model to see its subgroup calibration" />
              ) : fairness.isLoading ? (
                <LoadingBlock rows={6} />
              ) : fairness.isError ? (
                <ErrorState error={fairness.error} onRetry={() => void fairness.refetch()} />
              ) : fairRows.length === 0 ? (
                <EmptyState title="This model has no subgroup calibration stored" />
              ) : (
                <FairnessMatrix rows={fairRows} market={market} />
              )}
            </Section>

            <Section
              title="Has the incoming data drifted?"
              description={`Population stability index per feature against the training data. Above 0.20 means drift, 0.10 to 0.20 is worth watching. Live estimates are also checked every night.${drift.data?.created_at ? ` Last checked ${formatDate(drift.data.created_at)}.` : ""}`}
              actions={
                <span className="flex flex-wrap items-center gap-2">
                  <Segmented ariaLabel="Data to check" size="sm" value={source} onChange={setSource} options={DRIFT_SOURCES} />
                  {source === "batch_job" ? (
                    <Select value={jobId} onValueChange={setJobId} options={jobOptions} ariaLabel="Pricing run" placeholder={jobOptions.length ? "Choose a run" : "No finished runs for this model"} testId="drift-batch-job" />
                  ) : null}
                  <Button onClick={run} disabled={!modelId || runDrift.isPending || (source === "batch_job" && !jobId)} data-testid="run-drift">
                    <Activity /> {runDrift.isPending ? "Checking…" : "Run check"}
                  </Button>
                </span>
              }
            >
              {source === "synthetic" ? (
                <Note tone="info" title="Demonstration">
                  The shifted sample is the model&apos;s reference data with ages, BMI and risk factors moved on purpose. It shows the check firing; it says nothing about
                  real traffic.
                </Note>
              ) : null}
              {runDrift.isError ? <ErrorState error={runDrift.error} /> : null}
              {drift.isLoading && !noData ? (
                <LoadingBlock rows={3} />
              ) : drift.isError && !noData ? (
                <ErrorState error={drift.error} onRetry={() => void drift.refetch()} />
              ) : report && report.overall_status === "NO_DATA" ? (
                <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-[15px]">
                  <span>Overall</span>
                  <Tag tone="neutral" data-testid="drift-overall">
                    {overall?.label}
                  </Tag>
                  <span className="text-sm text-muted">
                    {report.n_rows ?? 0} estimates in the last {report.days ?? 30} days; at least {report.min_rows ?? 50} are needed for a verdict.
                  </span>
                </div>
              ) : !report || report.overall_status === "NOT_RUN" || report.features.length === 0 ? (
                <EmptyState title="No drift check yet">Check recent live estimates, a finished group pricing run, or the shifted demonstration sample.</EmptyState>
              ) : (
                <>
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-[15px]">
                    <span>Overall</span>
                    <Tag tone={overall?.tone ?? "neutral"} data-testid="drift-overall">
                      {overall?.label}
                    </Tag>
                    {report.source === "SYNTHETIC_SHIFT" ? <Tag tone="outline">Demonstration</Tag> : null}
                    {report.max_psi !== undefined && report.max_psi !== null ? (
                      <span className="text-sm text-muted">
                        highest PSI <span className="fig font-semibold text-ink">{formatRatio(report.max_psi, 3)}</span>
                      </span>
                    ) : null}
                    {report.source ? <span className="text-sm text-muted">compared with {driftSourceText(report)}</span> : null}
                    {report.n_rows ? (
                      <span className="text-sm text-muted">
                        <span className="fig">{report.n_rows}</span> rows
                      </span>
                    ) : null}
                  </div>
                  <ul className="border-t-2 border-ink">
                    {[...report.features]
                      .sort((a, b) => b.psi - a.psi)
                      .map((f) => (
                        <DriftRow key={f.feature} f={f} />
                      ))}
                  </ul>
                  <p className="text-[13px] text-muted">The thin line marks 0.10 and the dark line 0.20 on each bar.</p>
                </>
              )}
            </Section>
          </div>
        )}
      </RoleGate>
    </div>
  );
}
