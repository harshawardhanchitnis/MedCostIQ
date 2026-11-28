"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Field, Input, Note, Sheet } from "@/components/ui/primitives";
import type { Role } from "@/lib/api/types";
import { useAuth } from "@/lib/auth";
import { useMarket, withMarket } from "@/lib/market-context";

export const DEMO_PASSWORD = "MedCostIQ!2026";

export const DEMO_ACCOUNTS: Array<{ role: Role; email: string; title: string; blurb: string }> = [
  { role: "MEMBER", email: "member@medcostiq.dev", title: "Member", blurb: "Estimates, what-if, plan comparison, household and saved estimates." },
  { role: "ACTUARY", email: "actuary@medcostiq.dev", title: "Actuary", blurb: "Everything above, plus group pricing, the model registry and fairness checks." },
  { role: "ADMIN", email: "admin@medcostiq.dev", title: "Admin", blurb: "Everything above, plus promoting models, changing roles and the audit log." },
];

const loginSchema = z.object({
  email: z.email("Enter an email address like name@example.com"),
  password: z.string().min(1, "Enter your password"),
});

const registerSchema = z
  .object({
    full_name: z.string().max(120).optional(),
    email: z.email("Enter an email address like name@example.com"),
    password: z
      .string()
      .min(10, "Use at least 10 characters")
      .regex(/[A-Za-z]/, "Include at least one letter")
      .regex(/\d/, "Include at least one number"),
    confirm: z.string(),
  })
  .refine((v) => v.password === v.confirm, { path: ["confirm"], message: "The two passwords don't match" });

function nextPath(): string {
  if (typeof window === "undefined") return "/estimator";
  const n = new URLSearchParams(window.location.search).get("next");
  // Only allow same-site relative redirects.
  return n && n.startsWith("/") && !n.startsWith("//") ? n : "/estimator";
}

function AuthLayout({ title, intro, form, aside }: { title: string; intro: ReactNode; form: ReactNode; aside: ReactNode }) {
  return (
    <div className="grid gap-10 lg:grid-cols-[minmax(0,28rem)_minmax(0,1fr)] lg:gap-16">
      <div>
        <h1 className="text-[2.2rem] font-[680] sm:text-[2.6rem]">{title}</h1>
        <p className="mb-7 mt-2 text-[17px] text-ink-2">{intro}</p>
        <Sheet className="p-5 sm:p-6">{form}</Sheet>
      </div>
      <div className="lg:pt-24">{aside}</div>
    </div>
  );
}

export function DemoAccounts({ onPick, action = "Fill in" }: { onPick: (email: string) => void; action?: string }) {
  return (
    <div>
      <h2 className="text-[1.375rem] font-[650]">Try a demo account</h2>
      <p className="mt-1 max-w-[32rem] text-sm text-muted">
        These exist only in development builds. Each one shows what a different role can do. All use the password{" "}
        <code className="fig rounded-tag bg-ink/[0.07] px-1.5 py-0.5 text-ink">{DEMO_PASSWORD}</code>.
      </p>
      <ul className="mt-5 border-t-2 border-ink">
        {DEMO_ACCOUNTS.map((a) => (
          <li key={a.role} className="border-b border-rule">
            <button
              type="button"
              onClick={() => onPick(a.email)}
              data-testid={`demo-${a.role}`}
              className="group grid w-full grid-cols-[6.5rem_minmax(0,1fr)_auto] items-baseline gap-x-4 py-3.5 text-left focus-visible:outline-2 focus-visible:outline-ink"
            >
              <span className="font-display text-[1.1rem] font-[650] [font-stretch:86%]">
                <span className="group-hover:marked">{a.title}</span>
              </span>
              <span className="min-w-0">
                <span className="fig block truncate text-sm text-ink-2">{a.email}</span>
                <span className="mt-0.5 block text-[13px] text-muted">{a.blurb}</span>
              </span>
              <span className="text-sm font-semibold text-ink-2 underline decoration-rule-strong underline-offset-4 group-hover:decoration-ink">
                {action}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function LoginForm() {
  const { login } = useAuth();
  const { market } = useMarket();
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const form = useForm<z.infer<typeof loginSchema>>({ resolver: zodResolver(loginSchema), defaultValues: { email: "", password: "" } });
  const err = form.formState.errors;

  const submit = form.handleSubmit(async (v) => {
    setError(null);
    try {
      await login(v.email, v.password);
      router.push(withMarket(nextPath(), market));
    } catch (e) {
      setError((e as Error).message);
    }
  });

  return (
    <AuthLayout
      title="Sign in"
      intro="Save estimates, download PDF summaries, and, with the right role, price group cover and review models."
      form={
        <form onSubmit={submit} className="space-y-5" noValidate>
          <Field label="Email" htmlFor="email" error={err.email?.message}>
            <Input id="email" type="email" autoComplete="username" aria-invalid={!!err.email} {...form.register("email")} data-testid="login-email" />
          </Field>
          <Field label="Password" htmlFor="password" error={err.password?.message}>
            <Input id="password" type="password" autoComplete="current-password" aria-invalid={!!err.password} {...form.register("password")} data-testid="login-password" />
          </Field>
          {error ? (
            <Note tone="bad" title="Couldn't sign you in">
              {error}
            </Note>
          ) : null}
          <Button type="submit" className="w-full" size="lg" disabled={form.formState.isSubmitting} data-testid="login-submit">
            {form.formState.isSubmitting ? "Signing in…" : "Sign in"}
          </Button>
          <p className="text-sm text-ink-2">
            No account yet?{" "}
            <Link href={withMarket("/register", market)} className="font-semibold underline decoration-rule-strong underline-offset-4 hover:decoration-ink">
              Create one
            </Link>
          </p>
        </form>
      }
      aside={
        <DemoAccounts
          onPick={(email) => {
            form.setValue("email", email, { shouldValidate: true });
            form.setValue("password", DEMO_PASSWORD, { shouldValidate: true });
          }}
        />
      }
    />
  );
}

export function RegisterForm() {
  const { register: registerUser } = useAuth();
  const { market } = useMarket();
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const form = useForm<z.infer<typeof registerSchema>>({
    resolver: zodResolver(registerSchema),
    defaultValues: { full_name: "", email: "", password: "", confirm: "" },
  });
  const submit = form.handleSubmit(async (v) => {
    setError(null);
    try {
      await registerUser(v.email, v.password, v.full_name, market);
      router.push(withMarket("/estimator", market));
    } catch (e) {
      setError((e as Error).message);
    }
  });
  const err = form.formState.errors;
  return (
    <AuthLayout
      title="Create an account"
      intro="New accounts get the Member role. Your password is stored as an Argon2id hash, never as text."
      form={
        <form onSubmit={submit} className="space-y-5" noValidate>
          <Field label="Full name (optional)" htmlFor="full_name">
            <Input id="full_name" autoComplete="name" {...form.register("full_name")} />
          </Field>
          <Field label="Email" htmlFor="r-email" error={err.email?.message}>
            <Input id="r-email" type="email" autoComplete="email" aria-invalid={!!err.email} {...form.register("email")} data-testid="register-email" />
          </Field>
          <div className="grid gap-5 sm:grid-cols-2">
            <Field label="Password" htmlFor="r-password" error={err.password?.message} hint="10+ characters, a letter and a number">
              <Input id="r-password" type="password" autoComplete="new-password" aria-invalid={!!err.password} {...form.register("password")} data-testid="register-password" />
            </Field>
            <Field label="Repeat password" htmlFor="r-confirm" error={err.confirm?.message}>
              <Input id="r-confirm" type="password" autoComplete="new-password" aria-invalid={!!err.confirm} {...form.register("confirm")} data-testid="register-confirm" />
            </Field>
          </div>
          {error ? (
            <Note tone="bad" title="Couldn't create the account">
              {error}
            </Note>
          ) : null}
          <Button type="submit" className="w-full" size="lg" disabled={form.formState.isSubmitting} data-testid="register-submit">
            {form.formState.isSubmitting ? "Creating account…" : "Create account"}
          </Button>
          <p className="text-sm text-ink-2">
            Already have one?{" "}
            <Link href={withMarket("/login", market)} className="font-semibold underline decoration-rule-strong underline-offset-4 hover:decoration-ink">
              Sign in
            </Link>
          </p>
        </form>
      }
      aside={<DemoAccounts action="Use" onPick={() => router.push(withMarket("/login", market))} />}
    />
  );
}
