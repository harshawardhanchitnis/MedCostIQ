"use client";

import { KeyRound, LogIn, LogOut, Menu, MessageSquareText, Moon, Sun } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type ReactNode } from "react";
import { Disclaimer } from "@/components/common";
import { CopilotDrawer } from "@/components/copilot/copilot-drawer";
import { Button } from "@/components/ui/button";
import { Tag } from "@/components/ui/primitives";
import { Dialog, DialogContent } from "@/components/ui/radix";
import type { Role } from "@/lib/api/types";
import { useAuth } from "@/lib/auth";
import { CopilotUiProvider, useCopilotUi } from "@/lib/copilot-context";
import { MARKETS } from "@/lib/market";
import { useMarket, withMarket } from "@/lib/market-context";
import { useTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";
import { MarketSwitcher } from "./market-switcher";

interface NavItem {
  href: string;
  label: string;
}

interface NavGroup {
  title: string;
  min?: Role;
  items: NavItem[];
}

export const NAV_GROUPS: NavGroup[] = [
  {
    title: "Your costs",
    items: [
      { href: "/estimator", label: "Estimate" },
      { href: "/simulator", label: "What-if" },
      { href: "/plans", label: "Compare plans" },
      { href: "/scenarios", label: "Household & saved" },
    ],
  },
  {
    title: "Workbench",
    min: "ACTUARY",
    items: [
      { href: "/workbench/batch", label: "Group pricing" },
      { href: "/workbench/models", label: "Models" },
      { href: "/workbench/governance", label: "Fairness & drift" },
    ],
  },
  { title: "Administration", min: "ADMIN", items: [{ href: "/admin", label: "Users & audit log" }] },
];

function Wordmark({ className }: { className?: string }) {
  const { market } = useMarket();
  return (
    <Link
      href={withMarket("/", market)}
      aria-label="MedCostIQ home"
      className={cn("font-display text-[1.35rem] font-[760] leading-none tracking-[-0.01em] [font-stretch:80%]", className)}
    >
      MedCostIQ
    </Link>
  );
}

function NavList({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  const { market } = useMarket();
  const { hasRole } = useAuth();
  return (
    <nav aria-label="Primary" className="space-y-6">
      {NAV_GROUPS.filter((g) => !g.min || hasRole(g.min)).map((g) => (
        <div key={g.title}>
          <p className="px-3 pb-1.5 text-[13px] text-muted">{g.title}</p>
          <ul className="space-y-px">
            {g.items.map((n) => {
              const active = pathname === n.href || pathname.startsWith(`${n.href}/`);
              return (
                <li key={n.href}>
                  <Link
                    href={withMarket(n.href, market)}
                    onClick={onNavigate}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "flex rounded-control px-3 py-[7px] text-[15px] transition-colors",
                      active ? "font-semibold text-ink" : "text-ink-2 hover:bg-ink/[0.06] hover:text-ink",
                    )}
                  >
                    <span className={cn(active && "marked")}>{n.label}</span>
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );
}

function ThemeToggle({ withLabel = false }: { withLabel?: boolean }) {
  const { theme, toggle } = useTheme();
  const label = theme === "dark" ? "Use light theme" : "Use dark theme";
  return (
    <Button variant="ghost" size={withLabel ? "sm" : "icon"} onClick={toggle} aria-label={label} title={label}>
      {theme === "dark" ? <Sun /> : <Moon />}
      {withLabel ? (theme === "dark" ? "Light theme" : "Dark theme") : null}
    </Button>
  );
}

function AskButton({ onBeforeOpen, className }: { onBeforeOpen?: () => void; className?: string }) {
  const copilot = useCopilotUi();
  if (!copilot.available) return null;
  return (
    <Button
      variant="outline"
      className={cn("w-full justify-start", className)}
      onClick={() => {
        onBeforeOpen?.();
        copilot.setOpen(true);
      }}
      data-testid="copilot-open"
    >
      <MessageSquareText /> Ask about my numbers
    </Button>
  );
}

const ROLE_LABEL: Record<Role, string> = { MEMBER: "Member", ACTUARY: "Actuary", ADMIN: "Admin" };

function Account({ layout }: { layout: "rail" | "bar" }) {
  const { status, user, logout } = useAuth();
  const { market } = useMarket();
  if (status === "loading") return <div className={cn("animate-pulse rounded-control bg-ink/[0.07]", layout === "rail" ? "h-12" : "size-9")} />;
  if (!user)
    return layout === "rail" ? (
      <Button asChild variant="secondary" className="w-full" data-testid="nav-login">
        <Link href={withMarket("/login", market)}>
          <LogIn /> Sign in
        </Link>
      </Button>
    ) : (
      <Button asChild variant="ghost" size="sm" data-testid="nav-login">
        <Link href={withMarket("/login", market)}>Sign in</Link>
      </Button>
    );
  const account = (
    <Button asChild size="icon" variant="ghost" data-testid="nav-account">
      <Link href={withMarket("/account", market)} aria-label="Your account and password" title="Your account and password">
        <KeyRound />
      </Link>
    </Button>
  );
  if (layout === "bar")
    return (
      <div className="flex items-center">
        {account}
        <Button size="icon" variant="ghost" onClick={() => void logout()} aria-label={`Sign out ${user.email}`} data-testid="nav-logout">
          <LogOut />
        </Button>
      </div>
    );
  return (
    <div className="flex items-center gap-2" data-testid="nav-user">
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-semibold">{user.full_name || user.email}</p>
        <p className="flex items-center gap-1.5 text-[13px] text-muted">
          <Tag tone={user.role === "MEMBER" ? "neutral" : "ink"}>{ROLE_LABEL[user.role]}</Tag>
          <span className="truncate">{user.full_name ? user.email : null}</span>
        </p>
      </div>
      {account}
      <Button size="icon" variant="ghost" onClick={() => void logout()} aria-label="Sign out" title="Sign out" data-testid="nav-logout">
        <LogOut />
      </Button>
    </div>
  );
}

function Rail() {
  return (
    <aside className="sticky top-0 hidden h-dvh flex-col gap-7 overflow-y-auto border-r border-rule bg-sheet px-4 pb-5 pt-6 xl:flex">
      <Wordmark className="px-3" />
      <MarketSwitcher variant="rail" />
      <NavList />
      <div className="mt-auto space-y-3">
        <AskButton />
        <div className="border-t border-rule pt-3">
          <Account layout="rail" />
        </div>
        <ThemeToggle withLabel />
      </div>
    </aside>
  );
}

/** Consumer links inline in the top bar on mid-size screens (the menu still holds everything). */
function BarLinks() {
  const pathname = usePathname();
  const { market } = useMarket();
  return (
    <nav aria-label="Your costs" className="hidden items-center gap-1 lg:flex">
      {NAV_GROUPS[0]!.items.map((n) => {
        const active = pathname === n.href || pathname.startsWith(`${n.href}/`);
        return (
          <Link
            key={n.href}
            href={withMarket(n.href, market)}
            aria-current={active ? "page" : undefined}
            className={cn("rounded-control px-2.5 py-1.5 text-[15px]", active ? "font-semibold" : "text-ink-2 hover:bg-ink/[0.06] hover:text-ink")}
          >
            <span className={cn(active && "marked")}>{n.label}</span>
          </Link>
        );
      })}
    </nav>
  );
}

function MobileBar() {
  const [open, setOpen] = useState(false);
  return (
    <div className="sticky top-0 z-40 flex h-14 items-center gap-2 border-b border-rule bg-sheet/95 px-3 backdrop-blur sm:px-5 xl:hidden">
      <Wordmark className="pl-1 pr-3 text-[1.2rem]" />
      <BarLinks />
      <MarketSwitcher className="ml-auto" />
      <Account layout="bar" />
      <Button variant="ghost" size="icon" aria-label="Open menu" onClick={() => setOpen(true)}>
        <Menu />
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent title="MedCostIQ" side="left" className="max-w-[20rem] sm:max-w-[20rem]">
          <NavList onNavigate={() => setOpen(false)} />
          <div className="mt-auto space-y-3 border-t border-rule pt-4">
            <AskButton onBeforeOpen={() => setOpen(false)} />
            <ThemeToggle withLabel />
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function Colophon() {
  const { market } = useMarket();
  const cfg = MARKETS[market];
  return (
    <footer className="mx-auto w-full max-w-[1240px] px-4 pb-10 sm:px-8 lg:px-10">
      <div className="grid gap-6 border-t border-rule pt-6 text-[13px] text-muted md:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
        <div className="space-y-2">
          <Disclaimer />
          <p>
            {cfg.label} estimates follow the {cfg.regulatorLong}. The USA and India use separate data, models and plan rules, and amounts are
            never converted between currencies. MIT licensed.
          </p>
        </div>
        <div>
          <p className="font-semibold text-ink-2">Where the {cfg.label} numbers come from</p>
          <ul className="mt-1.5 space-y-1">
            {cfg.sources.map((s) => (
              <li key={s.name}>
                <a href={s.href} target="_blank" rel="noreferrer noopener" className="text-ink-2 underline decoration-rule-strong underline-offset-2 hover:text-ink">
                  {s.name}
                </a>
                , {s.detail.charAt(0).toLowerCase() + s.detail.slice(1)}
              </li>
            ))}
          </ul>
        </div>
      </div>
    </footer>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  return (
    <CopilotUiProvider>
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-[60] focus:rounded-control focus:bg-ink focus:px-3 focus:py-2 focus:text-on-ink"
      >
        Skip to content
      </a>
      <div className="xl:grid xl:grid-cols-[268px_minmax(0,1fr)]">
        <Rail />
        <MobileBar />
        <div className="flex min-h-dvh min-w-0 flex-col">
          <main id="main" className="mx-auto w-full max-w-[1240px] flex-1 px-4 py-8 sm:px-8 lg:px-10 lg:py-11">
            {children}
          </main>
          <Colophon />
        </div>
      </div>
      <CopilotDrawer />
    </CopilotUiProvider>
  );
}
