import { useEffect, useState } from "react";
import { Modal, Pill, useAction, type Api } from "./ui";

type Candidate = { id: number; name: string; year: number | null };
type Status = {
  configured: boolean;
  managed?: boolean;
  running: boolean;
  screenshots_waiting?: number;
  error: string;
  counts: Record<string, number>;
  review: {
    game: string;
    title: string;
    platform: string;
    candidates: Candidate[];
  }[];
};

export function Igdb({ api, onChanged }: { api: Api; onChanged: () => void }) {
  const { run, busy, alert } = useAction();
  const [status, setStatus] = useState<Status>();
  const load = () => api<Status>("igdb").then(setStatus);
  useEffect(() => {
    void load();
  }, []);
  useEffect(() => {
    if (!status?.running) return;
    const timer = setTimeout(() => {
      void load().then(onChanged);
    }, 2000);
    return () => clearTimeout(timer);
  }, [status]);
  if (!status) return null;
  const counts = status.counts;
  return (
    <section className="panel">
      <h2>Game details from IGDB</h2>
      <p className="note">
        Optional. Fills in titles, descriptions, age ratings, covers and
        screenshots for games without your own <code>.json</code> or{" "}
        <code>.png</code> files, which always win. Uses your own free Twitch
        developer app: create one at dev.twitch.tv/console, then enter its
        Client ID and secret. IGDB is free for non-commercial use.
      </p>
      {alert}
      {!status.configured ? (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            void run(async () => {
              await api("igdb/credentials", {
                client_id: f.get("client_id"),
                client_secret: f.get("client_secret"),
              });
              await load();
            });
          }}
        >
          <label>
            Client ID
            <input name="client_id" autoComplete="off" required />
          </label>
          <label>
            Client secret
            <input
              name="client_secret"
              type="password"
              autoComplete="off"
              required
            />
          </label>
          <button disabled={busy}>Save and check</button>
        </form>
      ) : (
        <>
          <p className="row">
            <Pill tone="good">Connected</Pill>
            {counts.matched ? <span>{counts.matched} matched</span> : null}
            {counts.review ? <span>{counts.review} to review</span> : null}
            {counts.none ? <span>{counts.none} not found</span> : null}
            {status.screenshots_waiting ? (
              <span>{status.screenshots_waiting} waiting for screenshots</span>
            ) : null}
          </p>
          {status.error && <p className="note">{status.error}</p>}
          <div className="row">
            <button
              disabled={busy || status.running}
              onClick={() =>
                void run(async () => {
                  await api("igdb/match", {});
                  await load();
                })
              }
            >
              {status.running ? "Looking up games…" : "Look up games"}
            </button>
            {!status.managed && (
              <button
                className="quiet"
                disabled={busy || status.running}
                onClick={() =>
                  void run(async () => {
                    await api("igdb/forget", {});
                    await load();
                  })
                }
              >
                Remove credentials
              </button>
            )}
          </div>
          {status.review.length > 0 && (
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Game</th>
                  <th scope="col">Which one is it?</th>
                </tr>
              </thead>
              <tbody>
                {status.review.map((r) => (
                  <tr key={r.game}>
                    <th scope="row">
                      {r.title} <small>{r.platform}</small>
                    </th>
                    <td className="row">
                      {r.candidates.map((c) => (
                        <button
                          key={c.id}
                          disabled={busy}
                          onClick={() =>
                            void run(async () => {
                              await api("igdb/review/" + r.game, {
                                match: c.id,
                              });
                              await load();
                              onChanged();
                            })
                          }
                        >
                          {c.name}
                          {c.year ? ` (${c.year})` : ""}
                        </button>
                      ))}
                      <button
                        className="quiet"
                        disabled={busy}
                        onClick={() =>
                          void run(async () => {
                            await api("igdb/review/" + r.game, { match: null });
                            await load();
                          })
                        }
                      >
                        None of these
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </section>
  );
}

type Matches = {
  state: string;
  match: number | null;
  own: { details: boolean; cover: boolean };
  search: string;
  games: (Candidate & { cover: string | null })[];
};

/** Give one library game another IGDB match, or none. */
export function MatchDialog({
  api,
  game,
  onChanged,
  onClose,
}: {
  api: Api;
  game: { id: string; title: string };
  onChanged: () => void;
  onClose: () => void;
}) {
  const { run, busy, alert } = useAction();
  const [title] = useState(game.title); // it changes with the match
  const [found, setFound] = useState<Matches>();
  const [text, setText] = useState("");
  const [done, setDone] = useState("");
  const path = "igdb/games/" + game.id;
  const search = (q: string) =>
    run(async () => {
      const next = await api<Matches>(path + "?q=" + encodeURIComponent(q));
      setFound(next);
      setText(next.search);
    });
  const choose = (match: number | null, message: string) =>
    run(async () => {
      await api(path, { match });
      setDone(message);
      onChanged();
    });
  useEffect(() => {
    void search("");
  }, []);
  const own = found?.own;
  return (
    <Modal title={"IGDB match for " + title} onClose={onClose}>
      {alert}
      {done ? (
        <>
          <p role="status">{done}</p>
          <div className="actions">
            <button onClick={onClose}>Done</button>
          </div>
        </>
      ) : (
        <>
          <p>
            Replaces the title, details, cover, age rating and screenshots from
            IGDB. Play rules use the new rating right away, so a player may gain
            or lose this game.
          </p>
          {own && (own.details || own.cover) && (
            <p>
              {own.details && own.cover
                ? "Your own details and cover files are used instead of IGDB’s and stay as they are."
                : `Your own ${own.details ? "details" : "cover"} file is used instead of IGDB’s and stays as it is.`}
            </p>
          )}
          <p className="note">
            Handhelds get the change at their next sync, but never replace a
            title, detail or cover they already show. Edit those on the
            handheld.
          </p>
          <form
            className="row lookup"
            role="search"
            onSubmit={(e) => {
              e.preventDefault();
              void search(text);
            }}
          >
            <input
              type="search"
              aria-label="Search IGDB"
              maxLength={120}
              value={text}
              onChange={(e) => setText(e.target.value)}
            />
            <button className="quiet" disabled={busy}>
              Search
            </button>
          </form>
          {busy && <p role="status">Asking IGDB…</p>}
          {found && !found.games.length && (
            <p>IGDB found no such game on this system. Try another name.</p>
          )}
          {!!found?.games.length && (
            <ul className="matches" aria-label="Games on IGDB">
              {found.games.map((g) => {
                const name = g.name + (g.year ? ` (${g.year})` : "");
                const current = g.id === found.match;
                return (
                  <li key={g.id}>
                    <span className="thumb">
                      {g.cover && (
                        <img
                          loading="lazy"
                          alt=""
                          src={"/api/v1/find/cover/" + g.cover}
                          onError={(e) => (e.currentTarget.hidden = true)}
                        />
                      )}
                    </span>
                    <span>
                      {name} {current && <Pill tone="good">Current</Pill>}
                    </span>
                    <button
                      className="quiet small"
                      aria-label={
                        (current ? "Fetch again: " : "Use this: ") + name
                      }
                      disabled={busy}
                      onClick={() =>
                        void choose(
                          g.id,
                          "This game is now matched to " + name + ".",
                        )
                      }
                    >
                      {current ? "Fetch again" : "Use this"}
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
          <div className="actions">
            <button
              className="quiet"
              disabled={busy || found?.state === "none"}
              onClick={() =>
                void choose(
                  null,
                  "This game has no IGDB match now, and lookups leave it alone.",
                )
              }
            >
              {found?.state === "none" ? "No match chosen" : "None of these"}
            </button>
          </div>
        </>
      )}
    </Modal>
  );
}
