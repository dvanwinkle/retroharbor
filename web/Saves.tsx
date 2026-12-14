import { useState, useEffect } from "react";
type Version = {
  person: number | null;
  id: string;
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
type Props = { api: <T>(path: string, body?: unknown) => Promise<T> };
export function Saves({ api }: Props) {
  const [devices, setDevices] = useState<Device[]>([]);
  const [items, setItems] = useState<Version[]>([]);
  const [tasks, setTasks] = useState<Restore[]>([]);
  const [error, setError] = useState("");
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  async function load() {
    try {
      const [d, s] = await Promise.all([
        api<Device[]>("devices"),
        api<{ versions: Version[]; restores: Restore[] }>("saves"),
      ]);
      setItems(s.versions);
      setTasks(s.restores);
      setDevices(d.filter((x) => x.state === "approved"));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }
  useEffect(() => {
    if (!open) return;
    void load();
    const t = setInterval(() => void load(), 10000);
    return () => clearInterval(t);
  }, [open]);
  async function restore(v: Version, id: string) {
    if (
      !confirm(
        "Send a new copy of " +
          v.name +
          " to RetroHarbor-Restores on this device? Active saves stay untouched.",
      )
    )
      return;
    setSaving(true);
    setError("");
    try {
      await api("saves/" + v.id + "/restore/" + id, {});
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  }
  return (
    <details
      className="settings"
      onToggle={(e) => setOpen(e.currentTarget.open)}
    >
      <summary>Save backups</summary>
      <h2>Version history</h2>
      {error && <p role="alert">{error}</p>}
      {loading ? (
        <p>Loading backups…</p>
      ) : items.length === 0 ? (
        <p>
          No backups yet. Start the agent with a configured save directory to
          back up supported saves after play.
        </p>
      ) : (
        <p>
          {items.length} versions ·{" "}
          {(items.reduce((sum, v) => sum + v.size, 0) / 1048576).toFixed(2)}{" "}
          MiB. Assign the same player and game to the replacement device before
          restoring.
        </p>
      )}
      {items.map((v) => (
        <article className="device" key={v.id}>
          <h3>
            {v.title} · {v.name}
          </h3>
          <p>
            {new Date(v.created * 1000).toLocaleString()} · {v.device} ·{" "}
            {v.size} bytes
          </p>
          <code>SHA-256 {v.sha}</code>
          <form
            className="bar"
            onSubmit={(e) => {
              e.preventDefault();
              void restore(
                v,
                String(new FormData(e.currentTarget).get("device")),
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
                Choose device
              </option>
              {devices
                .filter((d) => d.person === v.person)
                .map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name} · {d.id.slice(0, 8)}
                  </option>
                ))}
            </select>
            <button disabled={saving}>Restore a copy</button>
          </form>
          {tasks
            .filter((t) => t.version === v.id)
            .map((t) => (
              <p key={t.id}>
                {t.device} · {t.state} · {t.id}
              </p>
            ))}
        </article>
      ))}
    </details>
  );
}
