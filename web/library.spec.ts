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
  const open = (name: string) =>
    page.getByRole("link", { name: new RegExp("^" + name) }).click();
  await input();
  await check();
  await page.getByText("Create administrator").click();
  await page.getByText("Scan library").click();
  await expect(page.getByText("10 files indexed")).toBeVisible();
  await check();
  await page.evaluate(async () => {
    await navigator.serviceWorker.ready;
  });
  await open("Settings");
  await page.getByLabel("Display name for GB", { exact: true }).fill("Pocket");
  await page.getByText("Save mappings").click();
  await expect(page.getByText("Saved.", { exact: true })).toBeVisible();
  await check();
  // The rest of the flow runs in the cartridge look, so axe covers both themes.
  await page.getByRole("radio", { name: /Cartridge/ }).check();
  await expect(
    page.getByText("Cartridge saved for the household."),
  ).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("data-look", "cartridge");
  await check();
  await open("Library");
  await expect(page.getByLabel("Platform", { exact: true })).toContainText(
    "Pocket",
  );
  await page.screenshot({ path: "test-results/library.png" });
  await page.setViewportSize({ width: 375, height: 812 });
  await check();
  await open("Backups");
  await expect(
    page.getByRole("heading", { name: "No backups yet" }),
  ).toBeVisible();
  await check();
  await open("Library");
  await page.getByRole("button", { name: /^Missing/ }).click();
  await expect(page.locator(".card")).toHaveCount(0);
  await check();
  await page.getByText("Clear filters").click();
  await expect(page.locator(".card")).toHaveCount(10);
  await page.getByLabel("Search games").fill("moon");
  await page.getByLabel("Select Moon Bay").check();
  await expect(page.getByText("1 selected")).toBeVisible();
  await page.getByRole("button", { name: "Add to collection" }).click();
  await page.getByLabel("Collection name").fill("Weekend");
  await page.getByText("Create collection").click();
  await expect(page.getByLabel("Collection", { exact: true })).toHaveValue("1");
  await page.getByRole("button", { name: /Moon Bay/ }).click();
  await expect(page.getByRole("dialog")).toContainText("Weekend");
  await check();
  await page.getByRole("button", { name: "Close" }).click();
  await page.getByText("Sign out").click();
  await expect(page.locator("html")).toHaveAttribute("data-look", "cartridge");
  await input();
  await check();
  await page.getByText("Sign in", { exact: true }).click();
  await page
    .getByLabel("Collection", { exact: true })
    .selectOption({ label: "Weekend" });
  await expect(page.locator(".card")).toHaveCount(1);
  await expect(page.locator(".card")).toContainText("Moon Bay");
  await open("Family");
  await page.getByLabel("Player username").fill("junior");
  await page.getByLabel("Player password").fill("synthetic child password");
  await page.getByText("Create player").click();
  await page.getByRole("checkbox", { name: "junior" }).check();
  await page.getByLabel("Shared collection").selectOption({ label: "Weekend" });
  await page.getByRole("button", { name: "Share choices" }).click();
  await expect(
    page.getByRole("checkbox", { name: "junior" }),
  ).not.toBeChecked();
  await check();
  await page.getByText("Sign out").click();
  await page.getByLabel("Username", { exact: true }).fill("junior");
  await page
    .getByLabel("Password", { exact: true })
    .fill("synthetic child password");
  await page.getByText("Sign in", { exact: true }).click();
  await page.getByText("Request game").click();
  await expect(page.getByText("Requested", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "Settings" })).toHaveCount(0);
  await check();
  await page.getByText("Sign out").click();
  await input();
  await page.getByText("Sign in", { exact: true }).click();
  await expect(page.getByRole("link", { name: /^Requests/ })).toContainText(
    "1",
  );
  await open("Requests");
  await page.getByText("Approve", { exact: true }).click();
  await expect(page.getByText("Approved", { exact: true })).toBeVisible();
  await check();
  await page.reload();
  await page.context().setOffline(true);
  await page.goto("http://127.0.0.1:8000");
  await expect(page.getByText("Server unavailable")).toBeVisible();
  await page.context().setOffline(false);
});
