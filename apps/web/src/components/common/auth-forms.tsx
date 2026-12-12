"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Field, Input, Note, Sheet } from "@/components/ui/primitives";
import { useChangePassword, usePublicConfig } from "@/lib/api/hooks";
import type { DemoAccount, Role } from "@/lib/api/types";
import { useAuth } from "@/lib/auth";
import { useMarket, withMarket } from "@/lib/market-context";
import { safeNextPath } from "@/lib/utils";

/** Role descriptions only. The demo accounts and their password come from GET /meta/config at runtime and only a
 * development API lists them, so neither is ever compiled into the bundle. */
const ROLE_COPY: Record<Role, { title: string; blurb: string }> = {
  MEMBER: { title: "Member", blurb: "Estimates, what-if, plan comparison, household and saved estimates." },
  ACTUARY: { title: "Actuary", blurb: "Everything above, plus group pricing, the model registry and fairness checks." },
  ADMIN: { title: "Admin", blurb: "Everything above, plus promoting models, changing roles and the audit log." },
};

const loginSchema = z.object({
  email: z.email("Enter an email address like name@example.com"),
  password: z.string().min(1, "Enter your password"),
});

/** The client-side half of the API's password rules (the API also rejects common and e-mail-based passwords). */
const newPassword = z
  .string()
  .min(10, "Use at least 10 characters")
  .max(128, "Use at most 128 characters")
  .regex(/[A-Za-z]/, "Include at least one letter")
  .regex(/\d/, "Include at least one number")
  .refine((v) => new Set(v.toLowerCase()).size >= 6, "Use at least 6 different characters");

const registerSchema = z
  .object({
    full_name: z.string().max(120).optional(),
    email: z.email("Enter an email address like name@example.com"),
    password: newPassword,
    confirm: z.string(),
  })
  .refine((v) => v.password === v.confirm, { path: ["confirm"], message: "The two passwords don't match" });

const changePasswordSchema = z
  .object({ current: z.string().min(1, "Enter your current password"), password: newPassword, confirm: z.string() })
  .refine((v) => v.password === v.confirm, { path: ["confirm"], message: "The two passwords don't match" })
  .refine((v) => v.password !== v.current, { path: ["password"], message: "Choose a password you haven't used here" });

function nextPath(): string {
  if (typeof window === "undefined") return "/estimator";
  return safeNextPath(new URLSearchParams(window.location.search).get("next"));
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

/** The demo-account panel: rendered only when the API says this deployment has public demo accounts. */
export function DemoAccounts({
  onPick,
  action = "Fill in",
}: {
  onPick: (account: DemoAccount, password: string) => void;
  action?: string;
}) {
  const { data } = usePublicConfig();
  if (!data?.demo_accounts_enabled || !data.demo_password || data.demo_accounts.length === 0) return null;
  const password = data.demo_password;
  return (
    <div data-testid="demo-accounts">
      <h2 className="text-[1.375rem] font-[650]">Try a demo account</h2>
      <p className="mt-1 max-w-[32rem] text-sm text-muted">
        This is a development server, so it has demo accounts. Each one shows what a different role can do. All use the
        password <code className="fig rounded-tag bg-ink/[0.07] px-1.5 py-0.5 text-ink">{password}</code>.
      </p>
      <ul className="mt-5 border-t-2 border-ink">
        {data.demo_accounts.map((a) => (
          <li key={a.role} className="border-b border-rule">
            <button
              type="button"
              onClick={() => onPick(a, password)}
              data-testid={`demo-${a.role}`}
              className="group grid w-full grid-cols-[6.5rem_minmax(0,1fr)_auto] items-baseline gap-x-4 py-3.5 text-left focus-visible:outline-2 focus-visible:outline-ink"
            >
              <span className="font-display text-[1.1rem] font-[650] [font-stretch:86%]">
                <span className="group-hover:marked">{ROLE_COPY[a.role]?.title ?? a.role}</span>
              </span>
              <span className="min-w-0">
                <span className="fig block truncate text-sm text-ink-2">{a.email}</span>
                <span className="mt-0.5 block text-[13px] text-muted">{ROLE_COPY[a.role]?.blurb ?? a.name}</span>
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
          onPick={(account, password) => {
            form.setValue("email", account.email, { shouldValidate: true });
            form.setValue("password", password, { shouldValidate: true });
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
            <Field
              label="Password"
              htmlFor="r-password"
              error={err.password?.message}
              hint="10+ characters with letters and numbers; avoid common words and your e-mail"
            >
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

/** Change the signed-in user's password. The API signs out every session afterwards, this one included. */
export function ChangePasswordForm({ onChanged }: { onChanged: () => void }) {
  const change = useChangePassword();
  const [error, setError] = useState<string | null>(null);
  const form = useForm<z.infer<typeof changePasswordSchema>>({
    resolver: zodResolver(changePasswordSchema),
    defaultValues: { current: "", password: "", confirm: "" },
  });
  const err = form.formState.errors;
  const submit = form.handleSubmit(async (v) => {
    setError(null);
    try {
      await change.mutateAsync({ current_password: v.current, new_password: v.password });
      form.reset();
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    }
  });
  return (
    <form onSubmit={submit} className="space-y-5" noValidate data-testid="change-password-form">
      <Field label="Current password" htmlFor="cp-current" error={err.current?.message}>
        <Input id="cp-current" type="password" autoComplete="current-password" aria-invalid={!!err.current} {...form.register("current")} />
      </Field>
      <div className="grid gap-5 sm:grid-cols-2">
        <Field label="New password" htmlFor="cp-new" error={err.password?.message} hint="10+ characters with letters and numbers; avoid common words and your e-mail">
          <Input id="cp-new" type="password" autoComplete="new-password" aria-invalid={!!err.password} {...form.register("password")} />
        </Field>
        <Field label="Repeat new password" htmlFor="cp-confirm" error={err.confirm?.message}>
          <Input id="cp-confirm" type="password" autoComplete="new-password" aria-invalid={!!err.confirm} {...form.register("confirm")} />
        </Field>
      </div>
      {error ? (
        <Note tone="bad" title="Couldn't change the password">
          {error}
        </Note>
      ) : null}
      <Button type="submit" size="lg" disabled={form.formState.isSubmitting} data-testid="change-password-submit">
        {form.formState.isSubmitting ? "Changing password…" : "Change password"}
      </Button>
    </form>
  );
}
