import { useEffect, useState } from "react";
import { Pill, useAction, type Api } from "./ui";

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
