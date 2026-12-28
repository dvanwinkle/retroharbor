import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

declare const process: { env: Record<string, string | undefined> };
const base = process.env.BASE_URL ?? "http://127.0.0.1:8000";

test("create admin, import, search, collect and sign back in", async ({
  page,
}) => {
  await page.goto(base);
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
  const open = async (name: string) => {
    const link = page.getByRole("link", { name: new RegExp("^" + name) });
    if (!(await link.isVisible()))
      await page.getByRole("button", { name: /^More/ }).click();
    await link.click();
  };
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
  for (const width of [320, 375]) {
    await page.setViewportSize({ width, height: 812 });
    // Labels must fit their own tab, not run into the next one.
    expect(
      await page
        .locator(".tabs > a, .more-tab")
        .evaluateAll((tabs) =>
          tabs.every((t) => t.scrollWidth <= t.clientWidth),
        ),
    ).toBe(true);
    await check();
  }
  await page.getByRole("button", { name: /^More/ }).click();
  await check();
  await page.screenshot({ path: "test-results/menu.png" });
  await page.keyboard.press("Escape");
  await expect(page.getByRole("link", { name: "Backups" })).toBeHidden();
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
  await expect(page.getByRole("button", { name: /^More/ })).toContainText("1");
  await open("Requests");
  await page.getByText("Approve", { exact: true }).click();
  await expect(page.getByText("Approved", { exact: true })).toBeVisible();
  await check();
  await page.reload();
  await page.context().setOffline(true);
  await page.goto(base);
  await expect(page.getByText("Server unavailable")).toBeVisible();
  await page.context().setOffline(false);
});

test("set up a handheld over SSH", async ({ page }) => {
  // Server tests drive real SSH. Here the setup API is simulated to cover
  // every state the screen can show.
  const names = [
    "connect",
    "upload",
    "probe",
    "check",
    "install",
    "storage",
    "pairing",
    "agent",
  ];
  const job = (state: string, states: string[], detail = "") => ({
    state,
    host_key: "SHA256:synthetic",
    device: state === "done" ? "0".repeat(32) : null,
    steps: names.map((name, i) => ({
      name,
      state: states[i] ?? "pending",
      detail: states[i] === "failed" ? detail : "",
    })),
  });
  const starts: Record<string, string>[] = [];
  let script: object[] = [];
  let polls = 0;
  await page.route("**/api/v1/identity", (route) =>
    route.fulfill({ json: { fingerprint: "a".repeat(64), port: 8443 } }),
  );
  let proxied = true;
  await page.route("**/api/v1/devices/provision", (route) => {
    if (proxied) return route.fulfill({ status: 404, body: "" });
    starts.push(route.request().postDataJSON());
    polls = 0;
    return route.fulfill({ status: 202, json: { id: "job" + starts.length } });
  });
  await page.route("**/api/v1/devices/provision/*", (route) =>
    route.fulfill({ json: script[Math.min(polls++, script.length - 1)] }),
  );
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

  await page.goto(base);
  await page.getByLabel("Username").fill("player");
  await page.getByLabel("Password").fill("synthetic test password");
  await page.getByText("Sign in", { exact: true }).click();
  await page.getByRole("link", { name: /^Devices/ }).click();
  await page.getByLabel("Handheld address").fill("192.0.2.20");
  await page.getByLabel("Name", { exact: true }).fill("Living Room");
  await check();

  await page.getByRole("button", { name: "Set up" }).click();
  await expect(
    page.getByText(/did not answer this request \(HTTP 404\)/),
  ).toBeVisible();
  await page.getByRole("button", { name: "Dismiss" }).click();
  proxied = false;

  script = [
    job("running", ["running"]),
    job("needs-password", ["failed"], "The handheld refused the login."),
  ];
  await page.getByRole("button", { name: "Set up" }).click();
  await expect(page.getByText(/refused the default login/)).toBeVisible();
  expect(starts[0]).toEqual({ address: "192.0.2.20", name: "Living Room" });
  await check();

  script = [
    job("running", ["ok", "running"]),
    job("failed", ["ok", "ok", "failed"], "Close any running game first."),
  ];
  await page.getByLabel("Root password").fill("synthetic handheld password");
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText("Close any running game first.")).toBeVisible();
  expect(starts[1].password).toBe("synthetic handheld password");
  await check();

  script = [
    job(
      "done",
      names.map(() => "ok"),
    ),
  ];
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText(/Approve Living Room below/)).toBeVisible();
  expect(starts[2].password).toBeUndefined();
  await page.route("**/api/v1/devices", (route) =>
    route.fulfill({
      json: [
        {
          id: "0".repeat(32),
          person: null,
          name: "Living Room",
          state: "approved",
          version: "v0.1.0",
          seen: null,
          free: 0,
          online: 0,
          revision: 2,
          applied: 1,
          report: "failed",
          report_detail: "native platform directory is missing",
        },
      ],
    }),
  );
  await expect(
    page.getByText("Living Room is approved and set up."),
  ).toBeVisible({
    timeout: 10000,
  });
  await expect(
    page.getByText("The handheld said: native platform directory is missing"),
  ).toBeVisible();
  await check();
  await page.setViewportSize({ width: 375, height: 812 });
  await check();
  await page.getByRole("button", { name: "Set up another" }).click();
  await expect(page.getByLabel("Handheld address")).toHaveValue("");
});

test("review game details from IGDB", async ({ page }) => {
  // Server tests cover the IGDB lookup itself; here its answers are simulated.
  const chosen: object[] = [];
  const status = (review: boolean) => ({
    configured: true,
    running: false,
    error: "",
    counts: review ? { matched: 3, review: 1 } : { matched: 4 },
    review: review
      ? [
          {
            game: "a".repeat(64),
            title: "Star (USA)",
            platform: "Game Boy",
            candidates: [
              { id: 2, name: "Star Quest", year: 1991 },
              { id: 3, name: "Star Run", year: null },
            ],
          },
        ]
      : [],
  });
  await page.route("**/api/v1/igdb", (route) =>
    route.fulfill({ json: status(chosen.length === 0) }),
  );
  await page.route("**/api/v1/igdb/review/*", (route) => {
    chosen.push(route.request().postDataJSON());
    return route.fulfill({ json: { state: "matched" } });
  });
  await page.goto(base);
  await page.getByLabel("Username").fill("player");
  await page.getByLabel("Password").fill("synthetic test password");
  await page.getByText("Sign in", { exact: true }).click();
  await page.getByRole("link", { name: /^Settings/ }).click();
  await expect(page.getByText("1 to review")).toBeVisible();
  expect(
    (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
  ).toEqual([]);
  await page.getByRole("button", { name: "Star Quest (1991)" }).click();
  await expect(page.getByText("4 matched")).toBeVisible();
  await expect(page.getByText("Star (USA)")).toHaveCount(0);
  expect(chosen).toEqual([{ match: 2 }]);
});

test("browse IGDB for games and see which are in the library", async ({
  page,
}) => {
  const game = (id: number, name: string, owned: string[]) => ({
    id,
    name,
    summary: "A synthetic test game.",
    year: 1990,
    genres: ["Puzzle"],
    developer: "Tide Works",
    systems: ["Game Boy"],
    cover: null,
    owned,
    wanted: false,
  });
  const asked: string[] = [];
  const originals: (string | null)[] = [];
  await page.route("**/api/v1/find/systems", (route) =>
    route.fulfill({
      json: {
        configured: true,
        systems: [
          { folder: "gb", name: "Game Boy", until: 2003 },
          { folder: "switch", name: "Nintendo Switch", until: null },
          { folder: "snes", name: "Super Nintendo", until: 2000 },
        ],
      },
    }),
  );
  const wanted: unknown[] = [];
  await page.route("**/api/v1/wants", (route) => {
    wanted.push(route.request().postDataJSON());
    return route.fulfill({ status: 201, json: { id: 2 } });
  });
  await page.route("**/api/v1/find?*", (route) => {
    const query = new URL(route.request().url()).searchParams;
    asked.push(["q", "system", "page"].map((k) => query.get(k)).join("/"));
    originals.push(query.get("original"));
    if (query.get("original") === "true" && query.get("q") === "fog")
      return route.fulfill({ json: { games: [], more: false } });
    return route.fulfill({
      json: query.get("q")
        ? { games: [game(2, "Star Quest", [])], more: false }
        : {
            games: [game(1, "Moon", ["Game Boy"]), game(3, "Fog", [])],
            more: query.get("page") === "0",
          },
    });
  });
  await page.goto(base);
  await page.getByLabel("Username").fill("player");
  await page.getByLabel("Password").fill("synthetic test password");
  await page.getByText("Sign in", { exact: true }).click();
  await page.getByRole("link", { name: /^Find games/ }).click();
  await expect(page.locator(".card")).toHaveCount(2);
  await expect(page.getByText("In library")).toHaveCount(1);
  const clean = async () => {
    expect(
      (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
    ).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
  };
  await clean();
  await page.screenshot({ path: "test-results/find.png" });
  await page.getByRole("button", { name: "Next page" }).click();
  await expect(page.getByText("Page 2")).toBeVisible();
  await expect.poll(() => asked).toContain("//1");
  const original = page.getByLabel("Original releases only");
  await expect(original).not.toBeChecked();
  expect(new Set(originals)).toEqual(new Set(["false"]));
  await original.check();
  await expect.poll(() => originals.at(-1)).toBe("true");
  expect(asked.at(-1)).toBe("//0");
  await expect(page.getByText("Not filtered: Nintendo Switch.")).toBeVisible();
  await clean();
  await page.screenshot({ path: "test-results/find-original.png" });
  await page.getByLabel("System").selectOption("switch");
  await expect(original).toBeDisabled();
  await expect(original).not.toBeChecked();
  await expect(
    page.getByText("Not available for Nintendo Switch."),
  ).toBeVisible();
  await expect.poll(() => asked.at(-1)).toBe("/switch/0");
  expect(originals.at(-1)).toBe("false");
  await page.getByLabel("System").selectOption("gb");
  await expect(original).toBeChecked();
  await expect(page.getByText("Not filtered")).toHaveCount(0);
  await page.getByLabel("Search IGDB").fill("fog");
  await expect(
    page.getByText("or turn off Original releases only"),
  ).toBeVisible();
  await page.getByLabel("System").selectOption("snes");
  await page.getByLabel("Search IGDB").fill("star");
  await page.locator(".card .open", { hasText: "Star Quest" }).click();
  await expect(page.getByText("A synthetic test game.")).toBeVisible();
  expect(asked.at(-1)).toBe("star/snes/0");
  await page.getByRole("dialog").getByRole("button", { name: /^Want/ }).click();
  await expect(
    page.getByRole("dialog").getByText("On want list"),
  ).toBeVisible();
  expect(wanted).toEqual([{ id: 2, system: "snes" }]);
  await clean();
  await page.getByRole("button", { name: "Close" }).click();
  await page.setViewportSize({ width: 375, height: 812 });
  await expect(original).toBeChecked();
  await clean();
  await page.screenshot({ path: "test-results/find-original-phone.png" });
});

test("a cover that came too late is tried again", async ({ page }) => {
  const art =
    '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="86"><rect width="120" height="86" fill="teal"/></svg>';
  let slow = true;
  let asked = 0;
  await page.route("**/api/v1/find/systems", (route) =>
    route.fulfill({
      json: {
        configured: true,
        systems: [{ folder: "gb", name: "Game Boy", until: 2003 }],
      },
    }),
  );
  await page.route("**/api/v1/find?*", (route) =>
    route.fulfill({
      json: {
        games: [
          {
            id: 1,
            name: "Moon",
            summary: "A synthetic test game.",
            year: 1990,
            genres: ["Puzzle"],
            developer: "Tide Works",
            systems: ["Game Boy"],
            cover: "co1abc",
            owned: [],
            wanted: false,
          },
        ],
        more: false,
      },
    }),
  );
  await page.route("**/api/v1/find/cover/co1abc", (route) => {
    asked++;
    return slow
      ? route.fulfill({ status: 503, json: { detail: "Try again later." } })
      : route.fulfill({ contentType: "image/svg+xml", body: art });
  });
  await page.clock.install();
  await page.goto(base);
  await page.getByLabel("Username").fill("player");
  await page.getByLabel("Password").fill("synthetic test password");
  await page.getByText("Sign in", { exact: true }).click();
  await page.getByRole("link", { name: /^Find games/ }).click();
  const card = page.locator(".card");
  // The library's cards can still be there right after the click.
  await expect(card).toHaveCount(1);
  await expect(card.locator("svg.art")).toBeVisible();
  await page.screenshot({ path: "test-results/find-cover-late.png" });
  await page.setViewportSize({ width: 375, height: 812 });
  await expect(card.locator("svg.art")).toBeVisible();
  await page.screenshot({ path: "test-results/find-cover-late-phone.png" });
  expect(asked).toBe(1);
  await page.clock.fastForward(10_000);
  await expect.poll(() => asked).toBe(2);
  await expect(card.locator("svg.art")).toBeVisible();
  slow = false;
  // The next timer starts once the browser has seen the failure.
  await expect(async () => {
    await page.clock.fastForward(40_000);
    await expect(card.locator("img.art")).toBeVisible({ timeout: 500 });
  }).toPass();
  await page.screenshot({ path: "test-results/find-cover-phone.png" });
  await page.setViewportSize({ width: 1280, height: 720 });
  await expect(card.locator("img.art")).toBeVisible();
  await page.screenshot({ path: "test-results/find-cover.png" });
});

test("choose what happens when wanted games arrive", async ({ page }) => {
  const want = (id: number, name: string, state: string) => ({
    id,
    name,
    year: 1990,
    cover: null,
    systems: ["Game Boy"],
    collection: state === "sent" ? 7 : null,
    state,
    file: state === "waiting" ? "" : name + ".gb",
    detail: "",
    by: null,
    editable: true,
  });
  let items = [
    want(1, "Moon", "waiting"),
    want(2, "Star", "arrived"),
    want(3, "Fog", "sent"),
  ];
  const sent: unknown[] = [];
  await page.route("**/api/v1/wants", (route) =>
    route.fulfill({
      json: {
        items,
        collections: [{ id: 7, name: "Weekend", devices: ["Pocket"] }],
      },
    }),
  );
  await page.route("**/api/v1/wants/*/*", (route) => {
    const url = route.request().url();
    sent.push([url.split("/wants/")[1], route.request().postDataJSON()]);
    if (url.endsWith("remove")) items = items.slice(0, 2);
    else items = [{ ...items[0]!, collection: 7 }, ...items.slice(1)];
    return route.fulfill({ json: { ok: true } });
  });
  await page.goto(base);
  await page.getByLabel("Username").fill("player");
  await page.getByLabel("Password").fill("synthetic test password");
  await page.getByText("Sign in", { exact: true }).click();
  await page.getByRole("link", { name: /^Want list/ }).click();
  await expect(
    page.getByText("1 waiting for a file · 2 arrived"),
  ).toBeVisible();
  await expect(page.getByText("Added to Weekend")).toBeVisible();
  const arrival = page.getByLabel("When it arrives: Moon");
  await arrival.selectOption({ label: "Add to Weekend (syncs Pocket)" });
  await expect(arrival).toHaveValue("7");
  await page.screenshot({ path: "test-results/wants.png" });
  await page.getByRole("button", { name: "Clear Fog" }).click();
  await expect(page.getByText("Added to Weekend")).toHaveCount(0);
  expect(sent).toEqual([
    ["1/arrival", { collection: 7 }],
    ["3/remove", {}],
  ]);
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 812 });
    expect(
      (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
    ).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
  }
});

test("upload games to the inbox and file them", async ({ page }) => {
  // Playwright runs in Node, but the web build's types leave out its Buffer.
  const bytes = (text: string) =>
    (
      globalThis as unknown as { Buffer: { from(s: string): never } }
    ).Buffer.from(text);
  await page.goto(base);
  await page.getByLabel("Username").fill("player");
  await page.getByLabel("Password").fill("synthetic test password");
  await page.getByText("Sign in", { exact: true }).click();
  await page.getByRole("link", { name: /^Inbox/ }).click();
  await page.locator('input[type="file"]').setInputFiles([
    {
      name: "Lantern.gb",
      mimeType: "application/octet-stream",
      buffer: bytes("synthetic lantern"),
    },
    {
      name: "disc.iso",
      mimeType: "application/octet-stream",
      buffer: bytes("synthetic disc"),
    },
  ]);
  await expect(page.getByText("Filed in gb/Lantern.gb")).toBeVisible();
  await expect(page.getByText("In library")).toBeVisible({ timeout: 15000 });
  await expect(
    page.getByText("Choose which system this game is for."),
  ).toBeVisible();
  expect(
    (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
  ).toEqual([]);
  await page.getByLabel("System").selectOption("gb");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await expect(page.getByText("Filed in gb/disc.iso")).toBeVisible({
    timeout: 15000,
  });
  await expect(page.getByText("Waiting for you")).toHaveCount(0);
  await page.screenshot({ path: "test-results/inbox.png", fullPage: true });
  let checking = false;
  await page.route("**/api/v1/inbox", async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: { ...(await response.json()), checking },
    });
  });
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 812 });
    checking = true;
    await page.getByRole("button", { name: "Check now" }).click();
    await expect(
      page.getByRole("button", { name: "Checking…" }),
    ).toBeDisabled();
    expect(
      (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
    ).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    await page.screenshot({ path: `test-results/checking-${width}.png` });
    checking = false;
    await expect(page.getByRole("button", { name: "Check now" })).toBeEnabled();
  }
});

test("create and revoke an API token", async ({ page, playwright }) => {
  await page.goto(base);
  await page.getByLabel("Username").fill("player");
  await page.getByLabel("Password").fill("synthetic test password");
  await page.getByText("Sign in", { exact: true }).click();
  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByLabel("Token name").fill("My phone");
  await page.getByRole("button", { name: "Create token" }).click();
  const secret = page.locator(".token code");
  await expect(secret).toHaveText(/^rh_/);
  const app = await playwright.request.newContext({
    extraHTTPHeaders: { Authorization: "Bearer " + (await secret.innerText()) },
  });
  const url = base + "/api/v1/";
  expect((await app.get(url + "library?page=0")).status()).toBe(200);
  expect((await app.post(url + "scan")).status()).toBe(403);
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 812 });
    expect(
      (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
    ).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
  }
  // The real token is hidden before the screenshot.
  await page.getByRole("button", { name: "Done" }).click();
  await page
    .locator(".panel", { hasText: "API tokens" })
    .screenshot({ path: "test-results/tokens.png" });
  await page.getByRole("button", { name: "Revoke My phone" }).click();
  await page.getByRole("button", { name: "Revoke", exact: true }).click();
  await expect(page.getByText("My phone")).toHaveCount(0);
  expect((await app.get(url + "library?page=0")).status()).toBe(401);
  await app.dispose();
});

test("remove missing games after confirming", async ({ page }) => {
  let gone = true;
  const sent: unknown[] = [];
  await page.route("**/api/v1/library?*", async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    if (gone && json.games) {
      json.missing = 2;
      json.games.forEach((g: { copies: number }, i: number) => {
        if (i < 2) g.copies = 0;
      });
    }
    await route.fulfill({ response, json });
  });
  await page.route("**/api/v1/games/remove-missing", async (route) => {
    sent.push(route.request().postDataJSON());
    gone = false;
    await route.fulfill({
      json: {
        removed: 1,
        kept: [{ title: "Star Quest", reason: "It has save backups." }],
      },
    });
  });
  await page.goto(base);
  await page.getByLabel("Username").fill("player");
  await page.getByLabel("Password").fill("synthetic test password");
  await page.getByText("Sign in", { exact: true }).click();
  await page.locator(".card .open").first().click();
  await page.getByRole("button", { name: "Remove from library" }).click();
  await page.getByRole("button", { name: "Cancel" }).click();
  await page.getByRole("button", { name: "Close" }).click();
  expect(sent).toEqual([]);
  // The filter is applied by the server, so the mocked games need its reply.
  await page.route("**/api/v1/library?*health=missing*", async (route) => {
    const url = route.request().url().replace("health=missing", "health=");
    const response = await route.fetch({ url });
    const json = await response.json();
    json.missing = gone ? 2 : 0;
    json.games = gone ? json.games.slice(0, 2) : [];
    json.matched = json.games.length;
    json.games.forEach((g: { copies: number }) => (g.copies = 0));
    await route.fulfill({ response, json });
  });
  await page.getByRole("button", { name: /^Missing\s*2$/ }).click();
  const all = page.getByRole("button", { name: "Remove all 2 missing" });
  await expect(all).toBeVisible();
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 812 });
    expect(
      (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
    ).toEqual([]);
  }
  await all.click();
  await expect(page.getByRole("dialog")).toContainText("cannot be undone");
  await page.screenshot({ path: "test-results/missing.png" });
  await page.getByRole("button", { name: "Remove games" }).click();
  await expect(page.getByText("1 game removed.")).toBeVisible();
  await expect(page.getByText("It has save backups.")).toBeVisible();
  await expect(all).toHaveCount(0);
  expect(sent).toEqual([{ games: null, count: 2 }]);
  expect(
    (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
  ).toEqual([]);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});

test("see a game's screenshots", async ({ page }) => {
  await page.route("**/api/v1/library?*", async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    if (json.games?.length) json.games[0].screenshots = ["sc1", "sc2", "sc3"];
    await route.fulfill({ response, json });
  });
  await page.route("**/api/v1/games/*/screenshots/*", (route) =>
    route.fulfill({ path: "public/icon192.png" }),
  );
  await page.goto(base);
  await page.getByLabel("Username").fill("player");
  await page.getByLabel("Password").fill("synthetic test password");
  await page.getByText("Sign in", { exact: true }).click();
  await page.locator(".card .open").first().click();
  const shots = page.getByRole("group", { name: "Screenshots" });
  await expect(shots.getByRole("button")).toHaveCount(3);
  const second = shots.getByRole("button", { name: "Screenshot 2" });
  const before = (await second.boundingBox())!.width;
  await second.click();
  await expect(second).toHaveAttribute("aria-pressed", "true");
  expect((await second.boundingBox())!.width).toBeGreaterThan(before * 1.8);
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 812 });
    expect(
      (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
    ).toEqual([]);
  }
  await shots.scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/screenshots.png" });
});

test("users keep their own collections and follow shared ones", async ({
  page,
}) => {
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
  const signIn = async (name: string, password: string) => {
    await page.getByLabel("Username", { exact: true }).fill(name);
    await page.getByLabel("Password", { exact: true }).fill(password);
    await page.getByText("Sign in", { exact: true }).click();
  };
  const library = page.getByRole("heading", { name: "Game library" });
  const add = async (game: string) => {
    await page.getByLabel("Add a game").fill(game);
    await page.getByRole("button", { name: "Add " + game }).click();
    await expect(
      page.getByRole("button", { name: "Remove " + game }),
    ).toBeVisible();
  };
  await page.goto(base);
  await signIn("player", "synthetic test password");
  await page.getByRole("link", { name: /^Family/ }).click();
  await page.getByLabel("Player username").fill("robin");
  await page.getByLabel("Player password").fill("synthetic adult password");
  await page.getByLabel("Account type").selectOption("standard");
  await page.getByText("Create player").click();
  await expect(page.getByRole("heading", { name: "robin" })).toBeVisible();
  await page.getByLabel("Player username").fill("wren");
  await page.getByLabel("Player password").fill("synthetic child password");
  await expect(page.getByLabel("Include unrated games")).toHaveCount(0);
  await page
    .getByLabel("Games they can see")
    .selectOption("Older kids · up to E10+ or PEGI 7");
  await expect(page.getByLabel("Include unrated games")).not.toBeChecked();
  await expect(page.getByText(/have no rating/)).toBeVisible();
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 812 });
    await page.getByText("Create player").scrollIntoViewIfNeeded();
    await check();
    await page.screenshot({ path: `test-results/preset-${width}.png` });
  }
  await page.getByText("Create player").click();
  const wren = page.getByRole("article", { name: "wren" });
  await wren.getByText("Play rules · revision 1").click();
  await expect(
    wren.getByRole("button", { name: "Older kids" }),
  ).toHaveAttribute("aria-pressed", "true");
  await expect(wren.getByLabel("Daily limit")).toHaveValue("1440");
  await page.screenshot({
    path: "test-results/preset-rules.png",
    fullPage: true,
  });
  await check();
  await wren.getByRole("button", { name: "Every game" }).click();
  await wren.getByRole("button", { name: "Save rules" }).click();
  await expect(wren.getByText("Play rules · revision 2")).toBeVisible();
  await expect(wren.getByLabel("Allow unrated games")).toBeChecked();
  await page.getByRole("link", { name: /^Collections/ }).click();
  await page.getByLabel("New collection for everyone").fill("Harbor picks");
  await page.getByRole("button", { name: "Create" }).click();
  await add("Seabird");
  await check();
  await page.getByRole("button", { name: "Close" }).click();
  await page.getByText("Sign out").click();

  await signIn("robin", "synthetic adult password");
  await expect(library).toBeVisible();
  await check();
  await page.getByRole("link", { name: /^Collections/ }).click();
  await page.getByRole("button", { name: "Open Harbor picks" }).click();
  await expect(page.getByRole("dialog")).toContainText("Seabird");
  await expect(page.getByRole("button", { name: /^Remove/ })).toHaveCount(0);
  await expect(page.getByLabel("Add a game")).toHaveCount(0);
  await page.getByRole("button", { name: "Close" }).click();
  await page.getByLabel("New collection").fill("Robin’s");
  await page.getByRole("button", { name: "Create" }).click();
  const follows = page.getByRole("checkbox", { name: "Harbor picks" });
  await follows.click(); // it changes once the server has saved it
  await expect(follows).toBeChecked();
  await expect(page.getByText("from Harbor picks")).toBeVisible();
  await add("Sky Port");
  await expect(page.getByRole("heading", { name: "2 games" })).toBeVisible();
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 812 });
    await check();
    await page.screenshot({ path: `test-results/collection-${width}.png` });
  }
  await page.getByRole("button", { name: "Close" }).click();
  await expect(page.getByText("follows Harbor picks")).toBeVisible();
  await page.screenshot({ path: "test-results/collections.png" });
  await check();
  await page.getByRole("button", { name: "Open Robin’s" }).click();
  await page.getByRole("button", { name: "Delete collection" }).click();
  await page
    .getByRole("dialog", { name: /Delete Robin/ })
    .getByRole("button", { name: "Delete collection" })
    .click();
  await expect(page.getByText("None yet. Create one above.")).toBeVisible();

  await page.getByRole("button", { name: "Password" }).click();
  await page.getByLabel("Current password").fill("synthetic adult password");
  await page.getByLabel("New password").fill("another synthetic password");
  await check();
  await page.getByRole("button", { name: "Change password" }).click();
  await expect(page.getByText(/^Password changed/)).toBeVisible();
  await page.getByRole("button", { name: "Close" }).click();
  await page.getByText("Sign out").click();
  await signIn("robin", "another synthetic password");
  await expect(library).toBeVisible();
});

test("play hours are entered in local time", async ({ browser }) => {
  const context = await browser.newContext({ timezoneId: "America/New_York" });
  const page = await context.newPage();
  const check = async (name: string) => {
    for (const width of [1280, 375]) {
      await page.setViewportSize({ width, height: 812 });
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      expect(
        (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
      ).toEqual([]);
      await page.screenshot({
        path: `test-results/${name}-${width}.png`,
        fullPage: true,
      });
    }
  };
  await page.goto(base);
  await page.getByLabel("Username").fill("player");
  await page.getByLabel("Password").fill("synthetic test password");
  await page.getByText("Sign in", { exact: true }).click();
  await page.getByRole("link", { name: /^Family/ }).click();
  await page.getByLabel("Player username").fill("lark");
  await page.getByLabel("Player password").fill("synthetic child password");
  await page.getByText("Create player").click();
  const lark = page.getByRole("article", { name: "lark" });
  const start = lark.getByLabel("Earliest start");
  const switchZone = lark.getByRole("button", { name: "Use my time zone" });
  await lark.getByText("Play rules · not set up").click();
  await expect(lark.getByText("hours in America/New York")).toBeVisible();
  await expect(lark.getByText(/midnight UTC, [78]:00 PM your/)).toBeVisible();
  await expect(switchZone).toHaveCount(0);
  await start.fill("7");
  await lark.getByLabel("Weekday end").fill("20");
  await lark.getByLabel("Weekend end").fill("20");
  await lark.getByRole("button", { name: "Save rules" }).click();
  await expect(lark.getByText("Play rules · revision 1")).toBeVisible();

  await page.reload();
  await lark.getByText("Play rules · revision 1").click();
  await expect(start).toHaveValue("7");
  await expect(lark.getByLabel("Weekday end")).toHaveValue("20");
  await expect(lark.getByText("7:00 AM", { exact: true })).toBeVisible();
  await expect(lark.getByText("8:00 PM", { exact: true })).toHaveCount(2);
  await expect(switchZone).toHaveCount(0);
  await check("local-hours");

  // Rules saved before zones existed are in UTC until a parent switches them.
  let saved: { zone: string; start: number } | undefined;
  await page.route("**/api/v1/policies", async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    for (const entry of json) entry.rules.zone = "UTC";
    await route.fulfill({ response, json });
  });
  await page.route("**/api/v1/policies/*", async (route) => {
    saved = route.request().postDataJSON();
    await route.continue();
  });
  await page.reload();
  await lark.getByText("Play rules · revision 1").click();
  await expect(lark.getByText("hours in UTC", { exact: false })).toBeVisible();
  await expect(lark.getByText(/browser is in America\/New York/)).toBeVisible();
  await check("utc-hours");
  await lark.getByRole("button", { name: "Save rules" }).click();
  await expect(lark.getByText("Play rules · revision 2")).toBeVisible();
  expect(saved).toMatchObject({ zone: "UTC", start: 7 });
  await switchZone.click();
  await expect(start).toBeFocused();
  await expect(start).toHaveValue("7");
  await expect(lark.getByText(/check them before saving/)).toBeVisible();
  await check("switched-hours");
  await lark.getByRole("button", { name: "Save rules" }).click();
  await expect(lark.getByText("Play rules · revision 3")).toBeVisible();
  expect(saved).toMatchObject({ zone: "America/New_York", start: 7 });
  await context.close();
});

test("enable a disabled account again", async ({ page }) => {
  const check = async (name: string) => {
    for (const width of [1280, 375]) {
      await page.setViewportSize({ width, height: 812 });
      await disabled.scrollIntoViewIfNeeded();
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      expect(
        (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
      ).toEqual([]);
      await page.screenshot({ path: `test-results/${name}-${width}.png` });
    }
  };
  const create = async (name: string) => {
    await page.getByLabel("Player username").fill(name);
    await page.getByLabel("Player password").fill("synthetic child password");
    await page.getByText("Create player").click();
  };
  const plover = page.getByRole("article", { name: "plover" });
  const disabled = page.getByRole("region", { name: "Disabled accounts" });
  const dialog = page.getByRole("dialog");
  await page.goto(base);
  await page.getByLabel("Username").fill("player");
  await page.getByLabel("Password").fill("synthetic test password");
  await page.getByText("Sign in", { exact: true }).click();
  await page.getByRole("link", { name: /^Family/ }).click();
  await create("plover");
  await plover.getByRole("button", { name: "Disable account" }).click();
  await expect(dialog).toContainText("You can enable the account again");
  await dialog.getByRole("button", { name: "Disable account" }).click();
  await expect(plover).toHaveCount(0);
  await expect(disabled).toContainText("plover");

  await create("Plover");
  await expect(page.getByRole("alert")).toContainText(
    "plover is a disabled account. Enable it",
  );
  await expect(page.getByRole("alert")).toBeInViewport();
  await check("disabled-accounts");
  await disabled.getByRole("button", { name: "Enable plover" }).click();
  await expect(dialog).toContainText("the password they had");
  await expect(dialog).toContainText("Handhelds stay revoked");
  await check("enable-account");
  await dialog.getByRole("button", { name: "Enable account" }).click();
  await expect(plover).toBeVisible();
  await expect(disabled).toHaveCount(0);

  await page.getByText("Sign out").click();
  await page.getByLabel("Username", { exact: true }).fill("plover");
  await page
    .getByLabel("Password", { exact: true })
    .fill("synthetic child password");
  await page.getByText("Sign in", { exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Your games", exact: true }),
  ).toBeVisible();
});

test("change a decision and ask again after a no", async ({ page }) => {
  const check = async (name: string) => {
    for (const width of [1280, 375]) {
      await page.setViewportSize({ width, height: 812 });
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      expect(
        (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
      ).toEqual([]);
      await page.screenshot({ path: `test-results/${name}-${width}.png` });
    }
    await page.setViewportSize({ width: 1280, height: 812 });
  };
  const signIn = async (name: string, password: string) => {
    await page.getByLabel("Username", { exact: true }).fill(name);
    await page.getByLabel("Password", { exact: true }).fill(password);
    await page.getByText("Sign in", { exact: true }).click();
  };
  const owner = async () => {
    await page.getByText("Sign out").click();
    await signIn("player", "synthetic test password");
    await page.getByRole("link", { name: /^Requests/ }).click();
  };
  const child = async () => {
    await page.getByText("Sign out").click();
    await signIn("finch", "synthetic child password");
  };
  const row = page.getByRole("listitem").filter({ hasText: "finch" });
  const card = page.locator(".card").filter({ hasText: "Moon Bay" });
  await page.goto(base);
  await signIn("player", "synthetic test password");
  await page.getByRole("link", { name: /^Family/ }).click();
  await page.getByLabel("Player username").fill("finch");
  await page.getByLabel("Player password").fill("synthetic child password");
  await page.getByText("Create player").click();
  await page.getByRole("checkbox", { name: "finch" }).check();
  await page.getByLabel("Shared collection").selectOption({ label: "Weekend" });
  await page.getByRole("button", { name: "Share choices" }).click();
  await expect(page.getByRole("checkbox", { name: "finch" })).not.toBeChecked();

  await child();
  await card.getByRole("button", { name: "Request game" }).click();
  await expect(card.getByText("Requested", { exact: true })).toBeVisible();
  await owner();
  await row.getByRole("button", { name: "Decline" }).click();
  await expect(row.getByText("Declined", { exact: true })).toBeVisible();

  await child();
  await expect(card.getByText("Not approved")).toBeVisible();
  await expect(page.getByText("Moon Bay · declined")).toBeVisible();
  await page.getByRole("button", { name: "Dismiss" }).click();
  await expect(page.getByText("Moon Bay · declined")).toHaveCount(0);
  await check("ask-again");
  await card.getByRole("button", { name: "Ask again" }).click();
  await expect(card.getByText("Requested", { exact: true })).toBeVisible();

  // The same answer again is news again.
  await owner();
  await expect(row.getByText("Pending", { exact: true })).toBeVisible();
  await row.getByRole("button", { name: "Decline" }).click();
  await expect(row.getByText("Declined", { exact: true })).toBeVisible();
  await child();
  await expect(page.getByText("Moon Bay · declined").first()).toBeVisible();

  await owner();
  await row.getByRole("button", { name: "Approve Moon Bay for finch" }).click();
  await expect(row.getByText("Approved", { exact: true })).toBeVisible();
  await check("decisions");
  const back = row.getByRole("button", { name: "Take back Moon Bay" });
  const dialog = page.getByRole("dialog", { name: /^Take back approval/ });
  await back.click();
  await expect(dialog).toContainText("until that handheld next syncs");
  await check("take-back");
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(row.getByText("Approved", { exact: true })).toBeVisible();

  // Someone else changes it while this screen still shows the old decision.
  const { requests } = await page.evaluate(async () =>
    (await fetch("/api/v1/family")).json(),
  );
  const { person, offer } = requests[0];
  const decide = (action: string, was: string) =>
    page.evaluate(
      async ([path, was]) =>
        (
          await fetch("/api/v1/requests/" + path, {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-Requested-With": "web",
            },
            body: JSON.stringify({ was }),
          })
        ).status,
      [`${person}/${offer}/${action}`, was],
    );
  await back.click();
  expect(await decide("declined", "approved")).toBe(200);
  await dialog.getByRole("button", { name: "Take back" }).click();
  await expect(page.getByRole("alert")).toContainText("has changed");
  await expect(row.getByText("Declined", { exact: true })).toBeVisible();
  expect(await decide("approved", "declined")).toBe(200);
  await page.reload();
  await back.click();
  await dialog.getByRole("button", { name: "Take back" }).click();
  await expect(row.getByText("Declined", { exact: true })).toBeVisible();

  // A stand-in for a paired handheld's collection.
  const shelf = {
    id: 99,
    name: "Pocket",
    kind: "device",
    person,
    device: "d1",
    editable: true,
    games: ["a", "b"],
    follows: [],
    total: 2,
  };
  const game = { platform: "GB", own: true, from: [], state: "approval" };
  let added: unknown;
  await page.route("**/api/v1/collections", (route) =>
    route.fulfill({ json: [shelf] }),
  );
  await page.route("**/api/v1/collections/99", async (route) => {
    if (route.request().method() === "POST") {
      added = route.request().postDataJSON();
      await route.fulfill({ json: { id: 99 } });
      return;
    }
    await route.fulfill({
      json: {
        ...shelf,
        contents: [
          {
            ...game,
            id: "a",
            title: "Moon Bay",
            request: added ? "pending" : "declined",
          },
          { ...game, id: "b", title: "Seabird", request: "pending" },
        ],
      },
    });
  });
  await child();
  await expect(page.getByText("Moon Bay · no longer approved")).toHaveCount(2);
  await page.getByRole("link", { name: /^Collections/ }).click();
  await page.getByRole("button", { name: "Open Pocket" }).click();
  const ask = page.getByRole("button", { name: /^Ask/ });
  await expect(ask).toHaveCount(1);
  await expect(page.getByText("Not approved")).toBeVisible();
  await check("handheld-ask-again");
  await ask.click();
  await expect(ask).toHaveCount(0);
  expect(added).toEqual({ add: ["a"] });
});

test("see which files a scan skipped", async ({ page }) => {
  await page.route("**/api/v1/library?*", async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    if (json.job)
      json.job.skipped = {
        total: 140,
        files: [
          {
            path: "gb/Pok\\xe9 " + "long".repeat(30) + ".gb",
            reason: "Its name or folder is not UTF-8. Rename it.",
          },
          {
            path: "psx/Set.m3u",
            reason: "Disc 2.chd is missing or can't be used.",
          },
        ],
        unsupported: {
          total: 60,
          extensions: [
            { extension: ".xyz", count: 40 },
            { extension: "", count: 12 },
            { extension: ".bin", count: 3 },
          ],
        },
      };
    await route.fulfill({ response, json });
  });
  await page.goto(base);
  await page.getByLabel("Username").fill("player");
  await page.getByLabel("Password").fill("synthetic test password");
  await page.getByText("Sign in", { exact: true }).click();
  const skipped = page.getByText("200 files skipped in the last scan");
  await expect(page.getByText("Disc 2.chd is missing")).toBeHidden();
  await skipped.click();
  await expect(page.getByText("Disc 2.chd is missing")).toBeVisible();
  await expect(page.getByText("Showing the first 2.")).toBeVisible();
  await expect(page.getByText("60 files didn’t become games")).toBeVisible();
  for (const line of [".xyz: 40", "No usual extension: 12", "Others: 5"])
    await expect(page.locator(".skipped li", { hasText: line })).toBeVisible();
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 812 });
    expect(
      (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
    ).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    await page.screenshot({ path: `test-results/skipped-${width}.png` });
  }
});

test("see which games a handheld skipped and why", async ({ page }) => {
  // Server tests cover real reports. Here one is simulated for the screens.
  const reason = "The handheld has no folder for this system.";
  const game = (title: string, state: string, more = {}) => ({
    id: title,
    title,
    platform: "Game Boy",
    own: true,
    from: [],
    state,
    ...more,
  });
  const shelf = {
    id: 90,
    name: "Pocket",
    kind: "device",
    person: null,
    device: "pocket",
    editable: true,
    games: [],
    follows: [],
    total: 3,
  };
  const device = {
    id: "pocket",
    person: null,
    name: "Pocket",
    state: "approved",
    version: "1",
    seen: 1798016279,
    free: 1000,
    online: 1,
    revision: 3,
    applied: 3,
    report: "applied",
    report_detail: "",
    skipped: 2,
    kept: 1,
  };
  await page.route("**/api/v1/collections", (route) =>
    route.fulfill({ json: [shelf] }),
  );
  await page.route("**/api/v1/collections/90", (route) =>
    route.fulfill({
      json: {
        ...shelf,
        contents: [
          game("Seabird", "installed"),
          game("Sky Port", "skipped", { reason }),
          game("Star Quest", "skipped", {
            reason:
              "It was deleted on the handheld. To install it again, remove it here, let the handheld sync, then add it back.",
          }),
        ],
      },
    }),
  );
  await page.route("**/api/v1/devices", (route) =>
    route.fulfill({ json: [device] }),
  );
  const check = async (name: string) => {
    for (const width of [1280, 375]) {
      await page.setViewportSize({ width, height: 812 });
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      expect(
        (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
      ).toEqual([]);
      await page.screenshot({ path: `test-results/${name}-${width}.png` });
    }
  };
  await page.goto(base);
  await page.getByLabel("Username").fill("player");
  await page.getByLabel("Password").fill("synthetic test password");
  await page.getByText("Sign in", { exact: true }).click();
  await page.getByRole("link", { name: /^Collections/ }).click();
  await page.getByRole("button", { name: "Open Pocket" }).click();
  const games = page.getByRole("list", { name: "Games in this collection" });
  const skipped = games.getByRole("listitem").filter({ hasText: "Sky Port" });
  await expect(skipped).toContainText("Skipped");
  await expect(skipped).toContainText(reason);
  await expect(
    games.getByRole("listitem").filter({ hasText: "Seabird" }),
  ).toContainText("On the handheld");
  await check("skipped-games");
  await page.getByRole("button", { name: "Close" }).click();
  await page.setViewportSize({ width: 1280, height: 812 });
  await page.getByRole("link", { name: /^Devices/ }).click();
  const card = page.getByRole("article", { name: "Pocket" });
  await expect(card).toContainText("2 games skipped");
  await expect(card).toContainText("1 removed game stayed on the handheld");
  await expect(card).not.toContainText("Up to date");
  await card.scrollIntoViewIfNeeded();
  await check("skipped-device");
});

test("approve a game onto a handheld", async ({ page }) => {
  // Stand-ins for paired handhelds and the requests of their players.
  const finch = { person: 1, name: "finch", status: "pending", game: "a" };
  const wren = { ...finch, person: 2, name: "wren" };
  const pocket = { id: "d1", name: "Pocket", state: "queued" };
  type Row = Omit<typeof finch, "game"> & {
    offer: number;
    title: string;
    game: string | null;
    handhelds: (typeof pocket)[];
  };
  const requests: Row[] = [
    { ...finch, offer: 1, title: "Moon Bay", handhelds: [] },
    { ...wren, offer: 1, title: "Moon Bay", handhelds: [] },
    { ...finch, offer: 2, title: "Seabird", handhelds: [] },
    { ...finch, offer: 3, title: "Future", game: null, handhelds: [] },
    {
      ...wren,
      person: 3,
      name: "ibis",
      offer: 1,
      title: "Moon Bay",
      handhelds: [],
    },
  ];
  const device = (id: string, name: string, person: number) => ({
    id,
    name,
    person,
    revision: 1,
  });
  const sent: unknown[] = [];
  let waiting: { id: number; title: string }[] = [];
  await page.route("**/api/v1/family", async (route) => {
    const json = await (await route.fetch()).json();
    await route.fulfill({
      json: {
        ...json,
        devices: [
          device("d1", "Pocket", 1),
          device(
            "d2",
            "Living room handheld with a name as long as one can be, 60",
            2,
          ),
          device("d3", "Travel", 2),
        ],
        requests,
        waiting,
      },
    });
  });
  await page.route("**/api/v1/requests/**", async (route) => {
    const body = route.request().postDataJSON();
    sent.push(body);
    const [person, offer, action] = route.request().url().split("/").slice(-3);
    const row = requests.find(
      (r) => r.person === Number(person) && r.offer === Number(offer),
    )!;
    const names: Record<string, string> = { d1: "Pocket", d3: "Travel" };
    row.status = action;
    row.handhelds = body.device
      ? [
          {
            id: body.device,
            name: names[body.device],
            state: row.game ? "queued" : "missing",
          },
        ]
      : [];
    if (!row.game) waiting = [{ id: row.offer, title: row.title }];
    await route.fulfill({ json: { status: action, handhelds: row.handhelds } });
  });
  await page.route("**/api/v1/fulfillment/3", async (route) => {
    const row = requests.find((r) => r.offer === 3)!;
    row.game = "f";
    row.handhelds = [{ ...pocket, state: "blocked" }];
    waiting = [];
    await route.fulfill({ json: { available: true, requests: [row] } });
  });
  const check = async (name: string) => {
    for (const width of [1280, 375]) {
      await page.setViewportSize({ width, height: 812 });
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      expect(
        (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
      ).toEqual([]);
      await page.screenshot({
        path: `test-results/${name}-${width}.png`,
        fullPage: true,
      });
    }
    await page.setViewportSize({ width: 1280, height: 812 });
  };
  await page.goto(base);
  await page.getByLabel("Username", { exact: true }).fill("player");
  await page
    .getByLabel("Password", { exact: true })
    .fill("synthetic test password");
  await page.getByText("Sign in", { exact: true }).click();
  await page.getByRole("link", { name: /^Requests/ }).click();
  const row = (title: string, name: string) =>
    page
      .getByRole("listitem")
      .filter({ hasText: title })
      .filter({ hasText: name });
  const approve = (title: string, name: string) =>
    row(title, name).getByRole("button", { name: "Approve" }).click();
  const told = page.getByRole("status");
  await expect(page.getByLabel("Handheld for Moon Bay, finch")).toHaveValue(
    "d1",
  );
  await check("approve-onto-handheld");

  // The only handheld is already picked.
  await approve("Moon Bay", "finch");
  await expect(told).toHaveText(
    "Moon Bay approved for finch. Goes to Pocket at its next sync.",
  );
  expect(sent.pop()).toEqual({ was: "pending", device: "d1" });

  // With several, nothing is approved until one is picked.
  await approve("Moon Bay", "wren");
  await expect(
    row("Moon Bay", "wren").getByText("Pending", { exact: true }),
  ).toBeVisible();
  expect(sent).toEqual([]);
  await page.getByLabel("Handheld for Moon Bay, wren").selectOption("d3");
  await approve("Moon Bay", "wren");
  await expect(told).toContainText("Goes to Travel at its next sync.");
  expect(sent.pop()).toEqual({ was: "pending", device: "d3" });

  // Approving alone, by choice or because there is no handheld.
  await page.getByLabel("Handheld for Seabird, finch").selectOption("none");
  await approve("Seabird", "finch");
  await expect(told).toContainText("Seabird approved for finch. Not on a");
  expect(sent.pop()).toEqual({ was: "pending" });
  await expect(page.getByLabel("Handheld for Moon Bay, ibis")).toHaveCount(0);
  await approve("Moon Bay", "ibis");
  await expect(told).toContainText("Moon Bay approved for ibis. Not on a");
  expect(sent.pop()).toEqual({ was: "pending" });

  // A title without a file keeps the choice until one is linked.
  await approve("Future", "finch");
  await expect(told).toContainText("Goes to Pocket once it has a game file.");
  await check("approved-onto-handheld");
  await page.getByRole("button", { name: "Link a game" }).click();
  await page.getByLabel("Search available games").fill("Seabird");
  await page.getByRole("button", { name: "Use this game" }).click();
  await page.getByRole("button", { name: "Link game", exact: true }).click();
  await expect(told).toHaveText(
    "Game linked. finch: Can’t go to Pocket: play rules block it.",
  );
});

test("find games and backups without typing accents", async ({ page }) => {
  await page.route("**/api/v1/saves", (route) =>
    route.fulfill({
      json: {
        versions: ["Tidal Café", "Moon Bay"].map((title, i) => ({
          id: "v" + i,
          person: null,
          game: "g" + i,
          title,
          device: "Handheld",
          name: "save" + i + ".srm",
          sha: "0".repeat(64),
          size: 8192,
          created: 1750000000 + i,
        })),
        restores: [],
      },
    }),
  );
  await page.goto(base);
  await page.getByLabel("Username").fill("player");
  await page.getByLabel("Password").fill("synthetic test password");
  await page.getByText("Sign in", { exact: true }).click();
  const shot = async (name: string) => {
    for (const width of [1280, 375]) {
      await page.setViewportSize({ width, height: 812 });
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      expect(
        (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
      ).toEqual([]);
      await page.screenshot({ path: `test-results/${name}-${width}.png` });
    }
    await page.setViewportSize({ width: 1280, height: 812 });
  };
  const search = page.getByLabel("Search games");
  const cards = page.locator(".card");
  for (const [query, title] of [
    ["cafe", "Tidal Café"],
    ["CAFÉ", "Tidal Café"],
    ["móón", "Moon Bay"],
  ]) {
    await search.fill(query);
    await expect(cards).toHaveCount(1);
    await expect(cards).toContainText(title);
  }
  await search.fill("cafés");
  await expect(cards).toHaveCount(0);
  await search.fill("cafe");
  await expect(cards).toHaveCount(1);
  await shot("accents-library");

  await page.getByRole("link", { name: /^Collections/ }).click();
  await page.getByLabel("New collection for everyone").fill("Accents");
  await page.getByRole("button", { name: "Create" }).click();
  const results = page.getByRole("list", { name: "Search results" });
  for (const [query, title] of [
    ["MÓÓN", "Moon Bay"],
    ["CAFE", "Tidal Café"],
  ]) {
    await page.getByLabel("Add a game").fill(query);
    await expect(results.getByRole("listitem")).toHaveCount(1);
    await expect(results).toContainText(title);
  }
  await shot("accents-picker");
  await page.getByRole("button", { name: "Add Tidal Café" }).click();
  await expect(
    page.getByRole("button", { name: "Remove Tidal Café" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Close" }).click();

  await page.getByRole("link", { name: /^Backups/ }).click();
  const backups = page.getByRole("article");
  await expect(backups).toHaveCount(2);
  await page.getByLabel("Filter backups").fill("CAFE");
  await expect(backups).toHaveCount(1);
  await expect(backups).toContainText("Tidal Café");
  await shot("accents-saves");
  await page.getByLabel("Filter backups").fill("cafés");
  await expect(backups).toHaveCount(0);
});

test("correct a wrong IGDB match", async ({ page }) => {
  const sent: unknown[] = [];
  const searched: (string | null)[] = [];
  let match: number | null = 1;
  let down = false;
  await page.route("**/api/v1/library?*", async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    if (json.games?.length) {
      json.games[0].title = match === 1 ? "Wrong Moon" : "Right Moon";
      json.games[0].cover = match === 1 ? 1 : 0;
    }
    await route.fulfill({ response, json });
  });
  await page.route("**/api/v1/covers/*", (route) =>
    route.fulfill({ path: "public/icon192.png" }),
  );
  await page.route("**/api/v1/find/cover/*", (route) =>
    route.fulfill({ path: "public/icon192.png" }),
  );
  await page.route("**/api/v1/igdb/games/*", (route) => {
    if (down)
      return route.fulfill({
        status: 502,
        json: { detail: "Could not reach IGDB." },
      });
    const request = route.request();
    if (request.method() === "POST") {
      const body = request.postDataJSON();
      sent.push(body);
      match = body.match;
      return route.fulfill({ json: { state: match ? "matched" : "none" } });
    }
    const q = new URL(request.url()).searchParams.get("q");
    searched.push(q);
    return route.fulfill({
      json: {
        state: match ? "matched" : "none",
        match,
        own: { details: false, cover: true },
        search: q || "Moon",
        games: [
          { id: 1, name: "Wrong Moon", year: 2024, cover: "co1abc" },
          {
            id: 5,
            name: "Right Moon: The Long Synthetic Subtitle of the Harbor",
            year: 1990,
            cover: null,
          },
        ],
      },
    });
  });
  await page.goto(base);
  await page.getByLabel("Username").fill("player");
  await page.getByLabel("Password").fill("synthetic test password");
  await page.getByText("Sign in", { exact: true }).click();
  const card = page.locator(".card .open").first();
  await card.click();
  await expect(
    page.getByRole("dialog", { name: "Wrong Moon" }).locator("img.art"),
  ).toBeVisible();
  const change = page.getByRole("button", { name: "Change IGDB match" });
  await change.click();
  const dialog = page.getByRole("dialog", { name: /^IGDB match for/ });
  await expect(dialog.getByLabel("Search IGDB")).toHaveValue("Moon");
  await expect(dialog.getByText("Your own cover file is used")).toBeVisible();
  await expect(dialog.getByText("Current", { exact: true })).toBeVisible();
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 812 });
    expect(await dialog.evaluate((d) => d.scrollWidth <= d.clientWidth)).toBe(
      true,
    );
    expect(
      (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
    ).toEqual([]);
    await page.screenshot({ path: `test-results/match-${width}.png` });
  }
  await dialog.getByLabel("Search IGDB").fill("Right");
  await dialog.getByRole("button", { name: "Search", exact: true }).click();
  await expect.poll(() => searched).toEqual(["", "Right"]);

  // A failure is explained and leaves the choice open.
  const right = dialog.getByRole("button", { name: /^Use this: Right Moon/ });
  down = true;
  await right.click();
  await expect(dialog.getByRole("alert")).toContainText(
    "Could not reach IGDB.",
  );
  down = false;
  await right.click();
  await expect(dialog.getByRole("status")).toContainText(
    "now matched to Right Moon",
  );
  await dialog.getByRole("button", { name: "Done" }).click();
  const detail = page.getByRole("dialog", { name: "Right Moon" });
  await expect(detail.locator("svg.art")).toBeVisible();
  await expect(detail.locator("img.art")).toHaveCount(0);

  await change.click();
  await dialog.getByRole("button", { name: "None of these" }).click();
  await expect(dialog.getByRole("status")).toContainText("no IGDB match now");
  expect(sent).toEqual([{ match: 5 }, { match: null }]);
});

test("an expired sign-in returns to the same page", async ({
  page,
  context,
}) => {
  const signIn = async () => {
    await page.getByLabel("Username").fill("player");
    await page
      .getByLabel("Password", { exact: true })
      .fill("synthetic test password");
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
  };
  await page.goto(base + "/#devices");
  // A mistyped password is not a sign-in that ended.
  await page.getByLabel("Username").fill("player");
  await page.getByLabel("Password", { exact: true }).fill("not the password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("Check your username");
  await page.waitForLoadState("networkidle");
  await expect(page.getByText("Sign in to your library.")).toBeVisible();
  await signIn();
  const nav = page.getByRole("navigation", { name: "Sections" });
  await expect(nav).toBeVisible();
  // A wrong password gets the same answer but does not end the sign-in.
  await page.getByRole("button", { name: "Password", exact: true }).click();
  const dialog = page.getByRole("dialog");
  for (const box of await dialog.locator("input").all())
    await box.fill("not the right password");
  const asked = page.waitForResponse("**/api/v1/session");
  await dialog.locator("form button:not([type=button])").click();
  await asked;
  await expect(dialog.getByRole("alert")).toContainText("Check your username");
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 812 });
    // The dialog from before is still open the first time.
    await context.clearCookies();
    await expect(
      page.getByText("Your sign-in has ended. Sign in again to continue."),
    ).toBeVisible({ timeout: 20000 });
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(nav).toHaveCount(0);
    expect(
      (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
    ).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    await page.screenshot({ path: `test-results/ended-${width}.png` });
    await signIn();
    await expect(nav).toBeVisible();
    expect(new URL(page.url()).hash).toBe("#devices");
    await expect(
      page.getByRole("heading", { name: "Add a handheld" }),
    ).toBeVisible();
  }
});

test("an upload a proxy refuses says what to do instead", async ({ page }) => {
  await page.goto(base + "/#inbox");
  await page.getByLabel("Username").fill("player");
  await page
    .getByLabel("Password", { exact: true })
    .fill("synthetic test password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  let cut = false;
  await page.route("**/api/v1/inbox/upload?*", (route) =>
    cut
      ? route.abort("connectionreset")
      : route.fulfill({ status: 413, body: "<h1>Too large</h1>" }),
  );
  for (const [width, message] of [
    [1280, "doesn’t allow files this large"],
    [375, "The upload was cut off"],
  ] as const) {
    await page.setViewportSize({ width, height: 812 });
    cut = width === 375;
    await page.locator("input[type=file]").setInputFiles({
      name: "Large.gb",
      mimeType: "application/octet-stream",
      // Playwright runs in Node, but the web build's types leave out its Buffer.
      buffer: (
        globalThis as unknown as { Buffer: { from(s: string): never } }
      ).Buffer.from("synthetic"),
    });
    const alert = page.getByRole("alert").filter({ hasText: message });
    await expect(alert).toContainText("copy the file into .retroharbor/inbox");
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    await page.screenshot({ path: `test-results/refused-${width}.png` });
  }
});

test("extra time and unsaved play rules do not undo each other", async ({
  page,
}) => {
  await page.goto(base + "/#family");
  await page.getByLabel("Username").fill("player");
  await page
    .getByLabel("Password", { exact: true })
    .fill("synthetic test password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByLabel("Player username").fill("heron");
  await page.getByLabel("Player password").fill("synthetic child password");
  await page.getByText("Create player").click();
  const heron = page.getByRole("article", { name: "heron" });
  const daily = heron.getByLabel("Daily limit");
  const save = heron.getByRole("button", { name: "Save rules" });
  await heron.getByText("Play rules · not set up").click();
  await daily.fill("60");
  await save.click();
  await expect(heron.getByText("Play rules · revision 1")).toBeVisible();

  await daily.fill("45");
  await heron.getByRole("button", { name: "+15 min now" }).click();
  await expect(heron.getByText("Play rules · revision 2")).toBeVisible();
  await expect(daily).toHaveValue("45");
  const extra = heron.getByText(/^Extra time/);
  await expect(extra).toBeVisible();

  // Someone else's change to another field comes in beside the edit.
  await page.evaluate(async () => {
    const entries = await (await fetch("/api/v1/policies")).json();
    const entry = entries.find(
      (e: { rules: { daily: number } }) => e.rules.daily === 60,
    );
    await fetch("/api/v1/policies/" + entry.person, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Requested-With": "web",
      },
      body: JSON.stringify({ ...entry.rules, weekly: 300 }),
    });
  });
  await expect(heron.getByLabel("Weekly limit")).toHaveValue("300", {
    timeout: 20000,
  });
  await expect(daily).toHaveValue("45");

  await save.click();
  await expect(heron.getByText("Play rules · revision 4")).toBeVisible();
  await expect(extra).toBeVisible();
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 812 });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
  }
  await page.reload();
  await heron.getByText("Play rules · revision 4").click();
  await expect(daily).toHaveValue("45");
  await expect(heron.getByLabel("Weekly limit")).toHaveValue("300");
  await expect(extra).toBeVisible();
});

test("adults browse the library and add games from it", async ({ page }) => {
  const signIn = async (name: string, password: string) => {
    await page.getByLabel("Username", { exact: true }).fill(name);
    await page.getByLabel("Password", { exact: true }).fill(password);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
  };
  const create = async (name: string, type: string) => {
    await page.getByLabel("Player username").fill(name);
    await page.getByLabel("Player password").fill("synthetic player password");
    await page.getByLabel("Account type").selectOption(type);
    await page.getByText("Create player").click();
    await expect(page.getByRole("heading", { name })).toBeVisible();
  };
  const look = async (name: string) => {
    for (const width of [1280, 375, 320]) {
      await page.setViewportSize({ width, height: 812 });
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      // Labels must fit their own tab, not run into the next one.
      expect(
        await page
          .locator(".tabs > a")
          .evaluateAll((tabs) =>
            tabs.every((t) => t.scrollWidth <= t.clientWidth),
          ),
      ).toBe(true);
      expect(
        (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
      ).toEqual([]);
      await page.screenshot({ path: `test-results/${name}-${width}.png` });
    }
    await page.setViewportSize({ width: 1280, height: 812 });
  };
  await page.goto(base + "/#family");
  await signIn("player", "synthetic test password");
  await create("sandpiper", "standard");
  await create("turnstone", "child");
  await page.getByRole("link", { name: /^Collections/ }).click();
  await page.getByLabel("New collection for everyone").fill("Shared shelf");
  await page.getByRole("button", { name: "Create" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Close" }).click();
  await page.getByText("Sign out").click();

  // The handheld is synthetic; the server's own tests cover adding to one.
  const sent: unknown[] = [];
  await page.route("**/api/v1/library?*", async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    json.collections.push({
      id: 9001,
      name: "Pocket one",
      kind: "device",
      games: [],
    });
    await route.fulfill({ response, json });
  });
  await page.route("**/api/v1/collections/9001", (route) => {
    sent.push(route.request().postDataJSON());
    return route.fulfill({ json: { id: 9001 } });
  });
  await signIn("sandpiper", "synthetic player password");
  const games = page.getByRole("list", { name: "Games", exact: true });
  await expect(games.getByRole("listitem")).not.toHaveCount(0);
  await expect(page.getByRole("link", { name: "Library" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  // None of the administrator's tools.
  await expect(page.getByRole("button", { name: /can library/ })).toHaveCount(
    0,
  );
  await expect(page.getByRole("group", { name: "File status" })).toHaveCount(0);
  await look("adult-library");
  await page.getByLabel("Search games").fill("seabird");
  await expect(games.getByRole("listitem")).toHaveCount(1);
  await games.getByRole("button", { name: /Seabird/ }).click();
  const detail = page.getByRole("dialog", { name: "Seabird" });
  await expect(detail.getByText("Platform")).toBeVisible();
  await expect(
    detail.getByRole("button", { name: /IGDB|Remove from library/ }),
  ).toHaveCount(0);
  await look("adult-detail");
  await detail.getByRole("button", { name: "Select" }).click();
  await detail.getByRole("button", { name: "Close" }).click();
  const dock = page.getByRole("region", { name: "Selected games" });
  await expect(dock.getByRole("button")).toHaveText([
    "Add to collection",
    "Clear",
  ]);
  await dock.getByRole("button", { name: "Add to collection" }).click();
  const dialog = page.getByRole("dialog", { name: "Add to collection" });
  // Only what this person may change is offered.
  await expect(dialog.getByRole("option")).toHaveText([
    "Choose collection",
    "Pocket one · handheld",
  ]);
  await look("adult-collect");
  await dialog
    .getByLabel("Existing collection")
    .selectOption("Pocket one · handheld");
  await dialog.getByRole("button", { name: "Add games" }).click();
  await expect(dialog).toHaveCount(0);
  expect(sent).toEqual([{ add: [expect.any(String)] }]);

  await games.getByRole("checkbox", { name: "Select Seabird" }).click();
  await dock.getByRole("button", { name: "Add to collection" }).click();
  await dialog.getByLabel("Collection name").fill("Sandpiper picks");
  await dialog.getByRole("button", { name: "Create collection" }).click();
  await expect(page.getByText("Sandpiper picks · collection")).toBeVisible();
  await expect(page.getByRole("button", { name: "Rename" })).toBeVisible();
  await expect(games.getByRole("listitem")).toHaveCount(1);
  await page.getByLabel("Collection", { exact: true }).selectOption({
    label: "Shared shelf",
  });
  await expect(page.getByText("Shared shelf · collection")).toBeVisible();
  await expect(page.getByRole("button", { name: "Rename" })).toHaveCount(0);
  await page.getByRole("link", { name: /^Collections/ }).click();
  await expect(
    page.getByRole("button", { name: "Open Sandpiper picks" }),
  ).toBeVisible();
  await page.getByText("Sign out").click();

  // Children keep the request page, whatever address they open.
  await page.goto(base + "/#library");
  await signIn("turnstone", "synthetic player password");
  await expect(
    page.getByRole("heading", { name: "Your games", exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: "Library" })).toHaveCount(0);
});

test("read recent activity in plain words", async ({ page }) => {
  await page.goto(base + "/#settings");
  await page.getByLabel("Username").fill("player");
  await page
    .getByLabel("Password", { exact: true })
    .fill("synthetic test password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  const activity = page.getByRole("region", { name: "Recent activity" });
  await expect(
    activity.getByText("The administrator signed in").first(),
  ).toBeVisible();
  // More than one page, whatever the earlier tests did.
  await page.route("**/api/v1/audit*", (route) => {
    const before = new URL(route.request().url()).searchParams.get("before");
    const from = before ? Number(before) - 1 : 60;
    const count = Math.min(50, from);
    return route.fulfill({
      json: {
        entries: Array.from({ length: count }, (_, i) => ({
          id: from - i,
          at: 1798016279 - i * 3600,
          text: `Synthetic entry ${from - i}`,
        })),
        more: from > 50,
      },
    });
  });
  await page.reload();
  await expect(activity.getByRole("listitem")).toHaveCount(50);
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 812 });
    await activity.scrollIntoViewIfNeeded();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    expect(
      (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
    ).toEqual([]);
    await page
      .getByRole("heading", { name: "Recent activity" })
      .evaluate((h) => h.scrollIntoView());
    await page.screenshot({ path: `test-results/activity-${width}.png` });
  }
  await activity.getByRole("button", { name: "Show older" }).click();
  await expect(activity.getByRole("listitem")).toHaveCount(60);
  await expect(activity.getByRole("listitem").last()).toContainText(
    /^Synthetic entry 1(?!\d)/,
  );
  await expect(activity.getByRole("button")).toHaveCount(0);
});

test("a duplicate stays when its copy in the library is gone", async ({
  page,
}) => {
  await page.route("**/api/v1/inbox", async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    json.items = [
      {
        id: 7001,
        name: "Lantern copy.gb",
        size: 17,
        state: "duplicate",
        system: "",
        source: "",
        dump: "",
        target: "gb/Lantern (Synthetic Long Name for Small Screens).gb",
        detail:
          "Already in your library as gb/Lantern (Synthetic Long Name for Small Screens).gb.",
        game: null,
        title: null,
        details: "",
        changed: 1798016279,
      },
    ];
    await route.fulfill({ response, json });
  });
  await page.route("**/api/v1/inbox/7001", (route) =>
    route.fulfill({
      status: 409,
      json: {
        detail:
          "The copy in your library is gone, so this file stays. It will be checked again.",
      },
    }),
  );
  await page.goto(base + "/#inbox");
  await page.getByLabel("Username").fill("player");
  await page
    .getByLabel("Password", { exact: true })
    .fill("synthetic test password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByText("Already in library")).toBeVisible();
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 812 });
    await page.getByRole("button", { name: /^Remove/ }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText("It stays if gb/Lantern");
    expect(await dialog.evaluate((d) => d.scrollWidth <= d.clientWidth)).toBe(
      true,
    );
    expect(
      (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
    ).toEqual([]);
    await page.screenshot({ path: `test-results/duplicate-${width}.png` });
    await dialog.getByRole("button", { name: "Remove file" }).click();
    const alert = page.getByRole("alert");
    await expect(alert).toContainText("so this file stays");
    await alert.getByRole("button", { name: "Dismiss" }).click();
  }
});

test("free up space on a handheld", async ({ page }) => {
  // The handheld is simulated; its own tests cover what gets deleted.
  const device = {
    id: "pocket",
    person: null,
    name: "Pocket",
    state: "approved",
    version: "1",
    seen: 1798016279,
    free: 2 * 1024 ** 3,
    total: 32 * 1024 ** 3,
    removed: 300 * 1024 ** 2,
    freeing: 0,
    cleanup_error: "",
    online: 1,
    revision: 3,
    applied: 3,
    report: "applied",
    report_detail: "",
    skipped: 0,
    kept: 0,
  };
  const sent: unknown[] = [];
  await page.route("**/api/v1/devices", (route) =>
    route.fulfill({ json: [device] }),
  );
  await page.route("**/api/v1/devices/pocket/free", (route) => {
    sent.push(route.request().postDataJSON());
    device.freeing = 1;
    return route.fulfill({ json: { ok: true } });
  });
  await page.goto(base + "/#devices");
  await page.getByLabel("Username").fill("player");
  await page
    .getByLabel("Password", { exact: true })
    .fill("synthetic test password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  const card = page.getByRole("article", { name: "Pocket" });
  await expect(card).toContainText("2.0 GB free of 32 GB");
  await expect(card).toContainText("Removed games still use 300 MB");
  const button = card.getByRole("button", { name: "Free up space" });
  const look = async (name: string) => {
    for (const width of [1280, 375]) {
      await page.setViewportSize({ width, height: 812 });
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      expect(
        (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
      ).toEqual([]);
      await page.screenshot({ path: `test-results/${name}-${width}.png` });
    }
  };
  await card.scrollIntoViewIfNeeded();
  await look("space");
  await button.click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("all saves stay");
  await look("space-confirm");
  await dialog.getByRole("button", { name: "Cancel" }).click();
  expect(sent).toEqual([]);
  await button.click();
  await dialog.getByRole("button", { name: "Free up space" }).click();
  await expect(card).toContainText("Waiting for the handheld");
  await expect(button).toHaveCount(0);
  expect(sent).toEqual([{ removed: 300 * 1024 ** 2 }]);
  Object.assign(device, { freeing: 0, cleanup_error: "Some games stayed." });
  await expect(card).toContainText("The handheld said: Some games stayed.", {
    timeout: 10000,
  });
  Object.assign(device, { removed: 0, cleanup_error: "" });
  await expect(card).not.toContainText("Removed games", { timeout: 10000 });
  await expect(button).toHaveCount(0);
});
