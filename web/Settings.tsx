import { useState } from "react";
import { Activity } from "./Activity";
import { Igdb } from "./Igdb";
import type { LibraryData } from "./Library";
import { Tokens } from "./Tokens";
import { applyLook, CopyButton, looks, Pill, useAction, type Api } from "./ui";

const firmwareTones: Record<string, [string, string]> = {
  verified: ["Verified", "good"],
  available: ["Offered to handhelds", ""],
  missing: ["Missing", "warn"],
  conflict: ["Checksum conflict", "bad"],
  unreadable: ["Unreadable", "bad"],
};

export function Settings({
  api,
  data,
  onMapped,
}: {
  api: Api;
  data: LibraryData;
  onMapped: () => void;
}) {
  const { run, busy, alert } = useAction();
  const [saved, setSaved] = useState("");
  const [look, setLook] = useState(
    document.documentElement.dataset.look ?? "harbor",
  );
  const [lookSaved, setLookSaved] = useState("");
  return (
    <>
      <section className="head">
        <div>
          <h1>Settings</h1>
          <p>
            Look, server connection, platform names, game details, API tokens
            and firmware
          </p>
        </div>
      </section>
      {alert}
      <section className="panel">
        <h2>Look</h2>
        <p>
          Applies to everyone in the household, including players and the
          sign-in page.
        </p>
        <fieldset className="looks">
          <legend>Theme</legend>
          {looks.map((l) => (
            <label key={l.key} className="look">
              <input
                type="radio"
                name="look"
                value={l.key}
                checked={look === l.key}
                disabled={busy}
                onChange={() => {
                  const previous = look;
                  setLook(l.key);
                  applyLook(l.key);
                  setLookSaved("");
                  void run(async () => {
                    try {
                      await api("theme", { theme: l.key });
                    } catch (e) {
                      setLook(previous);
                      applyLook(previous);
                      throw e;
                    }
                    setLookSaved(l.name + " saved for the household.");
                  });
                }}
              />
              <span className="swatch" aria-hidden="true">
                {l.swatch.map((c) => (
                  <i key={c} style={{ background: c }} />
                ))}
              </span>
              <span>
                <b>{l.name}</b>
                <small>{l.note}</small>
              </span>
            </label>
          ))}
        </fieldset>
        <span role="status">{lookSaved}</span>
      </section>
      <section className="panel">
        <h2>Server connection</h2>
        {data.endpoint ? (
          <p className="row">
            <Pill tone="good">HTTPS</Pill> <code>{data.endpoint}</code>
            <CopyButton text={data.endpoint} />
          </p>
        ) : (
          <p>
            Local access only. Set PUBLIC_URL after configuring a trusted HTTPS
            proxy.
          </p>
        )}
      </section>
      {data.total > 0 && (
        <section className="panel">
          <h2>Platform mappings</h2>
          <p>
            Map each imported platform to a display name. Shared names group
            platforms in filters. Game IDs and collections stay intact.
          </p>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              const changed = Object.entries(data.mappings).filter(
                ([source, label]) => String(f.get(source)).trim() !== label,
              );
              void run(async () => {
                for (const [source] of changed)
                  await api("platforms", { source, label: f.get(source) });
                setSaved(changed.length ? "Saved." : "No changes to save.");
                onMapped();
              });
            }}
          >
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Folder</th>
                  <th scope="col">Display name</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(data.mappings).map(([source, label]) => (
                  <tr key={source + ":" + label}>
                    <th scope="row">
                      <code>{source}</code>
                    </th>
                    <td>
                      <input
                        aria-label={"Display name for " + source}
                        name={source}
                        maxLength={80}
                        defaultValue={label}
                        required
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="row">
              <button disabled={busy}>Save mappings</button>
              <span role="status">{saved}</span>
            </div>
          </form>
        </section>
      )}
      <Igdb api={api} onChanged={onMapped} />
      <Tokens api={api} />
      <section className="panel">
        <h2>Firmware</h2>
        <p className="note">
          Put BIOS files in <code>.retroharbor/bios</code> inside the library,
          laid out like the handheld's BIOS folder, and rescan. Each handheld
          installs only files its own system lists with a matching checksum, and
          never replaces a file already there. Optionally list SHA-256 values in{" "}
          <code>.retroharbor/checksums.json</code> as well.
        </p>
        {!data.firmware.length ? null : (
          <table className="table">
            <thead>
              <tr>
                <th scope="col">File</th>
                <th scope="col">State</th>
              </tr>
            </thead>
            <tbody>
              {data.firmware.map((f) => {
                const [text, tone] = firmwareTones[f.state] ?? [f.state, ""];
                return (
                  <tr key={f.name}>
                    <td>
                      <code>{f.name}</code>
                    </td>
                    <td>
                      <Pill tone={tone}>{text}</Pill>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </section>
      <Activity api={api} />
    </>
  );
}
