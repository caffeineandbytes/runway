import { expect, test } from "@playwright/test";

test("the page shows API health from the backend", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Runway" })).toBeVisible();
  await expect(page.getByLabel("API health")).toHaveText("ok");
});
