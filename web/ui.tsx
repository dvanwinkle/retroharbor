import { useEffect, useRef, useState, type ReactNode } from "react";

export type Api = <T>(path: string, body?: unknown) => Promise<T>;

export function bytes(n: number) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i++;
  }
  return (i ? n.toFixed(n < 10 ? 1 : 0) : n) + " " + units[i];
}

export function ago(seconds: number) {
  const d = Date.now() / 1000 - seconds;
  if (d < 60) return "just now";
  if (d < 3600) return Math.floor(d / 60) + " min ago";
  if (d < 86400) return Math.floor(d / 3600) + " h ago";
  if (d < 172800) return "yesterday";
  return new Date(seconds * 1000).toLocaleDateString();
}

export function duration(minutes: number) {
  const h = Math.floor(minutes / 60),
    m = minutes % 60;
  return h ? h + " h" + (m ? " " + m + " m" : "") : m + " m";
}

export function plural(n: number, what: string) {
  return n + " " + what + (n === 1 ? "" : "s");
}

const letters: Record<string, string> = {
  æ: "ae",
  œ: "oe",
  ø: "o",
  ł: "l",
  đ: "d",
  ð: "d",
  þ: "th",
  ħ: "h",
  ı: "i",
  ß: "ss",
  ς: "σ",
};

/** Text without case and accents, by the same rules as fold in
 * server/catalog.py. */
export function fold(text: string) {
  return text
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[æœøłđðþħıßς]/g, (c) => letters[c])
    .normalize("NFC");
}

export function Pill({
  tone = "",
  children,
}: {
  tone?: string;
  children: ReactNode;
}) {
  return <span className={"pill " + tone}>{children}</span>;
}

export function Meter({ value, label }: { value: number; label: string }) {
  const pct = Math.max(0, Math.min(1, value));
  return (
    <div
      className={"meter" + (pct >= 1 ? " full" : "")}
      role="meter"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(pct * 100)}
    >
      <b style={{ width: pct * 100 + "%" }} />
    </div>
  );
}

export function Modal({
  title,
  onClose,
  className = "",
  children,
}: {
  title: string;
  onClose: () => void;
  className?: string;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);
  return (
    <dialog
      ref={ref}
      className={className}
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => e.target === ref.current && onClose()}
    >
      <div className="sheet">
        <div className="sheet-head">
          <h2>{title}</h2>
          <button
            type="button"
            className="quiet icon"
            aria-label="Close"
            onClick={onClose}
          >
            ×
          </button>
        </div>
        {children}
      </div>
    </dialog>
  );
}

type Ask = {
  title: string;
  points?: string[];
  confirm: string;
  danger?: boolean;
};

/** In-page replacement for confirm() that lists the consequences. */
export function useConfirm() {
  const [ask, setAsk] = useState<Ask & { resolve: (ok: boolean) => void }>();
  function close(ok: boolean) {
    ask?.resolve(ok);
    setAsk(undefined);
  }
  const element = ask && (
    <Modal title={ask.title} onClose={() => close(false)} className="confirm">
      {ask.points && (
        <ul>
          {ask.points.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      )}
      <div className="actions">
        <button type="button" className="quiet" onClick={() => close(false)}>
          Cancel
        </button>
        <button
          type="button"
          className={ask.danger ? "danger" : ""}
          autoFocus
          onClick={() => close(true)}
        >
          {ask.confirm}
        </button>
      </div>
    </Modal>
  );
  return [
    element,
    (a: Ask) => new Promise<boolean>((resolve) => setAsk({ ...a, resolve })),
  ] as const;
}

/** Asks for a new password. `own` also asks for the current one. */
export function PasswordDialog({
  api,
  path,
  title,
  note,
  own = false,
  onClose,
}: {
  api: Api;
  path: string;
  title: string;
  note: string;
  own?: boolean;
  onClose: () => void;
}) {
  const { run, busy, alert } = useAction();
  const [done, setDone] = useState(false);
  return (
    <Modal title={title} onClose={onClose}>
      {alert}
      {done ? (
        <p role="status">Password changed. {note}</p>
      ) : (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            const body = Object.fromEntries(new FormData(e.currentTarget));
            void run(async () => {
              await api(path, body);
              setDone(true);
            });
          }}
        >
          {own && (
            <label>
              Current password
              <input
                name="current"
                type="password"
                required
                maxLength={256}
                autoComplete="current-password"
              />
            </label>
          )}
          <label>
            New password
            <input
              name="password"
              type="password"
              required
              minLength={12}
              maxLength={256}
              autoComplete="new-password"
            />
          </label>
          <small>Use at least 12 characters. {note}</small>
          <button disabled={busy}>Change password</button>
        </form>
      )}
    </Modal>
  );
}

/** Runs one action at a time and keeps its error with a retry. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<{
    message: string;
    retry: () => void;
  }>();
  async function run(fn: () => Promise<unknown>): Promise<boolean> {
    setBusy(true);
    setFailure(undefined);
    try {
      await fn();
      return true;
    } catch (e) {
      setFailure({
        message: e instanceof Error ? e.message : "Connection failed",
        retry: () => void run(fn),
      });
      return false;
    } finally {
      setBusy(false);
    }
  }
  const alert = failure && (
    <p role="alert" className="alert">
      {failure.message}
      <span>
        <button type="button" className="quiet" onClick={failure.retry}>
          Retry
        </button>
        <button
          type="button"
          className="quiet"
          onClick={() => setFailure(undefined)}
        >
          Dismiss
        </button>
      </span>
    </p>
  );
  return { run, busy, alert };
}

/** The server refused a sign-in. The app checks whether it has ended. */
export const refused = () => dispatchEvent(new Event("sign-in-refused"));

/** Polls a GET endpoint while mounted. */
export function usePoll<T>(api: Api, path: string, ms: number) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  async function load() {
    try {
      setData(await api<T>(path));
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }
  useEffect(() => {
    void load();
    const id = setInterval(() => void load(), ms);
    return () => clearInterval(id);
  }, [path]);
  return { data, error, load };
}

export function Skeleton({ count = 3 }: { count?: number }) {
  return (
    <div
      className="skeletons"
      role="progressbar"
      aria-busy="true"
      aria-label="Loading"
    >
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="skeleton" />
      ))}
    </div>
  );
}

export function CopyButton({
  text,
  label = "Copy",
}: {
  text: string;
  label?: string;
}) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      className="quiet small"
      onClick={() =>
        void navigator.clipboard?.writeText(text).then(() => {
          setDone(true);
          setTimeout(() => setDone(false), 1500);
        })
      }
    >
      {done ? "Copied" : label}
    </button>
  );
}

function seedOf(id: string) {
  return /^[0-9a-f]{6}/.test(id)
    ? parseInt(id.slice(0, 6), 16)
    : [...id].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7);
}

/** Locally generated fallback art, seeded by a stable ID. */
export function Cover({ id }: { id: string }) {
  const seed = seedOf(id);
  return (
    <svg
      className="art"
      aria-hidden="true"
      viewBox="0 0 120 86"
      shapeRendering="crispEdges"
    >
      <rect
        width="120"
        height="86"
        fill={["#7973cc", "#f28b69", "#2fa9ab", "#3976b1", "#bf628c"][seed % 5]}
      />
      <circle cx={24 + (seed % 72)} cy="30" r="16" fill="#ffdf94" />
      {[0, 1].map((layer) => (
        <g key={layer} fill={layer ? "#122d42" : "#304969"}>
          {Array.from({ length: 30 }, (_, i) => {
            const h =
              24 +
              layer * 14 +
              Math.round(5 * Math.sin(i / 3 + seed + layer * 2)) * 2;
            return <rect key={i} x={4 * i} y={h} width="4" height="52" />;
          })}
        </g>
      ))}
      <path fill="#276487" d="M0 57h120v29H0z" />
      <path
        fill="#9af3da"
        d="M14 65h20v2H14zm38 8h17v2H52zm37-12h22v2H89zM4 80h15v2H4z"
      />
      <g transform={"translate(" + ((seed % 78) + 10) + " 39)"}>
        <path fill="#fff3d8" d="M13 0v20H0zM16 6v14h9z" />
        <path fill="#101e34" d="M0 22h26l-5 5H5z" />
      </g>
    </svg>
  );
}

export const looks = [
  {
    key: "harbor",
    name: "Harbor",
    note: "Teal and navy with rounded cards. The original look.",
    swatch: ["#112e40", "#64eed3", "#f1f6f8"],
  },
  {
    key: "cartridge",
    name: "Cartridge",
    note: "Games as cartridges on a console-grey shelf, with pixel headings.",
    swatch: ["#3d3c3a", "#c8102e", "#d8d4cc"],
  },
] as const;
export type Look = (typeof looks)[number]["key"];

/** Apply the household look; it is cached so the next visit paints without a flash. */
export function applyLook(look: string) {
  document.documentElement.dataset.look = look;
  try {
    localStorage.setItem("look", look);
  } catch {}
}
