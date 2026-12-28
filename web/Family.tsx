import { useState } from "react";
import { open, Policy, presets, Usage, type Entry } from "./Policy";
import {
  PasswordDialog,
  Pill,
  plural,
  useAction,
  useConfirm,
  usePoll,
  type Api,
} from "./ui";

type Item = { id: number; name: string; kind?: string };
export type GameRequest = {
  offer: number;
  person: number;
  title: string;
  name: string;
  status: string;
  game: string | null;
  handhelds: Handheld[];
};
export type Handheld = {
  id: string;
  name: string;
  state: string;
  reason?: string;
};
export type FamilyData = {
  people: (Item & { role: string })[];
  disabled: (Item & { role: string })[];
  devices: {
    id: string;
    name: string;
    person: number | null;
    revision: number;
  }[];
  requests: GameRequest[];
  waiting: { id: number; title: string }[];
  games: number;
  unrated: number;
};

export function Family({
  api,
  family,
  reload,
  collections,
}: {
  api: Api;
  family?: FamilyData;
  reload: () => void;
  collections: Item[];
}) {
  const policies = usePoll<Entry[]>(api, "policies", 15000);
  const { run, busy, alert } = useAction();
  const adding = useAction();
  const [confirmation, confirm] = useConfirm();
  const [notice, tell] = useState("");
  const [resetting, reset] = useState<Item>();
  const [preset, choose] = useState(0);
  const now = Date.now() / 1000;
  return (
    <>
      <section className="head">
        <div>
          <h1>Family</h1>
          <p>
            {family
              ? plural(family.people.length, "player")
              : "Loading players…"}{" "}
            · one administrator
          </p>
        </div>
      </section>
      {alert}
      {confirmation}
      {resetting && (
        <PasswordDialog
          api={api}
          path={"people/" + resetting.id + "/password"}
          title={"New password for " + resetting.name}
          note={resetting.name + " is signed out everywhere."}
          onClose={() => reset(undefined)}
        />
      )}
      {family?.people.map((p) => {
        const entry = policies.data?.find((x) => x.person === p.id);
        const devices = family.devices.filter((d) => d.person === p.id);
        return (
          <article
            className="panel"
            key={p.id}
            aria-labelledby={"player-" + p.id}
          >
            <div className="panel-head">
              <h2 id={"player-" + p.id}>{p.name}</h2>
              <Pill>{p.role === "child" ? "Child" : "Standard"}</Pill>
              {entry && entry.extension > now && (
                <Pill tone="good">Extra time active</Pill>
              )}
              {entry && (
                <button
                  className="push"
                  disabled={busy}
                  aria-label={"+15 min now for " + p.name}
                  onClick={() =>
                    void run(async () => {
                      await api("policies/" + p.id + "/extend", {});
                      policies.load();
                    })
                  }
                >
                  +15 min now
                </button>
              )}
            </div>
            <Usage entry={entry} />
            <p>
              Devices · {devices.map((d) => d.name).join(", ") || "None"} ·{" "}
              <a href="#devices">Change in Devices</a>
            </p>
            <Policy
              api={api}
              person={p.id}
              name={p.name}
              entry={entry}
              reload={policies.load}
            />
            <button
              className="quiet"
              aria-label={"Reset password for " + p.name}
              onClick={() => reset(p)}
            >
              Reset password
            </button>{" "}
            <button
              className="danger subtle"
              disabled={busy}
              onClick={async () => {
                if (
                  await confirm({
                    title: "Disable " + p.name + "?",
                    points: [
                      "Their sessions end now.",
                      "Assigned devices are revoked. Installed games stay on them.",
                      "You can enable the account again here. Its handhelds must then be paired again.",
                    ],
                    confirm: "Disable account",
                    danger: true,
                  })
                )
                  void run(async () => {
                    await api("people/" + p.id + "/disable", {});
                    reload();
                  });
              }}
            >
              Disable account
            </button>
          </article>
        );
      })}
      {family && family.people.length > 0 && (
        <section className="panel">
          <h2>Share choices</h2>
          <p>
            Choose players, then share a collection or enter a title you don’t
            own yet. Every player requests access separately.
          </p>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const form = e.currentTarget;
              const f = new FormData(form);
              const people = f.getAll("person").map(Number);
              const collection = Number(f.get("collection"));
              const title = String(f.get("title")).trim();
              if (!people.length || !!collection === !!title) {
                tell("Choose players and exactly one source.");
                return;
              }
              tell("");
              void run(async () => {
                await api(
                  "share",
                  collection ? { people, collection } : { people, title },
                );
                form.reset();
                tell("Shared. Players can now request these games.");
                reload();
              });
            }}
          >
            <fieldset className="row">
              <legend>Players</legend>
              {family.people.map((p) => (
                <label key={p.id} className="inline">
                  <input type="checkbox" name="person" value={p.id} />
                  {p.name}
                </label>
              ))}
            </fieldset>
            <div className="row">
              <select name="collection" aria-label="Shared collection">
                <option value="">Choose collection</option>
                {collections
                  .filter((c) => c.kind === "global")
                  .map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
              </select>
              <input
                name="title"
                maxLength={160}
                placeholder="Or enter a catalog title"
                aria-label="Catalog title"
              />
              <button disabled={busy}>Share choices</button>
            </div>
            <p role="status">{notice}</p>
          </form>
        </section>
      )}
      <section className="panel">
        <h2>Add a player</h2>
        {adding.alert}
        <form
          className="row"
          onSubmit={(e) => {
            e.preventDefault();
            const form = e.currentTarget;
            const { unknown, ...account } = Object.fromEntries(
              new FormData(form),
            );
            const { esrb, pegi } = presets[preset];
            const rules = preset
              ? { ...open, esrb, pegi, unknown: !!unknown }
              : null;
            void adding.run(async () => {
              await api("people", { ...account, rules });
              form.reset();
              choose(0);
              policies.load();
              reload();
            });
          }}
        >
          <input
            aria-label="Player username"
            name="name"
            required
            maxLength={60}
            autoComplete="off"
            pattern="\S+"
            placeholder="Player username"
          />
          <input
            aria-label="Player password"
            name="password"
            type="password"
            required
            minLength={12}
            maxLength={256}
            autoComplete="new-password"
            placeholder="Password · 12+ characters"
          />
          <select aria-label="Account type" name="role">
            <option value="child">Child</option>
            <option value="standard">Standard</option>
          </select>
          <select
            aria-label="Games they can see"
            value={preset}
            onChange={(e) => choose(Number(e.target.value))}
          >
            {presets.map((p, i) => (
              <option key={p.label} value={i}>
                {p.label}
                {i ? ` · up to ${p.esrb} or PEGI ${p.pegi}` : ""}
              </option>
            ))}
          </select>
          {preset > 0 && (
            <label className="inline">
              <input type="checkbox" name="unknown" /> Include unrated games
            </label>
          )}
          <button disabled={adding.busy}>Create player</button>
        </form>
        <p className="note">
          {preset > 0 &&
            family &&
            `${family.unrated} of ${plural(family.games, "game")} in the library ${family.unrated === 1 ? "has" : "have"} no rating. Ratings come from IGDB or your own files. `}
          You can change this any time under the player’s Play rules. A child
          also needs your approval for each game on a handheld.
        </p>
      </section>
      {family && family.disabled.length > 0 && (
        <section className="panel" aria-labelledby="disabled-accounts">
          <h2 id="disabled-accounts">Disabled accounts</h2>
          <p>
            They can’t sign in, and their handhelds are revoked. Enabling one
            brings back its play rules, collections, requests and history. Its
            handhelds stay revoked until you pair them again.
          </p>
          <ul className="list">
            {family.disabled.map((p) => (
              <li key={p.id}>
                <span>
                  <b>{p.name}</b>
                  <small>{p.role === "child" ? "Child" : "Standard"}</small>
                </span>
                <button
                  className="quiet"
                  disabled={busy}
                  aria-label={"Enable " + p.name}
                  onClick={async () => {
                    if (
                      await confirm({
                        title: "Enable " + p.name + "?",
                        points: [
                          "They sign in again with the password they had. If someone else may know it, reset it right after.",
                          "Browsers and apps that were signed in stay signed out.",
                          "Handhelds stay revoked. Pair each one again and choose " +
                            p.name +
                            " under Devices. It starts with an empty collection.",
                        ],
                        confirm: "Enable account",
                      })
                    )
                      void run(async () => {
                        await api("people/" + p.id + "/enable", {});
                        reload();
                      });
                  }}
                >
                  Enable
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}
