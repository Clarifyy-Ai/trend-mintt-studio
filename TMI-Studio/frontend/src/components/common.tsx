import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ApiError } from "../api/http";

export const fmtUsd = (n: number | null | undefined, digits = 4): string =>
  n === null || n === undefined ? "–" : `$${Number(n).toFixed(n >= 1 ? 2 : digits)}`;
export const fmtInr = (n: number | null | undefined): string =>
  n === null || n === undefined ? "–" : `₹${Number(n).toLocaleString("en-IN", { maximumFractionDigits: 2, minimumFractionDigits: 2 })}`;
export const fmtWhen = (v: string | number | null | undefined): string => {
  if (v === null || v === undefined || v === "") return "–";
  const d = typeof v === "number" ? new Date(v < 1e12 ? v * 1000 : v) : new Date(v);
  return Number.isNaN(d.getTime()) ? String(v) : d.toLocaleString();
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
          a: ({ href, children }) => <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>,
          img: ({ src, alt }) => (src && safeUrl(src) ? <img src={src} alt={alt ?? ""} className="my-2 max-h-96 rounded-lg" loading="lazy" /> : null),
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}

export function StatusPill({ status }: { status: string }) {
  const tone: Record<string, string> = {
    done: "text-[#7ee787]", granted: "text-[#7ee787]", running: "text-accent2", queued: "muted", pending: "text-[#f5c451]",
    error: "text-danger", failed: "text-danger", denied: "text-danger", cancelled: "muted",
  };
  return <span className={`status-pill ${tone[status] ?? ""}`}>{status}</span>;
}

export function Screen({ title, actions, children }: { title: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="mx-auto w-full max-w-5xl p-4 md:p-6" aria-labelledby="screen-title">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <h1 id="screen-title" className="text-xl font-bold">{title}</h1>
        {actions}
      </div>
      {children}
    </section>
  );
}

export function NotAvailable({ path, description }: { path: string; description?: string }) {
  const { t } = useTranslation();
  return (
    <div className="card text-center" role="status" data-testid="not-available">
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
  return <p role="alert" className="text-sm text-danger">{msg}</p>;
}

export function Loading() {
  const { t } = useTranslation();
  return <p className="muted" role="status">{t("common.loading")}</p>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="muted py-4">{children}</p>;
}
