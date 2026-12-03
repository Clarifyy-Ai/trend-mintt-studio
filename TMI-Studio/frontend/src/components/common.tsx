import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { NavLink } from "react-router-dom";
import { ApiError } from "../api/http";
import { CodeBlock } from "./CodeBlock";
import { Icon } from "./Icon";

export const fmtUsd = (n: number | null | undefined, digits = 4): string =>
  n === null || n === undefined ? "–" : `$${Number(n).toFixed(n >= 1 ? 2 : digits)}`;
export const fmtInr = (n: number | null | undefined): string =>
  n === null || n === undefined ? "–" : `₹${Number(n).toLocaleString("en-IN", { maximumFractionDigits: 2, minimumFractionDigits: 2 })}`;
export const fmtWhen = (v: string | number | null | undefined): string => {
  if (v === null || v === undefined || v === "") return "–";
  const d = typeof v === "number" ? new Date(v < 1e12 ? v * 1000 : v) : new Date(v);
  return Number.isNaN(d.getTime()) ? String(v) : d.toLocaleString();
};
export const fmtAgo = (v: string | number | null | undefined, now = Date.now()): string => {
  if (v === null || v === undefined || v === "") return "";
  const ms = typeof v === "number" ? (v < 1e12 ? v * 1000 : v) : new Date(v).getTime();
  if (Number.isNaN(ms)) return "";
  const s = Math.max(0, Math.round((now - ms) / 1000));
  if (s < 60) return "now";
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  if (s < 604800) return `${Math.floor(s / 86400)}d`;
  return new Date(ms).toLocaleDateString();
};
export const fmtBytes = (n: number | undefined): string => {
  if (n === undefined || n === null) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1048576).toFixed(1)} MB`;
};

/** Only same-origin media and http(s) links are rendered; javascript: and data: URLs are dropped. */
export function safeUrl(url: string): string | null {
  if (/^\/(media|api)\//.test(url)) return url;
  if (/^https?:\/\//i.test(url)) return url;
  return null;
}

export function Markdown({ text, streaming = false }: { text: string; streaming?: boolean }) {
  return (
    <div className={`prose-tm ${streaming ? "caret" : ""}`}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        urlTransform={(u) => safeUrl(u) ?? ""}
        components={{
          pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
          a: ({ href, children }) => <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>,
          img: ({ src, alt }) => (src && safeUrl(src) ? <img src={src} alt={alt ?? ""} className="my-2 max-h-96 rounded-lg" loading="lazy" /> : null),
          table: ({ children }) => <div className="my-2 overflow-x-auto"><table>{children}</table></div>,
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}

const TONE: Record<string, string> = {
  done: "ok", completed: "ok", granted: "ok", approved: "ok", passed: "ok",
  running: "run", executing: "run", planning: "run", understanding: "run", validating: "run", received: "run", ready: "run",
  queued: "", pending: "warn", awaiting_approval: "warn", paused: "warn", needs_user_input: "warn", blocked: "warn",
  error: "bad", failed: "bad", denied: "bad", cancelled: "", skipped: "",
};
export function StatusPill({ status }: { status: string }) {
  const { t } = useTranslation();
  return <span className={`status-pill tone-${TONE[status] ?? ""}`}><span className="dot" aria-hidden="true" />{t(`status.${status}`, { defaultValue: status.replace(/_/g, " ") })}</span>;
}

export function Screen({ title, subtitle, actions, children, wide = false }: { title: string; subtitle?: ReactNode; actions?: ReactNode; children: ReactNode; wide?: boolean }) {
  return (
    <section className={`mx-auto w-full ${wide ? "max-w-[1400px]" : "max-w-[1100px]"} px-4 py-5 md:px-8 md:py-7`} aria-labelledby="screen-title">
      <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0">
          <h1 id="screen-title" className="text-[22px] font-semibold tracking-tight">{title}</h1>
          {subtitle && <p className="muted mt-1 text-[13px]">{subtitle}</p>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
      {children}
    </section>
  );
}

/** Round coloured avatar (emoji or initials). */
export function Avatar({ name, emoji, color, size = 36, live = false }: { name: string; emoji?: string; color?: string; size?: number; live?: boolean }) {
  const initials = name.split(/\s+/).map((w) => w[0] ?? "").join("").slice(0, 2).toUpperCase();
  return (
    <span className="relative inline-grid shrink-0 place-items-center rounded-full font-semibold text-white" aria-hidden="true"
      style={{ width: size, height: size, background: color || hashColor(name), fontSize: size * (emoji ? 0.5 : 0.38) }}>
      {emoji || initials}
      {live && <span className="live-dot absolute -bottom-0.5 -right-0.5 h-3 w-3 rounded-full border-2" />}
    </span>
  );
}
const PALETTE = ["#2563eb", "#7c3aed", "#db2777", "#ea580c", "#0d9488", "#16a34a", "#ca8a04", "#0891b2", "#4f46e5", "#be123c"];
export function hashColor(s: string): string {
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
  return PALETTE[h % PALETTE.length]!;
}

/** A control whose backend is missing: rendered disabled with an explanatory tooltip, never faked. */
export function DisabledHint({ label, reason, icon, small = false }: { label: string; reason: string; icon?: string; small?: boolean }) {
  return (
    <span className="tip inline-flex" data-tip={reason}>
      <button type="button" className={`btn ${small ? "btn-sm" : ""}`} disabled aria-disabled="true" title={reason} aria-label={`${label} (${reason})`}>
        {icon && <Icon name={icon} size={small ? 13 : 15} />}{label}
      </button>
    </span>
  );
}

export function Tabs({ tabs, label }: { tabs: { to: string; label: string; icon?: string; badge?: number }[]; label: string }) {
  return (
    <nav className="mb-5 flex gap-1 overflow-x-auto overflow-y-hidden border-b border-line" aria-label={label}>
      {tabs.map((tb) => (
        <NavLink key={tb.to} to={tb.to} end className={({ isActive }) => `tab ${isActive ? "tab-active" : ""}`}>
          {tb.icon && <Icon name={tb.icon} size={15} />}{tb.label}
          {!!tb.badge && <span className="count">{tb.badge}</span>}
        </NavLink>
      ))}
    </nav>
  );
}

export function Segmented<T extends string>({ value, options, onChange, label }: { value: T; options: { value: T; label: string; disabled?: boolean; title?: string; icon?: string }[]; onChange: (v: T) => void; label: string }) {
  return (
    <div role="radiogroup" aria-label={label} className="segmented">
      {options.map((o) => (
        <button key={o.value} type="button" role="radio" aria-checked={value === o.value} disabled={o.disabled} title={o.title}
          className={value === o.value ? "on" : ""} onClick={() => onChange(o.value)}>{o.icon && <Icon name={o.icon} size={14} />}{o.label}</button>
      ))}
    </div>
  );
}

export function Skeleton({ lines = 3 }: { lines?: number }) {
  return <div className="space-y-2" aria-hidden="true">{Array.from({ length: lines }, (_, i) => <div key={i} className="skeleton h-4" style={{ width: `${90 - i * 15}%` }} />)}</div>;
}

export function EmptyState({ icon = "sparkle", title, body, action }: { icon?: string; title: string; body?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center rounded-tm border border-dashed border-line px-6 py-10 text-center">
      <span className="mb-3 grid h-10 w-10 place-items-center rounded-lg border border-line bg-panel text-[var(--muted)]"><Icon name={icon} size={18} /></span>
      <p className="font-semibold">{title}</p>
      {body && <p className="muted mt-1 max-w-md text-sm">{body}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function NotAvailable({ path, description }: { path: string; description?: string }) {
  const { t } = useTranslation();
  return (
    <div className="card text-center" role="status" data-testid="not-available">
      <span className="muted mx-auto mb-2 grid h-10 w-10 place-items-center rounded-full bg-glass"><Icon name="plug" size={18} /></span>
      <p className="text-lg font-semibold">{t("shell.notAvailable")}</p>
      {description && <p className="muted mt-1">{description}</p>}
      <p className="muted mt-2 text-sm">{t("shell.notAvailableBody", { path })}</p>
    </div>
  );
}

export function ErrorLine({ error }: { error: unknown }) {
  const { t } = useTranslation();
  if (!error) return null;
  let msg = error instanceof Error ? error.message : String(error);
  if (error instanceof ApiError && error.status === 401) msg = t("errors.auth");
  if (error instanceof TypeError) msg = t("errors.offline");
  return <p role="alert" className="flex items-center gap-1.5 text-sm text-danger"><Icon name="alert" size={14} />{msg}</p>;
}

export function Loading() {
  const { t } = useTranslation();
  return <p className="muted flex items-center gap-2 text-sm" role="status"><span className="spinner" aria-hidden="true" />{t("common.loading")}</p>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="muted rounded-tm border border-dashed border-line px-4 py-8 text-center text-[13px]">{children}</p>;
}
