import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { Collections } from "./Collections";
import { Devices, type Device } from "./Devices";
import { Find } from "./Find";
import { Inbox } from "./Inbox";
import { Family, type FamilyData } from "./Family";
import { Library, noFilters, type Filters, type LibraryData } from "./Library";
import { Player } from "./Player";
import { Requests } from "./Requests";
import { Saves } from "./Saves";
import { Settings } from "./Settings";
import { Wants } from "./Wants";
import {
  applyLook,
  Cover,
  PasswordDialog,
  refused,
  Skeleton,
  useAction,
  usePoll,
} from "./ui";

type Session = {
  role: string | null;
  signed: boolean;
  setup: boolean;
  theme: string;
};

try {
  applyLook(localStorage.getItem("look") ?? "harbor");
} catch {
  applyLook("harbor");
}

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
  let result;
  try {
    result = await r.json();
  } catch {
    // A proxy or tunnel in front of the server answered instead of it.
    throw Error(
      `The server did not answer this request (HTTP ${r.status}). If RetroHarbor is behind a proxy or tunnel, check that it passes /api/v1/${path} through.`,
    );
  }
  // A wrong password while signing in does not end anything.
  if (r.status === 401 && !path.startsWith("auth/")) refused();
  if (!r.ok)
    throw Error(
      typeof result.detail === "string"
        ? result.detail
        : "Check your entries and try again.",
    );
  return result;
}

const views = [
  ["library", "Library"],
  ["find", "Find games"],
  ["wants", "Want list"],
  ["collections", "Collections"],
  ["inbox", "Inbox"],
  ["requests", "Requests"],
  ["family", "Family"],
  ["devices", "Devices"],
  ["backups", "Backups"],
  ["settings", "Settings"],
] as const;
type View = (typeof views)[number][0];
const userViews = [
  ["library", "Library"],
  ["games", "My games"],
  ["find", "Find games"],
  ["wants", "Want list"],
  ["collections", "Collections"],
] as const;
// Children ask for the games shared with them. Finding and wanting games is
// for adults: IGDB is not filtered by age.
const childViews = [userViews[1], userViews[4]] as const;

/** The section named in the address, or the first one. */
function useView<K extends string>(views: readonly (readonly [K, string])[]) {
  const current = () => {
    const hash = location.hash.slice(1);
    return (views.find(([key]) => key === hash) ?? views[0]!)[0];
  };
  const [view, setView] = useState(current);
  const heading = useRef<HTMLElement>(null);
  useEffect(() => {
    const change = () => {
      setView(current);
      heading.current?.focus();
    };
    addEventListener("hashchange", change);
    return () => removeEventListener("hashchange", change);
  }, []);
  useEffect(() => {
    document.title = "RetroHarbor · " + views.find(([k]) => k === view)?.[1];
  }, [view]);
  return [view, heading] as const;
}

/** All sections on a wide screen; on a phone, the first four and a More menu. */
function Tabs<K extends string>({
  views,
  view,
  badges = {},
}: {
  views: readonly (readonly [K, string])[];
  view: K;
  badges?: Partial<Record<K, number>>;
}) {
  const [open, setOpen] = useState(false);
  const nav = useRef<HTMLElement>(null);
  const main = views.length > 5 ? views.slice(0, 4) : views;
  const rest = views.slice(main.length);
  const hidden = rest.reduce((n, [key]) => n + (badges[key] ?? 0), 0);
  useEffect(() => setOpen(false), [view]);
  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => {
      if (!nav.current?.contains(e.target as Node)) setOpen(false);
    };
    const escape = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    addEventListener("pointerdown", away);
    addEventListener("keydown", escape);
    return () => {
      removeEventListener("pointerdown", away);
      removeEventListener("keydown", escape);
    };
  }, [open]);
  const badge = (n?: number) =>
    !!n && (
      <span className="badge" aria-label={n + " waiting"}>
        {n}
      </span>
    );
  const link = ([key, label]: readonly [K, string]) => (
    <a
      key={key}
      href={"#" + key}
      aria-current={view === key ? "page" : undefined}
      onClick={() => setOpen(false)}
    >
      {label}
      {badge(badges[key])}
    </a>
  );
  return (
    <nav ref={nav} className="tabs" aria-label="Sections">
      {main.map(link)}
      {rest.length > 0 && (
        <>
          <button
            type="button"
            className={
              "more-tab" + (rest.some(([key]) => key === view) ? " here" : "")
            }
            aria-expanded={open}
            onClick={() => setOpen(!open)}
          >
            More
            {badge(hidden)}
          </button>
          <div className={"rest" + (open ? " open" : "")}>{rest.map(link)}</div>
        </>
      )}
    </nav>
  );
}

function Brand() {
  return (
    <strong className="brand">
      <svg aria-hidden="true" viewBox="0 0 64 64">
        <rect width="64" height="64" rx="14" fill="#1b4560" />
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

function SignIn({
  setup,
  ended,
  onDone,
}: {
  setup: boolean;
  ended: boolean;
  onDone: () => Promise<void>;
}) {
  const { run, busy, alert } = useAction();
  const [show, setShow] = useState(false);
  const [length, setLength] = useState(0);
  return (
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
            await onDone();
          });
        }}
      >
        <h2>{setup ? "Create your admin account" : "Welcome back"}</h2>
        <p>
          {setup
            ? "This account manages your server and library."
            : ended
              ? "Your sign-in has ended. Sign in again to continue."
              : "Sign in to your library."}
        </p>
        {alert}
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
        <label htmlFor="password">Password</label>
        <span className="secret">
          <input
            id="password"
            type={show ? "text" : "password"}
            name="password"
            required
            minLength={12}
            maxLength={256}
            autoComplete={setup ? "new-password" : "current-password"}
            aria-describedby="password-hint"
            onChange={(e) => setLength(e.target.value.length)}
          />
          <button
            type="button"
            className="quiet small"
            aria-pressed={show}
            onClick={() => setShow(!show)}
          >
            Show
          </button>
        </span>
        <small id="password-hint" className={length >= 12 ? "ok" : ""}>
          {setup && length
            ? length >= 12
              ? "Length looks good."
              : 12 - length + " more characters needed."
            : "Use at least 12 characters."}
        </small>
        <button disabled={busy}>
          {busy ? "Working…" : setup ? "Create administrator" : "Sign in"}
        </button>
      </form>
    </section>
  );
}

/** The library page's games and filters, loaded while the page is `shown`. */
function useLibrary(shown: boolean) {
  const [filters, setFilters] = useState<Filters>(noFilters);
  const [data, setData] = useState<LibraryData>();
  const [error, setError] = useState("");
  const [revision, invalidate] = useState(0);
  const refresh = () => invalidate((n) => n + 1);
  const scanning =
    data?.job?.state === "queued" || data?.job?.state === "running";

  useEffect(() => {
    if (!shown) return;
    let active = true;
    const { query, platform, shelf, health, sort, page } = filters;
    const params = new URLSearchParams({
      q: query,
      platform,
      shelf: String(shelf),
      health,
      sort,
      page: String(page),
    });
    const timer = setTimeout(
      () =>
        void api<LibraryData>("library?" + params)
          .then((next) => {
            if (!active) return;
            setData(next);
            setError("");
            if (!next.games.length && page > 0)
              setFilters((f) => ({ ...f, page: 0 }));
          })
          .catch((e) => active && setError(e.message)),
      100,
    );
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [filters, revision, shown]);
  useEffect(() => {
    if (!scanning || !shown) return;
    const t = setTimeout(refresh, 650);
    return () => clearTimeout(t);
  }, [data, shown]);
  const set = (patch: Partial<Filters>) =>
    setFilters((f) => ({ ...f, page: 0, ...patch }));
  const alert = error && (
    <p role="alert" className="alert">
      {error}
      <button className="quiet" onClick={refresh}>
        Retry
      </button>
    </p>
  );
  return { data, filters, set, refresh, alert };
}

function Admin() {
  const [view, heading] = useView<View>(views);
  const { data, filters, set, refresh, alert } = useLibrary(true);
  const family = usePoll<FamilyData>(api, "family", 15000);
  const devices = usePoll<Device[]>(api, "devices", 15000);

  const badges: Partial<Record<View, number>> = {
    requests:
      (family.data?.requests.filter((r) => r.status === "pending").length ??
        0) + (family.data?.waiting.length ?? 0),
    devices: devices.data?.filter((d) => d.state === "pending").length ?? 0,
  };
  const collections = data?.collections ?? [];
  const people = family.data?.people ?? [];
  const reloadFamily = () => void family.load();

  return (
    <>
      <Tabs views={views} view={view} badges={badges} />
      <main ref={heading} className="content" tabIndex={-1}>
        {alert}
        {!data ? (
          <Skeleton count={6} />
        ) : view === "library" ? (
          <Library
            api={api}
            admin
            data={data}
            filters={filters}
            set={set}
            refresh={refresh}
            family={family.data}
            onFamilyChange={reloadFamily}
          />
        ) : view === "find" ? (
          <Find api={api} />
        ) : view === "wants" ? (
          <Wants api={api} admin />
        ) : view === "collections" ? (
          <Collections api={api} admin />
        ) : view === "inbox" ? (
          <Inbox api={api} />
        ) : view === "requests" ? (
          <Requests api={api} family={family.data} reload={reloadFamily} />
        ) : view === "family" ? (
          <Family
            api={api}
            family={family.data}
            reload={reloadFamily}
            collections={collections}
          />
        ) : view === "devices" ? (
          <Devices
            api={api}
            people={people}
            remote={!!data.endpoint}
            onChange={() => {
              void devices.load();
              reloadFamily();
            }}
          />
        ) : view === "backups" ? (
          <Saves api={api} />
        ) : (
          <Settings
            api={api}
            data={data}
            onMapped={() => {
              set({ platform: "" });
              refresh();
            }}
          />
        )}
      </main>
    </>
  );
}

function User({ child }: { child: boolean }) {
  const views = child ? childViews : userViews;
  const [view, heading] = useView<(typeof userViews)[number][0]>(views);
  const library = useLibrary(view === "library");
  return (
    <>
      <Tabs views={views} view={view} />
      <main ref={heading} className="content" tabIndex={-1}>
        {view === "library" ? (
          <>
            {library.alert}
            {library.data ? (
              <Library
                api={api}
                admin={false}
                data={library.data}
                filters={library.filters}
                set={library.set}
                refresh={library.refresh}
              />
            ) : (
              <Skeleton count={6} />
            )}
          </>
        ) : view === "find" ? (
          <Find api={api} />
        ) : view === "wants" ? (
          <Wants api={api} />
        ) : view === "collections" ? (
          <Collections api={api} admin={false} />
        ) : (
          <Player api={api} />
        )}
      </main>
    </>
  );
}

function App() {
  const [session, setSession] = useState<Session>();
  const [changing, setChanging] = useState(false);
  const [ended, setEnded] = useState(false);
  const [error, setError] = useState("");
  const { run, busy } = useAction();
  async function load() {
    const next = await api<Session>("session");
    applyLook(next.theme);
    setSession(next);
  }
  useEffect(() => {
    load().catch((e) => setError(e.message));
    // A wrong password is refused the same way, so ask before leaving the page.
    const check = () =>
      void api<Session>("session")
        .then((next) => {
          if (next.signed) return;
          setChanging(false);
          setEnded(true);
          setSession(next);
        })
        .catch(() => {});
    addEventListener("sign-in-refused", check);
    return () => removeEventListener("sign-in-refused", check);
  }, []);
  const admin = session?.signed && session.role === "admin";
  return (
    <div className={"app" + (session?.signed ? " admin" : "")}>
      <header className="top">
        <Brand />
        {session?.signed && (
          <span className="row">
            <button className="quiet small" onClick={() => setChanging(true)}>
              Password
            </button>
            <button
              className="quiet small"
              disabled={busy}
              onClick={() =>
                void run(async () => {
                  await api("logout", {});
                  location.hash = "";
                  location.reload();
                })
              }
            >
              Sign out
            </button>
          </span>
        )}
      </header>
      {changing && (
        <PasswordDialog
          api={api}
          path="password"
          title="Change your password"
          note="Other browsers and apps you signed in to are signed out."
          own
          onClose={() => setChanging(false)}
        />
      )}
      {error ? (
        <main className="content">
          <p role="alert" className="alert">
            {error}
            <button className="quiet" onClick={() => location.reload()}>
              Reload
            </button>
          </p>
        </main>
      ) : !session ? (
        <main className="content">
          <Skeleton />
        </main>
      ) : !session.signed ? (
        <main className="content">
          <SignIn setup={session.setup} ended={ended} onDone={load} />
        </main>
      ) : admin ? (
        <Admin />
      ) : (
        <User child={session.role === "child"} />
      )}
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<App />);

if ("serviceWorker" in navigator)
  void navigator.serviceWorker.register("/sw.js");
