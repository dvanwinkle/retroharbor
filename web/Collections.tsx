import { useEffect, useState } from "react";
import {
  Modal,
  Pill,
  plural,
  Skeleton,
  useAction,
  useConfirm,
  usePoll,
  type Api,
} from "./ui";

type Kind = "global" | "personal" | "device";
type Ref = { id: number; name: string; kind: Kind };
export type Collection = Ref & {
  person: number | null;
  device: string | null;
  editable: boolean;
  games: string[];
  follows: Ref[];
  total: number;
};
type Entry = {
  id: string;
  title: string;
  platform: string;
  own: boolean;
  from: number[];
  state?: string;
  request?: string | null;
  reason?: string;
};
type Detail = Collection & { contents: Entry[] };

const states: Record<string, [string, string]> = {
  installed: ["On the handheld", "good"],
  queued: ["Queued", "warn"],
  waiting: ["Not sent yet", "warn"],
  missing: ["File missing", "bad"],
  blocked: ["Blocked by play rules", "bad"],
  approval: ["Needs approval", "warn"],
  skipped: ["Skipped", "bad"],
};

export function Collections({ api, admin }: { api: Api; admin: boolean }) {
  const { data, error, load } = usePoll<Collection[]>(
    api,
    "collections",
    15000,
  );
  const { run, busy, alert } = useAction();
  const [open, setOpen] = useState<number>();
  if (!data)
    return error ? (
      <p role="alert" className="alert">
        {error}
      </p>
    ) : (
      <Skeleton />
    );
  const groups: [string, string, Collection[]][] = [
    [
      "For everyone",
      admin
        ? "Everyone can see and follow these. Only you can change them."
        : "Kept by the administrator. Follow one to get its games as it changes.",
      data.filter((c) => c.kind === "global"),
    ],
    [
      "Yours",
      "Only you can see these.",
      data.filter((c) => c.kind === "personal"),
    ],
    [
      "Handhelds",
      "What each handheld gets. It can follow collections and add single games.",
      data.filter((c) => c.kind === "device"),
    ],
  ];
  return (
    <>
      <section className="head">
        <div>
          <h1>Collections</h1>
          <p>{plural(data.length, "collection")}</p>
        </div>
      </section>
      {alert}
      <form
        className="panel row"
        onSubmit={(e) => {
          e.preventDefault();
          const form = e.currentTarget;
          const name = new FormData(form).get("name");
          void run(async () => {
            const made = await api<{ id: number }>("collections", { name });
            form.reset();
            await load();
            setOpen(made.id);
          });
        }}
      >
        <label>
          {admin ? "New collection for everyone" : "New collection"}
          <input name="name" required maxLength={80} autoComplete="off" />
        </label>
        <button disabled={busy}>Create</button>
      </form>
      {groups
        .filter(
          ([title, , list]) => list.length || (title === "Yours" && !admin),
        )
        .map(([title, note, list]) => (
          <section className="panel" key={title}>
            <h2>{title}</h2>
            <p className="note">{note}</p>
            {list.length ? (
              <ul className="list">
                {list.map((c) => (
                  <li key={c.id}>
                    <span>
                      <b>{c.name}</b>
                      <small>
                        {plural(c.total, "game")}
                        {c.follows.length > 0 &&
                          " · follows " +
                            c.follows.map((f) => f.name).join(", ")}
                      </small>
                    </span>
                    <button
                      className="quiet small"
                      aria-label={"Open " + c.name}
                      onClick={() => setOpen(c.id)}
                    >
                      Open
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <p>None yet. Create one above.</p>
            )}
          </section>
        ))}
      {open !== undefined && (
        <Editor
          key={open}
          api={api}
          id={open}
          admin={admin}
          all={data}
          onChange={load}
          onClose={() => setOpen(undefined)}
        />
      )}
    </>
  );
}

function Editor({
  api,
  id,
  admin,
  all,
  onChange,
  onClose,
}: {
  api: Api;
  id: number;
  admin: boolean;
  all: Collection[];
  onChange: () => Promise<void>;
  onClose: () => void;
}) {
  const path = "collections/" + id;
  const { data, error, load } = usePoll<Detail>(api, path, 10000);
  const { run, busy, alert } = useAction();
  const [confirmation, confirm] = useConfirm();
  const edit = (body: object) =>
    void run(async () => {
      await api(path, body);
      await Promise.all([load(), onChange()]);
    });
  if (!data)
    return (
      <Modal title="Collection" onClose={onClose} className="drawer">
        {error ? <p role="alert">{error}</p> : <Skeleton count={2} />}
      </Modal>
    );
  // The administrator sees what a user's handheld follows, not the user's list.
  const followable = [
    ...data.follows,
    ...all.filter(
      (c) =>
        data.kind !== "global" &&
        c.id !== id &&
        (c.kind === "global" ||
          (data.kind === "device" && c.kind === "personal")) &&
        !data.follows.some((f) => f.id === c.id),
    ),
  ].sort((a, b) => a.name.localeCompare(b.name));
  const names = new Map(data.follows.map((f) => [f.id, f.name]));
  return (
    <Modal title={data.name} onClose={onClose} className="drawer">
      {alert}
      {confirmation}
      {data.editable && data.kind !== "global" && (
        <fieldset>
          <legend>Follows</legend>
          {followable.length ? (
            followable.map((c) => (
              <label key={c.id} className="inline">
                <input
                  type="checkbox"
                  checked={data.follows.some((f) => f.id === c.id)}
                  disabled={busy}
                  onChange={(e) =>
                    edit({ [e.target.checked ? "follow" : "unfollow"]: [c.id] })
                  }
                />{" "}
                {c.name}
              </label>
            ))
          ) : (
            <p className="note">There are no collections to follow yet.</p>
          )}
        </fieldset>
      )}
      {data.editable && (
        <Picker
          api={api}
          busy={busy}
          has={data.contents.filter((g) => g.own).map((g) => g.id)}
          onAdd={(game) => edit({ add: [game] })}
        />
      )}
      <h3>{plural(data.contents.length, "game")}</h3>
      <ul className="list" aria-label="Games in this collection">
        {data.contents.map((g) => {
          const declined = g.state === "approval" && g.request === "declined";
          const [text, tone] = declined
            ? ["Not approved", "bad"]
            : (states[g.state ?? ""] ?? []);
          const act = admin ? "Approve" : declined ? "Ask again" : "Ask";
          const from = g.from.map((k) => names.get(k) ?? "a followed one");
          return (
            <li key={g.id}>
              <span>
                <b>{g.title}</b>
                <small>
                  {g.platform}
                  {!g.own && " · from " + from.join(", ")}
                </small>
                {g.reason && <small>{g.reason}</small>}
              </span>
              {text && <Pill tone={tone}>{text}</Pill>}
              {g.state === "approval" && (admin || g.request !== "pending") && (
                <button
                  className="small"
                  disabled={busy}
                  aria-label={act + (admin ? " " : " for ") + g.title}
                  onClick={() => edit({ add: [g.id] })}
                >
                  {act}
                </button>
              )}
              {g.own && data.editable && (
                <button
                  className="quiet small"
                  disabled={busy}
                  aria-label={"Remove " + g.title}
                  onClick={() => edit({ remove: [g.id] })}
                >
                  Remove
                </button>
              )}
            </li>
          );
        })}
      </ul>
      {data.editable && data.kind !== "device" && (
        <>
          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              edit({ name: new FormData(e.currentTarget).get("name") });
            }}
          >
            <label>
              Name
              <input
                name="name"
                required
                maxLength={80}
                defaultValue={data.name}
              />
            </label>
            <button className="quiet" disabled={busy}>
              Rename
            </button>
          </form>
          <button
            className="danger subtle"
            disabled={busy}
            onClick={async () => {
              if (
                await confirm({
                  title: "Delete " + data.name + "?",
                  points: [
                    "Its games stay in the library.",
                    "Collections that follow it lose its games.",
                    "Handhelds that got games from it remove them at their next sync.",
                  ],
                  confirm: "Delete collection",
                  danger: true,
                })
              )
                void run(async () => {
                  await api(path + "/remove", {});
                  await onChange();
                  onClose();
                });
            }}
          >
            Delete collection
          </button>
        </>
      )}
    </Modal>
  );
}

function Picker({
  api,
  busy,
  has,
  onAdd,
}: {
  api: Api;
  busy: boolean;
  has: string[];
  onAdd: (game: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<
    { id: string; title: string; platform: string }[]
  >([]);
  useEffect(() => {
    if (!query.trim()) return setFound([]);
    let active = true;
    const timer = setTimeout(() => {
      const params = new URLSearchParams({ page: "0", q: query.trim() });
      api<{ games: typeof found }>("library?" + params)
        .then((r) => active && setFound(r.games.slice(0, 8)))
        .catch(() => active && setFound([]));
    }, 200);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [query]);
  return (
    <div className="stack">
      <label>
        Add a game
        <input
          type="search"
          maxLength={255}
          placeholder="Search the library"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </label>
      {found.length > 0 && (
        <ul className="list" aria-label="Search results">
          {found.map((g) => (
            <li key={g.id}>
              <span>
                <b>{g.title}</b>
                <small>{g.platform}</small>
              </span>
              <button
                className="small"
                disabled={busy || has.includes(g.id)}
                aria-label={(has.includes(g.id) ? "Added " : "Add ") + g.title}
                onClick={() => onAdd(g.id)}
              >
                {has.includes(g.id) ? "Added" : "Add"}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
