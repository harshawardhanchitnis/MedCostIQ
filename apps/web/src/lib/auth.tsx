"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ApiError, api, loginRequest, logoutRequest, refreshRequest, setAccessToken, setRefreshHandler } from "./api/client";
import type { Role, TokenResponse, User } from "./api/types";

type AuthStatus = "loading" | "authenticated" | "anonymous";

interface AuthContextValue {
  status: AuthStatus;
  user: User | null;
  login: (email: string, password: string) => Promise<User>;
  register: (email: string, password: string, fullName?: string, preferredMarket?: "US" | "IN") => Promise<User>;
  logout: () => Promise<void>;
  hasRole: (min: Role) => boolean;
}

const ROLE_RANK: Record<Role, number> = { MEMBER: 1, ACTUARY: 2, ADMIN: 3 };

export function roleAtLeast(role: Role | undefined | null, min: Role): boolean {
  if (!role) return false;
  return ROLE_RANK[role] >= ROLE_RANK[min];
}

const AuthContext = createContext<AuthContextValue | null>(null);

/** Non-HttpOnly hint the API sets next to the (HttpOnly) refresh cookie. No hint => no session to restore. */
export const SESSION_HINT_COOKIE = "mciq_session";

export function hasSessionHint(): boolean {
  if (typeof document === "undefined") return false;
  return document.cookie.split(";").some((c) => c.trim().startsWith(`${SESSION_HINT_COOKIE}=`));
}

function clearSessionHint(): void {
  if (typeof document !== "undefined") document.cookie = `${SESSION_HINT_COOKIE}=; Max-Age=0; path=/; SameSite=Lax`;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [user, setUser] = useState<User | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const apply = useCallback((tok: TokenResponse | null) => {
    if (timer.current) clearTimeout(timer.current);
    if (!tok) {
      setAccessToken(null);
      setUser(null);
      setStatus("anonymous");
      return;
    }
    setAccessToken(tok.access_token);
    setUser(tok.user);
    setStatus("authenticated");
    // Refresh one minute before the 15-minute access token expires.
    const ms = Math.max(30, (tok.expires_in ?? 900) - 60) * 1000;
    timer.current = setTimeout(() => {
      refreshRequest()
        .then(apply)
        .catch(() => apply(null));
    }, ms);
  }, []);

  const refresh = useCallback(async (): Promise<string | null> => {
    // Anonymous visitors have no refresh cookie: skip the round trip (and the 401 it would log on every page load).
    if (!hasSessionHint()) {
      apply(null);
      return null;
    }
    try {
      const tok = await refreshRequest();
      apply(tok);
      return tok.access_token;
    } catch (e) {
      // the session is gone (expired, revoked or reused): stop trying on every page load. Keep the hint when the API
      // was merely unreachable.
      if (e instanceof ApiError && e.status === 401) clearSessionHint();
      apply(null);
      return null;
    }
  }, [apply]);

  useEffect(() => {
    setRefreshHandler(refresh);
    void refresh();
    return () => {
      setRefreshHandler(null);
      if (timer.current) clearTimeout(timer.current);
    };
  }, [refresh]);

  const login = useCallback(
    async (email: string, password: string) => {
      const tok = await loginRequest(email, password);
      apply(tok);
      return tok.user;
    },
    [apply],
  );

  const register = useCallback(
    async (email: string, password: string, fullName?: string, preferredMarket: "US" | "IN" = "US") => {
      await api<User>("/auth/register", {
        method: "POST",
        body: { email, password, full_name: fullName || null, preferred_market: preferredMarket },
        noRetry: true,
      });
      return login(email, password);
    },
    [login],
  );

  const logout = useCallback(async () => {
    try {
      await logoutRequest();
    } finally {
      apply(null);
    }
  }, [apply]);

  const value = useMemo<AuthContextValue>(
    () => ({ status, user, login, register, logout, hasRole: (min: Role) => roleAtLeast(user?.role, min) }),
    [status, user, login, register, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
