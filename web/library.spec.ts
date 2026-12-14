import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
test("create admin, import, search, collect and sign back in", async ({
  page,
}) => {
  await page.goto("http://127.0.0.1:8000");
  const check = async () => {
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    expect(
      (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
    ).toEqual([]);
  };
  const input = async () => {
    await page.getByLabel("Username").fill("player");
    await page.getByLabel("Password").fill("synthetic test password");
  };
  await input();
  await check();
  await page.getByText("Create administrator").click();
  await page.getByText("Scan library").click();
  await expect(page.getByText("10 files indexed")).toBeVisible();
  await check();
  await page.screenshot({ path: "test-results/library.png" });
  await page.setViewportSize({ width: 375, height: 812 });
  await check();
  await page.getByLabel("File status").selectOption("missing");
  await expect(page.locator(".card")).toHaveCount(0);
  await page.getByText("Clear filters").click();
  await expect(page.locator(".card")).toHaveCount(10);
  await page.getByLabel("Search games").fill("moon");
  await page.getByRole("button", { name: /Moon Bay/ }).click();
  await page.getByLabel("Collection name").fill("Weekend");
  await page.getByText("Create collection").click();
  await expect(page.getByLabel("Collection", { exact: true })).toHaveValue("1");
  await page.getByText("Sign out").click();
  await input();
  await page.getByText("Sign in", { exact: true }).click();
  await page
    .getByLabel("Collection", { exact: true })
    .selectOption({ label: "Weekend" });
  await expect(page.locator(".card")).toHaveCount(1);
  await expect(page.locator(".card")).toContainText("Moon Bay");
});
