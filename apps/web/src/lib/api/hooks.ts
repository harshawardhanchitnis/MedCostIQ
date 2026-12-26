"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { STATIC_MODES, MODES_BY_MARKET } from "../modes";
import { api, apiPath } from "./client";
import type {
  AuditLog,
  BatchJob,
  BatchLimits,
  CopilotResponse,
  CounterfactualResponse,
  DriftReport,
  FairnessAudit,
  FairnessRow,
  HouseholdMember,
  HouseholdResponse,
  Inputs,
  Market,
  ModeName,
  ModeSpec,
  ModelMetrics,
  ModelVersion,
  OptimizeRequest,
  OptimizeResponse,
  Paginated,
  PlanSummary,
  PredictionResult,
  PublicConfig,
  Procedure,
  Region,
  Role,
  RoomRentSimRequest,
  RoomRentSimResult,
  Scenario,
  User,
} from "./types";

/* ------------------------------------------------------------------ normalisers */

/** Accept either a bare array or a {items: [...]} page. */
export function asList<T>(r: T[] | Paginated<T> | { items?: T[] } | null | undefined): T[] {
  if (!r) return [];
  if (Array.isArray(r)) return r;
  return r.items ?? [];
}

type RawModelVersion = Omit<ModelVersion, "metrics"> & { metrics?: ModelMetrics; metrics_json?: ModelMetrics };

export function normaliseModel(m: RawModelVersion): ModelVersion {
  return { ...m, metrics: m.metrics ?? m.metrics_json ?? {} };
}

type RawFairness = Partial<FairnessAudit> & { groups?: FairnessRow[]; rows_json?: FairnessRow[]; results?: FairnessRow[] };

export function normaliseFairness(r: RawFairness): FairnessAudit {
  return {
    model_id: r.model_id,
    regime: r.regime ?? "NAIC",
    rows: r.rows ?? r.groups ?? r.results ?? r.rows_json ?? [],
    overall_status: r.overall_status,
    created_at: r.created_at,
  };
}

/* ------------------------------------------------------------------ meta */

/** Runtime flags from the API (e.g. whether this deployment has public demo accounts). Never baked into the bundle. */
export function usePublicConfig() {
  return useQuery({
    queryKey: ["public-config"],
    queryFn: () => api<PublicConfig>("/meta/config", { noRetry: true }),
    staleTime: 10 * 60_000,
    retry: 1,
  });
}

export function useModes(market: Market) {
  return useQuery({
    queryKey: ["modes", market],
    queryFn: () => api<ModeSpec[]>("/meta/modes", { query: { market } }),
    staleTime: 5 * 60_000,
    retry: 1,
    placeholderData: MODES_BY_MARKET[market].map((m) => STATIC_MODES[m]),
  });
}

/** Resolve one mode spec, preferring the live schema from the API. */
export function useModeSpec(market: Market, mode: ModeName) {
  const q = useModes(market);
  const live = q.data?.find((m) => m.mode === mode);
  return { spec: live ?? STATIC_MODES[mode], isLive: !q.isPlaceholderData && !!live, query: q };
}

/* ------------------------------------------------------------------ predictions */

export function useEstimate() {
  return useMutation({
    mutationFn: (body: { market: Market; mode: ModeName; inputs: Inputs; explain?: boolean; scenario_id?: string }) =>
      api<PredictionResult>("/predictions/estimate", { method: "POST", body: { explain: true, ...body } }),
  });
}

export function useCounterfactuals() {
  return useMutation({
    mutationFn: (body: {
      market: Market;
      mode: ModeName;
      inputs: Inputs;
      changes?: Array<{ key: string; label: string; overrides: Inputs }>;
    }) => api<CounterfactualResponse>("/predictions/counterfactuals", { method: "POST", body }),
  });
}

export function useHousehold() {
  return useMutation({
    mutationFn: (body: {
      market: Market;
      mode: ModeName;
      members: HouseholdMember[];
      plan_code?: string;
      n_draws?: number;
      seed?: number;
    }) => api<HouseholdResponse>("/predictions/household", { method: "POST", body }),
  });
}

/* ------------------------------------------------------------------ plans */

export function useRegions(market: Market) {
  return useQuery({
    queryKey: ["regions", market],
    queryFn: () => api<Region[]>("/plans/regions", { query: { market } }),
    staleTime: 10 * 60_000,
  });
}

export function usePlanSearch(params: Record<string, string | number | boolean | undefined>, enabled = true) {
  return useQuery({
    queryKey: ["plan-search", params],
    queryFn: () => api<PlanSummary[] | Paginated<PlanSummary>>("/plans/search", { query: params }).then(asList),
    enabled,
  });
}

export function useOptimize() {
  return useMutation({
    mutationFn: (body: OptimizeRequest) => api<OptimizeResponse>("/plans/optimize", { method: "POST", body }),
  });
}

export function useRoomRentSim() {
  return useMutation({
    mutationFn: (body: RoomRentSimRequest) =>
      api<RoomRentSimResult>("/plans/india/room-rent-sim", { method: "POST", body }),
  });
}

/** Server room-rent simulation for one request (the source of truth); keeps the last answer while a new one loads. */
export function useRoomRentSimulation(body: RoomRentSimRequest) {
  return useQuery({
    queryKey: ["room-rent-sim", body],
    queryFn: () => api<RoomRentSimResult>("/plans/india/room-rent-sim", { method: "POST", body }),
    placeholderData: keepPreviousData,
    staleTime: 10 * 60_000,
    retry: 1,
  });
}

export function useSpecialties(enabled = true) {
  return useQuery({
    queryKey: ["specialties"],
    queryFn: () => api<string[]>("/plans/india/specialties"),
    staleTime: 30 * 60_000,
    enabled,
  });
}

export function useProcedures(params: { q?: string; specialty?: string; city_tier?: string; limit?: number }, enabled = true) {
  return useQuery({
    queryKey: ["procedures", params],
    queryFn: () =>
      api<Procedure[] | Paginated<Procedure>>("/plans/india/procedures", { query: { limit: 25, ...params } }).then(asList),
    enabled,
  });
}

/* ------------------------------------------------------------------ scenarios */

export function useScenarios(enabled: boolean) {
  return useQuery({
    queryKey: ["scenarios"],
    queryFn: () => api<Scenario[] | Paginated<Scenario>>("/scenarios").then(asList),
    enabled,
  });
}

/** One page of saved scenarios for a market (the API caps a page at 100). */
export function useScenarioPage(enabled: boolean, market: Market, limit: number, offset: number) {
  return useQuery({
    queryKey: ["scenarios", "page", market, limit, offset],
    queryFn: () => api<Paginated<Scenario>>("/scenarios", { query: { market, limit, offset } }),
    placeholderData: keepPreviousData,
    enabled,
  });
}

export function useCreateScenario() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { name: string; market: Market; mode: ModeName; inputs: Inputs; members?: HouseholdMember[]; notes?: string }) =>
      api<Scenario>("/scenarios", { method: "POST", body }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["scenarios"] }),
  });
}

export function useDeleteScenario() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api<void>(apiPath`/scenarios/${id}`, { method: "DELETE" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["scenarios"] }),
  });
}

/* ------------------------------------------------------------------ batch */

export function useBatchJobs(market: Market, enabled: boolean) {
  return useQuery({
    queryKey: ["batch-jobs", market],
    queryFn: () => api<BatchJob[] | Paginated<BatchJob>>("/batch/jobs", { query: { market } }).then(asList),
    enabled,
  });
}

export function useBatchJob(id: string | null, poll: boolean) {
  return useQuery({
    queryKey: ["batch-job", id],
    queryFn: () => api<BatchJob>(apiPath`/batch/jobs/${id ?? ""}`),
    enabled: !!id,
    refetchInterval: poll ? 1500 : false,
  });
}

/** Upload limits from the API (the batch page must not hard-code them). */
export function useBatchLimits(enabled: boolean) {
  return useQuery({
    queryKey: ["batch-limits"],
    queryFn: () => api<BatchLimits>("/batch/limits"),
    staleTime: 30 * 60_000,
    enabled,
  });
}

export function useDeleteBatchJob() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api<void>(apiPath`/batch/jobs/${id}`, { method: "DELETE" }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["batch-jobs"] }),
  });
}

export function useCreateBatchJob() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (args: { file: File; market: Market; mode: ModeName }) => {
      const fd = new FormData();
      fd.append("file", args.file);
      fd.append("market", args.market);
      fd.append("mode", args.mode);
      return api<BatchJob>("/batch/jobs", { method: "POST", body: fd });
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["batch-jobs"] }),
  });
}

export function useStopLoss() {
  return useMutation({
    mutationFn: (args: { id: string; body: Record<string, number> }) =>
      api<Record<string, unknown>>(apiPath`/batch/jobs/${args.id}/stop-loss`, { method: "POST", body: args.body }),
  });
}

/* ------------------------------------------------------------------ models & governance */

export function useModels(market: Market, enabled = true) {
  return useQuery({
    queryKey: ["models", market],
    queryFn: () =>
      api<RawModelVersion[] | Paginated<RawModelVersion>>("/models", { query: { market } }).then((r) =>
        asList(r).map(normaliseModel),
      ),
    enabled,
  });
}

/** Full model version (GET /models/{id}) incl. calibration deciles and residual histogram. */
export function useModelDetail(id: string | null) {
  return useQuery({
    queryKey: ["model", id],
    queryFn: () => api<RawModelVersion>(apiPath`/models/${id ?? ""}`).then(normaliseModel),
    enabled: !!id,
  });
}

export function usePromoteModel() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (args: { id: string; force?: boolean; reason?: string }) =>
      api<ModelVersion>(apiPath`/models/${args.id}/promote`, {
        method: "POST",
        body: args.force ? { force: true, reason: args.reason } : {},
      }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["models"] });
      void qc.invalidateQueries({ queryKey: ["modes"] });
    },
  });
}

export function useFairness(modelId: string | null) {
  return useQuery({
    queryKey: ["fairness", modelId],
    queryFn: () => api<RawFairness>(apiPath`/governance/fairness/${modelId ?? ""}`).then(normaliseFairness),
    enabled: !!modelId,
  });
}

export function useDrift(modelId: string | null) {
  return useQuery({
    queryKey: ["drift", modelId],
    queryFn: async () => {
      try {
        return await api<DriftReport>(apiPath`/governance/drift/${modelId ?? ""}`);
      } catch (e) {
        if ((e as { status?: number }).status === 404) return null;
        throw e;
      }
    },
    enabled: !!modelId,
  });
}

export function useRunDrift() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (args: { modelId: string; source?: "live" | "batch_job" | "synthetic" | "reference"; batch_job_id?: string; synthetic_shift?: boolean; days?: number }) =>
      api<DriftReport>(apiPath`/governance/drift/${args.modelId}/run`, {
        method: "POST",
        body: { source: args.source, batch_job_id: args.batch_job_id, synthetic_shift: args.synthetic_shift, days: args.days },
      }),
    // a NO_DATA live check is not stored, so it must not replace the latest stored report
    onSuccess: (data, args) => {
      if (data.overall_status !== "NO_DATA") qc.setQueryData(["drift", args.modelId], data);
    },
  });
}

/* ------------------------------------------------------------------ copilot */

export function useCopilot() {
  return useMutation({
    mutationFn: (body: { market: Market; question: string; prediction_run_id?: string; context?: Record<string, unknown> }) =>
      api<CopilotResponse>("/copilot/explain", { method: "POST", body }),
  });
}

/* ------------------------------------------------------------------ admin */

export function useAdminUsers(q: string, enabled: boolean) {
  return useQuery({
    queryKey: ["admin-users", q],
    queryFn: () => api<User[] | Paginated<User>>("/admin/users", { query: { q } }).then(asList),
    enabled,
  });
}

export function useUpdateRole() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (args: { id: string; role: Role }) =>
      api<User>(apiPath`/admin/users/${args.id}/role`, { method: "PATCH", body: { role: args.role } }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["admin-users"] }),
  });
}

export function useUpdateStatus() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (args: { id: string; is_active: boolean }) =>
      api<User>(apiPath`/admin/users/${args.id}/status`, { method: "PATCH", body: { is_active: args.is_active } }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["admin-users"] }),
  });
}

/** Changes the signed-in user's password. The API then signs out every session of the user, this one included. */
export function useChangePassword() {
  return useMutation({
    mutationFn: (body: { current_password: string; new_password: string }) =>
      api<void>("/auth/change-password", { method: "POST", body }),
  });
}

export function useAuditLogs(params: { q?: string; limit: number; offset: number }, enabled: boolean) {
  return useQuery({
    queryKey: ["audit-logs", params],
    queryFn: async () => {
      const r = await api<AuditLog[] | Paginated<AuditLog>>("/admin/audit-logs", { query: params });
      if (Array.isArray(r)) return { items: r, total: r.length };
      return { items: r.items ?? [], total: r.total ?? r.items?.length ?? 0 };
    },
    enabled,
  });
}
