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
