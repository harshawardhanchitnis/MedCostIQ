import { expect, type Page } from "@playwright/test";

export const DEMO_PASSWORD = process.env.E2E_DEMO_PASSWORD ?? "MedCostIQ!2026";

export async function loginAs(page: Page, role: "MEMBER" | "ACTUARY" | "ADMIN", market: "US" | "IN" = "US") {
  await page.goto(`/login?market=${market}`);
  await page.getByTestId(`demo-${role}`).click();
  await page.getByTestId("login-submit").click();
  // the rail (desktop) and the top bar (mobile) each render a sign-out control; only one is visible
  await expect(page.getByTestId("nav-logout").filter({ visible: true }).first()).toBeVisible();
}

export async function switchMarket(page: Page, market: "US" | "IN") {
  // the rail (desktop) and the top bar (mobile) each render a market switch; only one is visible
  const pill = page.getByTestId(`market-${market}`).filter({ visible: true }).first();
  await pill.click();
  await expect(pill).toHaveAttribute("aria-checked", "true");
}

/** A throwaway account per test run, so tests that change a password or deactivate someone never touch the demo users. */
export function freshAccount(tag: string) {
  const stamp = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
  return { email: `e2e-${tag}-${stamp}@example.com`, password: `Kestrel-${stamp}-42` };
}

export async function registerAs(page: Page, email: string, password: string) {
  await page.goto("/register?market=US");
  await page.getByTestId("register-email").fill(email);
  await page.getByTestId("register-password").fill(password);
  await page.getByTestId("register-confirm").fill(password);
  await page.getByTestId("register-submit").click();
  await expect(page.getByTestId("nav-logout").filter({ visible: true }).first()).toBeVisible();
}

export async function signIn(page: Page, email: string, password: string, path = "/login?market=US") {
  await page.goto(path);
  await page.getByTestId("login-email").fill(email);
  await page.getByTestId("login-password").fill(password);
  await page.getByTestId("login-submit").click();
}

export async function signOut(page: Page) {
  await page.getByTestId("nav-logout").filter({ visible: true }).first().click();
  await expect(page.getByTestId("nav-logout").filter({ visible: true })).toHaveCount(0);
}
