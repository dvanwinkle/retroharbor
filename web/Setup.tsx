import { useEffect, useState } from "react";
import { Pill, useAction, usePoll, type Api } from "./ui";

type Step = { name: string; state: string; detail: string };
type Job = {
  state: "running" | "done" | "failed" | "needs-password";
  steps: Step[];
  host_key: string | null;
  device: string | null;
  approved?: boolean;
};

const labels: Record<string, string> = {
  connect: "Connect to the handheld",
  upload: "Copy the agent",
  probe: "Check the handheld",
  check: "Check storage and tools",
  install: "Install the agent",
  storage: "Set up private storage",
  pairing: "Pair with this server",
  agent: "Start the agent",
};

const marks: Record<string, string> = {
  ok: "Done",
  running: "In progress",
  failed: "Stopped",
  pending: "Waiting",
};

/** Set up a KNULLI handheld over SSH (decision 028). */
export function AddHandheld({
  api,
  approved,
  onDone,
}: {
  api: Api;
  approved: string[];
  onDone: () => void;
}) {
  const { data: identity } = usePoll<{ port: number | null }>(
    api,
    "identity",
    60000,
  );
  const [form, setForm] = useState({ address: "", name: "Handheld" });
  const [job, setJob] = useState<{ id: string; status?: Job }>();
  const [password, setPassword] = useState("");
  const { run, busy, alert } = useAction();
  const state = job?.status?.state ?? (job ? "running" : undefined);

  useEffect(() => {
    if (!job || state !== "running") return;
    const id = setInterval(async () => {
      try {
        const status = await api<Job>("devices/provision/" + job.id);
        setJob({ id: job.id, status });
        if (status.state === "done") onDone();
      } catch {
        // A missed poll is retried on the next tick.
      }
    }, 1000);
    return () => clearInterval(id);
  }, [job?.id, state]);

  const start = (secret?: string) =>
    void run(async () => {
      const result = await api<{ id: string }>("devices/provision", {
        ...form,
        ...(secret ? { password: secret } : {}),
      });
      setPassword("");
      setJob({ id: result.id });
    });

  if (!identity) return null;
  if (!identity.port)
    return (
      <section className="panel">
        <h2>Add a handheld</h2>
        <p className="note">
          Set DEVICE_PORT on the server to set up handhelds from this page.
        </p>
      </section>
    );

  const steps = job?.status?.steps;
  const stopped = steps?.find((s) => s.state === "failed");
  return (
    <section className="panel" aria-labelledby="add-handheld">
      <h2 id="add-handheld">Add a handheld</h2>
      {alert}
      {!job ? (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            start();
          }}
        >
          <p className="note">
            On the handheld, open the network settings, turn on SSH and note the
            IP address it shows.
          </p>
          <label>
            Handheld address
            <input
              name="address"
              required
              maxLength={253}
              inputMode="url"
              autoCapitalize="off"
              autoCorrect="off"
              spellCheck={false}
              placeholder="192.168.1.50"
              value={form.address}
              onChange={(e) => setForm({ ...form, address: e.target.value })}
            />
          </label>
          <label>
            Name
            <input
              name="name"
              required
              maxLength={40}
              pattern="[A-Za-z0-9][A-Za-z0-9 _\-]*"
              title="Letters, numbers, spaces, dashes and underscores"
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
            />
          </label>
          <button disabled={busy}>Set up</button>
        </form>
      ) : (
        <>
          <ol className="checklist" aria-label={"Setting up " + form.name}>
            {(
              steps ??
              Object.keys(labels).map((name) => ({
                name,
                state: "pending",
                detail: "",
              }))
            ).map((s) => (
              <li key={s.name} className={s.state}>
                <span>{labels[s.name] ?? s.name}</span>
                <small>{marks[s.state] ?? s.state}</small>
              </li>
            ))}
          </ol>
          {state === "running" && (
            <p role="status" className="note">
              Setting up {form.name}. Keep the handheld on and at the menu.
            </p>
          )}
          {state === "needs-password" && (
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault();
                start(password);
              }}
            >
              <p role="alert">
                The handheld refused the default login. Enter its root password.
                It is used for this setup only and never stored.
              </p>
              <label>
                Root password
                <input
                  type="password"
                  name="password"
                  autoComplete="off"
                  required
                  maxLength={128}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </label>
              <div className="row">
                <button disabled={busy}>Try again</button>
                <button
                  type="button"
                  className="quiet"
                  onClick={() => setJob(undefined)}
                >
                  Change details
                </button>
              </div>
            </form>
          )}
          {state === "failed" && (
            <>
              <p role="alert" className="alert">
                {stopped?.detail || "Setup stopped."}
              </p>
              <div className="row">
                <button disabled={busy} onClick={() => start()}>
                  Try again
                </button>
                <button className="quiet" onClick={() => setJob(undefined)}>
                  Change details
                </button>
              </div>
            </>
          )}
          {state === "done" && (
            <>
              <p role="status">
                <Pill tone="good">Ready</Pill>{" "}
                {job?.status?.approved
                  ? form.name + " was already approved and is syncing again."
                  : approved.includes(job?.status?.device ?? "")
                    ? form.name + " is approved and set up."
                    : "Approve " + form.name + " below to finish."}
              </p>
              {job?.status?.host_key && (
                <details className="more">
                  <summary>Details</summary>
                  <p className="note">
                    SSH host key <code>{job.status.host_key}</code>
                  </p>
                </details>
              )}
              <button
                className="quiet"
                onClick={() => {
                  setJob(undefined);
                  setForm({ address: "", name: "Handheld" });
                }}
              >
                Set up another
              </button>
            </>
          )}
        </>
      )}
    </section>
  );
}
