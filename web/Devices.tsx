import { useEffect, useState } from "react";
type Device = {
  id: string;
  name: string;
  state: string;
  version: string;
  seen: number | null;
  free: number;
  online: number;
  revision: number;
  applied: number;
  report: string;
};
type Props = {
  api: <T>(path: string, body?: unknown) => Promise<T>;
  collections: { id: number; name: string }[];
  remote: boolean;
};
export function Devices({ api, collections, remote }: Props) {
  const [list, setList] = useState<Device[]>([]);
  const [expanded, expand] = useState(false);
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function poll() {
    setList(await api<Device[]>("devices"));
  }
  useEffect(() => {
    if (!expanded) return;
    const update = () => void poll().catch((e) => setError(e.message));
    update();
    const id = setInterval(update, 5000);
    return () => clearInterval(id);
  }, [expanded]);
  useEffect(() => {
    if (!code) return;
    const t = setTimeout(() => setCode(""), 300000);
    return () => clearTimeout(t);
  }, [code]);
  async function act(path: string, body: object = {}) {
    setBusy(true);
    setError("");
    try {
      const result = await api<{ code?: string }>(path, body);
      setCode(result.code ?? "");
      await poll();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <details
      className="settings"
      onToggle={(e) => expand(e.currentTarget.open)}
    >
      <summary>Devices</summary>
      <h2>Pair a handheld</h2>
      {remote ? (
        <button disabled={busy} onClick={() => void act("pairing")}>
          Generate pairing code
        </button>
      ) : (
        <p>Finish HTTPS setup in Library settings before pairing.</p>
      )}
      {code && (
        <p role="status">
          Enter <strong>{code}</strong> on the device within five minutes.
          Verify the device ID before approval.
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      {list.map((d) => (
        <article className="device" key={d.id}>
          <h3>{d.name}</h3>
          <code>{d.id}</code>
          <p>
            {d.state} ·{" "}
            {d.online && d.state !== "revoked" ? "Online" : "Offline"}{" "}
            {d.seen
              ? " · " +
                new Date(d.seen * 1000).toLocaleString() +
                " · " +
                Math.floor(d.free / 1048576) +
                " MiB free · " +
                d.version
              : ""}
          </p>
          {d.state === "pending" && (
            <button
              disabled={busy}
              onClick={() => void act("devices/" + d.id + "/access/approve")}
            >
              Approve device
            </button>
          )}
          {d.state === "approved" && (
            <>
              <p>
                {d.revision
                  ? "Revision " +
                    d.revision +
                    " · " +
                    (d.applied === d.revision ? "Applied" : d.report)
                  : "No collection assigned"}
              </p>
              <form
                className="bar"
                onSubmit={(e) => {
                  e.preventDefault();
                  const id = Number(
                    new FormData(e.currentTarget).get("collection"),
                  );
                  if (
                    confirm(
                      id
                        ? "Replace the assigned set? Removed managed games will be archived on the device."
                        : "Archive all managed games on this device?",
                    )
                  )
                    void act("devices/" + d.id + "/assign", {
                      collection: id || null,
                    });
                }}
              >
                <select
                  name="collection"
                  aria-label="Choose collection"
                  required
                  defaultValue=""
                >
                  <option value="" disabled>
                    Select collection
                  </option>
                  {collections.map((c) => (
                    <option value={c.id} key={c.id}>
                      {c.name}
                    </option>
                  ))}
                  <option value="0">Remove managed games</option>
                </select>
                <button disabled={busy}>Queue change</button>
              </form>
            </>
          )}
          {d.state !== "revoked" && (
            <button
              className="quiet"
              disabled={busy}
              onClick={() => {
                if (
                  confirm(
                    "Revoke access permanently? Installed files will remain.",
                  )
                )
                  void act("devices/" + d.id + "/access/revoke");
              }}
            >
              Revoke access
            </button>
          )}
        </article>
      ))}
    </details>
  );
}
