import { useEffect, useState } from "react";
import { Cover, Modal, Pill, Skeleton, useAction, type Api } from "./ui";

type Game = {
  id: number;
  name: string;
  summary: string;
  year: number | null;
  genres: string[];
  developer: string;
  systems: string[];
  cover: string | null;
  owned: string[];
  wanted: boolean;
};
type Systems = {
  configured: boolean;
  systems: { folder: string; name: string; until: number | null }[];
};
type Results = { games: Game[]; more: boolean };
type Filters = {
  q: string;
  system: string;
  sort: string;
  original: boolean;
  page: number;
};

// Seconds until a cover that did not come is tried again, and once more.
const RETRIES = [10, 40];

function Art({ game }: { game: Game }) {
  const [failed, setFailed] = useState(false);
  const src = "/api/v1/find/cover/" + game.cover;
  useEffect(() => {
    if (!failed) return;
    const image = new Image();
    let tries = 0;
    let timer = 0;
    const later = () => {
      if (tries < RETRIES.length)
        timer = window.setTimeout(
          () => (image.src = src),
          RETRIES[tries++] * 1000,
        );
    };
    image.onload = () => setFailed(false);
    image.onerror = later;
    later();
    return () => {
      clearTimeout(timer);
      image.onload = image.onerror = null;
      image.removeAttribute("src");
    };
  }, [failed, src]);
  return game.cover && !failed ? (
    <img
      className="art"
      loading="lazy"
      alt=""
      src={src}
      onError={() => setFailed(true)}
    />
  ) : (
    <Cover id={String(game.id)} />
  );
}

export function Find({ api }: { api: Api }) {
  const [systems, setSystems] = useState<Systems>();
  const [filters, setFilters] = useState<Filters>({
    q: "",
    system: "",
    sort: "name",
    original: false,
    page: 0,
  });
  const [results, setResults] = useState<Results>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [detail, setDetail] = useState<Game>();
  const { run, busy, alert } = useAction();
  const set = (patch: Partial<Filters>) =>
    setFilters((f) => ({ ...f, page: 0, ...patch }));
  const ready = !!systems?.systems.length;
  const chosen = (systems?.systems ?? []).filter(
    (s) => !filters.system || s.folder === filters.system,
  );
  // Without a last year of releases, a system's games can't be told apart.
  const unfiltered = chosen.filter((s) => !s.until).map((s) => s.name);
  const filterable = unfiltered.length < chosen.length;
  const original = filters.original && filterable;

  useEffect(() => {
    let active = true;
    setError("");
    api<Systems>("find/systems")
      .then((s) => active && setSystems(s))
      .catch((e) => active && setError(e.message));
    return () => {
      active = false;
    };
  }, [attempt]);
  useEffect(() => {
    if (!ready) return;
    let active = true;
    setLoading(true);
    const params = new URLSearchParams({
      ...filters,
      original: String(original),
      page: String(filters.page),
    });
    const timer = setTimeout(
      () =>
        void api<Results>("find?" + params)
          .then((next) => {
            if (!active) return;
            setResults(next);
            setError("");
          })
          .catch((e) => active && setError(e.message))
          .finally(() => active && setLoading(false)),
      350,
    );
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [filters, original, ready, attempt]);

  function turn(page: number) {
    set({ page });
    scrollTo({ top: 0 });
  }

  const want = (game: Game) =>
    void run(async () => {
      await api("wants", { id: game.id, system: filters.system });
      const mark = (g: Game) => (g.id === game.id ? { ...g, wanted: true } : g);
      setResults((r) => r && { ...r, games: r.games.map(mark) });
      setDetail((d) => d && mark(d));
    });
  const status = (game: Game) =>
    game.owned.length ? (
      <Pill tone="good">In library</Pill>
    ) : game.wanted ? (
      <Pill tone="warn">On want list</Pill>
    ) : (
      <button
        type="button"
        className="quiet small"
        aria-label={"Want " + game.name}
        disabled={busy}
        onClick={() => want(game)}
      >
        Want
      </button>
    );

  return (
    <>
      <section className="head">
        <div>
          <h1>Find games</h1>
          <p>Browse games released for your systems, from IGDB.</p>
        </div>
      </section>
      {!detail && alert}
      {error && (
        <p role="alert" className="alert">
          {error}
          <button
            type="button"
            className="quiet"
            onClick={() => setAttempt((n) => n + 1)}
          >
            Retry
          </button>
        </p>
      )}
      {!systems ? (
        !error && <Skeleton count={6} />
      ) : !systems.configured ? (
        <section className="empty">
          <h2>Connect IGDB first</h2>
          <p>
            Add your IGDB credentials in <a href="#settings">Settings</a> to
            browse games.
          </p>
        </section>
      ) : !ready ? (
        <section className="empty">
          <h2>No systems to browse yet</h2>
          <p>
            Add a folder for a system to your library, such as <code>snes</code>
            . IGDB recognizes none of the current ones.
          </p>
        </section>
      ) : (
        <>
          <section className="toolbar find" aria-label="Search and filters">
            <input
              type="search"
              maxLength={120}
              placeholder="Search IGDB"
              aria-label="Search IGDB"
              value={filters.q}
              onChange={(e) => set({ q: e.target.value })}
            />
            <select
              aria-label="System"
              value={filters.system}
              onChange={(e) => set({ system: e.target.value })}
            >
              <option value="">All my systems</option>
              {systems.systems.map((s) => (
                <option key={s.folder} value={s.folder}>
                  {s.name}
                </option>
              ))}
            </select>
            <select
              aria-label="Sort"
              value={filters.q.trim() ? "match" : filters.sort}
              disabled={!!filters.q.trim()}
              onChange={(e) => set({ sort: e.target.value })}
            >
              {filters.q.trim() && <option value="match">Best match</option>}
              <option value="name">Name</option>
              <option value="popular">Most rated</option>
              <option value="newest">Newest release</option>
            </select>
            <div className="only">
              <label className="inline">
                <input
                  type="checkbox"
                  checked={original}
                  disabled={!filterable}
                  aria-describedby="original-note"
                  onChange={(e) => set({ original: e.target.checked })}
                />
                Original releases only
              </label>
              <small id="original-note">
                {!filterable
                  ? `Not available for ${filters.system ? unfiltered[0] : "your systems"}.`
                  : original
                    ? "Hides mods, games made after a system was discontinued and games without a release date." +
                      (unfiltered.length
                        ? ` Not filtered: ${unfiltered.join(", ")}.`
                        : "")
                    : ""}
              </small>
            </div>
          </section>
          {!results ? (
            !error && <Skeleton count={6} />
          ) : results.games.length ? (
            <ul className="grid" aria-label="Games on IGDB" aria-busy={loading}>
              {results.games.map((g) => (
                <li key={g.id} className="card">
                  <button
                    type="button"
                    className="open"
                    title={g.name}
                    onClick={() => setDetail(g)}
                  >
                    <span className="frame">
                      <Art game={g} />
                    </span>
                    <b>{g.name}</b>
                    <small>
                      {[g.systems.join(", "), g.year]
                        .filter(Boolean)
                        .join(" · ")}
                    </small>
                  </button>
                  <span className="row">{status(g)}</span>
                </li>
              ))}
            </ul>
          ) : (
            <section className="empty">
              <h2>No games found</h2>
              <p>
                Try another title or system
                {original && ", or turn off Original releases only"}.
              </p>
            </section>
          )}
          {results && (filters.page > 0 || results.more) && (
            <nav className="pager" aria-label="Result pages">
              <span>Page {filters.page + 1}</span>
              <div>
                <button
                  type="button"
                  className="quiet"
                  aria-label="Previous page"
                  disabled={loading || !filters.page}
                  onClick={() => turn(filters.page - 1)}
                >
                  ‹
                </button>
                <button
                  type="button"
                  className="quiet"
                  aria-label="Next page"
                  disabled={loading || !results.more}
                  onClick={() => turn(filters.page + 1)}
                >
                  ›
                </button>
              </div>
            </nav>
          )}
        </>
      )}
      {detail && (
        <Modal
          title={detail.name}
          className="drawer"
          onClose={() => setDetail(undefined)}
        >
          <Art game={detail} />
          {alert}
          {detail.owned.length > 0 ? (
            <Pill tone="good">In library: {detail.owned.join(", ")}</Pill>
          ) : (
            status(detail)
          )}
          <dl className="facts">
            {(
              [
                ["Systems", detail.systems.join(", ")],
                ["Released", detail.year],
                ["Genre", detail.genres.join(", ")],
                ["Developer", detail.developer],
              ] as const
            )
              .filter(([, value]) => value)
              .map(([label, value]) => (
                <div key={label}>
                  <dt>{label}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
          </dl>
          <p>{detail.summary || "IGDB has no description for this game."}</p>
        </Modal>
      )}
    </>
  );
}
