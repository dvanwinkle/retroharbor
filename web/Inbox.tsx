import { useRef, useState } from "react";
import {
  Pill,
  ago,
  bytes,
  refused,
  useAction,
  useConfirm,
  usePoll,
  type Api,
} from "./ui";

type Item = {
  id: number;
  name: string;
  size: number;
  state: "filed" | "held" | "ignored" | "duplicate" | "ready";
  system: string;
  source: "" | "extension" | "checksum" | "chosen";
  dump: "" | "good" | "unknown" | "unchecked";
  target: string;
  detail: string;
  game: string | null;
  title: string | null;
  details: string;
  changed: number;
};
type Status = {
  writable: boolean;
  checking: boolean;
  igdb: boolean;
  folders: string[];
  dats: { system: string; games: number }[];
  archive?: {
    systems: { system: string; games: number }[];
    unknown: string[];
  };
  items: Item[];
};

const FROM = {
  extension: "",
  checksum: ", from its checksum",
  chosen: ", your choice",
  "": "",
};

function Steps({ item, igdb }: { item: Item; igdb: boolean }) {
  const filed = item.state === "filed";
  return (
    <p className="row inbox-steps">
      {item.system && (
        <Pill tone="good">{item.system + FROM[item.source]}</Pill>
      )}
      {item.dump === "good" && <Pill tone="good">Known good dump</Pill>}
      {item.dump === "unknown" && <Pill tone="warn">Not a known dump</Pill>}
      {item.dump === "unchecked" && <Pill>Dump not checked</Pill>}
      {filed && <Pill tone="good">Filed in {item.target}</Pill>}
      {filed &&
        (item.game ? (
          <Pill tone="good">In library</Pill>
        ) : (
          <Pill>Adding to library…</Pill>
        ))}
      {filed &&
        item.game &&
        (item.details === "matched" || item.details === "sidecar" ? (
          <Pill tone="good">Details and cover added</Pill>
        ) : item.details === "review" ? (
          <Pill tone="warn">Pick its IGDB match in Settings</Pill>
        ) : item.details === "none" ? (
          <Pill>No IGDB match</Pill>
        ) : (
          <Pill>{igdb ? "Looking up details…" : "IGDB not set up"}</Pill>
        ))}
      {item.state === "duplicate" && (
        <Pill tone="warn">Already in library</Pill>
      )}
      {item.state === "ignored" && <Pill tone="bad">Can’t be added</Pill>}
    </p>
  );
}

const copyInstead =
  "copy the file into .retroharbor/inbox in your library instead.";

export function Inbox({ api }: { api: Api }) {
  const { data, error, load } = usePoll<Status>(api, "inbox", 3000);
  const { run, busy, alert } = useAction();
  const [confirm, ask] = useConfirm();
  const [systems, setSystems] = useState<Record<number, string>>({});
  const [uploading, setUploading] = useState("");
  const picker = useRef<HTMLInputElement>(null);

  async function upload(files: FileList) {
    const list = [...files];
    for (const [i, file] of list.entries()) {
      setUploading(`Uploading ${file.name} (${i + 1} of ${list.length})`);
      const r = await fetch(
        "/api/v1/inbox/upload?name=" + encodeURIComponent(file.name),
        {
          method: "POST",
          headers: {
            "X-Requested-With": "web",
            "Content-Type": "application/octet-stream",
          },
          body: file,
        },
      ).catch(() => {
        throw Error(
          `${file.name}: The upload was cut off. If this keeps happening, ${copyInstead}`,
        );
      });
      if (r.status === 401) refused();
      if (!r.ok) {
        const detail = await r.json().catch(() => ({}));
        throw Error(
          `${file.name}: ${
            typeof detail.detail === "string"
              ? detail.detail
              : r.status === 413
                ? `A proxy or tunnel in front of RetroHarbor doesn’t allow files this large. Raise its limit, or ${copyInstead}`
                : "Upload failed."
          }`,
        );
      }
    }
  }

  const decide = (item: Item, body: object) =>
    run(async () => {
      await api("inbox/" + item.id, body);
      await load();
    });

  async function remove(item: Item) {
    const ok = await ask({
      title: `Remove ${item.name} from the inbox?`,
      points: [
        "The file is deleted from the inbox folder.",
        ...(item.state === "duplicate"
          ? [`It stays if ${item.target} is no longer in your library.`]
          : []),
        "Nothing in your library changes.",
      ],
      confirm: "Remove file",
      danger: true,
    });
    if (ok) await decide(item, { action: "remove" });
  }

  if (!data)
    return error ? (
      <p role="alert" className="alert">
        {error}
      </p>
    ) : null;
  const waiting = data.items.filter((i) => i.state !== "filed");
  const filed = data.items.filter((i) => i.state === "filed");
  return (
    <>
      {confirm}
      <section className="head">
        <div>
          <h1>Inbox</h1>
          <p>
            {waiting.length} waiting · {filed.length} added this week
          </p>
        </div>
        <span className="row">
          <button
            type="button"
            className="quiet"
            disabled={busy || data.checking}
            onClick={() => void run(() => api("inbox/check", {}).then(load))}
          >
            {data.checking ? "Checking…" : "Check now"}
          </button>
          <button
            type="button"
            disabled={!data.writable || busy}
            onClick={() => picker.current?.click()}
          >
            Upload files
          </button>
          <input
            ref={picker}
            type="file"
            multiple
            hidden
            onChange={(e) => {
              const files = e.currentTarget.files;
              if (files?.length)
                void run(() =>
                  upload(files).finally(() => setUploading("")),
                ).then(load);
              e.currentTarget.value = "";
            }}
          />
        </span>
      </section>
      <section className="panel">
        <p className="note">
          Drop game files into <code>.retroharbor/inbox</code> in your library,
          or upload them here. Each one is checked, filed under its system and
          looked up on IGDB. RetroHarbor only adds new files: it never replaces
          or removes anything already in your library. Use only files you’re
          entitled to, such as your own cartridge dumps.
        </p>
        {!data.writable && (
          <p className="alert" role="status">
            The library is read-only, so the inbox is off. Mount the library
            writable to turn it on.
          </p>
        )}
        <p className="note">
          {data.dats.length
            ? "Dump check: " +
              data.dats
                .map((d) => `${d.system} (${d.games.toLocaleString()})`)
                .join(", ") +
              "."
            : "Add No-Intro or Redump DAT files to .retroharbor/dats to check dumps and tell systems apart."}
        </p>
        <p className="note">
          {data.archive?.systems.length
            ? "Archive for wanted games: " +
              data.archive.systems
                .map((s) => `${s.system} (${s.games.toLocaleString()})`)
                .join(", ") +
              "."
            : "Keep your own zipped games in .retroharbor/archive, in one folder per system, and wanted ones are added by themselves."}
          {!!data.archive?.unknown.length &&
            " These folders don’t match a system in your library: " +
              data.archive.unknown.join(", ") +
              "."}
        </p>
        {uploading && <p role="status">{uploading}</p>}
        {alert}
      </section>

      {waiting.length > 0 && (
        <section className="panel attention">
          <h2>Waiting for you</h2>
          <ul className="list inbox">
            {waiting.map((item) => (
              <li key={item.id}>
                <span className="row">
                  <strong>{item.name}</strong>
                  <span className="note">
                    {bytes(item.size)} · {ago(item.changed)}
                  </span>
                </span>
                <Steps item={item} igdb={data.igdb} />
                {item.detail && <span className="note">{item.detail}</span>}
                {item.state !== "ready" && (
                  <span className="row">
                    {item.state === "held" &&
                      !item.system &&
                      item.dump !== "" && (
                        <>
                          <label>
                            System
                            <select
                              value={systems[item.id] ?? ""}
                              onChange={(e) =>
                                setSystems({
                                  ...systems,
                                  [item.id]: e.target.value,
                                })
                              }
                            >
                              <option value="">Choose…</option>
                              {data.folders.map((f) => (
                                <option key={f}>{f}</option>
                              ))}
                            </select>
                          </label>
                          <button
                            type="button"
                            disabled={busy || !systems[item.id]}
                            onClick={() =>
                              void decide(item, {
                                action: "add",
                                system: systems[item.id],
                              })
                            }
                          >
                            Add
                          </button>
                        </>
                      )}
                    {item.state === "held" &&
                      item.dump === "unknown" &&
                      item.system && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void decide(item, { action: "add" })}
                        >
                          Add anyway
                        </button>
                      )}
                    {item.state !== "ignored" && (
                      <button
                        type="button"
                        className="quiet"
                        disabled={busy}
                        onClick={() => void remove(item)}
                      >
                        Remove from inbox
                      </button>
                    )}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="panel">
        <h2>Added this week</h2>
        {filed.length ? (
          <ul className="list inbox">
            {filed.map((item) => (
              <li key={item.id}>
                <span className="row">
                  <strong>{item.title ?? item.name}</strong>
                  <span className="note">
                    {item.name} · {bytes(item.size)} · {ago(item.changed)}
                  </span>
                </span>
                <Steps item={item} igdb={data.igdb} />
              </li>
            ))}
          </ul>
        ) : (
          <p className="note">
            Nothing yet. New games show up here as soon as they’re filed.
          </p>
        )}
      </section>
    </>
  );
}
