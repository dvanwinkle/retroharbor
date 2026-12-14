import { useEffect, useState } from "react";
type Rules = {
  daily: number;
  weekly: number;
  school: number;
  weekend: number;
  start: number;
  unknown: boolean;
  esrb: string;
  pegi: string;
  allow: string[];
  deny: string[];
};
type Entry = {
  person: number;
  revision: number;
  extension: number;
  rules: Rules;
  devices: { name: string; today: number; policy_received: number }[];
};
type Props = {
  person: number;
  selected: string[];
  api: <T>(path: string, body?: unknown) => Promise<T>;
};
export function Policy({ person, selected, api }: Props) {
  const [item, set] = useState<Entry>();
  const [open, toggle] = useState(false);
  const [error, fail] = useState("");
  const [busy, block] = useState(false);
  async function load() {
    try {
      set((await api<Entry[]>("policies")).find((p) => p.person === person));
    } catch (e) {
      fail((e as Error).message);
    }
  }
  useEffect(() => {
    if (!open) return;
    void load();
    const t = setInterval(() => void load(), 15000);
    return () => clearInterval(t);
  }, [open]);
  async function update(rules?: Rules) {
    block(true);
    fail("");
    try {
      await api("policies/" + person + (rules ? "" : "/extend"), rules ?? {});
      await load();
    } catch (e) {
      fail((e as Error).message);
    } finally {
      block(false);
    }
  }
  const r = item?.rules;
  return (
    <details
      onToggle={(e) => toggle(e.currentTarget.open)}
      className="settings"
    >
      <summary>Play rules {item ? "· revision " + item.revision : ""}</summary>
      <p>
        Times are UTC. Daily and weekly budgets apply per device. Only the
        simulator enforces play time. Server filters apply to new requests and
        downloads.
      </p>
      {error && <p role="alert">{error}</p>}
      {item?.devices.map((d, i) => (
        <p key={i}>
          {d.name} · {Math.floor(d.today / 60)} min today ·{" "}
          {d.policy_received === item.revision
            ? "Policy received"
            : "Awaiting receipt"}
        </p>
      ))}
      <form
        key={item?.revision ?? 0}
        onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          const mode = f.get("list");
          const allow = [...(r?.allow ?? [])].filter(
            (k) => mode === "keep" || !selected.includes(k),
          );
          const deny = [...(r?.deny ?? [])].filter(
            (k) => mode === "keep" || !selected.includes(k),
          );
          if (mode === "allow") allow.push(...selected);
          if (mode === "deny") deny.push(...selected);
          void update({
            daily: Number(f.get("daily")),
            weekly: Number(f.get("weekly")),
            start: Number(f.get("start")),
            school: Number(f.get("school")),
            weekend: Number(f.get("weekend")),
            esrb: String(f.get("esrb")),
            pegi: String(f.get("pegi")),
            unknown: f.has("unknown"),
            allow,
            deny,
          });
        }}
      >
        <div className="bar">
          {(
            [
              ["daily", "Daily minutes", 60, 1440],
              ["weekly", "Weekly minutes", 420, 10080],
              ["start", "Start hour", 7, 23],
              ["school", "Weekday end", 20, 24],
              ["weekend", "Weekend end", 21, 24],
            ] as const
          ).map(([key, label, initial, max]) => (
            <label key={key}>
              {label}{" "}
              <input
                type="number"
                required
                min={0}
                max={max}
                name={key}
                defaultValue={r?.[key] ?? initial}
              />
            </label>
          ))}
        </div>
        <div className="bar">
          <label>
            ESRB limit{" "}
            <select name="esrb" defaultValue={r?.esrb}>
              {["E", "E10+", "T", "M", "AO"].map((x) => (
                <option key={x}>{x}</option>
              ))}
            </select>
          </label>
          <label>
            PEGI limit{" "}
            <select name="pegi" defaultValue={r?.pegi}>
              {["3", "7", "12", "16", "18"].map((x) => (
                <option key={x}>{x}</option>
              ))}
            </select>
          </label>
          <label>
            <input name="unknown" type="checkbox" defaultChecked={r?.unknown} />{" "}
            Allow unrated games
          </label>
        </div>
        <p>
          {r?.allow.length ?? 0} allowed · {r?.deny.length ?? 0} denied ·{" "}
          {selected.length} selected in library
        </p>
        <div className="bar">
          <select aria-label="Selected game exceptions" name="list">
            <option value="keep">Keep exceptions</option>
            <option value="allow">Allow selected</option>
            <option value="deny">Deny selected</option>
            <option value="clear">Clear selected exceptions</option>
          </select>
          <button disabled={busy}>Save rules</button>
          {item && (
            <button
              disabled={busy}
              type="button"
              className="quiet"
              onClick={() => void update()}
            >
              Allow 15 minutes now
            </button>
          )}
        </div>
      </form>
    </details>
  );
}
