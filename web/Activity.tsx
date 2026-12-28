import { useEffect, useState } from "react";
import { useAction, type Api } from "./ui";

type Entry = { id: number; at: number; text: string };
type Page = { entries: Entry[]; more: boolean };

export function Activity({ api }: { api: Api }) {
  const { run, busy, alert } = useAction();
  const [entries, setEntries] = useState<Entry[]>([]);
  const [more, setMore] = useState(false);
  const load = (before?: number) =>
    run(async () => {
      const page = await api<Page>(
        "audit" + (before ? "?before=" + before : ""),
      );
      setEntries((all) => (before ? [...all, ...page.entries] : page.entries));
      setMore(page.more);
    });
  useEffect(() => {
    void load();
  }, []);
  return (
    <section className="panel" aria-labelledby="activity">
      <h2 id="activity">Recent activity</h2>
      <p className="note">
        Sign-ins, approvals, removals and other changes. Entries are deleted
        after a year.
      </p>
      {alert}
      <ul className="list">
        {entries.map((e) => (
          <li key={e.id}>
            <span>
              {e.text}
              <small>
                {new Date(e.at * 1000).toLocaleString([], {
                  dateStyle: "medium",
                  timeStyle: "short",
                })}
              </small>
            </span>
          </li>
        ))}
      </ul>
      {more && (
        <button
          className="quiet"
          disabled={busy}
          onClick={() => void load(entries[entries.length - 1]!.id)}
        >
          Show older
        </button>
      )}
    </section>
  );
}
