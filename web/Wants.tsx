import { Pill, Skeleton, useAction, usePoll, type Api } from "./ui";

type Want = {
  id: number;
  name: string;
  year: number | null;
  systems: string[];
  collection: number | null;
  state: "waiting" | "importing" | "arrived" | "sent";
  by: string | null;
  editable: boolean;
  file: string;
  detail: string;
};
type Status = {
  items: Want[];
  collections: { id: number; name: string; devices: string[] }[];
};

export function Wants({ api, admin = false }: { api: Api; admin?: boolean }) {
  const { data, error, load } = usePoll<Status>(api, "wants", 5000);
  const { run, busy, alert } = useAction();
  if (!data)
    return error ? (
      <p role="alert" className="alert">
        {error}
      </p>
    ) : (
      <Skeleton />
    );
  const here = (w: Want) => w.state === "arrived" || w.state === "sent";
  const waiting = data.items.filter((w) => !here(w)).length;
  const post = (path: string, body: object) =>
    void run(() => api(path, body).then(load));
  return (
    <>
      <section className="head">
        <div>
          <h1>Want list</h1>
          <p>
            {waiting} waiting for a file · {data.items.length - waiting} arrived
          </p>
        </div>
      </section>
      {alert}
      {data.items.length ? (
        <section className="panel">
          <p className="note">
            {admin ? (
              <>
                A game in your archive folder is added to the library for
                everyone. Otherwise put its file in the{" "}
                <a href="#inbox">Inbox</a>.
              </>
            ) : (
              "A game the household already has a file for is added to the library for everyone."
            )}{" "}
            Choose a collection to send it on to a handheld.
          </p>
          <ul className="list wants">
            {data.items.map((w) => {
              const target = data.collections.find(
                (c) => c.id === w.collection,
              );
              return (
                <li key={w.id}>
                  <div>
                    <strong>{w.name}</strong>
                    <p className="note">
                      {[w.systems.join(", "), w.year]
                        .concat(w.by ? "wanted by " + w.by : [])
                        .filter(Boolean)
                        .join(" · ")}
                    </p>
                    <p className="row inbox-steps">
                      {w.state === "waiting" ? (
                        <Pill>Waiting for a file</Pill>
                      ) : w.state === "importing" ? (
                        <Pill tone="warn">Adding to the library</Pill>
                      ) : (
                        <Pill tone="good">In library</Pill>
                      )}
                      {w.state === "sent" && (
                        <Pill tone="good">
                          Added to {target?.name ?? "collection"}
                        </Pill>
                      )}
                      {w.file && <span className="note">{w.file}</span>}
                    </p>
                    {w.detail && <p className="note">{w.detail}</p>}
                  </div>
                  <div className="row" hidden={!w.editable}>
                    {w.state !== "sent" && (
                      <label>
                        {!here(w) ? "When it arrives" : "Add to collection"}
                        <select
                          aria-label={
                            (!here(w)
                              ? "When it arrives: "
                              : "Add to collection: ") + w.name
                          }
                          value={w.collection ?? ""}
                          disabled={busy}
                          onChange={(e) =>
                            post(`wants/${w.id}/arrival`, {
                              collection: Number(e.target.value) || null,
                            })
                          }
                        >
                          <option value="">Just keep it in the library</option>
                          {data.collections.map((c) => (
                            <option key={c.id} value={c.id}>
                              Add to {c.name}
                              {c.devices.length > 0 &&
                                ` (syncs ${c.devices.join(", ")})`}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                    <button
                      type="button"
                      className="quiet"
                      aria-label={(!here(w) ? "Remove " : "Clear ") + w.name}
                      disabled={busy}
                      onClick={() => post(`wants/${w.id}/remove`, {})}
                    >
                      {!here(w) ? "Remove" : "Clear"}
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      ) : (
        <section className="empty">
          <h2>Nothing on your list yet</h2>
          <p>
            Open <a href="#find">Find games</a> and choose Want on a game.
          </p>
        </section>
      )}
    </>
  );
}
