import { useEffect, useState } from "react";
import {
  CopyButton,
  Pill,
  Skeleton,
  ago,
  bytes,
  useAction,
  useConfirm,
  usePoll,
  type Api,
} from "./ui";
import { AddHandheld } from "./Setup";

export type Device = {
  id: string;
  person: number | null;
  name: string;
  state: string;
  version: string;
  seen: number | null;
  free: number;
  online: number;
  revision: number;
  applied: number;
  report: string;
  report_detail: string;
};
type Props = {
  api: Api;
  collections: { id: number; name: string }[];
  people: { id: number; name: string }[];
  remote: boolean;
  onChange: () => void;
};

function Sync({ d }: { d: Device }) {
  if (!d.revision) return <p className="note">No collection assigned yet.</p>;
  if (d.applied === d.revision)
    return (
      <p>
        <Pill tone="good">Up to date</Pill> Revision {d.revision} applied
      </p>
    );
  const steps = ["Queued", "Downloading", "Applied"];
  const at = d.report === "downloading" ? 1 : 0;
  return (
    <div>
      <ol className="steps" aria-label={"Sync of revision " + d.revision}>
        {steps.map((s, i) => (
          <li key={s} className={i < at ? "done" : i === at ? "current" : ""}>
            {s}
          </li>
        ))}
      </ol>
      {d.report === "failed" && (
        <>
          <Pill tone="bad">Last attempt failed. The device will retry.</Pill>
          {d.report_detail && (
            <p className="note">The handheld said: {d.report_detail}</p>
          )}
        </>
      )}
      {d.report === "deferred" && (
        <Pill tone="warn">Deferred until the device is idle</Pill>
      )}
    </div>
  );
}

export function Devices({ api, collections, people, remote, onChange }: Props) {
  const { data: list, error, load } = usePoll<Device[]>(api, "devices", 5000);
  const { run, busy, alert } = useAction();
  const [confirmation, confirm] = useConfirm();
  const [code, setCode] = useState<{ code: string; expires: number }>();
  const [now, tick] = useState(Date.now());
  useEffect(() => {
    if (!code) return;
    const id = setInterval(() => tick(Date.now()), 1000);
    return () => clearInterval(id);
  }, [code]);
  const remaining = code
    ? Math.max(0, Math.round((code.expires - now) / 1000))
    : 0;
  const act = (path: string, body: object = {}) =>
    run(async () => {
      await api(path, body);
      await load();
      onChange();
    });
  const owner = (d: Device) =>
    people.find((p) => p.id === d.person)?.name ?? "Administrator";
  const pending = list?.filter((d) => d.state === "pending") ?? [];
  const approved = list?.filter((d) => d.state === "approved") ?? [];
  const revoked = list?.filter((d) => d.state === "revoked") ?? [];
  return (
    <>
      <section className="head">
        <div>
          <h1>Devices</h1>
          <p>
            {approved.length} approved · {pending.length} waiting
          </p>
        </div>
      </section>
      {alert}
      {error && <p role="alert">{error}</p>}
      {confirmation}
      <AddHandheld
        api={api}
        approved={approved.map((d) => d.id)}
        onDone={() => {
          void load();
          onChange();
        }}
      />
      <details className="panel more">
        <summary>Pair manually with a code</summary>
        <p className="note">
          For an agent you installed yourself behind an HTTPS proxy.
        </p>
        {!remote ? (
          <p>Finish HTTPS setup in Settings before pairing.</p>
        ) : code && remaining ? (
          <div className="pairing" role="status">
            <span className="code">{code.code}</span>
            <CopyButton text={code.code} />
            <p>
              Enter this code on the device within {Math.floor(remaining / 60)}:
              {String(remaining % 60).padStart(2, "0")}. Check the device ID
              before approving it.
            </p>
          </div>
        ) : (
          <button
            disabled={busy}
            onClick={() =>
              void run(async () => {
                const result = await api<{ code: string }>("pairing", {});
                setCode({ code: result.code, expires: Date.now() + 300000 });
              })
            }
          >
            {code ? "Generate a new code" : "Generate pairing code"}
          </button>
        )}
      </details>
      {!list && <Skeleton count={2} />}
      {pending.map((d) => (
        <article
          className="panel attention"
          key={d.id}
          aria-labelledby={"device-" + d.id}
        >
          <div className="panel-head">
            <h2 id={"device-" + d.id}>{d.name}</h2>
            <Pill tone="warn">Waiting for approval</Pill>
          </div>
          <p>Check that this ID matches the one shown on the device.</p>
          <code>{d.id}</code>
          <div className="row">
            <button
              disabled={busy}
              onClick={() => void act("devices/" + d.id + "/access/approve")}
            >
              Approve device
            </button>
            <button
              className="danger subtle"
              disabled={busy}
              onClick={async () => {
                if (
                  await confirm({
                    title: "Reject " + d.name + "?",
                    points: [
                      "The device cannot pair again with this identity.",
                    ],
                    confirm: "Reject device",
                    danger: true,
                  })
                )
                  void act("devices/" + d.id + "/access/revoke");
              }}
            >
              Reject
            </button>
          </div>
        </article>
      ))}
      {approved.map((d) => (
        <article
          className="panel"
          key={d.id}
          aria-labelledby={"device-" + d.id}
        >
          <div className="panel-head">
            <h2 id={"device-" + d.id}>{d.name}</h2>
            <span
              className={"status " + (d.online ? "on" : "off")}
              title={
                d.seen ? new Date(d.seen * 1000).toLocaleString() : undefined
              }
            >
              {d.online ? "Online" : "Offline"}
              {d.seen ? " · seen " + ago(d.seen) : " · never seen"}
            </span>
          </div>
          <p className="note">
            {owner(d)}
            {d.seen ? " · " + bytes(d.free) + " free · agent " + d.version : ""}
          </p>
          <Sync d={d} />
          <form
            className="row"
            onSubmit={async (e) => {
              e.preventDefault();
              const id = Number(
                new FormData(e.currentTarget).get("collection"),
              );
              const name = collections.find((c) => c.id === id)?.name;
              if (
                await confirm({
                  title: id
                    ? "Send “" + name + "” to " + d.name + "?"
                    : "Remove managed games?",
                  points: id
                    ? [
                        "Games in the collection are queued for download.",
                        "Managed games not in it are archived on the device.",
                        "Saves and games you copied yourself stay untouched.",
                      ]
                    : [
                        "All managed games are archived on " + d.name + ".",
                        "Saves and games you copied yourself stay untouched.",
                      ],
                  confirm: "Queue change",
                  danger: !id,
                })
              )
                void act("devices/" + d.id + "/assign", {
                  collection: id || null,
                });
            }}
          >
            <select
              name="collection"
              aria-label={"Collection for " + d.name}
              required
              defaultValue=""
            >
              <option value="" disabled>
                Choose collection
              </option>
              {collections.map((c) => (
                <option value={c.id} key={c.id}>
                  {c.name}
                </option>
              ))}
              <option value="0">Remove managed games</option>
            </select>
            <button className="quiet" disabled={busy}>
              Queue change
            </button>
          </form>
          <details className="more">
            <summary>Details</summary>
            <p>
              ID <code>{d.id}</code> <CopyButton text={d.id} />
            </p>
          </details>
          <button
            className="danger subtle"
            disabled={busy}
            onClick={async () => {
              if (
                await confirm({
                  title: "Revoke " + d.name + "?",
                  points: [
                    "The device loses access permanently.",
                    "Installed games and saves stay on it.",
                  ],
                  confirm: "Revoke access",
                  danger: true,
                })
              )
                void act("devices/" + d.id + "/access/revoke");
            }}
          >
            Revoke access
          </button>
        </article>
      ))}
      {list && !pending.length && !approved.length && (
        <section className="empty">
          <h2>No devices yet</h2>
          <p>Add a handheld above to install the agent and pair it.</p>
        </section>
      )}
      {revoked.length > 0 && (
        <details className="panel more">
          <summary>Revoked devices ({revoked.length})</summary>
          <ul className="list">
            {revoked.map((d) => (
              <li key={d.id}>
                <span>
                  <b>{d.name}</b>
                  <small>{d.id}</small>
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </>
  );
}
