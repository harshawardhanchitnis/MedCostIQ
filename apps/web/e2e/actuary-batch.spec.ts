import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";
import { loginAs } from "./helpers";

const TEMPLATES = fileURLToPath(new URL("../public/templates/", import.meta.url));

for (const market of ["US", "IN"] as const) {
  test(`actuary scores a ${market} census via ARQ + SSE and exports CSV`, async ({ page }) => {
    test.setTimeout(120_000);
    await loginAs(page, "ACTUARY", market);
    await page.goto(`/workbench/batch?market=${market}`);
    const file = market === "US" ? "sample_us_employer_census.csv" : "sample_in_corporate_gmc_census.csv";
    await page.getByTestId("file-input").setInputFiles(path.join(TEMPLATES, file));
    await page.getByTestId("batch-upload").click();
    await expect(page.getByTestId("batch-job-detail")).toBeVisible();
    await expect(page.getByTestId("batch-status")).toHaveText("Completed", { timeout: 90_000 });
    await expect(page.getByTestId("cohort-kpis")).toBeVisible();
    if (market === "US") await expect(page.getByTestId("kpi-pmpm")).toContainText("$");
    else await expect(page.getByTestId("kpi-gst")).toContainText("₹");
    await page.getByTestId("stop-loss-run").click();
    await expect(page.getByTestId("stop-loss-result")).toBeVisible();
    const download = page.waitForEvent("download");
    await page.getByTestId("batch-export").click();
    expect((await download).suggestedFilename()).toMatch(/\.csv$/);
  });
}

test("actuary sees model registry and governance console", async ({ page }) => {
  await loginAs(page, "ACTUARY", "US");
  await page.goto("/workbench/models?market=US");
  await expect(page.getByTestId("lift-table")).toContainText("0.7447");
  await page.goto("/workbench/governance?market=US");
  await expect(page.getByTestId("fairness-matrix")).toBeVisible();
  await page.getByTestId("run-drift").click();
  await expect(page.getByTestId("drift-overall")).toBeVisible();
});

test("actuary checks a finished pricing run for drift", async ({ page }) => {
  test.setTimeout(120_000);
  await loginAs(page, "ACTUARY", "US");
  await page.goto("/workbench/batch?market=US");
  await page.getByTestId("file-input").setInputFiles(path.join(TEMPLATES, "sample_us_employer_census.csv"));
  await page.getByTestId("batch-upload").click();
  await expect(page.getByTestId("batch-status")).toHaveText("Completed", { timeout: 90_000 });

  await page.goto("/workbench/governance?market=US");
  await page.getByTestId("governance-model").click();
  await page.getByRole("option", { name: /^Full health profile: .*\(champion\)$/ }).click();
  await page.getByRole("radio", { name: "A pricing run" }).click();
  await expect(page.getByTestId("run-drift")).toBeDisabled(); // a run has to be chosen first
  await page.getByTestId("drift-batch-job").click();
  await page.getByRole("option", { name: /sample_us_employer_census\.csv/ }).first().click();
  await page.getByTestId("run-drift").click();
  await expect(page.getByText("compared with a group pricing run")).toBeVisible();
  await expect(page.getByTestId("drift-overall")).toBeVisible();
});

test("member is refused the workbench", async ({ page }) => {
  await loginAs(page, "MEMBER", "US");
  await page.goto("/workbench/batch?market=US");
  await expect(page.getByTestId("forbidden")).toBeVisible();
});
