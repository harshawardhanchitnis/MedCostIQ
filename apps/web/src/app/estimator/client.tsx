"use client";

import { FileDown, Save, Stethoscope } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { EmptyState, ErrorState, ProvenanceBadge } from "@/components/common";
import { ModeForm, normaliseInputs } from "@/components/estimator/mode-form";
import { ProcedureModal } from "@/components/estimator/procedure-modal";
import { ResultPanel } from "@/components/estimator/result-panel";
import { Button } from "@/components/ui/button";
import { Input, Note, PageHeader, Sheet, Skeleton, Tag } from "@/components/ui/primitives";
import { Segmented } from "@/components/ui/radix";
import { apiPath, downloadFile } from "@/lib/api/client";
import { useCreateScenario, useEstimate, useModeSpec } from "@/lib/api/hooks";
import type { Inputs, ModeName } from "@/lib/api/types";
import { useAuth } from "@/lib/auth";
import { useInsights } from "@/lib/insights";
import { useMarket, withMarket } from "@/lib/market-context";
import { MODE_LABEL, MODES_BY_MARKET, STATIC_MODES, defaultInputs } from "@/lib/modes";

export function EstimatorClient() {
  const { market, config } = useMarket();
  const { status } = useAuth();
  const insights = useInsights();
  const [mode, setMode] = useState<ModeName>(config.clinicalMode);
  const [inputsByMode, setInputsByMode] = useState<Partial<Record<ModeName, Inputs>>>({});
  const [scenarioName, setScenarioName] = useState("");
  const [savedId, setSavedId] = useState<string | null>(null);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const estimate = useEstimate();
  const save = useCreateScenario();
  const { spec, isLive } = useModeSpec(market, mode);
  const autoRan = useRef<string | null>(null);

  // Keep the selected mode inside the active market.
  useEffect(() => {
    if (!MODES_BY_MARKET[market].includes(mode)) setMode(config.clinicalMode);
  }, [market, mode, config.clinicalMode]);

  const inputs = inputsByMode[mode] ?? defaultInputs(STATIC_MODES[mode]);
  const result = estimate.data && estimate.data.mode === mode && estimate.data.market === market ? estimate.data : null;

  const run = (values: Inputs) => {
    const clean = normaliseInputs(spec, values);
    setInputsByMode((s) => ({ ...s, [mode]: clean }));
    setSavedId(null);
    estimate.mutate(
      { market, mode, inputs: clean, explain: true },
      { onSuccess: (r) => insights.setEstimate(market, r) },
    );
  };

  // Run once per mode with defaults so the page never opens empty.
  useEffect(() => {
    if (!MODES_BY_MARKET[market].includes(mode) || autoRan.current === mode) return;
    autoRan.current = mode;
    run(inputs);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- intentionally once per mode
  }, [mode, market]);

  const onSave = () => {
    if (!result) return;
    save.mutate(
      {
        name: scenarioName.trim() || `${MODE_LABEL[mode].short}, ${new Date().toLocaleDateString("en-GB")}`,
        market,
        mode,
        inputs: result.inputs,
      },
      { onSuccess: (s) => setSavedId(s.id) },
    );
  };

  const onPdf = async () => {
    if (!savedId) return;
    setPdfError(null);
    try {
      await downloadFile(apiPath`/scenarios/${savedId}/report.pdf`, `medcostiq-${market}-${mode}.pdf`);
    } catch (e) {
      setPdfError((e as Error).message);
    }
  };

  return (
    <div>
      <PageHeader
        title="Estimate next year's medical costs"
        description={
          market === "US"
            ? "Answer a few questions about your health. You get an average yearly cost in dollars, a likely range, and the factors behind it."
            : "Answer a few questions about your health. You get an average yearly cost in rupees, a likely range, and the factors behind it."
        }
        actions={market === "IN" ? <ProcedureModal /> : null}
      />

      <div className="mb-8 space-y-2">
        <Segmented
          ariaLabel="Estimate type"
          value={mode}
          onChange={(m) => setMode(m)}
          options={MODES_BY_MARKET[market].map((m) => ({ value: m, label: MODE_LABEL[m].short, testId: `mode-${m}` }))}
        />
        <p className="flex flex-wrap items-center gap-2 text-sm text-muted">
          {MODE_LABEL[mode].detail}
          {spec.champion ? <ProvenanceBadge provenance={spec.champion.data_provenance} /> : null}
          {!isLive ? <Tag tone="warn">Offline: using the bundled question list</Tag> : null}
        </p>
      </div>

      <div className="grid gap-10 lg:grid-cols-[minmax(0,21rem)_minmax(0,1fr)] xl:grid-cols-[minmax(0,23rem)_minmax(0,1fr)]">
        <section aria-labelledby="details-h" className="h-fit">
          <h2 id="details-h" className="mb-6 text-[1.375rem] font-[650]">
            Your details
          </h2>
          <ModeForm key={`${market}-${mode}`} spec={spec} defaultValues={inputs} onSubmit={run} submitting={estimate.isPending} />
        </section>

        <div className="min-w-0 space-y-5">
          {estimate.isError ? <ErrorState error={estimate.error} onRetry={() => run(inputs)} /> : null}
          {result ? (
            <ResultPanel
              result={result}
              spec={spec}
              actions={
                status === "authenticated" ? (
                  <>
                    <Input
                      value={scenarioName}
                      onChange={(e) => setScenarioName(e.target.value)}
                      placeholder="Name this estimate (optional)"
                      aria-label="Estimate name"
                      className="sm:max-w-72"
                    />
                    <Button onClick={onSave} disabled={save.isPending || !!savedId} data-testid="save-scenario">
                      <Save /> {savedId ? "Saved" : save.isPending ? "Saving…" : "Save estimate"}
                    </Button>
                    <Button onClick={() => void onPdf()} disabled={!savedId} variant="outline" data-testid="export-pdf" title={savedId ? undefined : "Save the estimate first"}>
                      <FileDown /> Download PDF
                    </Button>
                  </>
                ) : (
                  <p className="text-sm text-ink-2">
                    <Link className="font-semibold underline decoration-rule-strong underline-offset-4 hover:decoration-ink" href={withMarket("/login?next=/estimator", market)}>
                      Sign in
                    </Link>{" "}
                    to save this estimate and download it as a PDF.
                  </p>
                )
              }
            />
          ) : estimate.isPending ? (
            <Sheet className="space-y-4 p-7" aria-busy="true">
              <Skeleton className="h-5 w-56" />
              <Skeleton className="h-16 w-72" />
              <Skeleton className="h-12 w-full" />
              <Skeleton className="h-40 w-full" />
            </Sheet>
          ) : (
            <EmptyState icon={<Stethoscope />} title="Fill in your details to see an estimate">
              You&apos;ll get an average yearly cost, the range most years fall in, and a line-by-line explanation.
            </EmptyState>
          )}
          {save.isError ? <ErrorState error={save.error} /> : null}
          {pdfError ? (
            <Note tone="bad" title="The PDF didn't download">
              {pdfError}
            </Note>
          ) : null}
        </div>
      </div>
    </div>
  );
}
