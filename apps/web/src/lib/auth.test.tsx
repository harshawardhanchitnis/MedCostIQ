import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, getAccessToken, setAccessToken } from "./api/client";
import { AuthProvider, SESSION_HINT_COOKIE, hasSessionHint, roleAtLeast, useAuth } from "./auth";

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

const tokenBody = (token: string) => ({
  access_token: token,
  token_type: "bearer",
  expires_in: 900,
  user: { id: "u1", email: "actuary@medcostiq.dev", full_name: "Demo Actuary", role: "ACTUARY" },
});

function Who() {
  const { status, user, hasRole } = useAuth();
  return (
    <div>
      <p data-testid="status">{status}</p>
      <p data-testid="email">{user?.email ?? ""}</p>
      <p data-testid="can-batch">{String(hasRole("ACTUARY"))}</p>
      <p data-testid="can-admin">{String(hasRole("ADMIN"))}</p>
    </div>
  );
}

function setHint() {
  document.cookie = `${SESSION_HINT_COOKIE}=1; path=/`;
}

describe("AuthProvider", () => {
  beforeEach(() => {
    setAccessToken(null);
    document.cookie = `${SESSION_HINT_COOKIE}=; Max-Age=0; path=/`;
  });
  afterEach(() => vi.unstubAllGlobals());

  it("does not call /auth/refresh for a visitor without a session", async () => {
    const fetchMock = vi.fn(async () => json(401, { title: "Unauthorized", status: 401 }));
    vi.stubGlobal("fetch", fetchMock);
    render(
      <AuthProvider>
        <Who />
      </AuthProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("anonymous"));
    expect(fetchMock).not.toHaveBeenCalled();
    // a protected call that gets 401 does not trigger a refresh round trip either
    await expect(api("/scenarios")).rejects.toMatchObject({ status: 401 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("restores the session from the refresh cookie on load", async () => {
    setHint();
    const fetchMock = vi.fn(async (url: string) => {
      if (url.endsWith("/auth/refresh")) return json(200, tokenBody("tok-1"));
      return json(404, {});
    });
    vi.stubGlobal("fetch", fetchMock);
    render(
      <AuthProvider>
        <Who />
      </AuthProvider>,
    );
    expect(screen.getByTestId("status")).toHaveTextContent("loading");
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("authenticated"));
    expect(screen.getByTestId("email")).toHaveTextContent("actuary@medcostiq.dev");
    expect(screen.getByTestId("can-batch")).toHaveTextContent("true");
    expect(screen.getByTestId("can-admin")).toHaveTextContent("false");
    expect(getAccessToken()).toBe("tok-1");
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/v1/auth/refresh");
    expect(init.method).toBe("POST");
    expect(init.credentials).toBe("same-origin");
  });

  it("falls back to anonymous when there is no valid refresh cookie, and drops the stale hint", async () => {
    setHint();
    vi.stubGlobal("fetch", vi.fn(async () => json(401, { title: "Unauthorized", status: 401 })));
    render(
      <AuthProvider>
        <Who />
      </AuthProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("anonymous"));
    expect(getAccessToken()).toBeNull();
    expect(hasSessionHint()).toBe(false);
  });

  it("retries a request once with a refreshed token after a 401", async () => {
    setHint();
    let refreshed = false;
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/refresh")) {
        const first = !refreshed;
        refreshed = true;
        return first ? json(200, tokenBody("tok-initial")) : json(200, tokenBody("tok-fresh"));
      }
      const auth = (init?.headers as Record<string, string> | undefined)?.Authorization;
      return auth === "Bearer tok-fresh" ? json(200, { ok: true }) : json(401, { title: "expired" });
    });
    vi.stubGlobal("fetch", fetchMock);
    render(
      <AuthProvider>
        <Who />
      </AuthProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("authenticated"));
    await expect(api<{ ok: boolean }>("/scenarios")).resolves.toEqual({ ok: true });
    expect(getAccessToken()).toBe("tok-fresh");
  });
});

describe("roleAtLeast", () => {
  it("ranks MEMBER < ACTUARY < ADMIN", () => {
    expect(roleAtLeast("ADMIN", "ACTUARY")).toBe(true);
    expect(roleAtLeast("MEMBER", "ACTUARY")).toBe(false);
    expect(roleAtLeast(null, "MEMBER")).toBe(false);
  });
});
