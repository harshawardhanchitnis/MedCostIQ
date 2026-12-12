"use client";

import { Download, FileSpreadsheet, ShieldPlus } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import { Area, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { EmptyState, ErrorState, RoleGate } from "@/components/common";
import { CsvTable } from "@/components/workbench/data-table";
import { Button } from "@/components/ui/button";
import { AXIS_STROKE, AXIS_TICK, ChartLegend, ChartTooltipBox, GRID_STROKE } from "@/components/ui/chart";
import { Figure, FigureRow, Label, Note, PageHeader, Section, Sheet, SheetHead, Tag, type TagTone } from "@/components/ui/primitives";
import { Progress, Segmented, Select, Slider } from "@/components/ui/radix";
import { apiPath, downloadFile, fetchText, streamSSE } from "@/lib/api/client";
import { useBatchJob, useBatchJobs, useBatchLimits, useCreateBatchJob, useDeleteBatchJob, useStopLoss } from "@/lib/api/hooks";
import type { BatchJob, CohortSummary, Market, ModeName } from "@/lib/api/types";
import { formatCurrency, formatDate, formatNumber, formatPercent } from "@/lib/format";
import { IN_SUM_INSURED_TIERS } from "@/lib/market";
import { useMarket } from "@/lib/market-context";
import { MODE_LABEL, MODES_BY_MARKET } from "@/lib/modes";
import { cn, parseCsv } from "@/lib/utils";

/** "5 MB" style size for the upload limit the API publishes. */
export function formatMegabytes(bytes: number): string {
  const mb = bytes / (1024 * 1024);
  return `${Number.isInteger(mb) ? mb : mb.toFixed(1)} MB`;
}

/** Client-side pre-check of a chosen file against the API's limits; null when it may be uploaded. */
export function uploadProblem(file: { name: string; size: number }, maxBytes: number | null | undefined): string | null {
  if (!/\.csv$/i.test(file.name)) return "Choose a .csv file.";
  if (maxBytes && file.size > maxBytes) return `That file is over ${formatMegabytes(maxBytes)}. Split it and upload the parts.`;
  return null;
}

/** Progress streams end after a few minutes with a `reconnect` event; follow them until the job is done. */
export async function followJobEvents(
  path: string,
  onEvent: (e: { event: string; data: string }) => void,
  signal: AbortSignal,
  open: typeof streamSSE = streamSSE,
  maxStreams = 30,
): Promise<void> {
  for (let i = 0; i < maxStreams && !signal.aborted; i++) {
    let again = false;
    await open(
      path,
      (e) => {
        if (e.event === "reconnect") again = true;
        else onEvent(e);
      },
      signal,
    );
    if (!again) return;
  }
}

const STATUS: Record<string, { label: string; tone: TagTone }> = {
  QUEUED: { label: "Queued", tone: "neutral" },
  RUNNING: { label: "Running", tone: "info" },
  COMPLETED: { label: "Completed", tone: "good" },
  FAILED: { label: "Failed", tone: "bad" },
};
const statusOf = (s: string) => STATUS[s] ?? { label: s.charAt(0) + s.slice(1).toLowerCase(), tone: "neutral" as TagTone };

function num(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

function gstOf(s: CohortSummary): { rate: number; amount: number | null; premium: number | null } {
  const gmc = s.gmc ?? null;
  if (gmc) {
    return {
      rate: num(gmc.gst_rate) ?? 0.18,
      amount: num(gmc.gst_amount),
      premium: num(gmc.office_premium_incl_gst),
    };
  }
  if (typeof s.gst === "number") return { rate: 0.18, amount: s.gst, premium: null };
  if (s.gst && typeof s.gst === "object") return { rate: s.gst.rate ?? 0.18, amount: s.gst.amount ?? null, premium: null };
  return { rate: 0.18, amount: null, premium: null };
}

function prettyKey(k: string): string {
  const s = k.replace(/_/g, " ").replace(/\b(pmpm|pepy|gst|si|p\d\d)\b/gi, (m) => m.toUpperCase());
  return s.charAt(0).toUpperCase() + s.slice(1);
}

const PERCENT_WORDS = new Set(["share", "rate", "ratio", "pct", "probability"]);
const COUNT_WORDS = new Set(["count", "members", "n", "claimants", "employees"]);

/** Format a stop-loss result by the words in its key (matched whole, so "corporate" is not a "rate"). */
function formatResultValue(k: string, v: unknown, market: Market): string {
  if (typeof v === "number") {
    const words = k.toLowerCase().split("_");
    const last = words[words.length - 1] ?? "";
    if (PERCENT_WORDS.has(last)) return v <= 1.5 ? formatPercent(v) : `${v.toFixed(1)}%`;
    if (words.some((w) => COUNT_WORDS.has(w))) return formatNumber(v, market);
    return formatCurrency(v, market);
  }
  if (typeof v === "boolean") return v ? "Yes" : "No";
  if (v === null || v === undefined) return "–";
  return typeof v === "object" ? JSON.stringify(v) : String(v);
}

function CohortKpis({ job, market }: { job: BatchJob; market: Market }) {
  const s = job.cohort_summary ?? {};
  const money = (v: unknown) => formatCurrency(num(v), market);
  const gst = gstOf(s);
  return (
    <FigureRow data-testid="cohort-kpis">
      {market === "US" ? (
        <Figure size="lg" label="Per member per month (PMPM)" value={<span className="marked">{money(s.pmpm)}</span>} testId="kpi-pmpm" />
      ) : (
        <Figure size="lg" label="Per employee per year (PEPY)" value={<span className="marked">{money(s.pepy ?? num(s.mean) ?? null)}</span>} hint={`PMPM ${money(s.pmpm)}. Dependents count toward their employee.`} testId="kpi-pepy" />
      )}
      <Figure label="Members priced" value={formatNumber(num(s.members) ?? job.total_rows ?? null, market)} />
      <Figure label="Total expected cost" value={money(s.total_expected)} />
      <Figure label="Cost carried by the top 5%" value={formatPercent(num(s.top5_share))} tone="warn" />
      <Figure label="Average per member" value={money(s.mean)} />
      <Figure label="Median per member" value={money(s.median)} />
      <Figure label="Bad year per member (P90)" value={money(s.p90_member ?? s.p90)} hint={num(s.gini) !== null ? `Gini ${num(s.gini)?.toFixed(3)}` : undefined} />
      {market === "IN" ? (
        <Figure
          label={`Group GST (${Math.round(gst.rate * 100)}%)`}
          value={gst.amount !== null ? money(gst.amount) : money((num(s.total_expected) ?? 0) * gst.rate)}
          hint={
            gst.amount !== null
              ? gst.premium !== null
                ? `Premium with GST ${money(gst.premium)}`
                : "On the estimated group premium"
              : "On expected cost as a stand-in for premium"
          }
          testId="kpi-gst"
        />
      ) : (
        <Figure
          label="Members by risk"
          value={
            <span className="text-lg">
              {Object.entries(s.risk_tier_counts ?? {})
                .map(([k, v]) => `${k.charAt(0)}${k.slice(1).toLowerCase()} ${v}`)
                .join(", ") || "–"}
            </span>
          }
        />
      )}
    </FigureRow>
  );
}

function LorenzChart({ points }: { points: Array<{ pop_share: number; cost_share: number }> }) {
  const data = [{ pop_share: 0, cost_share: 0 }, ...points].map((p) => ({ ...p, equality: p.pop_share }));
  const pct = (v: number) => `${Math.round(v * 100)}%`;
  return (
    <div className="space-y-3">
      <div className="h-[260px] w-full" role="img" aria-label="Lorenz curve: share of total cost against share of members, cheapest first">
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={data} margin={{ top: 8, right: 12, bottom: 4, left: 0 }}>
            <CartesianGrid stroke={GRID_STROKE} />
            <XAxis dataKey="pop_share" type="number" domain={[0, 1]} tickFormatter={pct} tick={AXIS_TICK} stroke={AXIS_STROKE} tickLine={false} />
            <YAxis domain={[0, 1]} tickFormatter={pct} tick={AXIS_TICK} stroke="transparent" tickLine={false} width={44} />
            <Tooltip
              cursor={{ stroke: "var(--ink)", strokeDasharray: "3 3" }}
              content={({ active, payload, label }) =>
                active && payload?.length ? (
                  <ChartTooltipBox
                    title={`Cheapest ${pct(Number(label))} of members`}
                    rows={payload
                      .filter((p) => p.dataKey === "cost_share")
                      .map((p) => ({ key: "c", label: "Share of total cost", value: formatPercent(Number(p.value)), color: "var(--series-1)" }))}
                  />
                ) : null
              }
            />
            <Line type="linear" dataKey="equality" stroke="var(--muted)" strokeDasharray="4 4" strokeWidth={1.5} dot={false} isAnimationActive={false} />
            <Area type="monotone" dataKey="cost_share" stroke="var(--series-1)" strokeWidth={2} fill="var(--series-1)" fillOpacity={0.14} isAnimationActive={false} />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <ChartLegend
        items={[
          { key: "c", label: "Share of total cost", color: "var(--series-1)" },
          { key: "e", label: "If everyone cost the same", color: "var(--muted)", dashed: true },
        ]}
      />
    </div>
  );
}

function StopLossPanel({ job, market }: { job: BatchJob; market: Market }) {
  const stop = useStopLoss();
  const [attachment, setAttachment] = useState(50000);
  const [buffer, setBuffer] = useState(0.1);
  const [topupSi, setTopupSi] = useState(500000);
  const run = () =>
    stop.mutate({ id: job.id, body: market === "US" ? { attachment_point: attachment } : { buffer_pct: buffer, topup_sum_insured: topupSi } });
  const entries = stop.data
    ? Object.entries(stop.data).filter(([k, v]) => !["market", "currency"].includes(k) && (typeof v !== "object" || v === null))
    : [];
  return (
    <Sheet>
      <SheetHead
        title={market === "US" ? "Specific stop-loss" : "Corporate buffer and group top-up"}
        description={
          market === "US"
            ? "Claims above the per-member attachment point are reinsured. Everything below stays with the employer."
            : "A corporate buffer (a share of the base cover pool) and a group top-up pay for claims beyond each employee's cover."
        }
      />
      <div className="space-y-5 p-5">
        {market === "US" ? (
          <div className="space-y-1">
            <div className="flex items-baseline justify-between">
              <Label>Attachment point</Label>
              <span className="fig font-semibold">{formatCurrency(attachment, "US")}</span>
            </div>
            <Slider min={25000} max={150000} step={5000} value={[attachment]} onValueChange={([v]) => setAttachment(v ?? attachment)} thumbLabel="Attachment point" />
          </div>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1">
              <div className="flex items-baseline justify-between">
                <Label>Corporate buffer</Label>
                <span className="fig font-semibold">{formatPercent(buffer, 0)}</span>
              </div>
              <Slider min={0} max={0.3} step={0.01} value={[buffer]} onValueChange={([v]) => setBuffer(v ?? buffer)} thumbLabel="Corporate buffer percent" />
            </div>
            <div className="space-y-1.5">
              <Label>Group top-up Sum Insured</Label>
              <Select
                value={String(topupSi)}
                onValueChange={(v) => setTopupSi(Number(v))}
                ariaLabel="Top-up sum insured"
                options={IN_SUM_INSURED_TIERS.map((t) => ({ value: String(t), label: formatCurrency(t, "IN", { compact: true }) }))}
              />
            </div>
          </div>
        )}
        <Button onClick={run} disabled={stop.isPending} data-testid="stop-loss-run">
          {stop.isPending ? "Working it out…" : "Work it out"}
        </Button>
        {stop.isError ? <ErrorState error={stop.error} /> : null}
        {entries.length > 0 ? (
          <dl className="grid grid-cols-[minmax(0,1fr)_auto] text-sm" data-testid="stop-loss-result">
            {entries.map(([k, v]) => (
              <div key={k} className="contents">
                <dt className="border-b border-rule py-1.5 text-ink-2">{prettyKey(k)}</dt>
                <dd className="fig border-b border-rule py-1.5 text-right font-semibold">{formatResultValue(k, v, market)}</dd>
              </div>
            ))}
          </dl>
        ) : null}
      </div>
    </Sheet>
  );
}

function JobDetail({ jobId, market, onFinished, onDeleted }: { jobId: string; market: Market; onFinished?: () => void; onDeleted?: () => void }) {
  const remove = useDeleteBatchJob();
  const [live, setLive] = useState<{ processed: number; total: number; status: string } | null>(null);
  const [streamFailed, setStreamFailed] = useState(false);
  const job = useBatchJob(jobId, streamFailed);
  const [csv, setCsv] = useState<{ header: string[]; rows: string[][] } | null>(null);
  const [exportErr, setExportErr] = useState<string | null>(null);
  const refetch = job.refetch;

  useEffect(() => {
    const ctrl = new AbortController();
    setLive(null);
    setStreamFailed(false);
    setCsv(null);
    followJobEvents(
      apiPath`/batch/jobs/${jobId}/events`,
      (e) => {
        try {
          const d = JSON.parse(e.data || "{}") as { processed_rows?: number; total_rows?: number; status?: string };
          setLive((prev) => ({
            processed: d.processed_rows ?? prev?.processed ?? 0,
            total: d.total_rows ?? prev?.total ?? 0,
            status: d.status ?? (e.event === "done" ? "COMPLETED" : prev?.status ?? "RUNNING"),
          }));
        } catch {
          /* heartbeat / non-JSON event */
        }
        if (e.event === "done" || e.event === "error") void refetch();
      },
      ctrl.signal,
    )
      .then(() => void refetch())
      .catch((err: Error) => {
        if (err.name !== "AbortError") setStreamFailed(true);
      });
    return () => ctrl.abort();
  }, [jobId, refetch]);

  const j = job.data;
  const status = j?.status ?? live?.status ?? "QUEUED";
  const done = status === "COMPLETED";
  const processed = live?.processed ?? j?.processed_rows ?? 0;
  const total = live?.total || j?.total_rows || 0;
  const pct = total > 0 ? (processed / total) * 100 : done ? 100 : 0;
  const st = statusOf(status);

  useEffect(() => {
    if (done || status === "FAILED") onFinished?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- refresh the run list once per final status
  }, [done, status]);

  useEffect(() => {
    if (!done || csv) return;
    fetchText(apiPath`/batch/jobs/${jobId}/export.csv`)
      .then((t) => setCsv(parseCsv(t)))
      .catch(() => setCsv({ header: [], rows: [] }));
  }, [done, csv, jobId]);

  return (
    <div className="space-y-10" data-testid="batch-job-detail">
      <div className="space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <span className="truncate font-semibold">{j?.filename ?? "Pricing run"}</span>
            <Tag tone={st.tone} data-testid="batch-status">
              {st.label}
            </Tag>
            <span className="text-[13px] text-muted">{streamFailed ? "Live updates unavailable, checking every few seconds" : "Live updates on"}</span>
          </div>
          {status === "COMPLETED" || status === "FAILED" ? (
            <Button
              size="sm"
              variant="outline"
              disabled={remove.isPending}
              onClick={() => remove.mutate(jobId, { onSuccess: () => onDeleted?.() })}
              data-testid="batch-delete"
            >
              Delete run and files
            </Button>
          ) : null}
          <span className="fig text-sm text-muted" data-testid="batch-progress-text">
            {formatNumber(processed)} of {formatNumber(total)} rows
          </span>
        </div>
        <Progress value={pct} label="Pricing progress" />
        {remove.isError ? <ErrorState error={remove.error} /> : null}
        {j?.error_message ? (
          <Note tone="bad" title="The run failed">
            {j.error_message}
          </Note>
        ) : null}
      </div>

      {done && j ? (
        <>
          <CohortKpis job={j} market={market} />
          <div className="grid gap-6 xl:grid-cols-2">
            <Sheet>
              <SheetHead title="Where the cost sits" description="How much of the total cost the most expensive members carry." />
              <div className="p-5">
                {j.cohort_summary?.lorenz && j.cohort_summary.lorenz.length > 0 ? (
                  <LorenzChart points={j.cohort_summary.lorenz} />
                ) : (
                  <EmptyState title="This run has no concentration data" />
                )}
              </div>
            </Sheet>
            <StopLossPanel job={j} market={market} />
          </div>
          <Section
            title="Every member, priced"
            description="Cells that start with = + - or @ are neutralised on export so the file can't run spreadsheet formulas."
            actions={
              <Button
                variant="outline"
                data-testid="batch-export"
                onClick={() => {
                  setExportErr(null);
                  downloadFile(apiPath`/batch/jobs/${jobId}/export.csv`, `medcostiq-${market}-batch-${jobId}.csv`).catch((e: Error) => setExportErr(e.message));
                }}
              >
                <Download /> Download CSV
              </Button>
            }
          >
            {exportErr ? (
              <Note tone="bad" title="The download didn't start">
                {exportErr}
              </Note>
            ) : null}
            {csv && csv.header.length > 0 ? <CsvTable header={csv.header} rows={csv.rows} market={market} /> : <p className="text-sm text-muted">Loading rows…</p>}
          </Section>
        </>
      ) : null}
    </div>
  );
}

export function BatchClient() {
  const { market, config } = useMarket();
  const [mode, setMode] = useState<ModeName>(config.clinicalMode);
  const [file, setFile] = useState<File | null>(null);
  const [fileErr, setFileErr] = useState<string | null>(null);
  const [drag, setDrag] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const create = useCreateBatchJob();
  const jobs = useBatchJobs(market, true);
  const limits = useBatchLimits(true);
  const maxBytes = limits.data?.max_bytes ?? null;

  useEffect(() => {
    setMode(config.clinicalMode);
    setJobId(null);
    setFile(null);
  }, [config.clinicalMode]);

  const pick = useCallback(
    (f: File | undefined) => {
      setFileErr(null);
      if (!f) return;
      const problem = uploadProblem(f, maxBytes);
      if (problem) return setFileErr(problem);
      setFile(f);
    },
    [maxBytes],
  );

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDrag(false);
    pick(e.dataTransfer.files[0]);
  };

  const upload = () => {
    if (!file) return;
    create.mutate({ file, market, mode }, { onSuccess: (j) => setJobId(j.id) });
  };

  const history = useMemo(() => (jobs.data ?? []).filter((j) => j.market === market), [jobs.data, market]);

  return (
    <div>
      <PageHeader
        title={market === "US" ? "Price an employer group" : "Price a company's group cover"}
        description={
          market === "US"
            ? "Upload a self-funded employer's census in dollars. Every member is priced in the background, and you can size specific stop-loss on the result."
            : "Upload a corporate Group Medical Cover census in rupees. Every employee is priced in the background, 18% GST is applied, and you can size the buffer and top-up."
        }
      />
      <RoleGate min="ACTUARY" feature="group pricing">
        <div className="grid gap-10 lg:grid-cols-[minmax(0,21rem)_minmax(0,1fr)]">
          <div className="space-y-10">
            <section aria-labelledby="new-run-h" className="space-y-5">
              <h2 id="new-run-h" className="text-[1.375rem] font-[650]">
                New pricing run
              </h2>
              <div className="space-y-1.5">
                <Label>Model</Label>
                <div>
                  <Segmented
                    ariaLabel="Batch model"
                    size="sm"
                    value={mode}
                    onChange={setMode}
                    options={MODES_BY_MARKET[market].map((m) => ({ value: m, label: MODE_LABEL[m].short }))}
                  />
                </div>
              </div>
              <div
                role="button"
                tabIndex={0}
                aria-label="Drop a census CSV here, or press Enter to choose a file"
                data-testid="dropzone"
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") inputRef.current?.click();
                }}
                onClick={() => inputRef.current?.click()}
                onDragOver={(e) => {
                  e.preventDefault();
                  setDrag(true);
                }}
                onDragLeave={() => setDrag(false)}
                onDrop={onDrop}
                className={cn(
                  "flex cursor-pointer items-center gap-4 rounded-sheet border-2 border-dashed px-4 py-5 transition-colors focus-visible:outline-2 focus-visible:outline-ink",
                  drag ? "border-ink bg-mark/40" : "border-rule-strong hover:border-ink",
                )}
              >
                <FileSpreadsheet className="size-7 shrink-0 text-muted" aria-hidden />
                <div className="min-w-0">
                  <p className="truncate text-[15px] font-semibold">{file ? file.name : "Drop a census CSV here"}</p>
                  <p className="text-[13px] text-muted">{file
                      ? `${(file.size / 1024).toFixed(1)} KB, ready to upload`
                      : `or click to choose one.${maxBytes ? ` Up to ${formatMegabytes(maxBytes)}.` : ""}`}</p>
                </div>
                <input ref={inputRef} type="file" accept=".csv,text/csv" className="sr-only" data-testid="file-input" onChange={(e) => pick(e.target.files?.[0])} />
              </div>
              {fileErr ? (
                <Note tone="bad" title="That file can't be used">
                  {fileErr}
                </Note>
              ) : null}
              <Button className="w-full" disabled={!file || create.isPending} onClick={upload} data-testid="batch-upload">
                {create.isPending ? "Uploading…" : "Upload and price"}
              </Button>
              {create.isError ? <ErrorState error={create.error} /> : null}
              <div className="space-y-1.5 text-sm">
                <a href={config.censusTemplate} download className="flex items-center gap-1.5 font-semibold text-ink-2 underline decoration-rule-strong underline-offset-4 hover:text-ink" data-testid="template-link">
                  <Download className="size-4" aria-hidden /> Template, 3 rows
                </a>
                <button
                  type="button"
                  className="flex items-center gap-1.5 text-left font-semibold text-ink-2 underline decoration-rule-strong underline-offset-4 hover:text-ink"
                  data-testid="template-full"
                  onClick={() => {
                    setFileErr(null);
                    downloadFile(apiPath`/batch/templates/${market}`, config.censusTemplate.split("/").pop() ?? "census.csv").catch((e: Error) => setFileErr(e.message));
                  }}
                >
                  <Download className="size-4" aria-hidden /> Sample census, 500 rows
                </button>
              </div>
              <Note title="Model inputs only">
                Only member_id, relationship and the model&apos;s input columns are accepted. Names, SSNs, Aadhaar and PAN numbers, phone numbers, birth
                dates and any other column are {limits.data?.pii_policy === "strip" ? "removed before the file is stored" : "refused"}. Member ids are
                replaced with a pseudonym, the upload is deleted once it is priced, and results are kept for{" "}
                {limits.data?.retention_days ?? 7} days.
              </Note>
            </section>

            <section aria-labelledby="runs-h">
              <h2 id="runs-h" className="text-[1.2rem] font-[650]">
                Earlier {config.label} runs
              </h2>
              {jobs.isError ? (
                <ErrorState error={jobs.error} onRetry={() => void jobs.refetch()} className="mt-3" />
              ) : history.length === 0 ? (
                <p className="mt-2 text-sm text-muted">None yet. Your runs will be listed here.</p>
              ) : (
                <ul className="mt-3 border-t border-rule">
                  {history.slice(0, 10).map((j) => {
                    const st = statusOf(j.status);
                    return (
                      <li key={j.id} className="border-b border-rule">
                        <button
                          type="button"
                          onClick={() => setJobId(j.id)}
                          aria-current={j.id === jobId ? "true" : undefined}
                          className={cn("flex w-full items-center justify-between gap-3 px-1 py-2.5 text-left hover:bg-ink/[0.04]", j.id === jobId && "bg-ink/[0.06]")}
                        >
                          <span className="min-w-0">
                            <span className="block truncate text-sm font-semibold">{j.filename}</span>
                            <span className="text-[12px] text-muted">{formatDate(j.created_at)}</span>
                          </span>
                          <Tag tone={st.tone}>{st.label}</Tag>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </section>
          </div>
          <div className="min-w-0">
            {jobId ? (
              <JobDetail
                key={jobId}
                jobId={jobId}
                market={market}
                onFinished={() => void jobs.refetch()}
                onDeleted={() => setJobId(null)}
              />
            ) : (
              <EmptyState icon={<ShieldPlus />} title="Upload a census to start pricing">
                Members are priced by a background worker, and progress updates here as it goes. You can also open an earlier run from the list.
              </EmptyState>
            )}
          </div>
        </div>
      </RoleGate>
    </div>
  );
}
