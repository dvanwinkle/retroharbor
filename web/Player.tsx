import { useState } from "react";
import {
  Cover,
  Modal,
  Skeleton,
  duration,
  useAction,
  usePoll,
  type Api,
} from "./ui";

type PlayerData = {
  seconds: number;
  daily: number | null;
  extended: boolean;
  choices: { id: number; title: string; status: string; cover: number }[];
  notices: { id: number; message: string }[];
  devices: { name: string }[];
  favorites: { label: string; offer: number }[];
};

const labels: Record<string, [string, string]> = {
  eligible: ["Ask to play", ""],
  cancelled: ["Ask to play", ""],
  pending: ["Requested", "warn"],
  declined: ["Not approved", "bad"],
  waiting: ["Approved · coming soon", "warn"],
  available: ["Approved", "good"],
  deploying: ["On its way", "warn"],
  ready: ["Ready to play", "good"],
  failed: ["Couldn’t install", "bad"],
};

function readDismissed(): number[] {
  try {
    return JSON.parse(sessionStorage.getItem("dismissed") ?? "[]");
  } catch {
    return [];
  }
}

function Ring({ left, total }: { left: number; total: number }) {
  const r = 34,
    c = 2 * Math.PI * r,
    pct = total ? Math.max(0, left) / total : 0;
  return (
    <svg className="ring" viewBox="0 0 84 84" aria-hidden="true">
      <circle cx="42" cy="42" r={r} />
      <circle
        cx="42"
        cy="42"
        r={r}
        className="fill"
        strokeDasharray={pct * c + " " + c}
        transform="rotate(-90 42 42)"
      />
      <text x="42" y="48" textAnchor="middle">
        {Math.max(0, left)}m
      </text>
    </svg>
  );
}

export function Player({ api }: { api: Api }) {
  const { data, error, load } = usePoll<PlayerData>(api, "player", 15000);
  const { run, busy, alert } = useAction();
  const [label, filter] = useState("");
  const [saving, setSaving] = useState<{ id: number; title: string }>();
  const [dismissed, setDismissed] = useState(readDismissed);
  if (!data) return error ? <p role="alert">{error}</p> : <Skeleton />;
  const played = Math.floor(data.seconds / 60);
  const left = data.daily === null ? null : data.daily - played;
  // By ID, because the same answer can be given twice.
  const notices = data.notices.filter((n) => !dismissed.includes(n.id));
  const names = [...new Set(data.favorites.map((f) => f.label))];
  const send = (path: string, body: unknown = {}) =>
    run(async () => {
      await api(path, body);
      await load();
    });
  function dismiss() {
    const next = [...dismissed, ...notices.map((n) => n.id)];
    setDismissed(next);
    try {
      sessionStorage.setItem("dismissed", JSON.stringify(next));
    } catch {
      /* private browsing */
    }
  }
  return (
    <>
      <section className="kid">
        {left !== null && data.daily ? (
          <Ring left={left} total={data.daily} />
        ) : null}
        <div>
          <h1>Your games</h1>
          <p>
            {data.extended
              ? "Extra time is on right now."
              : left === null
                ? played + " minutes played today."
                : left > 0
                  ? left +
                    " minutes left today, of " +
                    duration(data.daily ?? 0) +
                    "."
                  : "Today’s play time is used up."}{" "}
            {data.devices.map((d) => d.name).join(", ") || "No device yet."}
          </p>
          {left !== null && left > 0 && left <= 10 && !data.extended && (
            <p className="soon">Almost time to save and take a break.</p>
          )}
        </div>
      </section>
      {alert}
      {notices.length > 0 && (
        <section className="notices" aria-label="News">
          <ul>
            {notices.slice(0, 3).map((n) => (
              <li key={n.id}>{n.message}</li>
            ))}
          </ul>
          <button className="quiet small" onClick={dismiss}>
            Dismiss
          </button>
        </section>
      )}
      {!data.choices.length ? (
        <section className="empty">
          <h2>No games shared yet</h2>
          <p>Ask your administrator to share a collection with you.</p>
        </section>
      ) : (
        <>
          {names.length > 0 && (
            <div className="chips" role="group" aria-label="My collections">
              {["", ...names].map((l) => (
                <button
                  key={l}
                  className="chip"
                  aria-pressed={label === l}
                  onClick={() => filter(l)}
                >
                  {l || "All games"}
                </button>
              ))}
            </div>
          )}
          <ul className="grid big" aria-label="Games">
            {data.choices
              .filter(
                (g) =>
                  !label ||
                  data.favorites.some(
                    (f) => f.label === label && f.offer === g.id,
                  ),
              )
              .map((g) => {
                const [text, tone] = labels[g.status] ?? [g.status, ""];
                return (
                  <li key={g.id} className="card">
                    <span className="frame">
                      {g.cover ? (
                        <img
                          className="art"
                          loading="lazy"
                          alt=""
                          src={`/api/v1/player/${g.id}/cover`}
                        />
                      ) : (
                        <Cover id={"offer-" + g.id} />
                      )}
                      <span className={"ribbon " + tone}>{text}</span>
                    </span>
                    <b>{g.title}</b>
                    <span className="row">
                      {g.status === "pending" && (
                        <button
                          disabled={busy}
                          className="quiet small"
                          onClick={() =>
                            void send("player/" + g.id + "/cancel")
                          }
                        >
                          Cancel request
                        </button>
                      )}
                      {["eligible", "cancelled", "declined"].includes(
                        g.status,
                      ) && (
                        <button
                          disabled={busy}
                          className="small"
                          onClick={() =>
                            void send("player/" + g.id + "/request")
                          }
                        >
                          {g.status === "declined"
                            ? "Ask again"
                            : "Request game"}
                        </button>
                      )}
                      <button
                        className="quiet small"
                        aria-label={"Save " + g.title}
                        onClick={() => setSaving(g)}
                      >
                        <span aria-hidden="true">♡</span> Save
                      </button>
                    </span>
                  </li>
                );
              })}
          </ul>
        </>
      )}
      {saving && (
        <Modal
          title={"Save " + saving.title}
          onClose={() => setSaving(undefined)}
        >
          {alert}
          {names.length > 0 && (
            <div className="row">
              {names.map((n) => (
                <button
                  key={n}
                  className="quiet"
                  disabled={busy}
                  onClick={async () => {
                    if (
                      await send("player/" + saving.id + "/favorite", {
                        name: n,
                      })
                    )
                      setSaving(undefined);
                  }}
                >
                  {n}
                </button>
              ))}
            </div>
          )}
          <form
            className="stack"
            onSubmit={async (e) => {
              e.preventDefault();
              const name = new FormData(e.currentTarget).get("name");
              if (await send("player/" + saving.id + "/favorite", { name }))
                setSaving(undefined);
            }}
          >
            <label>
              New collection
              <input
                required
                name="name"
                maxLength={50}
                placeholder="Collection name"
              />
            </label>
            <button disabled={busy}>Save to collection</button>
          </form>
        </Modal>
      )}
    </>
  );
}
