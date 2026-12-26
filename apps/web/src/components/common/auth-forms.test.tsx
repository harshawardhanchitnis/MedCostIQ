import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { PublicConfig } from "@/lib/api/types";
import { ChangePasswordForm, DemoAccounts } from "./auth-forms";

const DEV_CONFIG: PublicConfig = {
  demo_accounts_enabled: true,
  demo_accounts: [
    { email: "member@example.test", name: "Demo Member", role: "MEMBER", preferred_market: "US" },
    { email: "admin@example.test", name: "Demo Admin", role: "ADMIN", preferred_market: "US" },
  ],
  demo_password: "runtime-only-password-1",
};

function withConfig(config: PublicConfig) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      url.endsWith("/meta/config")
        ? new Response(JSON.stringify(config), { status: 200, headers: { "content-type": "application/json" } })
        : new Response("{}", { status: 404, headers: { "content-type": "application/json" } }),
    ),
  );
}

function wrap(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe("<DemoAccounts />", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("renders nothing when the API has no public demo accounts", async () => {
    withConfig({ demo_accounts_enabled: false, demo_accounts: [], demo_password: null });
    const { container } = wrap(<DemoAccounts onPick={() => {}} />);
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 20));
    expect(container).toBeEmptyDOMElement();
    expect(screen.queryByTestId("demo-MEMBER")).toBeNull();
  });

  it("lists the accounts and hands over the password served by a development API", async () => {
    withConfig(DEV_CONFIG);
    const onPick = vi.fn();
    wrap(<DemoAccounts onPick={onPick} />);
    const admin = await screen.findByTestId("demo-ADMIN");
    expect(screen.getByText("runtime-only-password-1")).toBeInTheDocument();
    await userEvent.setup().click(admin);
    expect(onPick).toHaveBeenCalledWith(DEV_CONFIG.demo_accounts[1], "runtime-only-password-1");
  });

  it("does not compile any demo password into the module", () => {
    const source = readFileSync(resolve(process.cwd(), "src/components/common/auth-forms.tsx"), "utf8");
    expect(source).not.toContain("MedCostIQ!2026");
    expect(source).not.toMatch(/@medcostiq\.dev/);
  });
});

describe("<ChangePasswordForm />", () => {
  afterEach(() => vi.unstubAllGlobals());

  async function fill(current: string, next: string, again: string) {
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Current password"), current);
    await user.type(screen.getByLabelText("New password"), next);
    await user.type(screen.getByLabelText("Repeat new password"), again);
    await user.click(screen.getByTestId("change-password-submit"));
  }

  it("sends the current and new password, then reports the change", async () => {
    const fetchMock = vi.fn(async () => new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    const onChanged = vi.fn();
    wrap(<ChangePasswordForm onChanged={onChanged} />);
    await fill("Old-pass-2024", "Brisk-Lantern-77", "Brisk-Lantern-77");
    await waitFor(() => expect(onChanged).toHaveBeenCalledOnce());
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/v1/auth/change-password");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({ current_password: "Old-pass-2024", new_password: "Brisk-Lantern-77" });
  });

  it("checks the repeat and shows the API's refusal", async () => {
    const fetchMock = vi.fn(
      async () =>
        new Response(JSON.stringify({ type: "about:blank#invalid-credentials", title: "Forbidden", status: 403, detail: "The current password is not correct" }), {
          status: 403,
          headers: { "content-type": "application/problem+json" },
        }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const onChanged = vi.fn();
    wrap(<ChangePasswordForm onChanged={onChanged} />);
    await fill("Old-pass-2024", "Brisk-Lantern-77", "Brisk-Lantern-78");
    expect(await screen.findByText("The two passwords don't match")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    await userEvent.setup().clear(screen.getByLabelText("Repeat new password"));
    await userEvent.setup().type(screen.getByLabelText("Repeat new password"), "Brisk-Lantern-77");
    await userEvent.setup().click(screen.getByTestId("change-password-submit"));
    expect(await screen.findByText("The current password is not correct")).toBeInTheDocument();
    expect(onChanged).not.toHaveBeenCalled();
  });
});
