import { expect, test } from "@playwright/test";
import { DEMO_PASSWORD, freshAccount, registerAs, signIn } from "./helpers";

test.describe("Account and sign-in", () => {
  test("a member changes their password and only the new one works", async ({ page }) => {
    const { email, password } = freshAccount("pw");
    const next = `${password}-new`;
    await registerAs(page, email, password);

    await page.goto("/account?market=US");
    await page.getByLabel("Current password").fill(password);
    await page.getByLabel("New password", { exact: true }).fill(next);
    await page.getByLabel("Repeat new password").fill(next);
    await page.getByTestId("change-password-submit").click();
    await expect(page.getByTestId("password-changed")).toBeVisible();

    await signIn(page, email, password);
    await expect(page.getByText("Couldn't sign you in")).toBeVisible();

    await signIn(page, email, next, "/login?market=US&next=/account");
    await expect(page).toHaveURL(/\/account\?/);
    await expect(page.getByTestId("change-password-form")).toBeVisible();
  });

  const offSite: [string, string][] = [
    ["a backslash path", "/\\example.org/x"],
    ["a protocol-relative URL", "//example.org/x"],
    ["an absolute URL", "https://example.org/x"],
    ["a dot segment that collapses to //", "/..//example.org/x"],
    ["a path with a tab in it", "/\t/example.org"],
  ];
  for (const [label, next] of offSite) {
    test(`sign-in stays on this site when next is ${label}`, async ({ page, baseURL }) => {
      await signIn(page, "member@medcostiq.dev", DEMO_PASSWORD, `/login?market=US&next=${encodeURIComponent(next)}`);
      await expect(page).toHaveURL(/\/estimator\?/);
      expect(new URL(page.url()).origin).toBe(new URL(baseURL ?? "http://localhost:3000").origin);
    });
  }
});
