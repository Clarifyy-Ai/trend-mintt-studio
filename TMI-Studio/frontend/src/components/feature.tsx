import { forwardRef, useEffect, useRef, useState, type ReactNode } from "react";
import { useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ApiError } from "../api/http";
import { asList, EventSocket, notifications, V1, type BusEvent, type Notification, type SockLike } from "../api/v1";
import { Empty, ErrorLine, Loading, NotAvailable, fmtWhen } from "./common";
import { Icon } from "./Icon";

/** Loading / not-mounted / error / empty / data states for one query. */
export function QueryState<T>({ q, path, isEmpty, empty, children }: {
  q: UseQueryResult<T>; path: string; isEmpty?: (d: T) => boolean; empty?: ReactNode; children: (d: T) => ReactNode;
}) {
  const { t } = useTranslation();
  if (q.isPending) return <Loading />;
  if (q.isError) {
    if (q.error instanceof ApiError && q.error.notAvailable) return <NotAvailable path={`${V1}${path}`} />;
    return <div className="card"><ErrorLine error={q.error} /><button type="button" className="btn btn-sm mt-2" onClick={() => void q.refetch()}>{t("common.retry")}</button></div>;
  }
  if (isEmpty?.(q.data)) return <Empty>{empty ?? t("common.empty")}</Empty>;
  return <>{children(q.data)}</>;
}

/**
 * Masked secret input. Uncontrolled: the value lives only in the DOM node, is read once on submit
 * via the ref and cleared straight after - never in React/Zustand state, never echoed back.
 */
export const SecretInput = forwardRef<HTMLInputElement, { id: string; label: string; name?: string; required?: boolean }>(
  function SecretInput({ id, label, name, required }, ref) {
    return (
      <label htmlFor={id} className="block text-sm">
        <span className="mb-1 block">{label}</span>
        <input ref={ref} id={id} name={name ?? id} type="password" className="input" autoComplete="new-password" spellCheck={false}
          required={required} data-secret="true" defaultValue="" />
      </label>
    );
  },
);

/** Read-and-wipe helper for SecretInput refs. */
export function takeSecret(el: HTMLInputElement | null): string {
  if (!el) return "";
  const v = el.value;
  el.value = "";
  return v;
}

export function Field({ id, label, children }: { id: string; label: string; children: ReactNode }) {
  return <label htmlFor={id} className="block text-sm"><span className="mb-1 block">{label}</span>{children}</label>;
}

/** Notification bell: unread count from the API, refreshed live by /ws events. */
export function NotificationBell({ socketFactory }: { socketFactory?: (url: string) => SockLike }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [live, setLive] = useState<BusEvent[]>([]);
  const q = useQuery({ queryKey: ["v1", "notifications"], queryFn: () => notifications.list(false, 30), retry: false, refetchInterval: 30000 });
  const items = asList<Notification>(q.data, "notifications");
  const unread = items.filter((n) => !n.read).length + live.length;
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const sock = new EventSocket(["notification*", "notifications.*", "approval*"], (ev) => {
      setLive((l) => [ev, ...l].slice(0, 20));
      void qc.invalidateQueries({ queryKey: ["v1", "notifications"] });
      if (ev.topic?.startsWith("approval")) void qc.invalidateQueries({ queryKey: ["v1", "approvals"] });
    }, socketFactory);
    if (typeof WebSocket !== "undefined" || socketFactory) sock.start();
    return () => sock.stop();
  }, [qc, socketFactory]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  const markAll = async () => { setLive([]); try { await notifications.readAll(); } catch { /* shown via query */ } void q.refetch(); };

  return (
    <div className="relative" ref={ref}>
      <button type="button" className="icon-btn relative" aria-haspopup="dialog" aria-expanded={open} onClick={() => { setOpen(!open); }}
        aria-label={t("notify.bell", { count: unread })}>
        <Icon name="bell" />{unread > 0 && <span className="count absolute -right-0.5 -top-0.5" data-testid="bell-count">{unread}</span>}
      </button>
      {open && (
        <div role="dialog" aria-label={t("notify.title")} className="absolute right-0 z-40 mt-2 w-[min(360px,calc(100vw-32px))] rounded-tm border border-line bg-bg2 p-3 shadow-tm">
          <div className="mb-2 flex items-center justify-between"><h2 className="font-semibold">{t("notify.title")}</h2>
            <button type="button" className="btn btn-sm" onClick={() => void markAll()}>{t("notify.readAll")}</button></div>
          <ul className="max-h-80 space-y-2 overflow-y-auto text-sm" aria-live="polite">
            {live.map((ev, i) => <li key={`l${i}`} className="card p-2"><b>{ev.topic}</b>{typeof ev.data === "object" && ev.data && "title" in ev.data ? `: ${String((ev.data as { title: unknown }).title)}` : ""}</li>)}
            {q.isPending && <li><Loading /></li>}
            {q.isError && <li><ErrorLine error={q.error} /></li>}
            {!q.isPending && items.length === 0 && live.length === 0 && <li className="muted">{t("notify.empty")}</li>}
            {items.map((n) => (
              <li key={n.id} className={`card p-2 ${n.read ? "opacity-70" : ""}`}>
                <div className="font-medium">{n.title}</div>{n.body && <div className="muted">{n.body}</div>}
                <div className="muted text-xs">{fmtWhen(n.created_at)}</div>
                {!n.read && <button type="button" className="btn btn-sm mt-1" onClick={() => void notifications.read(n.id).then(() => q.refetch())}>{t("notify.markRead")}</button>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
