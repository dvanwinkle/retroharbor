import { useEffect, useRef, useState } from "react";
import { applyExceptions, open, type Entry } from "./Policy";
import type { FamilyData, GameRequest } from "./Family";
import { MatchDialog } from "./Igdb";
import { linked } from "./Requests";
import { Cover, Modal, plural, useAction, useConfirm, type Api } from "./ui";

export type Game = {
  id: string;
  title: string;
  platform: string;
  copies: number;
  cover: number;
  shelves: number[];
  screenshots?: string[];
  genre?: string;
  description?: string;
  year?: number | string;
  developer?: string;
  publisher?: string;
  players?: number | string;
  rating?: string;
};
export type Shelf = {
  id: number;
  name: string;
  kind?: string;
  games: string[];
};
export type LibraryData = {
  firmware: { platform: string; name: string; state: string }[];
  total: number;
  matched: number;
  missing: number;
  duplicates: number;
  mappings: Record<string, string>;
  platforms: Record<string, number>;
  endpoint: string;
  games: Game[];
  collections: Shelf[];
  job: null | {
    state: string;
    message: string;
    skipped?: {
      total: number;
      files: { path: string; reason: string }[];
      unsupported: {
        total: number;
        extensions: { extension: string; count: number }[];
      };
    };
  };
};
export type Filters = {
  query: string;
  platform: string;
  shelf: number;
  health: string;
  sort: string;
  page: number;
};
export const PAGE = 40;
export const noFilters: Filters = {
  query: "",
  platform: "",
  shelf: 0,
  health: "",
  sort: "title",
  page: 0,
};

const statuses = [
  ["", "All"],
  ["present", "Available"],
  ["missing", "Missing"],
  ["copies", "Duplicates"],
] as const;

type Props = {
  api: Api;
  /** Scanning, file status, removal, matching and player rules. */
  admin: boolean;
  data: LibraryData;
  filters: Filters;
  set: (patch: Partial<Filters>) => void;
  refresh: () => void;
  family?: FamilyData;
  onFamilyChange?: () => void;
};

function pageList(current: number, count: number) {
  const pages = [...new Set([0, current - 1, current, current + 1, count - 1])]
    .filter((p) => p >= 0 && p < count)
    .sort((a, b) => a - b);
  return pages.flatMap((p, i) =>
    i && p - pages[i - 1] > 1 ? ["…" + p, p] : [p],
  );
}

type Removed = {
  removed: number;
  kept: { title: string; reason: string }[];
};

export function Library({
  api,
  admin,
  data,
  filters,
  set,
  refresh,
  family,
  onFamilyChange,
}: Props) {
  const { run, busy, alert } = useAction();
  const [confirmation, confirm] = useConfirm();
  const [selected, select] = useState<string[]>([]);
  const [detail, setDetail] = useState<Game>();
  const [matching, setMatching] = useState<Game>();
  // A new match can change the picture behind a cover's address.
  const [changed, setChanged] = useState<Record<string, number>>({});
  const art = (id: string) =>
    "/api/v1/covers/" + id + (changed[id] ? "?v=" + changed[id] : "");
  const [dialog, setDialog] = useState<
    "collect" | "rules" | "link" | "rename"
  >();
  const [notice, setNotice] = useState<Removed>();
  const [link, setLink] = useState("");
  const last = useRef(-1);
  const job = data.job;
  const scanning = job?.state === "queued" || job?.state === "running";
  const skipped = job?.state === "complete" ? job.skipped : undefined;
  const unsupported = skipped?.unsupported;
  const unlisted =
    (unsupported?.total ?? 0) -
    (unsupported?.extensions ?? []).reduce((sum, e) => sum + e.count, 0);
  const systems = [...new Set(Object.values(data.mappings))].sort();
  const shelf = data.collections.find((c) => c.id === filters.shelf);
  // Only the administrator changes the collections for everyone.
  const editable = data.collections.filter((c) => admin || c.kind !== "global");
  const mine = !!shelf && editable.includes(shelf);
  const visible = data.games;
  const pages = Math.ceil(data.matched / PAGE);
  const waiting = family?.waiting ?? [];
  const active = [
    filters.query && ["query", "Search: " + filters.query],
    filters.platform && ["platform", filters.platform],
    shelf && ["shelf", "Collection: " + shelf.name],
    filters.health && [
      "health",
      statuses.find(([v]) => v === filters.health)?.[1] ?? "",
    ],
  ].filter(Boolean) as [keyof Filters, string][];
  const cleared = { query: "", platform: "", shelf: 0, health: "" };

  useEffect(
    () => setDetail((d) => d && visible.find((g) => g.id === d.id)),
    [data],
  );

  function toggle(index: number, range: boolean) {
    const id = visible[index].id;
    const on = !selected.includes(id);
    const ids =
      range && last.current >= 0
        ? visible
            .slice(
              Math.min(last.current, index),
              Math.max(last.current, index) + 1,
            )
            .map((g) => g.id)
        : [id];
    select((s) =>
      on ? [...new Set([...s, ...ids])] : s.filter((k) => !ids.includes(k)),
    );
    last.current = index;
  }
  const allOnPage =
    visible.length > 0 && visible.every((g) => selected.includes(g.id));

  async function removeFromShelf() {
    if (!shelf) return;
    const ok = await confirm({
      title: "Remove from " + shelf.name + "?",
      points: [
        plural(selected.length, "game") + " will leave this collection.",
        "Games it gets from a followed collection stay.",
        "Game files and other collections stay unchanged.",
        "Handhelds using this collection remove them at their next sync.",
      ],
      confirm: "Remove games",
    });
    if (ok)
      await run(async () => {
        await api("collections/" + shelf.id, { remove: selected });
        select([]);
        refresh();
      });
  }

  async function removeMissing(game?: Game) {
    const count = game ? 1 : data.missing;
    const ok = await confirm({
      title: game
        ? "Remove " + game.title + "?"
        : "Remove " + plural(count, "missing game") + "?",
      points: [
        "Removes details, artwork and collection membership. This cannot be undone.",
        "No game files are deleted. A file you add back later is a new entry.",
        "Games with save backups stay.",
        ...(game || data.missing === data.matched
          ? []
          : ["Includes missing games your other filters are hiding."]),
        "If a whole system is missing, check your storage first.",
      ],
      confirm: game ? "Remove game" : "Remove games",
      danger: true,
    });
    if (!ok) return;
    setDetail(undefined);
    setNotice(undefined);
    await run(async () => {
      setNotice(
        await api<Removed>("games/remove-missing", {
          games: game ? [game.id] : null,
          count,
        }),
      );
      select([]);
      refresh();
    });
  }

  return (
    <>
      <section className="head">
        <div>
          <h1>Game library</h1>
          <p>
            {plural(data.total, "game")} · {plural(systems.length, "platform")}{" "}
            · {plural(data.collections.length, "collection")}
          </p>
        </div>
        {admin && (
          <div className="scan">
            <button
              disabled={busy || scanning}
              onClick={() =>
                void run(async () => {
                  await api("scan", {});
                  refresh();
                })
              }
            >
              {scanning ? "Scanning…" : job ? "Rescan library" : "Scan library"}
            </button>
            <div role="status">{job?.message}</div>
          </div>
        )}
      </section>
      {admin && scanning && (
        <progress className="progress" aria-label="Scan progress" />
      )}
      {alert}
      {skipped &&
        unsupported &&
        skipped.files.length + unsupported.extensions.length > 0 && (
          <details className="removed more skipped">
            <summary>
              {plural(skipped.total + unsupported.total, "file")} skipped in the
              last scan
            </summary>
            {skipped.files.length > 0 && (
              <>
                <p>
                  Games already in the library stay as they were. Fix these
                  files, then rescan.
                </p>
                {skipped.total > skipped.files.length && (
                  <p>Showing the first {skipped.files.length}.</p>
                )}
                <ul>
                  {skipped.files.map((f, i) => (
                    <li key={i}>
                      <b>{f.path}</b>: {f.reason}
                    </li>
                  ))}
                </ul>
              </>
            )}
            {unsupported.extensions.length > 0 && (
              <>
                <p>
                  {plural(unsupported.total, "file")} didn’t become games,
                  because RetroHarbor doesn’t know the format or the file is a
                  disc track that no CUE, GDI or M3U file lists. Files that
                  aren’t games are fine to leave. By extension:
                </p>
                <ul>
                  {unsupported.extensions.map((e) => (
                    <li key={e.extension}>
                      <b>{e.extension || "No usual extension"}</b>: {e.count}
                    </li>
                  ))}
                  {unlisted > 0 && <li>Others: {unlisted}</li>}
                </ul>
              </>
            )}
          </details>
        )}
      {!data.total && !admin ? (
        <section className="empty">
          <h2>No games yet</h2>
          <p>Games show up here once the administrator has added them.</p>
        </section>
      ) : !data.total ? (
        <section className="empty">
          <h2>Bring your games aboard</h2>
          <p>
            Place your game files in the server’s library folder, organized by
            platform. For example, use <code>gb/Moon Bay.gb</code>.
          </p>
          <p>
            Scan the library to index your files. Your originals stay untouched.
          </p>
        </section>
      ) : (
        <>
          <section className="toolbar" aria-label="Search and filters">
            <input
              type="search"
              maxLength={255}
              placeholder="Search games"
              aria-label="Search games"
              value={filters.query}
              onChange={(e) => set({ query: e.target.value })}
            />
            <select
              aria-label="Platform"
              value={filters.platform}
              onChange={(e) => set({ platform: e.target.value })}
            >
              <option value="">All platforms</option>
              {systems.map((s) => (
                <option key={s} value={s}>
                  {s}
                  {data.platforms?.[s] !== undefined
                    ? " · " + data.platforms[s]
                    : ""}
                </option>
              ))}
            </select>
            <select
              aria-label="Collection"
              value={filters.shelf}
              onChange={(e) => set({ shelf: Number(e.target.value) })}
            >
              <option value={0}>All collections</option>
              {data.collections.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
            <select
              aria-label="Sort"
              value={filters.sort}
              onChange={(e) => set({ sort: e.target.value })}
            >
              <option value="title">Title A–Z</option>
              <option value="platform">Platform</option>
            </select>
          </section>
          {admin && (
            <div className="chips" role="group" aria-label="File status">
              {statuses.map(([value, label]) => (
                <button
                  key={value}
                  className="chip"
                  aria-pressed={filters.health === value}
                  onClick={() => set({ health: value })}
                >
                  {label}
                  {value === "missing" && (
                    <span className="count">{data.missing}</span>
                  )}
                  {value === "copies" && (
                    <span className="count">{data.duplicates}</span>
                  )}
                </button>
              ))}
            </div>
          )}
          {active.length > 0 && (
            <div className="chips active" aria-label="Active filters">
              {active.map(([key, label]) => (
                <button
                  key={key}
                  className="chip removable"
                  aria-label={"Remove filter " + label}
                  onClick={() =>
                    set({ [key]: cleared[key as keyof typeof cleared] })
                  }
                >
                  {label}
                </button>
              ))}
              <button className="chip quiet" onClick={() => set(cleared)}>
                Clear all
              </button>
            </div>
          )}
          {link && <p role="status">{link}</p>}
          {notice && (
            <div className="removed" role="status">
              <p>{plural(notice.removed, "game")} removed.</p>
              {notice.kept.length > 0 && (
                <>
                  <p>{plural(notice.kept.length, "game")} kept:</p>
                  <ul>
                    {notice.kept.map((k, i) => (
                      <li key={i}>
                        <b>{k.title}</b>: {k.reason}
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </div>
          )}
          {filters.health === "missing" && data.missing > 0 && (
            <div className="shelf">
              <span>These files were gone at the last scan.</span>
              <button
                className="quiet small"
                disabled={busy || scanning}
                onClick={() => void removeMissing()}
              >
                Remove all {data.missing} missing
              </button>
            </div>
          )}
          {shelf && (
            <div className="shelf">
              <span>
                <b>{shelf.name}</b> · collection
              </span>
              {shelf.kind === "device" ? (
                <a href="#collections">Change what it follows</a>
              ) : (
                mine && (
                  <button
                    className="quiet small"
                    onClick={() => setDialog("rename")}
                  >
                    Rename
                  </button>
                )
              )}
            </div>
          )}
          <div className="hint">
            <span>
              {selected.length
                ? "Shift-click a checkbox to select a range."
                : "Open a game for details, or tick games to act on several at once."}
            </span>
            {visible.length > 0 && (
              <button
                className="quiet small"
                onClick={() =>
                  select((s) =>
                    allOnPage
                      ? s.filter((k) => !visible.some((g) => g.id === k))
                      : [...new Set([...s, ...visible.map((g) => g.id)])],
                  )
                }
              >
                {allOnPage ? "Deselect page" : "Select all on page"}
              </button>
            )}
          </div>
          {!visible.length ? (
            <section className="empty">
              <h2>No games match</h2>
              <p>
                {active.length
                  ? "Nothing matches " +
                    active.map(([, l]) => l).join(", ") +
                    "."
                  : "Try another search."}
              </p>
              <button onClick={() => set(cleared)}>Clear filters</button>
            </section>
          ) : (
            <ul className="grid" aria-label="Games">
              {visible.map((g, i) => {
                const on = selected.includes(g.id);
                return (
                  <li key={g.id} className={"card" + (on ? " selected" : "")}>
                    <button
                      className="open"
                      onClick={() => setDetail(g)}
                      title={g.title}
                    >
                      <span className="frame">
                        {g.cover ? (
                          <img
                            className="art"
                            loading="lazy"
                            alt=""
                            src={art(g.id)}
                          />
                        ) : (
                          <Cover id={g.id} />
                        )}
                        {!g.copies ? (
                          <span className="tag missing">Missing</span>
                        ) : admin && g.copies > 1 ? (
                          <span className="tag copies">{g.copies} copies</span>
                        ) : null}
                      </span>
                      <b>{g.title}</b>
                      <small>
                        {g.platform}
                        {g.year ? " · " + g.year : ""}
                      </small>
                    </button>
                    <input
                      type="checkbox"
                      className="pick"
                      aria-label={"Select " + g.title}
                      checked={on}
                      onChange={() => {}}
                      onClick={(e) => toggle(i, e.shiftKey)}
                    />
                  </li>
                );
              })}
            </ul>
          )}
          {pages > 1 && (
            <nav className="pager" aria-label="Library pages">
              <span>
                {filters.page * PAGE + 1}–
                {Math.min(data.matched, (filters.page + 1) * PAGE)} of{" "}
                {data.matched}
              </span>
              <div>
                <button
                  className="quiet"
                  disabled={!filters.page}
                  aria-label="Previous page"
                  onClick={() => set({ page: filters.page - 1 })}
                >
                  ‹
                </button>
                {pageList(filters.page, pages).map((p) =>
                  typeof p === "string" ? (
                    <span key={p} aria-hidden="true">
                      …
                    </span>
                  ) : (
                    <button
                      key={p}
                      className="quiet"
                      aria-current={p === filters.page ? "page" : undefined}
                      aria-label={"Page " + (p + 1)}
                      onClick={() => set({ page: p })}
                    >
                      {p + 1}
                    </button>
                  ),
                )}
                <button
                  className="quiet"
                  disabled={filters.page + 1 >= pages}
                  aria-label="Next page"
                  onClick={() => set({ page: filters.page + 1 })}
                >
                  ›
                </button>
              </div>
            </nav>
          )}
        </>
      )}
      <div
        className="dock"
        role="region"
        aria-label="Selected games"
        hidden={!selected.length}
      >
        <b role="status">{selected.length} selected</b>
        <button onClick={() => setDialog("collect")}>Add to collection</button>
        {shelf && mine && (
          <button
            className="quiet"
            disabled={busy}
            onClick={() => void removeFromShelf()}
          >
            Remove from {shelf.name}
          </button>
        )}
        {admin && (
          <button className="quiet" onClick={() => setDialog("rules")}>
            Player rules
          </button>
        )}
        {waiting.length > 0 && selected.length === 1 && (
          <button className="quiet" onClick={() => setDialog("link")}>
            Link to request
          </button>
        )}
        <button className="quiet" onClick={() => select([])}>
          Clear
        </button>
      </div>
      {confirmation}
      {detail && (
        <Detail
          game={detail}
          art={art(detail.id)}
          admin={admin}
          onMatch={() => setMatching(detail)}
          collections={data.collections}
          selected={selected.includes(detail.id)}
          onToggle={() => toggle(visible.indexOf(detail), false)}
          onRemove={() => void removeMissing(detail)}
          onClose={() => setDetail(undefined)}
        />
      )}
      {matching && (
        <MatchDialog
          api={api}
          game={matching}
          onChanged={() => {
            setChanged((all) => ({ ...all, [matching.id]: Date.now() }));
            refresh();
          }}
          onClose={() => setMatching(undefined)}
        />
      )}
      {dialog === "collect" && (
        <Modal title="Add to collection" onClose={() => setDialog(undefined)}>
          <p>{plural(selected.length, "game")} selected.</p>
          {alert}
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault();
              const name = new FormData(e.currentTarget).get("name");
              void run(async () => {
                const result = await api<{ id: number }>("collections", {
                  name,
                  games: selected,
                });
                select([]);
                setDialog(undefined);
                set({ ...cleared, shelf: result.id });
                refresh();
              });
            }}
          >
            <label>
              New collection
              <input
                required
                name="name"
                placeholder="Collection name"
                aria-label="Collection name"
                maxLength={80}
              />
            </label>
            <button disabled={busy}>Create collection</button>
          </form>
          {editable.length > 0 && (
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault();
                const id = Number(
                  new FormData(e.currentTarget).get("collection"),
                );
                void run(async () => {
                  await api("collections/" + id, { add: selected });
                  select([]);
                  setDialog(undefined);
                  refresh();
                });
              }}
            >
              <label>
                Existing collection
                <select name="collection" required defaultValue="">
                  <option value="" disabled>
                    Choose collection
                  </option>
                  {editable.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                      {c.kind === "device" && " · handheld"}
                    </option>
                  ))}
                </select>
              </label>
              <button className="quiet" disabled={busy}>
                Add games
              </button>
              <small>
                Handhelds using this collection get the change at their next
                sync.
              </small>
            </form>
          )}
        </Modal>
      )}
      {dialog === "rename" && shelf && (
        <Modal title="Rename collection" onClose={() => setDialog(undefined)}>
          {alert}
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault();
              const name = new FormData(e.currentTarget).get("name");
              void run(async () => {
                await api("collections/" + shelf.id, { name });
                setDialog(undefined);
                refresh();
              });
            }}
          >
            <label>
              Name
              <input
                name="name"
                required
                maxLength={80}
                defaultValue={shelf.name}
              />
            </label>
            <button disabled={busy}>Save name</button>
          </form>
        </Modal>
      )}
      {dialog === "rules" && (
        <RulesDialog
          api={api}
          people={family?.people ?? []}
          games={selected}
          onClose={() => setDialog(undefined)}
        />
      )}
      {dialog === "link" && (
        <Modal title="Link to request" onClose={() => setDialog(undefined)}>
          <p>
            Use{" "}
            <b>
              {visible.find((g) => g.id === selected[0])?.title ??
                "the selected game"}
            </b>{" "}
            for every approved request of one title.
          </p>
          {alert}
          <form
            className="stack"
            onSubmit={(e) => {
              e.preventDefault();
              const offer = Number(new FormData(e.currentTarget).get("offer"));
              void run(async () => {
                const { requests } = await api<{ requests: GameRequest[] }>(
                  "fulfillment/" + offer,
                  { game: selected[0] },
                );
                setLink(linked(requests));
                select([]);
                setDialog(undefined);
                onFamilyChange?.();
              });
            }}
          >
            <label>
              Waiting title
              <select name="offer" required defaultValue="">
                <option value="" disabled>
                  Choose title
                </option>
                {waiting.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.title}
                  </option>
                ))}
              </select>
            </label>
            <button disabled={busy}>Link game</button>
          </form>
        </Modal>
      )}
    </>
  );
}

function Detail({
  game,
  art,
  admin,
  onMatch,
  collections,
  selected,
  onToggle,
  onRemove,
  onClose,
}: {
  game: Game;
  art: string;
  admin: boolean;
  onMatch: () => void;
  collections: Shelf[];
  selected: boolean;
  onToggle: () => void;
  onRemove: () => void;
  onClose: () => void;
}) {
  const [large, setLarge] = useState("");
  const shelves = collections.filter((c) => game.shelves.includes(c.id));
  const facts = [
    ["Platform", game.platform],
    [
      "Files",
      !game.copies
        ? "Missing"
        : game.copies > 1
          ? game.copies + " identical copies"
          : "Available",
    ],
    ["Genre", game.genre],
    ["Year", game.year],
    ["Developer", game.developer],
    ["Publisher", game.publisher],
    ["Players", game.players],
    ["Rating", game.rating],
  ].filter(([, v]) => v !== undefined && v !== null && v !== "");
  return (
    <Modal title={game.title} onClose={onClose} className="drawer">
      {game.cover ? (
        <img className="art" alt="" src={art} />
      ) : (
        <Cover id={game.id} />
      )}
      {game.description && <p>{game.description}</p>}
      {!!game.screenshots?.length && (
        <div className="shots" role="group" aria-label="Screenshots">
          {game.screenshots.map((s, i) => (
            <button
              key={s}
              type="button"
              aria-label={"Screenshot " + (i + 1)}
              aria-pressed={large === s}
              onClick={() => setLarge(large === s ? "" : s)}
            >
              <img
                loading="lazy"
                alt=""
                src={"/api/v1/games/" + game.id + "/screenshots/" + s}
              />
            </button>
          ))}
        </div>
      )}
      <dl className="facts">
        {facts.map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
        <div>
          <dt>Collections</dt>
          <dd>{shelves.map((s) => s.name).join(", ") || "None"}</dd>
        </div>
      </dl>
      <div className="actions">
        <button className={selected ? "quiet" : ""} onClick={onToggle}>
          {selected ? "Deselect" : "Select"}
        </button>
        {admin && (
          <button className="quiet" onClick={onMatch}>
            Change IGDB match
          </button>
        )}
        {admin && !game.copies && (
          <button className="danger" onClick={onRemove}>
            Remove from library
          </button>
        )}
      </div>
    </Modal>
  );
}

function RulesDialog({
  api,
  people,
  games,
  onClose,
}: {
  api: Api;
  people: { id: number; name: string }[];
  games: string[];
  onClose: () => void;
}) {
  const [policies, setPolicies] = useState<Entry[]>();
  const { run, busy, alert } = useAction();
  const [done, setDone] = useState("");
  useEffect(() => {
    void run(async () => setPolicies(await api<Entry[]>("policies")));
  }, []);
  return (
    <Modal title="Player rules for selected games" onClose={onClose}>
      <p>
        Exceptions apply on top of rating limits. An explicit denial wins over
        an allow.
      </p>
      {alert}
      {!people.length ? (
        <p>Add a player under Family first.</p>
      ) : (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            const person = Number(f.get("person"));
            const mode = String(f.get("mode")) as "allow" | "deny" | "clear";
            const entry = policies?.find((p) => p.person === person);
            void run(async () => {
              await api(
                "policies/" + person,
                applyExceptions(entry?.rules ?? open, games, mode),
              );
              setDone(
                "Saved. Devices receive the new rules on their next sync.",
              );
            });
          }}
        >
          <label>
            Player
            <select name="person" required defaultValue="">
              <option value="" disabled>
                Choose player
              </option>
              {people.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          <fieldset>
            <legend>For {plural(games.length, "selected game")}</legend>
            {[
              ["allow", "Always allow"],
              ["deny", "Always block"],
              ["clear", "Remove exceptions"],
            ].map(([value, label], i) => (
              <label key={value} className="inline">
                <input
                  type="radio"
                  name="mode"
                  value={value}
                  defaultChecked={!i}
                />{" "}
                {label}
              </label>
            ))}
          </fieldset>
          <button disabled={busy || !policies}>Save exceptions</button>
          <p role="status">{done}</p>
        </form>
      )}
    </Modal>
  );
}
