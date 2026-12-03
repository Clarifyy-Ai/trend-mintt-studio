/**
 * Computer / Browser live view (Claude computer-use style): the latest screenshot taken by the
 * browser_* / desktop_* tools, a live activity log, an "AI is controlling" indicator, the desktop
 * control switch and a kill switch that cancels every live run and task.
 */
import { useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api } from "../api/adapter";
import { orch } from "../api/orchestrator";
import { CONTROL_TOOL, useActivity, useUi } from "../state/ui";
import { ErrorLine, fmtAgo, safeUrl } from "./common";
import { Icon } from "./Icon";

const toUrl = (u: string) => safeUrl(/^(https?:|\/)/.test(u) ? u : `/media/${u.replace(/\\/g, "/")}`);
const isImg = (u: string) => /\.(png|jpe?g|webp|gif)$/i.test(u);

export default function ComputerPanel({ embedded = false }: { embedded?: boolean }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const setPanel = useUi((s) => s.setPanel);
  const { items, liveRuns, liveTasks, clear } = useActivity();
  const controlling = items.some((x) => CONTROL_TOOL.test(x.tool) && x.status === "running");
  const busy = liveRuns.length + liveTasks.length > 0;

  const desk = useQuery({ queryKey: ["desktop"], queryFn: api.desktop.get, retry: false, refetchInterval: 10000 });
  const shots = useQuery({
    queryKey: ["media", "screenshots"],
    queryFn: () => api.media.list(80).then((m) => m.filter((x) => /(^|\/)screenshots\//.test(x.path) && x.kind === "image")),
    refetchInterval: busy ? 2500 : 10000,
    retry: false,
  });
  const handoff = useQuery({ queryKey: ["handoff"], queryFn: api.handoff.list, refetchInterval: busy ? 2000 : 8000, retry: false });
  const setDesk = useMutation({ mutationFn: api.desktop.set, onSuccess: (d) => qc.setQueryData(["desktop"], d) });

  const [killMsg, setKillMsg] = useState("");
  const kill = useMutation({
    mutationFn: async () => {
      const r = await Promise.allSettled([
        ...liveRuns.map((id) => api.runs.cancel(id)),
        ...liveTasks.map((id) => orch.cancel(id)),
        ...(handoff.data ?? []).map((h) => api.handoff.cancel(h.request_id)),
        ...(desk.data?.allow ? [api.desktop.set(false)] : []),
      ]);
      return r.filter((x) => x.status === "fulfilled").length;
    },
    onSuccess: (n) => { setKillMsg(t("ui.stoppedAll", { count: n })); void qc.invalidateQueries(); },
  });

  // Newest image: from live tool activity first, else the newest saved screenshot.
  const latest = useMemo(() => {
    for (const it of items) for (const m of it.media) if (isImg(m)) { const u = toUrl(m); if (u) return { url: u, ts: it.ts, tool: it.tool }; }
    const s = shots.data?.[0];
    return s ? { url: s.url, ts: undefined as number | undefined, tool: s.name } : null;
  }, [items, shots.data]);
  const [zoom, setZoom] = useState(false);

  return (
    <div className="flex h-full flex-col">
      <div className="flex h-14 shrink-0 items-center gap-2 border-b border-line px-3">
        <Icon name="monitor" />
        <h2 className="flex-1 font-semibold">{t("ui.computer")}</h2>
        <button type="button" className="icon-btn" aria-label={t("common.refresh")} onClick={() => { void shots.refetch(); void handoff.refetch(); }}><Icon name="refresh" size={16} /></button>
        {!embedded && <button type="button" className="icon-btn" aria-label={t("common.close")} onClick={() => setPanel(null)}><Icon name="close" /></button>}
      </div>

      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
        <div role="status" aria-live="polite" className={`flex items-center gap-2 rounded-lg border px-3 py-2 text-sm ${controlling ? "control-banner font-semibold" : "border-line"}`}>
          <span className={`h-2.5 w-2.5 rounded-full ${controlling ? "live-dot" : busy ? "bg-[var(--run)]" : "bg-[var(--muted)]"}`} aria-hidden="true" />
          <span className="flex-1">{controlling ? t("ui.aiControlling") : busy ? t("ui.aiWorking") : t("ui.aiIdle")}</span>
          <button type="button" className="btn-danger-solid btn-sm" onClick={() => kill.mutate()} disabled={kill.isPending}
            title={t("ui.killHint")}><Icon name="power" size={13} />{t("ui.stopAll")}</button>
        </div>
        {killMsg && <p role="status" className="muted text-xs">{killMsg}</p>}

        {/* Screen control switch (desktop automation permission for this session). */}
        <div className="card flex items-center gap-3 !p-3">
          <Icon name="hand" className="muted" />
          <div className="min-w-0 flex-1">
            <p className="text-sm font-medium">{t("ui.screenControl")}</p>
            <p className="muted text-xs">{desk.data && !desk.data.available ? t("ui.desktopUnavailable") : t("ui.screenControlHint")}</p>
          </div>
          {desk.isError ? <span className="muted text-xs">{t("ui.unavailable")}</span> : (
            <button type="button" role="switch" aria-checked={!!desk.data?.allow} aria-label={t("ui.screenControl")}
              disabled={!desk.data?.available || setDesk.isPending} onClick={() => setDesk.mutate(!desk.data?.allow)}
              className={`relative h-6 w-11 rounded-full border border-line transition disabled:opacity-40 ${desk.data?.allow ? "bg-[var(--accent)]" : "bg-glass"}`}>
              <span className={`absolute top-0.5 h-[18px] w-[18px] rounded-full bg-white shadow transition-all ${desk.data?.allow ? "left-[22px]" : "left-0.5"}`} />
            </button>
          )}
        </div>
        <ErrorLine error={setDesk.error ?? kill.error} />

        {(handoff.data ?? []).map((h) => <HandoffCard key={h.request_id} h={h} onDone={() => void handoff.refetch()} />)}

        <figure className="overflow-hidden rounded-xl border border-line bg-code">
          {latest ? (
            <button type="button" className="block w-full" onClick={() => setZoom(true)} aria-label={t("ui.enlarge")}>
              <img src={latest.url} alt={t("ui.latestScreenshot")} className="max-h-[42vh] w-full object-contain" />
            </button>
          ) : (
            <div className="grid aspect-video place-items-center p-6 text-center text-sm text-[#9db0a6]">
              <div><Icon name="monitor" size={28} className="mx-auto mb-2 opacity-60" />{shots.isPending ? t("common.loading") : t("ui.noScreenshot")}</div>
            </div>
          )}
          {latest && <figcaption className="flex justify-between px-3 py-1.5 text-xs text-[#9db0a6]"><span className="truncate">{latest.tool}</span><span>{fmtAgo(latest.ts)}</span></figcaption>}
        </figure>
        {zoom && latest && (
          <div className="fixed inset-0 z-50 grid place-items-center bg-black/80 p-4" role="dialog" aria-label={t("ui.latestScreenshot")} onClick={() => setZoom(false)}>
            <img src={latest.url} alt={t("ui.latestScreenshot")} className="max-h-full max-w-full rounded-lg" />
          </div>
        )}

        <section aria-labelledby="act-h">
          <div className="mb-1 flex items-center justify-between">
            <h3 id="act-h" className="muted text-xs font-semibold uppercase tracking-wider">{t("ui.activity")}</h3>
            {items.length > 0 && <button type="button" className="btn-ghost text-xs" onClick={clear}>{t("ui.clear")}</button>}
          </div>
          {items.length === 0 ? <p className="muted text-sm">{t("ui.noActivity")}</p> : (
            <ol className="space-y-1" aria-live="polite">
              {items.slice(0, 60).map((a) => (
                <li key={a.key} className="flex items-start gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-[var(--hover)]">
                  <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${a.status === "running" ? "live-dot" : a.status === "done" || a.status === "completed" ? "bg-[var(--ok)]" : a.status === "error" || a.status === "denied" ? "bg-[var(--danger)]" : "bg-[var(--muted)]"}`} aria-hidden="true" />
                  <div className="min-w-0 flex-1">
                    <div className="flex gap-2"><code className={`text-xs ${CONTROL_TOOL.test(a.tool) ? "accent-text" : ""}`}>{a.tool}</code><span className="muted ml-auto text-[11px]">{fmtAgo(a.ts)}</span></div>
                    {a.detail && <p className="muted line-clamp-2 break-all text-xs">{a.detail}</p>}
                  </div>
                </li>
              ))}
            </ol>
          )}
        </section>

        {(shots.data?.length ?? 0) > 1 && (
          <section aria-labelledby="shots-h">
            <h3 id="shots-h" className="muted mb-1 text-xs font-semibold uppercase tracking-wider">{t("ui.recentScreens")}</h3>
            <div className="grid grid-cols-3 gap-1.5">
              {shots.data!.slice(1, 10).map((s) => (
                <a key={s.path} href={s.url} target="_blank" rel="noopener noreferrer" className="overflow-hidden rounded-lg border border-line">
                  <img src={s.url} alt={s.name} className="aspect-video w-full object-cover" loading="lazy" />
                </a>
              ))}
            </div>
          </section>
        )}
      </div>
    </div>
  );
}

function HandoffCard({ h, onDone }: { h: { request_id: string; kind: string; prompt: string; secret: boolean }; onDone: () => void }) {
  const { t } = useTranslation();
  const ref = useRef<HTMLInputElement>(null);
  const [err, setErr] = useState("");
  const submit = async () => {
    const el = ref.current;
    if (!el) return;
    const v = el.value;
    el.value = "";
    try { await api.handoff.submit(h.request_id, v); onDone(); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
  };
  return (
    <form className="card space-y-2 !border-[var(--warn)] !p-3" autoComplete="off" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
      <p className="flex items-center gap-1.5 text-sm font-semibold"><Icon name="hand" size={15} />{t("ui.handoffTitle")}</p>
      <p className="text-sm">{h.prompt}</p>
      <label className="sr-only" htmlFor={`ho-${h.request_id}`}>{h.prompt}</label>
      <input id={`ho-${h.request_id}`} ref={ref} className="input" type={h.secret ? "password" : "text"} autoComplete={h.secret ? "new-password" : "off"} spellCheck={false} />
      <div className="flex gap-2">
        <button type="submit" className="btn-primary btn-sm">{t("ui.handoffSend")}</button>
        <button type="button" className="btn btn-sm" onClick={() => void api.handoff.cancel(h.request_id).then(onDone)}>{t("common.cancel")}</button>
      </div>
      {err && <p role="alert" className="text-xs text-danger">{err}</p>}
    </form>
  );
}
