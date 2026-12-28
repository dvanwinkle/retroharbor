import { useEffect, useState } from "react";
import type { FamilyData } from "./Family";
import type { Game } from "./Library";
import {
  Modal,
  Pill,
  Skeleton,
  plural,
  useAction,
  useConfirm,
  type Api,
} from "./ui";

type Entry = FamilyData["requests"][number];

export function Requests({
  api,
  family,
  reload,
}: {
  api: Api;
  family?: FamilyData;
  reload: () => void;
}) {
  const { run, busy, alert } = useAction();
  const [confirmation, confirm] = useConfirm();
  const [all, setAll] = useState(false);
  const [linking, setLinking] = useState<{ id: number; title: string }>();
  if (!family) return <Skeleton />;
  const pending = family.requests.filter((r) => r.status === "pending");
  const decided = family.requests.filter((r) => r.status !== "pending");
  const decide = (r: Entry, action: string) =>
    void run(async () => {
      try {
        await api("requests/" + r.person + "/" + r.offer + "/" + action, {
          was: r.status,
        });
      } finally {
        reload(); // it may have changed since this list was loaded
      }
    });
  async function takeBack(r: Entry) {
    const child =
      family?.people.find((p) => p.id === r.person)?.role === "child";
    if (
      await confirm({
        title: "Take back approval of " + r.title + "?",
        points: [
          ...(!child
            ? [
                `${r.name} is not a child account, so their handhelds don’t change. Use play rules to block a game.`,
              ]
            : r.game
              ? [
                  `It is no longer sent to ${r.name}’s handhelds.`,
                  "A copy already installed can be played until that handheld next syncs. The sync then takes it out of the games.",
                  "Saves stay, and so do game files you put on the handheld yourself.",
                ]
              : []),
          `${r.name} is told, and can ask again.`,
        ],
        confirm: "Take back",
        danger: true,
      })
    )
      decide(r, "declined");
  }
  return (
    <>
      <section className="head">
        <div>
          <h1>Requests</h1>
          <p>
            {plural(pending.length, "request")} waiting ·{" "}
            {plural(family.waiting.length, "title")} without a game file
          </p>
        </div>
      </section>
      {alert}
      {confirmation}
      <section className="panel">
        <h2>Waiting for you</h2>
        {!pending.length ? (
          <p className="note">
            Nothing to review. New requests from players appear here.
          </p>
        ) : (
          <ul className="list">
            {pending.map((r) => (
              <li key={r.person + "-" + r.offer}>
                <Pill tone="warn">Pending</Pill>
                <span>
                  <b>{r.title}</b>
                  <small>Requested by {r.name}</small>
                </span>
                <span className="row">
                  <button disabled={busy} onClick={() => decide(r, "approved")}>
                    Approve
                  </button>
                  <button
                    className="quiet"
                    disabled={busy}
                    onClick={() => decide(r, "declined")}
                  >
                    Decline
                  </button>
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
      {family.waiting.length > 0 && (
        <section className="panel">
          <h2>Needs a game file</h2>
          <p className="note">
            Approved catalog titles stay here until you link an imported game.
            Approval never starts a download.
          </p>
          <ul className="list">
            {family.waiting.map((w) => (
              <li key={w.id}>
                <Pill tone="warn">No file</Pill>
                <span>
                  <b>{w.title}</b>
                </span>
                <button className="quiet" onClick={() => setLinking(w)}>
                  Link a game
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {decided.length > 0 && (
        <section className="panel">
          <h2>Recent decisions</h2>
          <p className="note">
            You can change a decision. Players can ask again after a no.
          </p>
          <ul className="list">
            {decided.slice(0, all ? undefined : 30).map((r) => (
              <li key={r.person + "-" + r.offer}>
                <Pill tone={r.status === "approved" ? "good" : ""}>
                  {r.status === "approved"
                    ? "Approved"
                    : r.status === "declined"
                      ? "Declined"
                      : "Cancelled"}
                </Pill>
                <span>
                  <b>{r.title}</b>
                  <small>{r.name}</small>
                </span>
                {r.status === "approved" && (
                  <button
                    className="quiet small"
                    disabled={busy}
                    aria-label={`Take back ${r.title} for ${r.name}`}
                    onClick={() => void takeBack(r)}
                  >
                    Take back
                  </button>
                )}
                {r.status === "declined" && (
                  <button
                    className="quiet small"
                    disabled={busy}
                    aria-label={`Approve ${r.title} for ${r.name}`}
                    onClick={() => decide(r, "approved")}
                  >
                    Approve
                  </button>
                )}
              </li>
            ))}
          </ul>
          {!all && decided.length > 30 && (
            <button className="quiet" onClick={() => setAll(true)}>
              Show all {decided.length}
            </button>
          )}
        </section>
      )}
      {linking && (
        <LinkPicker
          api={api}
          offer={linking}
          onClose={() => setLinking(undefined)}
          onDone={() => {
            setLinking(undefined);
            reload();
          }}
        />
      )}
    </>
  );
}

function LinkPicker({
  api,
  offer,
  onClose,
  onDone,
}: {
  api: Api;
  offer: { id: number; title: string };
  onClose: () => void;
  onDone: () => void;
}) {
  const [query, setQuery] = useState(offer.title);
  const [games, setGames] = useState<Game[]>();
  const { run, busy, alert } = useAction();
  const [confirmation, confirm] = useConfirm();
  useEffect(() => {
    const t = setTimeout(
      () =>
        void api<{ games: Game[] }>(
          "library?" +
            new URLSearchParams({ page: "0", health: "present", q: query }),
        ).then(
          (d) => setGames(d.games.slice(0, 8)),
          () => setGames([]),
        ),
      200,
    );
    return () => clearTimeout(t);
  }, [query]);
  return (
    <Modal title={"Link a game to " + offer.title} onClose={onClose}>
      {alert}
      {confirmation}
      <input
        type="search"
        aria-label="Search available games"
        value={query}
        maxLength={255}
        onChange={(e) => setQuery(e.target.value)}
      />
      {!games ? (
        <Skeleton count={2} />
      ) : !games.length ? (
        <p className="note">
          No available games match. Import the file and rescan first.
        </p>
      ) : (
        <ul className="list">
          {games.map((g) => (
            <li key={g.id}>
              <span>
                <b>{g.title}</b>
                <small>{g.platform}</small>
              </span>
              <button
                disabled={busy}
                onClick={async () => {
                  if (
                    await confirm({
                      title: "Use " + g.title + "?",
                      points: [
                        "Every approved request for " +
                          offer.title +
                          " gets this game.",
                        "Players are notified that it is available.",
                      ],
                      confirm: "Link game",
                    })
                  )
                    await run(async () => {
                      await api("fulfillment/" + offer.id, { game: g.id });
                      onDone();
                    });
                }}
              >
                Use this game
              </button>
            </li>
          ))}
        </ul>
      )}
    </Modal>
  );
}
