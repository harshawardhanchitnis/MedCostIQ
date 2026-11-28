"use client";

import { Database, FlaskConical, Lock, RefreshCw, ShieldAlert, ShieldCheck, TriangleAlert } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Note, Sheet, Skeleton, Tag, type TagTone } from "@/components/ui/primitives";
import { ApiError } from "@/lib/api/client";
import type { Market, ParityStatus, Provenance, RiskTier, Role } from "@/lib/api/types";
import { useAuth } from "@/lib/auth";
import { formatCurrency, type MoneyOptions } from "@/lib/format";
import { DISCLAIMER, PROVENANCE_LABEL } from "@/lib/market";
import { useMarket, withMarket } from "@/lib/market-context";
import { cn } from "@/lib/utils";

export function Money({
  value,
  market,
  className,
  ...opts
}: { value: number | null | undefined; market?: Market; className?: string } & MoneyOptions) {
  const ctx = useMarket();
  const m = market ?? ctx.market;
  return <span className={cn("fig", className)}>{formatCurrency(value, m, opts)}</span>;
}

/** Full amount, plus the lakh/crore reading for large Indian figures. */
export function MoneyWithCompact({ value, market, className }: { value: number; market?: Market; className?: string }) {
  const ctx = useMarket();
  const m = market ?? ctx.market;
  return (
    <span className={cn("inline-flex flex-wrap items-baseline gap-x-3 gap-y-1", className)}>
      <span className="fig">{formatCurrency(value, m)}</span>
      {m === "IN" && Math.abs(value) >= 1e5 ? (
        <span className="fig text-[0.45em] font-semibold text-muted">{formatCurrency(value, m, { compact: true })}</span>
      ) : null}
    </span>
  );
}

export function ProvenanceBadge({ provenance, className }: { provenance: Provenance | string | undefined; className?: string }) {
  if (!provenance) return null;
  const meta = PROVENANCE_LABEL[provenance as Provenance] ?? { label: provenance, tone: "neutral" as const };
  const Icon = provenance === "CALIBRATED_FIXTURE" ? FlaskConical : Database;
  return (
    <Tag tone={meta.tone} className={className} title={`Data provenance: ${provenance}`}>
      <Icon aria-hidden />
      {meta.label}
    </Tag>
  );
}

const TIER_META: Record<RiskTier, { label: string; tone: TagTone }> = {
  LOW: { label: "Low risk", tone: "good" },
  MODERATE: { label: "Moderate risk", tone: "outline" },
  HIGH: { label: "High risk", tone: "warn" },
  CATASTROPHIC: { label: "Very high risk", tone: "bad" },
};

export function RiskTierBadge({ tier, className }: { tier: RiskTier | undefined; className?: string }) {
  if (!tier) return null;
  const m = TIER_META[tier] ?? { label: tier, tone: "neutral" as const };
  return (
    <Tag tone={m.tone} className={className} data-testid="risk-tier">
      {m.label}
    </Tag>
  );
}

export function ParityChip({ status }: { status: ParityStatus | string }) {
  const tone: TagTone = status === "PASS" ? "good" : status === "WARN" ? "warn" : status === "FAIL" ? "bad" : "neutral";
  const Icon = status === "PASS" ? ShieldCheck : status === "WARN" ? TriangleAlert : ShieldAlert;
  const label = status === "PASS" ? "Pass" : status === "WARN" ? "Watch" : status === "FAIL" ? "Fail" : status;
  return (
    <Tag tone={tone}>
      <Icon aria-hidden />
      {label}
    </Tag>
  );
}

export function Disclaimer({ className }: { className?: string; compact?: boolean }) {
  return (
    <p className={cn("max-w-[44rem] text-[13px] leading-relaxed text-muted", className)}>
      <span className="font-semibold text-ink-2">An estimate, not advice or a quote. </span>
      {DISCLAIMER}
    </p>
  );
}

export function ErrorState({ error, onRetry, className }: { error: unknown; onRetry?: () => void; className?: string }) {
  const msg = error instanceof Error ? error.message : "The request did not complete.";
  const network = error instanceof ApiError && error.isNetwork;
  return (
    <Note tone="bad" icon={<TriangleAlert />} title={network ? "Can't reach the MedCostIQ API" : "That didn't work"} className={className}>
      <p>{network ? "Check that the API container is running, then try again." : msg}</p>
      {onRetry ? (
        <Button size="sm" variant="outline" className="mt-2" onClick={onRetry}>
          <RefreshCw /> Try again
        </Button>
      ) : null}
    </Note>
  );
}

/** An empty area is an invitation to act: say what goes here and how to fill it. */
export function EmptyState({ icon, title, children, className }: { icon?: ReactNode; title: ReactNode; children?: ReactNode; className?: string }) {
  return (
    <div className={cn("flex gap-4 rounded-sheet border border-dashed border-rule-strong px-5 py-6", className)}>
      {icon ? <div className="mt-0.5 shrink-0 text-muted [&_svg]:size-6">{icon}</div> : null}
      <div className="min-w-0">
        <p className="font-display text-lg font-[650] [font-stretch:88%]">{title}</p>
        {children ? <div className="mt-1 max-w-[40rem] text-[15px] text-ink-2">{children}</div> : null}
      </div>
    </div>
  );
}

export function LoadingBlock({ rows = 3, className }: { rows?: number; className?: string }) {
  return (
    <div className={cn("space-y-3", className)} aria-busy="true" aria-live="polite">
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className={cn("h-9", i % 3 === 2 ? "w-2/3" : "w-full")} />
      ))}
    </div>
  );
}

const ROLE_COPY: Record<Role, string> = {
  MEMBER: "a MedCostIQ account",
  ACTUARY: "the Actuary or Admin role",
  ADMIN: "the Admin role",
};

/** Client-side role gate. The API enforces RBAC independently; this only explains and redirects. */
export function RoleGate({ min, children, feature }: { min: Role; children: ReactNode; feature: string }) {
  const { status, user, hasRole } = useAuth();
  const { market } = useMarket();
  if (status === "loading") return <LoadingBlock rows={4} />;
  if (status === "anonymous" || !user) {
    const next = typeof window !== "undefined" ? window.location.pathname : "/";
    return (
      <Sheet className="max-w-xl p-6" data-testid="auth-required">
        <Lock className="size-6 text-muted" aria-hidden />
        <h2 className="mt-3 text-[1.375rem] font-[650]">Sign in to use {feature}</h2>
        <p className="mt-1 text-[15px] text-ink-2">This needs {ROLE_COPY[min]}. The sign-in page lists demo accounts you can use.</p>
        <Button asChild className="mt-4">
          <Link href={withMarket(`/login?next=${encodeURIComponent(next)}`, market)}>Sign in</Link>
        </Button>
      </Sheet>
    );
  }
  if (!hasRole(min)) {
    return (
      <Sheet className="max-w-xl p-6" data-testid="forbidden">
        <ShieldAlert className="size-6 text-warn" aria-hidden />
        <h2 className="mt-3 text-[1.375rem] font-[650]">
          {feature.charAt(0).toUpperCase() + feature.slice(1)} needs {ROLE_COPY[min]}
        </h2>
        <p className="mt-1 text-[15px] text-ink-2">
          You&apos;re signed in as <span className="font-semibold">{user.email}</span> with the {user.role.toLowerCase()} role. Ask an
          administrator for access, or sign in with the matching demo account.
        </p>
      </Sheet>
    );
  }
  return <>{children}</>;
}
