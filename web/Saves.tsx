import { useState } from "react";
import {
  CopyButton,
  Pill,
  Skeleton,
  ago,
  bytes,
  plural,
  useAction,
  useConfirm,
  usePoll,
  type Api,
} from "./ui";

type Version = {
  person: number | null;
  id: string;
  game: string;
  title: string;
  device: string;
  name: string;
  sha: string;
  size: number;
  created: number;
};
type Restore = { id: string; version: string; state: string; device: string };
type Device = {
  person: number | null;
  id: string;
  name: string;
  state: string;
};

const restoreLabels: Record<string, [string, string]> = {
  queued: ["Restore queued", "warn"],
  copied: ["Copy on device", "good"],
};

export function Saves({ api }: { api: Api }) {
  const saves = usePoll<{ versions: Version[]; restores: Restore[] }>(
    api,
    "saves",
    10000,
  );
  const devices = usePoll<Device[]>(api, "devices", 10000);
  const { run, busy, alert } = useAction();
  const [confirmation, confirm] = useConfirm();
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState<string[]>([]);
  const [restoring, setRestoring] = useState<string>();
  if (!saves.data)
    return saves.error ? <p role="alert">{saves.error}</p> : <Skeleton />;
  const items = [...saves.data.versions].sort((a, b) => b.created - a.created);
  const ready = devices.data?.filter((d) => d.state === "approved") ?? [];
  const q = query.toLowerCase();
  const groups = new Map<string, Version[]>();
  for (const v of items)
    if (
      !q ||
      (v.title + " " + v.device + " " + v.name).toLowerCase().includes(q)
    )
      groups.set(v.game, [...(groups.get(v.game) ?? []), v]);

  async function restore(v: Version, device: string) {
    const target = ready.find((d) => d.id === device)?.name ?? "this device";
    if (
      !(await confirm({
        title: "Restore a copy to " + target + "?",
        points: [
          "A new copy of " +
            v.name +
            " goes to RetroHarbor-Restores on the device.",
          "The active save stays untouched.",
        ],
        confirm: "Restore a copy",
      }))
    )
      return;
    await run(async () => {
      await api("saves/" + v.id + "/restore/" + device, {});
      setRestoring(undefined);
      await saves.load();
    });
  }

  return (
    <>
      <section className="head">
        <div>
          <h1>Save backups</h1>
          <p>
            {items.length
              ? plural(items.length, "version") +
                " · " +
                bytes(items.reduce((sum, v) => sum + v.size, 0))
              : "Version history for supported saves"}
          </p>
        </div>
      </section>
      {alert}
      {confirmation}
      {!items.length ? (
        <section className="empty">
          <h2>No backups yet</h2>
          <p>
            Start the agent with a configured save directory to back up
            supported saves after play.
          </p>
        </section>
      ) : (
        <>
          <div className="toolbar">
            <input
              type="search"
              aria-label="Filter backups"
              placeholder="Filter by game, device or file"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
          <p className="note">
            Assign the same player and game to a replacement device before
            restoring.
          </p>
          {[...groups].map(([game, versions]) => {
            const open = expanded.includes(game);
            const shown = open ? versions : versions.slice(0, 3);
            return (
              <article
                className="panel"
                key={game}
                aria-labelledby={"save-" + game}
              >
                <div className="panel-head">
                  <h2 id={"save-" + game}>{versions[0].title}</h2>
                  <span className="note">
                    {plural(versions.length, "version")} ·{" "}
                    {bytes(versions.reduce((s, v) => s + v.size, 0))}
                  </span>
                </div>
                <ol className="timeline">
                  {shown.map((v) => {
                    const tasks = saves.data!.restores.filter(
                      (t) => t.version === v.id,
                    );
                    const targets = ready.filter((d) => d.person === v.person);
                    return (
                      <li key={v.id}>
                        <time
                          title={new Date(v.created * 1000).toLocaleString()}
                        >
                          {ago(v.created)}
                        </time>
                        <span>
                          <b>{v.name}</b>
                          <small>
                            {v.device} · {bytes(v.size)}
                          </small>
                          <details className="more">
                            <summary>Checksum</summary>
                            <code>{v.sha}</code> <CopyButton text={v.sha} />
                          </details>
                          {tasks.map((t) => {
                            const [text, tone] = restoreLabels[t.state] ?? [
                              t.state,
                              "",
                            ];
                            return (
                              <Pill key={t.id} tone={tone}>
                                {text} · {t.device}
                              </Pill>
                            );
                          })}
                        </span>
                        {restoring === v.id ? (
                          <form
                            className="row"
                            onSubmit={(e) => {
                              e.preventDefault();
                              void restore(
                                v,
                                String(
                                  new FormData(e.currentTarget).get("device"),
                                ),
                              );
                            }}
                          >
                            <select
                              name="device"
                              aria-label="Restore destination"
                              required
                              defaultValue=""
                            >
                              <option value="" disabled>
                                {targets.length
                                  ? "Choose device"
                                  : "No eligible device"}
                              </option>
                              {targets.map((d) => (
                                <option key={d.id} value={d.id}>
                                  {d.name} · {d.id.slice(0, 8)}
                                </option>
                              ))}
                            </select>
                            <button disabled={busy}>Restore a copy</button>
                            <button
                              type="button"
                              className="quiet"
                              onClick={() => setRestoring(undefined)}
                            >
                              Cancel
                            </button>
                          </form>
                        ) : (
                          <button
                            className="quiet small"
                            onClick={() => setRestoring(v.id)}
                          >
                            Restore
                          </button>
                        )}
                      </li>
                    );
                  })}
                </ol>
                {versions.length > 3 && (
                  <button
                    className="quiet small"
                    onClick={() =>
                      setExpanded((e) =>
                        open ? e.filter((k) => k !== game) : [...e, game],
                      )
                    }
                  >
                    {open
                      ? "Show fewer"
                      : "Show " + plural(versions.length - 3, "older version")}
                  </button>
                )}
              </article>
            );
          })}
          {!groups.size && <p>No backups match “{query}”.</p>}
        </>
      )}
    </>
  );
}
