import { useEffect, useState } from "react";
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
import { AddHandheld } from "./Setup";

export type Device = {
  id: string;
  person: number | null;
  name: string;
  state: string;
  version: string;
  seen: number | null;
  free: number;
  /** Null until the agent on the handheld reports them. */
  total?: number | null;
  removed?: number | null;
  freeing?: number;
  cleanup_error?: string;
  online: number;
  revision: number;
  applied: number;
  report: string;
  report_detail: string;
  skipped: number;
  kept: number;
  collection?: number | null;
};
type Props = {
  api: Api;
  people: { id: number; name: string }[];
  remote: boolean;
  onChange: () => void;
};

function Sync({ d }: { d: Device }) {
  if (!d.revision) return <p className="note">No games chosen yet.</p>;
  if (d.applied === d.revision)
    return (
      <>
        <p>
          {d.skipped ? (
            <Pill tone="warn">{plural(d.skipped, "game")} skipped</Pill>
          ) : (
            <Pill tone="good">Up to date</Pill>
          )}{" "}
          Revision {d.revision} applied
        </p>
        {d.skipped > 0 && (
          <p className="note">
            Its collection says why. Once that is fixed, choose Sync now.
          </p>
        )}
        {d.kept > 0 && (
          <p className="note">
            {plural(d.kept, "removed game")} stayed on the handheld, because the
            files were changed or the system’s folder is missing.
          </p>
        )}
      </>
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

/** What removed games still take up on the card, and a way to delete them. */
function Space({
  d,
  busy,
  onFree,
}: {
  d: Device;
  busy: boolean;
  onFree: () => void;
}) {
  if (d.freeing)
    return (
      <p role="status">
        <Pill tone="warn">Freeing up space</Pill> Waiting for the handheld to
        delete its removed games.
      </p>
    );
  if (!d.removed) return null;
  return (
    <>
      <p className="row">
        <span>Removed games still use {bytes(d.removed)} on the card.</span>
        <button className="quiet small" disabled={busy} onClick={onFree}>
          Free up space
        </button>
      </p>
      {d.cleanup_error && (
        <p className="note">The handheld said: {d.cleanup_error}</p>
      )}
    </>
  );
}

export function Devices({ api, people, remote, onChange }: Props) {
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
            {d.seen
              ? bytes(d.free) +
                " free" +
                (d.total ? " of " + bytes(d.total) : "") +
                " · agent " +
                d.version
              : "Not seen yet"}
          </p>
          <Space
            d={d}
            busy={busy}
            onFree={async () => {
              if (
                await confirm({
                  title: "Free up space on " + d.name + "?",
                  points: [
                    `Deletes ${bytes(d.removed ?? 0)} of games you already removed from it.`,
                    "Games in its collection and all saves stay.",
                    "Your library keeps its files, so you can add a game again.",
                    "It happens once the handheld is online with no game running.",
                  ],
                  confirm: "Free up space",
                  danger: true,
                })
              )
                void act("devices/" + d.id + "/free", { removed: d.removed });
            }}
          />
          <Sync d={d} />
          <div className="row">
            <label>
              Belongs to
              <select
                aria-label={"Owner of " + d.name}
                value={d.person ?? 0}
                disabled={busy}
                onChange={async (e) => {
                  const person = Number(e.target.value) || null;
                  const name =
                    people.find((p) => p.id === person)?.name ??
                    "the administrator";
                  if (
                    await confirm({
                      title: "Give " + d.name + " to " + name + "?",
                      points: [
                        "They choose its games, within their play rules.",
                        "It stops following the previous owner’s own collections.",
                        "Its save backups move with it.",
                      ],
                      confirm: "Change owner",
                    })
                  )
                    void act("devices/" + d.id + "/owner", { person });
                }}
              >
                <option value={0}>Administrator</option>
                {people.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <a href="#collections">Choose games</a>
            <button
              className="quiet"
              disabled={busy}
              onClick={() => void act("devices/" + d.id + "/sync")}
            >
              Sync now
            </button>
          </div>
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
