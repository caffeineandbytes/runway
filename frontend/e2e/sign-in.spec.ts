import { expect, type Page, test } from "@playwright/test";

const POLICY =
  "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; " +
  "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'";

declare global {
  interface Window {
    reportViolation: (directive: string) => Promise<void>;
    injectedScriptRan?: boolean;
  }
}

/** Everything the browser blocks because of the policy, on every page this one loads. */
async function collectViolations(page: Page): Promise<string[]> {
  const violations: string[] = [];
  await page.exposeFunction("reportViolation", (directive: string) => {
    violations.push(directive);
  });
  await page.addInitScript(() => {
    document.addEventListener("securitypolicyviolation", (event) => {
      void window.reportViolation(event.effectiveDirective);
    });
  });
  return violations;
}

async function signIn(page: Page) {
  const password = process.env.E2E_PASSWORD;
  if (password === undefined) {
    throw new Error("E2E_PASSWORD is not set. Use make e2e.");
  }
  await page.getByLabel(/password/i).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("No accounts yet")).toBeVisible();
}

async function expectNoSidewaysScroll(page: Page) {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

async function expectTouchHeight(page: Page, buttonName: string) {
  const box = await page.getByRole("button", { name: buttonName }).boundingBox();
  expect(box?.height).toBeGreaterThanOrEqual(44);
}

test("signing in lasts across a reload until signing out, within the policy", async ({ page }) => {
  const violations = await collectViolations(page);
  await page.goto("/");
  await signIn(page);

  await page.reload();
  await expect(page.getByText("No accounts yet")).toBeVisible();

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();

  expect(violations).toEqual([]);
});

test("the page sends the policy, which blocks an injected inline script", async ({ page }) => {
  const violations = await collectViolations(page);
  const response = await page.goto("/");
  expect(response?.headers()["content-security-policy"]).toBe(POLICY);
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();

  await page.evaluate(() => {
    const script = document.createElement("script");
    script.textContent = "window.injectedScriptRan = true;";
    document.body.append(script);
  });

  // The browser reports the block a moment later. This also shows the test above would
  // have seen a violation.
  await expect.poll(() => violations).toEqual(["script-src-elem"]);
  expect(await page.evaluate(() => window.injectedScriptRan)).toBeUndefined();
});

test("both screens fit a small phone", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 });
  await page.goto("/");

  const password = page.getByLabel(/password/i);
  await expect(password).toBeVisible();
  await expect(password).toHaveAttribute("autocomplete", "current-password");
  const fontSize = await password.evaluate((field) => parseFloat(getComputedStyle(field).fontSize));
  // iOS zooms in on a smaller field.
  expect(fontSize).toBeGreaterThanOrEqual(16);
  await expectTouchHeight(page, "Sign in");
  await expectNoSidewaysScroll(page);

  await signIn(page);
  await expectTouchHeight(page, "Sign out");
  await expectNoSidewaysScroll(page);
});
