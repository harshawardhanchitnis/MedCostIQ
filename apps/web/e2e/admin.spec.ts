import { expect, test } from "@playwright/test";
import { freshAccount, loginAs, registerAs, signIn, signOut } from "./helpers";

test.describe("Admin journey", () => {
  test("admin manages roles and searches the audit log", async ({ page }) => {
    await loginAs(page, "ADMIN", "US");
    await page.goto("/admin");
    await expect(page.getByTestId("users-table")).toContainText("member@medcostiq.dev");
    await page.getByRole("tab", { name: "Audit log" }).click();
    await page.getByTestId("audit-search").fill("login");
    await expect(page.getByTestId("audit-table")).toBeVisible();
  });

  test("admin deactivates someone, who then cannot sign in until reactivated", async ({ page }) => {
    const { email, password } = freshAccount("status");
    await registerAs(page, email, password);
    await signOut(page);

    await loginAs(page, "ADMIN", "US");
    await page.goto("/admin");
    await page.getByTestId("user-search").fill(email);
    const row = page.getByTestId("users-table").getByRole("row").filter({ hasText: email });
    await expect(row.getByText("Active", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: `Deactivate ${email}` }).click();
    await page.getByRole("button", { name: `Confirm deactivating ${email}` }).click();
    await expect(row.getByText("Deactivated", { exact: true })).toBeVisible();
    await signOut(page);

    await signIn(page, email, password);
    await expect(page.getByText("Couldn't sign you in")).toBeVisible();

    await loginAs(page, "ADMIN", "US");
    await page.goto("/admin");
    await page.getByTestId("user-search").fill(email);
    await page.getByRole("button", { name: `Reactivate ${email}` }).click();
    await expect(row.getByText("Active", { exact: true })).toBeVisible();
    await signOut(page);

    await signIn(page, email, password);
    await expect(page.getByTestId("nav-logout").filter({ visible: true }).first()).toBeVisible();
  });

  test("anonymous visitors are asked to sign in", async ({ page }) => {
    await page.goto("/admin");
    await expect(page.getByTestId("auth-required")).toBeVisible();
  });
});
