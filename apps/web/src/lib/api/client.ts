import type { ProblemDetail, TokenResponse } from "./types";

/** All API calls are same-origin; Next.js rewrites /api/v1/* to the FastAPI service. */
export const API_BASE = "/api/v1";

export class ApiError extends Error {
  readonly status: number;
  readonly problem: ProblemDetail | null;

  constructor(status: number, message: string, problem: ProblemDetail | null = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.problem = problem;
  }

  /** True when the API could not be reached at all (or the same-origin proxy could not reach it). */
  get isNetwork(): boolean {
    return this.status === 0 || (this.problem === null && [500, 502, 503, 504].includes(this.status));
  }
}

/* ---------------------------------------------------------------- token store (memory only) */

let accessToken: string | null = null;
let refreshHandler: (() => Promise<string | null>) | null = null;
let inflightRefresh: Promise<string | null> | null = null;

export function setAccessToken(token: string | null): void {
  accessToken = token;
}

export function getAccessToken(): string | null {
  return accessToken;
}

/** The AuthProvider registers how to refresh; the client calls it once on a 401. */
export function setRefreshHandler(fn: (() => Promise<string | null>) | null): void {
  refreshHandler = fn;
}

async function refreshOnce(): Promise<string | null> {
  if (!refreshHandler) return null;
  inflightRefresh ??= refreshHandler().finally(() => {
    inflightRefresh = null;
  });
  return inflightRefresh;
}

/* ---------------------------------------------------------------- request helpers */

export interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  query?: Record<string, string | number | boolean | null | undefined>;
  /** Skip the retry-on-401 refresh dance (used by the auth endpoints themselves). */
  noRetry?: boolean;
  signal?: AbortSignal;
  headers?: Record<string, string>;
}

/** Builds an API path, percent-encoding every interpolated value so an id can never add segments, a query or a
 * fragment: apiPath`/scenarios/${id}/report.pdf`. */
export function apiPath(strings: TemplateStringsArray, ...values: Array<string | number>): string {
  return strings.reduce((out, s, i) => out + s + (i < values.length ? encodeURIComponent(String(values[i])) : ""), "");
}

/** The same-origin URL for an API path. Only paths under {@link API_BASE} are accepted: an absolute, protocol-relative
 * or backslashed URL throws, so the bearer token that {@link rawFetch} attaches can never be sent to another host. */
export function buildUrl(path: string, query?: RequestOptions["query"]): string {
  if (!path.startsWith("/") || path.startsWith("//") || /[\\\u0000-\u001f]/.test(path)) {
    throw new Error(`Refusing a non-API URL: ${path.slice(0, 40)}`);
  }
  const url = path === API_BASE || path.startsWith(`${API_BASE}/`) ? path : `${API_BASE}${path}`;
  if (!query) return url;
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null || v === "") continue;
    qs.set(k, String(v));
  }
  const s = qs.toString();
  return s ? `${url}${url.includes("?") ? "&" : "?"}${s}` : url;
}

export function problemMessage(problem: ProblemDetail | null, fallback: string): string {
  if (!problem) return fallback;
  const fieldErrors = problem.errors
    ?.map((e) => {
      const field = e.field ?? e.loc?.filter((x) => x !== "body").join(".");
      const msg = e.msg ?? e.message;
      return field && msg ? `${field}: ${msg}` : msg;
    })
    .filter(Boolean);
  if (fieldErrors && fieldErrors.length > 0) return fieldErrors.join("; ");
  return problem.detail ?? problem.title ?? fallback;
}

async function parseError(res: Response): Promise<ApiError> {
  let problem: ProblemDetail | null = null;
  try {
    const ct = res.headers.get("content-type") ?? "";
    if (ct.includes("json")) {
      const raw = (await res.json()) as ProblemDetail & { detail?: unknown };
      // FastAPI default 422 uses {detail: [...]}; normalise to problem.errors
      if (Array.isArray(raw.detail)) {
        problem = { ...raw, detail: undefined, errors: raw.detail as ProblemDetail["errors"] };
      } else {
        problem = raw;
      }
    }
  } catch {
    problem = null;
  }
  const fallback =
    res.status === 429
      ? "Too many requests. Please slow down."
      : !problem && res.status >= 500
        ? `The MedCostIQ API is unavailable (HTTP ${res.status}). Is the backend running?`
        : `Request failed (${res.status})`;
  return new ApiError(res.status, problemMessage(problem, fallback), problem);
}

export async function rawFetch(path: string, opts: RequestOptions = {}): Promise<Response> {
  const headers: Record<string, string> = { Accept: "application/json", ...opts.headers };
  let body: BodyInit | undefined;
  if (opts.body instanceof FormData) {
    body = opts.body;
  } else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  const url = buildUrl(path, opts.query); // throws for a non-API URL before any token is attached
  const doFetch = (token: string | null) =>
    fetch(url, {
      method: opts.method ?? (body ? "POST" : "GET"),
      headers: token ? { ...headers, Authorization: `Bearer ${token}` } : headers,
      body,
      credentials: "same-origin",
      signal: opts.signal,
    });

  let res: Response;
  try {
    res = await doFetch(accessToken);
  } catch (err) {
    if ((err as Error).name === "AbortError") throw err;
    throw new ApiError(0, "Cannot reach the MedCostIQ API. Is the backend running?");
  }
  if (res.status === 401 && !opts.noRetry) {
    const fresh = await refreshOnce();
    if (fresh) res = await doFetch(fresh);
  }
  return res;
}

export async function api<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const res = await rawFetch(path, opts);
  if (!res.ok) throw await parseError(res);
  if (res.status === 204) return undefined as T;
  const ct = res.headers.get("content-type") ?? "";
  if (!ct.includes("json")) return (await res.text()) as T;
  return (await res.json()) as T;
}

/** Fetch a binary resource (PDF / CSV) with auth and trigger a browser download. */
export async function downloadFile(path: string, filename: string): Promise<void> {
  const res = await rawFetch(path, { headers: { Accept: "*/*" } });
  if (!res.ok) throw await parseError(res);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function fetchText(path: string): Promise<string> {
  const res = await rawFetch(path, { headers: { Accept: "text/csv,*/*" } });
  if (!res.ok) throw await parseError(res);
  return res.text();
}

/* ---------------------------------------------------------------- auth endpoints */

export async function loginRequest(email: string, password: string): Promise<TokenResponse> {
  return api<TokenResponse>("/auth/login", { method: "POST", body: { email, password }, noRetry: true });
}

let inflightRefreshRequest: Promise<TokenResponse> | null = null;

/**
 * Single-flight: the mount-time session restore, the pre-expiry timer and the retry-on-401 path can fire at the
 * same moment; sending the rotating refresh cookie twice would look like token theft to the server.
 */
export async function refreshRequest(): Promise<TokenResponse> {
  inflightRefreshRequest ??= api<TokenResponse>("/auth/refresh", { method: "POST", noRetry: true }).finally(() => {
    inflightRefreshRequest = null;
  });
  return inflightRefreshRequest;
}

export async function logoutRequest(): Promise<void> {
  await api<void>("/auth/logout", { method: "POST", noRetry: true });
}

/* ---------------------------------------------------------------- server-sent events over fetch */

export interface SSEEvent {
  event: string;
  data: string;
}

/**
 * Parse an SSE byte stream. We use fetch + ReadableStream rather than `EventSource` so the bearer
 * token travels in the Authorization header instead of the URL (keeps tokens out of logs).
 */
export function parseSSEChunk(buffer: string): { events: SSEEvent[]; rest: string } {
  const events: SSEEvent[] = [];
  const normalised = buffer.replace(/\r\n/g, "\n");
  const blocks = normalised.split("\n\n");
  const rest = blocks.pop() ?? "";
  for (const block of blocks) {
    let event = "message";
    const data: string[] = [];
    for (const line of block.split("\n")) {
      if (line.startsWith(":")) continue;
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
    }
    if (data.length > 0 || event !== "message") events.push({ event, data: data.join("\n") });
  }
  return { events, rest };
}

export async function streamSSE(
  path: string,
  onEvent: (e: SSEEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await rawFetch(path, { headers: { Accept: "text/event-stream" }, signal });
  if (!res.ok || !res.body) throw await parseError(res);
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const { events, rest } = parseSSEChunk(buffer);
    buffer = rest;
    events.forEach(onEvent);
  }
  if (buffer.trim()) parseSSEChunk(`${buffer}\n\n`).events.forEach(onEvent);
}
