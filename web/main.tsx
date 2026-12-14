import { Family, Player } from "./Family";
import { Saves } from "./Saves";
import { Devices } from "./Devices";
import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

type Game = {
  cover: number;
  genre?: string;
  description?: string;
  id: string;
  title: string;
  platform: string;
  copies: number;
};
type Shelf = { id: number; name: string; games: string[] };
type Library = {
  firmware: { platform: string; name: string; state: string }[];
  total: number;
  matched: number;
  missing: number;
  duplicates: number;
  mappings: Record<string, string>;
  endpoint: string;
  games: Game[];
  collections: Shelf[];
  job: null | { state: string; message: string };
};
type Session = { role: string | null; signed: boolean; setup: boolean };
async function api<T>(path: string, body?: unknown): Promise<T> {
  const r = await fetch(
    "/api/v1/" + path,
    body
      ? {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Requested-With": "web",
          },
          body: JSON.stringify(body),
        }
      : {},
  );
  const result = await r.json();
  if (!r.ok)
    throw Error(
      typeof result.detail === "string"
        ? result.detail
        : "Check your entries and try again.",
    );
  return result;
}
function Brand() {
  return (
    <strong className="brand">
      <svg aria-hidden="true" viewBox="0 0 64 64">
        <rect width="64" height="64" rx="14" fill="#112e40" />
        <rect x="21" y="12" width="22" height="28" rx="3" fill="#e9f4ff" />
        <rect x="25" y="17" width="14" height="10" rx="1" fill="#112e40" />
        <path
          d="M26 33h12M10 40q7 7 14 0q8 7 16 0q7 7 14 0M10 49q7 7 14 0q8 7 16 0q7 7 14 0"
          stroke="#59ead4"
          strokeWidth="3"
          strokeLinecap="round"
          fill="none"
        />
      </svg>
      RetroHarbor
    </strong>
  );
}
function Cover({ id }: { id: string }) {
  const seed = parseInt(id.slice(0, 6), 16);
  return (
    <svg
      className="art"
      aria-hidden="true"
      viewBox="0 0 120 86"
      shapeRendering="crispEdges"
    >
      <rect
        width="120"
        height="86"
        fill={["#7973cc", "#f28b69", "#2fa9ab", "#3976b1", "#bf628c"][seed % 5]}
      />
      <circle cx={24 + (seed % 72)} cy="30" r="16" fill="#ffdf94" />
      {[0, 1].map((layer) => (
        <g key={layer} fill={layer ? "#122d42" : "#304969"}>
          {Array.from({ length: 30 }, (_, i) => {
            const h =
              24 +
              layer * 14 +
              Math.round(5 * Math.sin(i / 3 + seed + layer * 2)) * 2;
            return <rect key={i} x={4 * i} y={h} width="4" height="52" />;
          })}
        </g>
      ))}
      <path fill="#276487" d="M0 57h120v29H0z" />
      <path
        fill="#9af3da"
        d="M14 65h20v2H14zm38 8h17v2H52zm37-12h22v2H89zM4 80h15v2H4z"
      />
      <g transform={"translate(" + ((seed % 78) + 10) + " 39)"}>
        <path fill="#fff3d8" d="M13 0v20H0zM16 6v14h9z" />
        <path fill="#101e34" d="M0 22h26l-5 5H5z" />
      </g>
    </svg>
  );
}
function App() {
  const [session, setSession] = useState<Session>();
  const [data, setData] = useState<Library>();
  const [error, setError] = useState("");
  const [query, search] = useState(""),
    [platform, filter] = useState(""),
    [shelf, open] = useState(0);
  const [health, setHealth] = useState("");
  const [page, setPage] = useState(0);
  const [selected, select] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Connection failed");
    } finally {
      setBusy(false);
    }
  }
  const [revision, invalidate] = useState(0);
  function refresh() {
    invalidate((n) => n + 1);
  }
  async function load() {
    setSession(await api<Session>("session"));
  }
  useEffect(() => {
    void run(load);
  }, []);
  const job = data?.job;
  const scanning = job?.state === "queued" || job?.state === "running";
  useEffect(() => {
    if (session?.role !== "admin") return;
    let active = true;
    const params = new URLSearchParams({
      q: query,
      platform,
      shelf: String(shelf),
      health,
      page: String(page),
    });
    const timer = setTimeout(
      () =>
        void api<Library>("library?" + params)
          .then((next) => {
            if (active) {
              setData(next);
              if (!next.games.length && page > 0) setPage(0);
            }
          })
          .catch((e) => {
            if (active) setError(e.message);
          }),
      100,
    );
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [session, query, platform, shelf, health, page, revision]);
  useEffect(() => {
    if (!scanning) return;
    const t = setTimeout(refresh, 650);
    return () => clearTimeout(t);
  }, [data]);
  const setup = session?.setup;
  const visible = data?.games ?? [];
  const systems = [...new Set(Object.values(data?.mappings ?? {}))].sort();
  const pages = Math.ceil((data?.matched ?? 0) / 40);
  const index = page;
  useEffect(() => setPage(0), [query, platform, shelf, health]);
  function count(n: number, what: string) {
    return n + " " + what + (n === 1 ? "" : "s");
  }
  function reset() {
    setHealth("");
    search("");
    filter("");
    open(0);
  }
  return (
    <main>
      <header>
        <Brand />
        {session?.signed && (
          <button
            className="quiet"
            onClick={() =>
              void run(async () => {
                await api("logout", {});
                location.reload();
              })
            }
          >
            Sign out
          </button>
        )}
      </header>
      {error && (
        <p role="alert">
          {error} <button onClick={() => location.reload()}>Reload</button>
        </p>
      )}
      {!session ? (
        <p>Connecting…</p>
      ) : !session.signed ? (
        <section className="auth">
          <div className="poster">
            <Cover id="1f57af" />
            <h1>
              All your games.
              <br />
              Wherever you play.
            </h1>
          </div>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const body = Object.fromEntries(new FormData(e.currentTarget));
              void run(async () => {
                await api(setup ? "auth/setup" : "auth/login", body);
                await load();
              });
            }}
          >
            <h2>{setup ? "Create your admin account" : "Welcome back"}</h2>
            <p>
              {setup
                ? "This account manages your server and library."
                : "Sign in to your library."}
            </p>
            <label>
              Username
              <input
                name="name"
                autoComplete="username"
                required
                maxLength={60}
                pattern="\S+"
              />
            </label>
            <label>
              Password
              <input
                type="password"
                name="password"
                required
                minLength={12}
                maxLength={256}
                autoComplete={setup ? "new-password" : "current-password"}
              />
            </label>
            <small>Use at least 12 characters.</small>
            <button disabled={busy}>
              {setup ? "Create administrator" : "Sign in"}
            </button>
          </form>
        </section>
      ) : session.role !== "admin" ? (
        <Player api={api} />
      ) : (
        data && (
          <>
            <section className="hero">
              <div>
                <small>YOUR SERVER</small>
                <h1>Game library</h1>
                <span>
                  {count(data.total, "game")} ·{" "}
                  {count(systems.length, "platform")} ·{" "}
                  {count(data.collections.length, "collection")}
                </span>
              </div>
              <div>
                <button
                  disabled={busy || scanning}
                  onClick={() =>
                    void run(async () => {
                      await api("scan", {});
                      refresh();
                    })
                  }
                >
                  {scanning
                    ? "Scanning…"
                    : job
                      ? "Rescan library"
                      : "Scan library"}
                </button>
                <div role="status">{job?.message}</div>
              </div>
            </section>
            <Family
              api={api}
              collections={data.collections}
              selected={selected}
            />
            <Saves api={api} />
            <Devices
              api={api}
              collections={data.collections}
              remote={!!data.endpoint}
            />
            <details className="settings">
              <summary>Library settings</summary>
              {data.firmware.length > 0 && (
                <>
                  <h2>Firmware checks</h2>
                  <ul>
                    {data.firmware.map((f) => (
                      <li key={f.platform + "/" + f.name}>
                        {f.platform} · {f.name} · {f.state}
                      </li>
                    ))}
                  </ul>
                </>
              )}
              <h2>Server connection</h2>
              <p>
                {data.endpoint
                  ? "Configured HTTPS endpoint · " + data.endpoint
                  : "Local access only. Set PUBLIC_URL after configuring a trusted HTTPS proxy."}
              </p>
              {data.total > 0 && (
                <>
                  <h2>Platform mappings</h2>
                  <p>
                    Map each imported platform to a display name. Shared names
                    group platforms in filters. Game IDs and collections stay
                    intact.
                  </p>
                  {Object.entries(data.mappings).map(([source, label]) => (
                    <form
                      key={source + ":" + label}
                      className="bar"
                      onSubmit={(e) => {
                        e.preventDefault();
                        const label = new FormData(e.currentTarget).get(
                          "label",
                        );
                        void run(async () => {
                          await api("platforms", { source, label });
                          filter("");
                          refresh();
                        });
                      }}
                    >
                      <label>
                        {source}{" "}
                        <input
                          aria-label={"Display name for " + source}
                          name="label"
                          maxLength={80}
                          defaultValue={label}
                          required
                        />
                      </label>
                      <button disabled={busy}>Save mapping</button>
                    </form>
                  ))}
                </>
              )}
            </details>
            {!data.total ? (
              <section className="empty">
                <h2>Bring your games aboard</h2>
                <p>
                  Place your game files in the server’s library folder,
                  organized by platform. For example, use{" "}
                  <code>gb/Moon Bay.gb</code>.
                </p>
                <p>
                  Scan the library to index your files. Your originals stay
                  untouched.
                </p>
              </section>
            ) : (
              <>
                <section className="bar">
                  <input
                    type="search"
                    maxLength={255}
                    placeholder="Search games"
                    aria-label="Search games"
                    value={query}
                    onChange={(e) => search(e.target.value)}
                  />
                  <select
                    aria-label="Platform"
                    value={platform}
                    onChange={(e) => filter(e.target.value)}
                  >
                    <option value="">All platforms</option>
                    {systems.map((s) => (
                      <option key={s}>{s}</option>
                    ))}
                  </select>
                  <select
                    aria-label="Collection"
                    value={shelf}
                    onChange={(e) => open(Number(e.target.value))}
                  >
                    <option value={0}>All collections</option>
                    {data.collections.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                      </option>
                    ))}
                  </select>
                  <select
                    aria-label="File status"
                    value={health}
                    onChange={(e) => setHealth(e.target.value)}
                  >
                    <option value="">All statuses</option>
                    <option value="present">Available</option>
                    <option value="missing">Missing ({data.missing})</option>
                    <option value="copies">
                      Duplicates ({data.duplicates})
                    </option>
                  </select>
                </section>
                {selected.length ? (
                  <form
                    className="bar save"
                    onSubmit={(e) => {
                      e.preventDefault();
                      const name = new FormData(e.currentTarget).get("name");
                      void run(async () => {
                        const result = await api<{ id: number }>(
                          "collections",
                          { name, games: selected },
                        );
                        select([]);
                        reset();
                        open(result.id);
                        refresh();
                      });
                    }}
                  >
                    <b>{selected.length} selected</b>
                    <input
                      required
                      name="name"
                      placeholder="Collection name"
                      aria-label="Collection name"
                      maxLength={80}
                    />
                    <button disabled={busy}>Create collection</button>
                    <button
                      type="button"
                      className="quiet"
                      onClick={() => select([])}
                    >
                      Cancel
                    </button>
                  </form>
                ) : (
                  <p>Select games to create a collection.</p>
                )}
                {!visible.length && (
                  <button onClick={reset}>Clear filters</button>
                )}
                <section className="grid">
                  {visible.map((g) => (
                    <button
                      className="card"
                      key={g.id}
                      aria-pressed={selected.includes(g.id)}
                      onClick={() =>
                        select(
                          selected.includes(g.id)
                            ? selected.filter((k) => k !== g.id)
                            : [...selected, g.id],
                        )
                      }
                    >
                      {g.cover ? (
                        <img
                          className="art"
                          loading="lazy"
                          alt=""
                          src={"/api/v1/covers/" + g.id}
                        />
                      ) : (
                        <Cover id={g.id} />
                      )}
                      <b>{g.title}</b>
                      {g.genre && <small>{g.genre}</small>}
                      {g.description && (
                        <small>{g.description.slice(0, 160)}</small>
                      )}
                      <small>
                        {g.platform}
                        {!g.copies
                          ? " · Missing"
                          : g.copies > 1
                            ? " · " + g.copies + " copies"
                            : ""}
                      </small>
                    </button>
                  ))}
                </section>
                {pages > 1 && (
                  <nav className="bar" aria-label="Library pages">
                    <button
                      disabled={!index}
                      onClick={() => setPage(index - 1)}
                    >
                      Previous
                    </button>
                    <span aria-live="polite">
                      Page {index + 1} of {pages}
                    </span>
                    <button
                      disabled={index + 1 === pages}
                      onClick={() => setPage(index + 1)}
                    >
                      Next
                    </button>
                  </nav>
                )}
              </>
            )}
          </>
        )
      )}
    </main>
  );
}
createRoot(document.getElementById("root")!).render(<App />);

if ("serviceWorker" in navigator)
  void navigator.serviceWorker.register("/sw.js");
