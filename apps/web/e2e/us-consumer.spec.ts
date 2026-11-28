import { expect, test } from "@playwright/test";
import { loginAs } from "./helpers";

test.describe("US consumer journey (USD $)", () => {
  test("landing mini-estimator returns a USD estimate", async ({ page }) => {
    await page.goto("/?market=US");
    await expect(page.getByTestId("market-US").first()).toHaveAttribute("aria-checked", "true");
    await page.getByTestId("mini-run").click();
    const result = page.getByTestId("mini-result");
    await expect(result).toBeVisible();
    await expect(result).toContainText("$");
    await expect(result).not.toContainText("₹");
  });

  test("clinical MEPS estimate shows range, breakdown and additive SHAP drivers", async ({ page }) => {
    await page.goto("/estimator?market=US");
    await page.getByTestId("mode-US_CLINICAL_MEPS").click();
    await page.getByTestId("estimate-submit").click();
    await expect(page.getByTestId("expected-cost")).toContainText("$");
    await expect(page.getByTestId("risk-tier")).toBeVisible();
    await expect(page.getByTestId("range-gauge")).toBeVisible();
    await expect(page.getByTestId("service-breakdown")).toContainText("Prescription drugs");
    await expect(page.getByTestId("shap-row").first()).toBeVisible();
  });

  test("what-if simulator projects 5-year savings", async ({ page }) => {
    await page.goto("/simulator?market=US");
    await page.getByTestId("simulate").click();
    await expect(page.getByTestId("simulation-result")).toBeVisible();
    await expect(page.getByTestId("best-saving")).toContainText("$");
  });

  test("ACA plan optimizer ranks plans with a crossover chart", async ({ page }) => {
    await page.goto("/plans?market=US");
    await page.getByTestId("hsa-toggle").click();
    await page.getByTestId("optimize").click();
    await expect(page.getByTestId("optimize-result")).toBeVisible();
    await expect(page.getByTestId("plan-card").first()).toContainText("MOOP");
    await expect(page.getByTestId("tco-chart")).toBeVisible();
  });

  test("member can save a scenario and run the household bundler", async ({ page }) => {
    await loginAs(page, "MEMBER", "US");
    await page.goto("/estimator?market=US");
    await page.getByTestId("estimate-submit").click();
    await expect(page.getByTestId("expected-cost")).toBeVisible();
    await page.getByTestId("save-scenario").click();
    await expect(page.getByTestId("save-scenario")).toContainText("Saved");
    await page.goto("/scenarios?market=US");
    await page.getByTestId("household-run").click();
    await expect(page.getByTestId("household-result")).toBeVisible();
  });
});
