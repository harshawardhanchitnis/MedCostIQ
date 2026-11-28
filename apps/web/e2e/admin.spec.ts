import { expect, test } from "@playwright/test";
import { loginAs } from "./helpers";

test.describe("Admin journey", () => {
  test("admin manages roles and searches the audit log", async ({ page }) => {
    await loginAs(page, "ADMIN", "US");
    await page.goto("/admin");
    await expect(page.getByTestId("users-table")).toContainText("member@medcostiq.dev");
    await page.getByRole("tab", { name: "Audit log" }).click();
    await page.getByTestId("audit-search").fill("login");
    await expect(page.getByTestId("audit-table")).toBeVisible();
  });

  test("anonymous visitors are asked to sign in", async ({ page }) => {
    await page.goto("/admin");
    await expect(page.getByTestId("auth-required")).toBeVisible();
  });
});
