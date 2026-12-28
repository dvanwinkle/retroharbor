import { useEffect, useRef, useState } from "react";
import { Meter, Pill, duration, useAction, type Api } from "./ui";

export type Rules = {
  daily: number;
  weekly: number;
  school: number;
  weekend: number;
  start: number;
  /** IANA time zone of the three hours. */
  zone: string;
  unknown: boolean;
  esrb: string;
  pegi: string;
  allow: string[];
  deny: string[];
};
export type Entry = {
  person: number;
  revision: number;
  extension: number;
  rules: Rules;
  devices: { name: string; today: number; policy_received: number }[];
};
const detected = Intl.DateTimeFormat().resolvedOptions().timeZone;
/** This browser's time zone. Chrome says Etc/Unknown when it can't tell. */
const here = !detected || detected === "Etc/Unknown" ? "UTC" : detected;

/** No limits, the same as having no rules. */
export const open: Rules = {
  daily: 1440,
  weekly: 10080,
  start: 0,
  school: 24,
  weekend: 24,
  zone: here,
  esrb: "AO",
  pegi: "18",
  unknown: true,
  allow: [],
  deny: [],
};

/** Starting points for what a player sees. The first one is everything. */
export const presets = [
  { label: "Every game", esrb: "AO", pegi: "18" },
  { label: "Young kids", esrb: "E", pegi: "3" },
  { label: "Older kids", esrb: "E10+", pegi: "7" },
  { label: "Teens", esrb: "T", pegi: "12" },
];

export function applyExceptions(
  rules: Rules,
  games: string[],
  mode: "allow" | "deny" | "clear",
) {
  const allow = rules.allow.filter((k) => !games.includes(k));
  const deny = rules.deny.filter((k) => !games.includes(k));
  if (mode === "allow") allow.push(...games);
  if (mode === "deny") deny.push(...games);
  return { ...rules, allow, deny };
}

/** The latest saved rules, keeping every field changed here since `base`. */
function keepEdits(mine: Rules, base: Rules, latest: Rules): Rules {
  const edited = Object.entries(mine).filter(
    ([key, value]) =>
      JSON.stringify(value) !== JSON.stringify(base[key as keyof Rules]),
  );
  return { ...latest, ...Object.fromEntries(edited) };
}

let titleCache: Promise<Record<string, string>> | undefined;
function titles(api: Api) {
  titleCache ??= api<{ games: { id: string; title: string }[] }>("library")
    .then((d) => Object.fromEntries(d.games.map((g) => [g.id, g.title])))
    .catch((e) => {
      titleCache = undefined;
      throw e;
    });
  return titleCache;
}

function clock(hour: number) {
  if (hour === 24) return "Midnight";
  return new Date(2000, 0, 1, hour).toLocaleTimeString([], {
    hour: "numeric",
    minute: "2-digit",
  });
}
const place = (zone: string) => zone.replaceAll("_", " ");
/** Budgets count UTC days, so they start again at this local time. */
function resetTime() {
  const midnight = new Date();
  midnight.setUTCHours(0, 0, 0, 0);
  return midnight.toLocaleTimeString([], {
    hour: "numeric",
    minute: "2-digit",
  });
}

const minuteFields = [
  ["daily", "Daily limit", 1440, [30, 60, 120]],
  ["weekly", "Weekly limit", 10080, [210, 420, 600]],
] as const;
const hourFields = [
  ["start", "Earliest start", 23],
  ["school", "Weekday end", 24],
  ["weekend", "Weekend end", 24],
] as const;
const days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export function Policy({
  api,
  person,
  name,
  entry,
  reload,
}: {
  api: Api;
  person: number;
  name: string;
  entry?: Entry;
  reload: () => void;
}) {
  const [rules, setRules] = useState<Rules>(entry?.rules ?? open);
  const [names, setNames] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState("");
  const { run, busy, alert } = useAction();
  const base = useRef(rules);
  useEffect(() => {
    // Extra time also makes a new revision, so this can run during an edit.
    const before = base.current;
    const latest = entry?.rules ?? open;
    base.current = latest;
    setRules((mine) => keepEdits(mine, before, latest));
  }, [entry?.revision]);
  const exceptions = rules.allow.length + rules.deny.length;
  useEffect(() => {
    if (exceptions) void titles(api).then(setNames, () => {});
  }, [exceptions > 0]);
  const invalid = rules.start >= Math.min(rules.school, rules.weekend);
  const update = (patch: Partial<Rules>) => {
    setSaved("");
    setRules((r) => ({ ...r, ...patch }));
  };
  return (
    <details className="rules">
      <summary>
        Play rules {entry ? "· revision " + entry.revision : "· not set up"}
      </summary>
      {alert}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (invalid) return;
          void run(async () => {
            await api("policies/" + person, rules);
            setSaved(
              "Saved. Devices receive the new rules on their next sync.",
            );
            reload();
          });
        }}
      >
        <fieldset>
          <legend>Time budgets</legend>
          <p className="note">
            Daily and weekly budgets apply on each device separately. Days start
            at midnight UTC{here !== "UTC" && `, ${resetTime()} your time`}, and
            weeks start on Monday.
          </p>
          {minuteFields.map(([key, label, max, choices]) => (
            <div className="field" key={key}>
              <label htmlFor={"rule-" + person + "-" + key}>{label}</label>
              <span className="row">
                <input
                  id={"rule-" + person + "-" + key}
                  type="number"
                  required
                  min={0}
                  max={max}
                  value={rules[key]}
                  onChange={(e) => update({ [key]: Number(e.target.value) })}
                  aria-describedby={"rule-" + person + "-" + key + "-read"}
                />
                <span id={"rule-" + person + "-" + key + "-read"}>
                  minutes · {duration(rules[key])}
                </span>
              </span>
              <span className="row">
                {choices.map((m) => (
                  <button
                    type="button"
                    key={m}
                    className="chip"
                    aria-pressed={rules[key] === m}
                    onClick={() => update({ [key]: m })}
                  >
                    {duration(m)}
                  </button>
                ))}
              </span>
            </div>
          ))}
        </fieldset>
        <fieldset>
          <legend>Schedule · hours in {place(rules.zone)}</legend>
          <p className="note">
            Whole hours from 0 to 24. Weekdays are Monday to Friday.
          </p>
          <div role="status">
            {rules.zone !== here ? (
              <p className="note">
                These hours are in {place(rules.zone)} time. This browser is in{" "}
                {place(here)}.{" "}
                <button
                  type="button"
                  className="quiet small"
                  onClick={() => {
                    update({ zone: here });
                    document
                      .getElementById("rule-" + person + "-start")
                      ?.focus();
                  }}
                >
                  Use my time zone
                </button>
              </p>
            ) : (
              entry &&
              entry.rules.zone !== here && (
                <p className="note">
                  Now in {place(here)} time. The hours themselves have not
                  changed, so check them before saving.
                </p>
              )
            )}
          </div>
          <div className="hours">
            {hourFields.map(([key, label, max]) => (
              <div className="field" key={key}>
                <label htmlFor={"rule-" + person + "-" + key}>{label}</label>
                <input
                  id={"rule-" + person + "-" + key}
                  type="number"
                  required
                  min={key === "start" ? 0 : 1}
                  max={max}
                  value={rules[key]}
                  onChange={(e) => update({ [key]: Number(e.target.value) })}
                  aria-describedby={"rule-" + person + "-" + key + "-read"}
                />
                <small id={"rule-" + person + "-" + key + "-read"}>
                  {clock(rules[key])}
                </small>
              </div>
            ))}
          </div>
          <div className="week" aria-label={"Allowed hours for " + name}>
            {days.map((d, i) => {
              const end = i < 5 ? rules.school : rules.weekend;
              return (
                <div className="day" key={d}>
                  <span>{d}</span>
                  <div
                    className="track"
                    title={`${clock(rules.start)}–${clock(end)}`}
                  >
                    <b
                      style={{
                        left: (rules.start / 24) * 100 + "%",
                        width:
                          (Math.max(0, end - rules.start) / 24) * 100 + "%",
                      }}
                    />
                  </div>
                </div>
              );
            })}
            <div className="axis" aria-hidden="true">
              <span>0</span>
              <span>6</span>
              <span>12</span>
              <span>18</span>
              <span>24</span>
            </div>
          </div>
          {invalid && (
            <p role="alert" className="alert">
              The earliest start must come before both end hours.
            </p>
          )}
        </fieldset>
        <fieldset>
          <legend>Ratings</legend>
          <div className="row">
            {presets.map(({ label, esrb, pegi }, i) => (
              <button
                type="button"
                key={label}
                className="chip"
                aria-pressed={
                  rules.esrb === esrb &&
                  rules.pegi === pegi &&
                  (i > 0 || rules.unknown)
                }
                onClick={() => update({ esrb, pegi, unknown: i === 0 })}
              >
                {label}
              </button>
            ))}
          </div>
          <div className="row">
            <label>
              ESRB limit{" "}
              <select
                value={rules.esrb}
                onChange={(e) => update({ esrb: e.target.value })}
              >
                {["E", "E10+", "T", "M", "AO"].map((x) => (
                  <option key={x}>{x}</option>
                ))}
              </select>
            </label>
            <label>
              PEGI limit{" "}
              <select
                value={rules.pegi}
                onChange={(e) => update({ pegi: e.target.value })}
              >
                {["3", "7", "12", "16", "18"].map((x) => (
                  <option key={x}>{x}</option>
                ))}
              </select>
            </label>
            <label className="inline">
              <input
                type="checkbox"
                checked={rules.unknown}
                onChange={(e) => update({ unknown: e.target.checked })}
              />{" "}
              Allow unrated games
            </label>
          </div>
        </fieldset>
        <fieldset>
          <legend>Game exceptions</legend>
          {!exceptions ? (
            <p className="note">
              None. Tick games in the library and choose Player rules to add
              some.
            </p>
          ) : (
            <ul className="exceptions">
              {(
                [
                  ...rules.allow.map((id) => [id, "allow"]),
                  ...rules.deny.map((id) => [id, "deny"]),
                ] as [string, string][]
              ).map(([id, kind]) => (
                <li key={kind + id}>
                  <Pill tone={kind === "allow" ? "good" : "warn"}>
                    {kind === "allow" ? "Allowed" : "Blocked"}
                  </Pill>
                  <span>{names[id] ?? "Game " + id.slice(0, 8)}</span>
                  <button
                    type="button"
                    className="quiet small"
                    onClick={() =>
                      update(applyExceptions(rules, [id], "clear"))
                    }
                  >
                    Remove
                  </button>
                </li>
              ))}
            </ul>
          )}
        </fieldset>
        <p className="note">
          Only the simulator enforces play time. Server filters apply to new
          requests, approvals, deployments and downloads.
        </p>
        <div className="row">
          <button disabled={busy || invalid}>Save rules</button>
          <span role="status">{saved}</span>
        </div>
      </form>
    </details>
  );
}

export function Usage({ entry }: { entry?: Entry }) {
  if (!entry?.devices.length) return null;
  const daily = entry.rules.daily;
  return (
    <ul className="usage">
      {entry.devices.map((d, i) => {
        const used = Math.floor(d.today / 60);
        return (
          <li key={i}>
            <span>
              <b>{d.name}</b> · {duration(used)} of {duration(daily)} today
            </span>
            <Meter
              value={daily ? used / daily : 1}
              label={d.name + " play time today"}
            />
            <Pill tone={d.policy_received === entry.revision ? "good" : "warn"}>
              {d.policy_received === entry.revision
                ? "Rules received"
                : "Waiting for device"}
            </Pill>
          </li>
        );
      })}
    </ul>
  );
}
