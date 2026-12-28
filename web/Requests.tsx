import { useEffect, useState } from "react";
import type { FamilyData, GameRequest, Handheld } from "./Family";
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

/** Where an approved game is, or why a handheld doesn't get it. */
function whereabouts(handhelds: Handheld[]) {
  if (!handhelds.length)
    return "Not on a handheld yet. Add it to one under Collections.";
  return handhelds
    .map(({ name, state, reason }) =>
      state === "installed"
        ? `On ${name}.`
        : state === "queued"
          ? `Goes to ${name} at its next sync.`
          : state === "missing"
            ? `Goes to ${name} once it has a game file.`
            : state === "blocked"
              ? `Can’t go to ${name}: play rules block it.`
              : `Not on ${name} yet.${reason ? " " + reason : ""}`,
    )
    .join(" ");
}

/** What linking a file did for each player with an approval. */
export function linked(requests: GameRequest[]) {
  return [
    "Game linked.",
    ...requests.map((r) => `${r.name}: ${whereabouts(r.handhelds)}`),
  ].join(" ");
}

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
  const [notice, tell] = useState("");
  const [linking, setLinking] = useState<{ id: number; title: string }>();
  if (!family) return <Skeleton />;
  const pending = family.requests.filter((r) => r.status === "pending");
  const decided = family.requests.filter((r) => r.status !== "pending");
  const decide = (r: GameRequest, action: string, device?: string) =>
    void run(async () => {
      tell("");
      try {
        const { handhelds } = await api<{ handhelds: Handheld[] }>(
          "requests/" + r.person + "/" + r.offer + "/" + action,
          { was: r.status, device },
        );
        if (action === "approved")
          tell(`${r.title} approved for ${r.name}. ${whereabouts(handhelds)}`);
      } finally {
        reload(); // it may have changed since this list was loaded
      }
    });
  const approval = (r: GameRequest, small = "") => (
    <Approval
      request={r}
      devices={family.devices.filter((d) => d.person === r.person)}
      busy={busy}
      small={small}
      onApprove={(device) => decide(r, "approved", device)}
    />
  );
  async function takeBack(r: GameRequest) {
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
      <p role="status">{notice}</p>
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
                  {approval(r)}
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
                  <small>
                    {r.name}
                    {r.status === "approved" &&
                      " · " + whereabouts(r.handhelds)}
                  </small>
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
                {r.status === "declined" && approval(r, "quiet small")}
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
          onDone={(requests) => {
            setLinking(undefined);
            tell(linked(requests));
            reload();
          }}
        />
      )}
    </>
  );
}

/** Approves a game, and puts it on one of the player's handhelds if they have
 * any. With several, none is picked for the administrator unless the player
 * already added the game to one. */
function Approval({
  request,
  devices,
  busy,
  small,
  onApprove,
}: {
  request: GameRequest;
  devices: FamilyData["devices"];
  busy: boolean;
  small: string;
  onApprove: (device?: string) => void;
}) {
  const picked =
    devices.length === 1 ? devices[0].id : (request.handhelds[0]?.id ?? "");
  return (
    <form
      className="row"
      onSubmit={(e) => {
        e.preventDefault();
        const device = new FormData(e.currentTarget).get("device");
        onApprove(device && device !== "none" ? String(device) : undefined);
      }}
    >
      {devices.length > 0 && (
        <select
          // A changed list of handhelds must not move the choice to another.
          key={devices.map((d) => d.id).join() + picked}
          name="device"
          required
          defaultValue={picked}
          aria-label={`Handheld for ${request.title}, ${request.name}`}
        >
          <option value="" disabled>
            Choose a handheld
          </option>
          {devices.map((d) => (
            <option key={d.id} value={d.id}>
              Add to {d.name}
            </option>
          ))}
          <option value="none">Don’t add to a handheld</option>
        </select>
      )}
      <button
        className={small}
        disabled={busy}
        aria-label={
          small ? `Approve ${request.title} for ${request.name}` : undefined
        }
      >
        Approve
      </button>
    </form>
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
  onDone: (requests: GameRequest[]) => void;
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
                          " gets this game, on the handheld chosen when you approved it.",
                        "Players are notified that it is available.",
                      ],
                      confirm: "Link game",
                    })
                  )
                    await run(async () => {
                      const { requests } = await api<{
                        requests: GameRequest[];
                      }>("fulfillment/" + offer.id, { game: g.id });
                      onDone(requests);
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
