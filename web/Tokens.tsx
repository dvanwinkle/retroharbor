import { useEffect, useState } from "react";
import { ago, CopyButton, Pill, useAction, useConfirm, type Api } from "./ui";

type Token = {
  id: number;
  name: string;
  access: "read" | "manage" | "user";
  login: number;
  person: string | null;
  created: number;
  used: number | null;
};

export function Tokens({ api }: { api: Api }) {
  const { run, busy, alert } = useAction();
  const [element, ask] = useConfirm();
  const [tokens, setTokens] = useState<Token[]>([]);
  const [fresh, setFresh] = useState("");
  const load = () => api<Token[]>("tokens").then(setTokens);
  useEffect(() => {
    void run(load);
  }, []);
  return (
    <section className="panel">
      <h2>API tokens and apps</h2>
      <p className="note">
        Let your own apps and scripts use RetroHarbor. Tokens never reach
        passwords, accounts, handheld setup or other tokens. Read tokens can see
        player names, requests and play time. Apps people sign in to are listed
        here too, and can do what that person can.
      </p>
      {alert}
      {element}
      {fresh && (
        <div className="token" role="status">
          <b>Copy this token now. It won’t be shown again.</b>
          <code>{fresh}</code>
          <div className="row">
            <CopyButton text={fresh} />
            <button
              type="button"
              className="quiet small"
              onClick={() => setFresh("")}
            >
              Done
            </button>
          </div>
        </div>
      )}
      {tokens.length > 0 && (
        <ul className="tokens">
          {tokens.map((t) => (
            <li key={t.id}>
              <span>
                <b>{t.name}</b>
                <small>{t.used ? "Used " + ago(t.used) : "Never used"}</small>
              </span>
              <Pill>
                {t.login
                  ? "Signed in: " + (t.person ?? "you")
                  : t.access === "manage"
                    ? "Read and manage"
                    : "Read"}
              </Pill>
              <button
                className="quiet small"
                disabled={busy}
                aria-label={"Revoke " + t.name}
                onClick={() =>
                  void ask({
                    title: "Revoke " + t.name + "?",
                    points: ["Apps using this token stop working right away."],
                    confirm: "Revoke",
                    danger: true,
                  }).then((ok) => {
                    if (ok)
                      void run(async () => {
                        await api("tokens/" + t.id + "/revoke", {});
                        await load();
                      });
                  })
                }
              >
                Revoke
              </button>
            </li>
          ))}
        </ul>
      )}
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault();
          const form = e.currentTarget;
          const f = new FormData(form);
          void run(async () => {
            const made = await api<{ token: string }>("tokens", {
              name: f.get("name"),
              access: f.get("access"),
            });
            setFresh(made.token);
            form.reset();
            await load();
          });
        }}
      >
        <label>
          Token name
          <input
            name="name"
            maxLength={60}
            placeholder="My phone"
            autoComplete="off"
            required
          />
        </label>
        <label>
          Access
          <select name="access" defaultValue="read">
            <option value="read">Read</option>
            <option value="manage">Read and manage</option>
          </select>
        </label>
        <button disabled={busy}>Create token</button>
      </form>
    </section>
  );
}
