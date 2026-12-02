"use client";

import { Trophy } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { EmptyState, ErrorState, LoadingBlock, ProvenanceBadge, RoleGate } from "@/components/common";
import { Button } from "@/components/ui/button";
import { AXIS_STROKE, AXIS_TICK, ChartLegend, ChartTooltipBox, GRID_STROKE } from "@/components/ui/chart";
import { Input, Label, Note, PageHeader, Section, Sheet, SheetHead, Tag } from "@/components/ui/primitives";
import { Segmented } from "@/components/ui/radix";
import { TBody, TD, TH, THead, TR, Table, TableWrap } from "@/components/ui/table";
import { ApiError } from "@/lib/api/client";
import { useModelDetail, useModels, usePromoteModel } from "@/lib/api/hooks";
import type { Market, ModeName, ModelVersion } from "@/lib/api/types";
import { useAuth } from "@/lib/auth";
import { formatCurrency, formatDate, formatPercent, formatRatio } from "@/lib/format";
import { useMarket } from "@/lib/market-context";
import { MODE_LABEL, MODES_BY_MARKET } from "@/lib/modes";
import { cn } from "@/lib/utils";

/** Verified baselines of the original college notebook (insurance.csv, 80/20 split, random_state=2). */
export const LEGACY_BASELINES = [
  { name: "Original notebook: linear regression", r2: 0.7447, mae: 4267.21, rmse: 6191.69 },
  { name: "Original notebook: random forest", r2: 0.838, mae: 2771.35, rmse: 4932.65 },
];

/** The model's quantile coverage at P90: per-level object (current registries) or a flat float (older ones). */
export function p90Coverage(m: ModelVersion): number | null {
  const c = m.metrics.coverage;
  return c?.levels?.p90?.coverage ?? c?.p90 ?? null;
}

/** "Champion", or "Provisional champion" when training found no version that passes every gate. */
export function championLabel(m: ModelVersion): string | null {
  if (m.status !== "CHAMPION") return null;
  return m.champion_gate?.status === "PROVISIONAL" ? "Provisional champion" : "Champion";
}

/** Failed promotion gates from a 409 promotion-gate-failed answer, or null for any other error. */
function gateFailures(error: unknown): string[] | null {
  if (!(error instanceof ApiError) || error.status !== 409 || !error.problem?.type?.endsWith("promotion-gate-failed")) return null;
  return (error.problem.errors ?? []).map((e) => (e as { detail?: string }).detail ?? e.msg ?? "").filter(Boolean);
}

function CalibrationChart({ model, market }: { model: ModelVersion; market: Market }) {
  const deciles = model.metrics.calibration_deciles ?? [];
  if (deciles.length === 0) return <EmptyState title="This model has no decile calibration stored" />;
  const fmt = (v: number) => formatCurrency(v, market, { compact: true });
  return (
    <div className="space-y-3">
      <div className="h-[260px] w-full" role="img" aria-label="Mean predicted and mean actual cost by predicted decile">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={deciles} margin={{ top: 8, right: 12, bottom: 4, left: 4 }}>
            <CartesianGrid stroke={GRID_STROKE} vertical={false} />
            <XAxis dataKey="decile" tick={AXIS_TICK} stroke={AXIS_STROKE} tickLine={false} />
            <YAxis tickFormatter={fmt} width={60} tick={AXIS_TICK} stroke="transparent" tickLine={false} />
            <Tooltip
              cursor={{ stroke: "var(--ink)", strokeDasharray: "3 3" }}
              content={({ active, payload, label }) =>
                active && payload?.length ? (
                  <ChartTooltipBox
                    title={`Decile ${label}`}
                    rows={payload.map((p) => ({
                      key: String(p.dataKey),
                      label: p.dataKey === "mean_pred" ? "Predicted" : "Actual",
                      value: formatCurrency(Number(p.value), market),
                      color: p.dataKey === "mean_pred" ? "var(--series-1)" : "var(--series-2)",
                    }))}
                  />
                ) : null
              }
            />
            <Line dataKey="mean_pred" stroke="var(--series-1)" strokeWidth={2} dot={{ r: 3, strokeWidth: 0, fill: "var(--series-1)" }} isAnimationActive={false} />
            <Line dataKey="mean_actual" stroke="var(--series-2)" strokeWidth={2} dot={{ r: 3, strokeWidth: 0, fill: "var(--series-2)" }} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <ChartLegend
        items={[
          { key: "p", label: "Mean predicted", color: "var(--series-1)" },
          { key: "a", label: "Mean actual", color: "var(--series-2)" },
        ]}
      />
    </div>
  );
}

function ResidualChart({ model, market }: { model: ModelVersion; market: Market }) {
  const bins = model.metrics.residuals?.bins ?? [];
  const counts = model.metrics.residuals?.counts ?? [];
  if (counts.length === 0) return <EmptyState title="This model has no residual histogram stored" />;
  const data = counts.map((c, i) => {
    const lo = bins[i] ?? 0;
    const hi = bins[i + 1] ?? lo;
    return { bin: formatCurrency((lo + hi) / 2, market, { compact: true }), count: c };
  });
  return (
    <div className="h-[260px] w-full" role="img" aria-label="Distribution of holdout residuals">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 8, right: 12, bottom: 4, left: 0 }} barCategoryGap={2}>
          <CartesianGrid vertical={false} stroke={GRID_STROKE} />
          <XAxis dataKey="bin" tick={AXIS_TICK} stroke={AXIS_STROKE} tickLine={false} interval="preserveStartEnd" />
          <YAxis tick={AXIS_TICK} width={40} stroke="transparent" tickLine={false} />
          <Tooltip
            cursor={{ fill: "var(--ink)", fillOpacity: 0.06 }}
            content={({ active, payload, label }) =>
              active && payload?.length ? (
                <ChartTooltipBox title={`Residual around ${label}`} rows={[{ key: "n", label: "Holdout rows", value: String(payload[0]?.value ?? "") }]} />
              ) : null
            }
          />
          <Bar dataKey="count" fill="var(--series-1)" radius={[3, 3, 0, 0]} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export function ModelsClient() {
  const { market, config } = useMarket();
  const { hasRole, status } = useAuth();
  const enabled = status === "authenticated" && hasRole("ACTUARY");
  const models = useModels(market, enabled);
  const promote = usePromoteModel();
  const [pending, setPending] = useState<ModelVersion | null>(null);
  const [reason, setReason] = useState("");
  const gates = gateFailures(promote.error);
  const [mode, setMode] = useState<ModeName>(config.clinicalMode);
  const [selected, setSelected] = useState<string | null>(null);

  useEffect(() => {
    setMode(config.benchmarkMode);
    setSelected(null);
  }, [config.benchmarkMode]);

  const rows = useMemo(() => (models.data ?? []).filter((m) => m.mode === mode), [models.data, mode]);
  const champion = rows.find((m) => m.status === "CHAMPION");
  const activeRow = rows.find((m) => m.id === selected) ?? champion ?? rows[0];
  // The list endpoint omits calibration/residuals; fetch the full version for the diagnostics charts.
  const detail = useModelDetail(activeRow?.id ?? null);
  const active = detail.data && detail.data.id === activeRow?.id ? detail.data : activeRow;
  const money = (v: number | undefined) => formatCurrency(v ?? null, market);
  const baseline = rows.find((m) => m.is_baseline);
  const isLegacyMode = mode === "US_BENCHMARK_6F";

  return (
    <div>
      <PageHeader
        title="Models"
        description="Each candidate is trained with cross-validation, tested on held-out data, given calibrated ranges and checked for subgroup calibration. One champion serves each estimate type, and promotion is gated on those checks."
      />
      <RoleGate min="ACTUARY" feature="the model registry">
        <div className="mb-8">
          <Segmented
            ariaLabel="Estimate type"
            value={mode}
            onChange={(m) => {
              setMode(m);
              setSelected(null);
            }}
            options={MODES_BY_MARKET[market].map((m) => ({ value: m, label: MODE_LABEL[m].short }))}
          />
        </div>
        {models.isLoading ? (
          <LoadingBlock rows={6} />
        ) : models.isError ? (
          <ErrorState error={models.error} onRetry={() => void models.refetch()} />
        ) : rows.length === 0 ? (
          <EmptyState title="No models registered for this estimate type">Run the training pipeline, then seed the registry.</EmptyState>
        ) : (
          <div className="space-y-12">
            <Section
              title="Held-out results"
              description={`Errors are in ${config.currency}. Lift compares RMSE with the ${isLegacyMode ? "original notebook's random forest" : "linear baseline"}. Select a row to see its diagnostics.`}
            >
              {isLegacyMode ? (
                <Note tone="info" icon={<Trophy />} title="Scored on the original notebook's own test rows">
                  The notebook&apos;s 80/20 split (random_state=2) is reproduced exactly, so the first two rows and the models below are compared on
                  the same 268 people.
                </Note>
              ) : null}
              <TableWrap>
                <Table data-testid="lift-table">
                  <THead>
                    <TR>
                      <TH>Model</TH>
                      <TH className="text-right">R²</TH>
                      <TH className="text-right">MAE</TH>
                      <TH className="text-right">RMSE</TH>
                      <TH className="text-right">Tweedie dev.</TH>
                      <TH className="text-right">CV R²</TH>
                      <TH className="text-right">P90 coverage</TH>
                      <TH className="text-right">RMSE lift</TH>
                      <TH>
                        <span className="sr-only">Actions</span>
                      </TH>
                    </TR>
                  </THead>
                  <TBody>
                    {isLegacyMode
                      ? LEGACY_BASELINES.map((b) => (
                          <TR key={b.name} className="text-muted">
                            <TD>{b.name}</TD>
                            <TD className="fig text-right">{formatRatio(b.r2, 4)}</TD>
                            <TD className="fig text-right">{formatCurrency(b.mae, "US", { decimals: 2 })}</TD>
                            <TD className="fig text-right">{formatCurrency(b.rmse, "US", { decimals: 2 })}</TD>
                            <TD className="text-right">–</TD>
                            <TD className="text-right">–</TD>
                            <TD className="text-right">–</TD>
                            <TD className="text-right">–</TD>
                            <TD />
                          </TR>
                        ))
                      : null}
                    {rows.map((m) => {
                      const h = m.metrics.holdout ?? {};
                      const cv = m.metrics.cv ?? {};
                      const lift = m.metrics.lift_vs_baseline;
                      const ref = isLegacyMode ? LEGACY_BASELINES[1] : baseline?.metrics.holdout;
                      const rmseLift = lift?.rmse_pct ?? lift?.rmse_pct_change ?? (ref?.rmse && h.rmse && !m.is_baseline ? h.rmse / ref.rmse - 1 : undefined);
                      const isActive = m.id === active?.id;
                      return (
                        <TR key={m.id} className={cn("cursor-pointer hover:bg-ink/[0.04]", isActive && "bg-ink/[0.06]")} onClick={() => setSelected(m.id)} aria-selected={isActive}>
                          <TD>
                            <span className="flex flex-wrap items-center gap-1.5">
                              <span className="font-semibold">{m.name}</span>
                              {championLabel(m) ? <Tag tone={m.champion_gate?.status === "PROVISIONAL" ? "warn" : "mark"}>{championLabel(m)}</Tag> : null}
                              {m.status !== "CHAMPION" && ["EXCLUDED", "NOT_SELECTABLE"].includes(m.champion_gate?.status ?? "") ? (
                                <Tag tone="outline">Not eligible</Tag>
                              ) : null}
                              {m.is_baseline ? <Tag tone="outline">Baseline</Tag> : null}
                            </span>
                            <span className="fig text-[12px] text-muted">{m.version_tag}</span>
                          </TD>
                          <TD className="fig text-right font-semibold">{formatRatio(h.r2, 4)}</TD>
                          <TD className="fig text-right">{money(h.mae)}</TD>
                          <TD className="fig text-right">{money(h.rmse)}</TD>
                          <TD className="fig text-right">{h.tweedie_deviance === null ? "n/a" : formatRatio(h.tweedie_deviance, 3)}</TD>
                          <TD className="fig text-right">
                            {formatRatio(cv.r2_mean, 3)}
                            {cv.r2_std !== undefined ? <span className="text-[12px] text-muted"> ±{formatRatio(cv.r2_std, 3)}</span> : null}
                          </TD>
                          <TD className="fig text-right">{formatPercent(p90Coverage(m))}</TD>
                          <TD className={cn("fig text-right", rmseLift !== undefined && rmseLift < 0 && "font-semibold text-down")}>
                            {rmseLift !== undefined ? `${(rmseLift * 100).toFixed(1)}%` : "–"}
                          </TD>
                          <TD className="text-right">
                            {hasRole("ADMIN") && m.status !== "CHAMPION" ? (
                              <Button
                                size="sm"
                                variant="outline"
                                disabled={promote.isPending}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setPending(m);
                                  setReason("");
                                  promote.mutate({ id: m.id });
                                }}
                                data-testid={`promote-${m.algorithm}`}
                              >
                                Make champion
                              </Button>
                            ) : null}
                          </TD>
                        </TR>
                      );
                    })}
                  </TBody>
                </Table>
              </TableWrap>
              {promote.isError && gates && pending ? (
                <Note tone="warn" title={`${pending.name} did not pass the promotion checks`}>
                  <ul className="list-disc space-y-0.5 pl-4" data-testid="promotion-gates">
                    {gates.map((g) => (
                      <li key={g}>{g}</li>
                    ))}
                  </ul>
                  <form
                    className="mt-3 space-y-1.5"
                    onSubmit={(e) => {
                      e.preventDefault();
                      promote.mutate({ id: pending.id, force: true, reason });
                    }}
                  >
                    <Label>Reason for overriding (kept in the audit log)</Label>
                    <div className="flex gap-2">
                      <Input value={reason} onChange={(e) => setReason(e.target.value)} minLength={10} maxLength={1000} aria-label="Override reason" data-testid="promotion-reason" />
                      <Button type="submit" variant="outline" disabled={reason.trim().length < 10 || promote.isPending} data-testid="promotion-override">
                        Promote anyway
                      </Button>
                    </div>
                  </form>
                </Note>
              ) : promote.isError ? (
                <ErrorState error={promote.error} />
              ) : null}
              {promote.isSuccess ? (
                <Note tone="good" title="Champion changed">
                  New estimates use it straight away, with no downtime.
                </Note>
              ) : null}
            </Section>

            {active ? (
              <Section
                title={`Diagnostics: ${active.name}`}
                actions={
                  <span className="flex flex-wrap items-center gap-2 text-sm text-muted">
                    <ProvenanceBadge provenance={active.data_provenance} /> Trained {formatDate(active.trained_at)}
                  </span>
                }
              >
                <div className="grid gap-6 xl:grid-cols-2">
                  <Sheet>
                    <SheetHead title="Calibration by decile" description="If the model is calibrated, the two lines sit on top of each other." />
                    <div className="p-5">
                      <CalibrationChart model={active} market={market} />
                    </div>
                  </Sheet>
                  <Sheet>
                    <SheetHead title="Residuals" description={`Actual minus predicted on held-out rows, in ${config.currency}.`} />
                    <div className="p-5">
                      <ResidualChart model={active} market={market} />
                    </div>
                  </Sheet>
                </div>
              </Section>
            ) : null}
          </div>
        )}
      </RoleGate>
    </div>
  );
}
