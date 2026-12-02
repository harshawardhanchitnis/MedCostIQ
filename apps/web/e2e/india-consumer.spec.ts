import { expect, test } from "@playwright/test";
import { loginAs, switchMarket } from "./helpers";

test.describe("India consumer journey (INR ₹)", () => {
  test("market switcher flips the landing estimator to rupees", async ({ page }) => {
    await page.goto("/?market=US");
    await switchMarket(page, "IN");
    await expect(page).toHaveURL(/market=IN/);
    await page.getByTestId("mini-run").click();
    const result = page.getByTestId("mini-result");
    await expect(result).toContainText("₹");
    await expect(result).not.toContainText("$");
  });

  test("NSS clinical estimate with PM-JAY procedure reference", async ({ page }) => {
    await page.goto("/estimator?market=IN");
    await page.getByTestId("mode-IN_CLINICAL_NSS").click();
    await page.getByTestId("estimate-submit").click();
    await expect(page.getByTestId("expected-cost")).toContainText("₹");
    await expect(page.getByTestId("service-breakdown")).toContainText("Medicines");
    await page.getByTestId("pmjay-open").click();
    await expect(page.getByRole("dialog")).toContainText("PM-JAY");
  });

  test("retail premium benchmark mode returns an INR premium", async ({ page }) => {
    await page.goto("/estimator?market=IN");
    await page.getByTestId("mode-IN_BENCHMARK_10F").click();
    await page.getByTestId("estimate-submit").click();
    await expect(page.getByTestId("expected-cost")).toContainText("₹");
  });

  test("plan optimizer exposes room-rent traps, top-ups, GST and PED rules", async ({ page }) => {
    await page.goto("/plans?market=IN");
    await expect(page.getByText("0% GST on retail health policies")).toBeVisible();
    await page.getByTestId("ped-toggle").click();
    await expect(page.getByText(/caps PED waiting periods at 36 months/)).toBeVisible();
    const sim = page.getByTestId("room-rent-sim");
    await expect(sim).toBeVisible();
    const simAnswers: Array<{ oop: number }> = [];
    page.on("response", async (res) => {
      if (res.url().includes("/plans/india/room-rent-sim") && res.ok()) simAnswers.push(await res.json());
    });
    await sim.getByTestId("rr-room-DELUXE_SUITE").click();
    await expect(sim.getByTestId("rr-penalty")).not.toHaveText("₹0");
    // the figures shown are the API's (the server is the source of truth, APP-05)
    await expect(sim.getByTestId("rr-source")).toHaveAttribute("data-source", "server");
    await expect.poll(() => simAnswers.length).toBeGreaterThan(0);
    const oop = simAnswers[simAnswers.length - 1]!.oop;
    const shown = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 0, maximumFractionDigits: 0 }).format(oop);
    await expect(sim.getByTestId("rr-oop")).toHaveText(shown);
    await page.getByTestId("optimize").click();
    await expect(page.getByTestId("plan-card").first()).toContainText("Sum Insured");
  });

  test("household floater vs. senior-parent split analysis", async ({ page }) => {
    await loginAs(page, "MEMBER", "IN");
    await page.goto("/scenarios?market=IN");
    await page.getByTestId("household-run").click();
    await expect(page.getByTestId("floater-analysis")).toBeVisible();
  });
});
