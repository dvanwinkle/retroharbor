import { Policy } from "./Policy";
import { useState, useEffect } from "react";
type Api = <T>(path: string, body?: unknown) => Promise<T>;
type Item = { id: number; name: string };
type FamilyData = {
  people: (Item & { role: string })[];
  devices: {
    id: string;
    name: string;
    person: number | null;
    revision: number;
  }[];
  requests: {
    offer: number;
    person: number;
    title: string;
    name: string;
    status: string;
    game: string | null;
  }[];
  waiting: { id: number; title: string }[];
};
type PlayerData = {
  seconds: number;
  choices: { id: number; title: string; status: string }[];
  notices: { message: string }[];
  devices: { name: string }[];
  favorites: { label: string; offer: number }[];
};
function usePanel<T>(api: Api, path: string) {
  const [data, set] = useState<T>();
  const [error, fail] = useState("");
  const [busy, block] = useState(false);
  async function load() {
    try {
      set(await api<T>(path));
    } catch (e) {
      fail((e as Error).message);
    }
  }
  useEffect(() => {
    void load();
    const id = setInterval(() => void load(), 15000);
    return () => clearInterval(id);
  }, [path]);
  async function send(url: string, body: unknown = {}, form?: HTMLFormElement) {
    fail("");
    block(true);
    try {
      await api(url, body);
      form?.reset();
      await load();
    } catch (e) {
      fail((e as Error).message);
    } finally {
      block(false);
    }
  }
  return {
    data,
    send,
    busy,
    alert: error ? <p role="alert">{error}</p> : null,
  };
}
export function Family({
  api,
  collections,
  selected,
}: {
  api: Api;
  collections: Item[];
  selected: string[];
}) {
  const { data, send, busy, alert } = usePanel<FamilyData>(api, "family");
  const [notice, tell] = useState("");
  return (
    <details className="settings">
      <summary>
        Family and requests (
        {data?.requests.filter((r) => r.status === "pending").length ?? 0}{" "}
        pending)
      </summary>
      {alert}
      <h2>Add a player</h2>
      <form
        className="bar"
        onSubmit={(e) => {
          e.preventDefault();
          void send(
            "people",
            Object.fromEntries(new FormData(e.currentTarget)),
            e.currentTarget,
          );
        }}
      >
        <input
          aria-label="Player username"
          name="name"
          required
          maxLength={60}
          autoComplete="off"
          pattern="\S+"
          placeholder="Player username"
        />
        <input
          aria-label="Player password"
          name="password"
          type="password"
          required
          minLength={12}
          maxLength={256}
          autoComplete="new-password"
          placeholder="Password · 12+ characters"
        />
        <select aria-label="Account type" name="role">
          <option value="child">Child</option>
          <option value="standard">Standard</option>
        </select>
        <button disabled={busy}>Create player</button>
      </form>
      {data?.people.map((p) => (
        <article className="device" key={p.id}>
          <h3>
            {p.name} · {p.role}
          </h3>
          <Policy api={api} person={p.id} selected={selected} />
          <p>
            Devices ·{" "}
            {data.devices
              .filter((d) => d.person === p.id)
              .map((d) => d.name)
              .join(", ") || "None assigned"}
          </p>
          {data.devices
            .filter((d) => d.person === null && !d.revision)
            .map((d) => (
              <button
                disabled={busy}
                key={d.id}
                onClick={() => {
                  if (confirm("Assign " + d.name + " to " + p.name + "?"))
                    void send("people/" + p.id + "/device/" + d.id);
                }}
              >
                Assign {d.name}
              </button>
            ))}
          <button
            className="quiet"
            disabled={busy}
            onClick={() => {
              if (
                confirm(
                  "Disable " +
                    p.name +
                    " and revoke assigned devices? This action cannot be undone here.",
                )
              )
                void send("people/" + p.id + "/disable");
            }}
          >
            Disable account
          </button>
        </article>
      ))}
      {data && data.people.length > 0 && (
        <>
          <h2>Share choices</h2>
          <p>
            Choose players, then share a collection or enter a title you don’t
            own yet. Every player requests access separately.
          </p>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              const people = f.getAll("person").map(Number);
              const collection = Number(f.get("collection"));
              const title = String(f.get("title")).trim();
              if (!people.length || !!collection === !!title) {
                tell("Choose players and exactly one source.");
                return;
              }
              tell("");
              void send(
                "share",
                collection ? { people, collection } : { people, title },
                e.currentTarget,
              );
            }}
          >
            <div className="bar">
              {data.people.map((p) => (
                <label key={p.id}>
                  <input type="checkbox" name="person" value={p.id} />
                  {p.name}
                </label>
              ))}
            </div>
            <div className="bar">
              <select name="collection" aria-label="Shared collection">
                <option value="">Choose collection</option>
                {collections.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
              <input
                name="title"
                maxLength={160}
                placeholder="Or enter a catalog title"
                aria-label="Catalog title"
              />
              <button disabled={busy}>Share choices</button>
            </div>
            <p role="status">{notice}</p>
          </form>
        </>
      )}
      {data?.requests.map((r) => (
        <article key={r.person + "-" + r.offer} className="device">
          <h3>
            {r.name} · {r.title}
          </h3>
          <p>{r.status}</p>
          {r.status === "pending" && (
            <>
              <button
                disabled={busy}
                onClick={() =>
                  void send(
                    "requests/" + r.person + "/" + r.offer + "/approved",
                  )
                }
              >
                Approve
              </button>
              <button
                className="quiet"
                disabled={busy}
                onClick={() =>
                  void send(
                    "requests/" + r.person + "/" + r.offer + "/declined",
                  )
                }
              >
                Decline
              </button>
            </>
          )}
        </article>
      ))}
      {data?.waiting.map((w) => (
        <p key={w.id}>
          {w.title} · Select one imported game in the library to fulfill this
          title.{" "}
          <button
            disabled={busy || selected.length !== 1}
            onClick={() => {
              if (
                confirm(
                  "Use the selected game for all approved requests for " +
                    w.title +
                    "?",
                )
              )
                void send("fulfillment/" + w.id, { game: selected[0] });
            }}
          >
            Link selected game
          </button>
        </p>
      ))}
    </details>
  );
}
export function Player({ api }: { api: Api }) {
  const { data, send, busy, alert } = usePanel<PlayerData>(api, "player");
  const [label, filter] = useState("");
  return (
    <>
      <section className="hero">
        <div>
          <h1>Discover games</h1>
          <span>
            {data?.devices.map((d) => d.name).join(", ") ||
              "No devices assigned"}
          </span>
        </div>
      </section>
      {alert}
      {data && (
        <>
          <p>{Math.floor(data.seconds / 60)} minutes played today (UTC)</p>
          {data.notices.map((n, i) => (
            <p key={i}>{n.message}</p>
          ))}
          {!data.choices.length && (
            <p>
              No games shared yet. Ask your administrator to share a collection.
            </p>
          )}
          <div className="bar">
            <select
              aria-label="My collections"
              value={label}
              onChange={(e) => filter(e.target.value)}
            >
              <option value="">All games</option>
              {[...new Set(data.favorites.map((f) => f.label))].map((l) => (
                <option key={l}>{l}</option>
              ))}
            </select>
          </div>
          {data.choices
            .filter(
              (g) =>
                !label ||
                data.favorites.some(
                  (f) => f.label === label && f.offer === g.id,
                ),
            )
            .map((g) => (
              <article key={g.id} className="device">
                <h2>{g.title}</h2>
                <p>{g.status}</p>
                {g.status === "pending" && (
                  <button
                    disabled={busy}
                    className="quiet"
                    onClick={() => void send("player/" + g.id + "/cancel")}
                  >
                    Cancel request
                  </button>
                )}
                {["eligible", "cancelled"].includes(g.status) && (
                  <button
                    disabled={busy}
                    onClick={() => void send("player/" + g.id + "/request")}
                  >
                    Request game
                  </button>
                )}
                <form
                  className="bar"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void send(
                      "player/" + g.id + "/favorite",
                      Object.fromEntries(new FormData(e.currentTarget)),
                      e.currentTarget,
                    );
                  }}
                >
                  <input
                    required
                    name="name"
                    maxLength={50}
                    aria-label={"Collection for " + g.title}
                    placeholder="Collection name"
                  />
                  <button disabled={busy} className="quiet">
                    Add to collection
                  </button>
                </form>
              </article>
            ))}
        </>
      )}
    </>
  );
}
