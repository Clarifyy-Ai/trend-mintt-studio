/** Memory, Routines, Connectors (live on legacy endpoints) + shell screens for §7.1 resources not built yet. */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api } from "../api/adapter";
import type { V1Item } from "../api/types";
import { Empty, ErrorLine, Loading, NotAvailable, Screen, StatusPill, fmtUsd, fmtWhen } from "../components/common";

export function Memory() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const m = useQuery({ queryKey: ["memory", q], queryFn: () => api.memory.list(q) });
  const refresh = () => qc.invalidateQueries({ queryKey: ["memory"] });
  const add = useMutation({ mutationFn: (text: string) => api.memory.add(text), onSuccess: refresh });
  const upd = useMutation({ mutationFn: ({ id, pinned }: { id: string | number; pinned: boolean }) => api.memory.update(id, { pinned }), onSuccess: refresh });
  const del = useMutation({ mutationFn: api.memory.remove, onSuccess: refresh });
  const toggle = useMutation({ mutationFn: api.memory.setEnabled, onSuccess: refresh });
  return (
    <Screen title={t("memory.title")} actions={m.data && <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={m.data.enabled} onChange={(e) => toggle.mutate(e.target.checked)} />{t("memory.enabled")}</label>}>
      <form className="card mb-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); const f = e.currentTarget; const v = String(new FormData(f).get("text") ?? "").trim(); if (v) { add.mutate(v); f.reset(); } }}>
        <label htmlFor="mem-add" className="sr-only">{t("memory.add")}</label>
        <input id="mem-add" name="text" className="input" placeholder={t("memory.add")} />
        <button type="submit" className="btn-primary">{t("common.add")}</button>
      </form>
      <label htmlFor="mem-q" className="sr-only">{t("common.search")}</label>
      <input id="mem-q" type="search" className="input mb-3" placeholder={t("common.search")} value={q} onChange={(e) => setQ(e.target.value)} />
      <ErrorLine error={m.error ?? add.error ?? del.error} />
      {m.isLoading && <Loading />}
      {m.data?.memories.length === 0 && <Empty>{t("memory.empty")}</Empty>}
      <ul className="space-y-2">
        {m.data?.memories.map((x) => (
          <li key={x.id} className="card flex flex-wrap items-center gap-2">
            <span className="badge">{x.category}</span>
            <span className="min-w-0 flex-1">{x.text}</span>
            <button type="button" className="btn btn-sm" aria-pressed={!!x.pinned} onClick={() => upd.mutate({ id: x.id, pinned: !x.pinned })}>{x.pinned ? t("memory.unpin") : t("memory.pin")}</button>
            <button type="button" className="btn-danger btn-sm" onClick={() => { if (window.confirm(t("common.confirmDelete"))) del.mutate(x.id); }}>{t("common.delete")}</button>
          </li>
        ))}
      </ul>
    </Screen>
  );
}

export function Routines() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const r = useQuery({ queryKey: ["routines"], queryFn: api.routines.list });
  const refresh = () => qc.invalidateQueries({ queryKey: ["routines"] });
  const create = useMutation({ mutationFn: api.routines.create, onSuccess: refresh });
  const upd = useMutation({ mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) => api.routines.update(id, { enabled }), onSuccess: refresh });
  const del = useMutation({ mutationFn: api.routines.remove, onSuccess: refresh });
  const run = useMutation({ mutationFn: api.routines.run, onSuccess: refresh });
  return (
    <Screen title={t("routines.title")}>
      <form className="card mb-4 grid gap-2 md:grid-cols-2" onSubmit={(e) => {
        e.preventDefault();
        const form = e.currentTarget;
        const f = new FormData(form);
        create.mutate({ name: String(f.get("name")), prompt: String(f.get("prompt")), schedule: String(f.get("schedule")), max_cost_usd: Number(f.get("max") || 0), enabled: true }, { onSuccess: () => form.reset() });
      }}>
        <label className="text-sm">{t("routines.name")}<input name="name" required className="input mt-1" /></label>
        <label className="text-sm">{t("routines.schedule")}<input name="schedule" required className="input mt-1" /></label>
        <label className="text-sm md:col-span-2">{t("routines.prompt")}<textarea name="prompt" required rows={2} className="input mt-1" /></label>
        <label className="text-sm">{t("routines.maxCost")}<input name="max" inputMode="decimal" className="input mt-1" defaultValue="0" /></label>
        <div className="flex items-end"><button type="submit" className="btn-primary" disabled={create.isPending}>{t("common.add")}</button></div>
      </form>
      <ErrorLine error={r.error ?? create.error ?? run.error ?? del.error} />
      {r.isLoading && <Loading />}
      {r.data?.length === 0 && <Empty>{t("routines.empty")}</Empty>}
      <ul className="space-y-2">
        {r.data?.map((s) => (
          <li key={s.id} className="card">
            <div className="flex flex-wrap items-center gap-2">
              <b className="flex-1">{s.name}</b>
              <span className="muted text-xs">{s.schedule} · {t("routines.next")}: {fmtWhen(s.next_run)} · {fmtUsd(s.max_cost_usd ?? 0, 2)}</span>
              <label className="flex items-center gap-1 text-sm"><input type="checkbox" checked={s.enabled} onChange={(e) => upd.mutate({ id: s.id, enabled: e.target.checked })} />{t("common.enabled")}</label>
              <button type="button" className="btn btn-sm" onClick={() => run.mutate(s.id)}>{t("routines.runNow")}</button>
              <button type="button" className="btn-danger btn-sm" onClick={() => { if (window.confirm(t("common.confirmDelete"))) del.mutate(s.id); }}>{t("common.delete")}</button>
            </div>
            <p className="muted mt-1 text-sm">{s.prompt}</p>
          </li>
        ))}
      </ul>
    </Screen>
  );
}

function V1List({ path, description }: { path: string; description: string }) {
  const { t } = useTranslation();
  const q = useQuery({ queryKey: ["v1", path], queryFn: () => api.v1.list(path), retry: false });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorLine error={q.error} />;
  if (q.data === null || q.data === undefined) return <NotAvailable path={`/api/v1${path}`} description={description} />;
  if (!q.data.length) return <Empty>{t("common.empty")}</Empty>;
  return (
    <ul className="space-y-2">
      {q.data.map((x: V1Item) => (
        <li key={x.id} className="card flex items-center gap-2"><span className="flex-1">{x.name ?? x.title ?? x.id}</span>{x.status && <StatusPill status={x.status} />}</li>
      ))}
    </ul>
  );
}

export function Connectors() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const c = useQuery({ queryKey: ["connectors"], queryFn: api.connectors.list });
  const refresh = () => qc.invalidateQueries({ queryKey: ["connectors"] });
  const en = useMutation({ mutationFn: ({ name, enabled }: { name: string; enabled: boolean }) => api.connectors.setEnabled(name, enabled), onSuccess: refresh });
  const del = useMutation({ mutationFn: api.connectors.remove, onSuccess: refresh });
  const [res, setRes] = useState<Record<string, string>>({});
  return (
    <Screen title={t("connectors.title")}>
      <h2 className="mb-2 font-semibold">{t("connectors.connected")}</h2>
      <ErrorLine error={c.error ?? en.error ?? del.error} />
      {c.isLoading && <Loading />}
      {c.data?.length === 0 && <Empty>{t("connectors.empty")}</Empty>}
      <ul className="mb-6 space-y-2">
        {c.data?.map((x) => {
          const secrets = x.type === "stdio" ? (x.env ?? []).map((e) => `${e.var}: ${e.set ? t("connectors.secretSet") : t("connectors.secretMissing")}`) : x.token ? [`token: ${x.token.set ? t("connectors.secretSet") : t("connectors.secretMissing")}`] : [];
          return (
            <li key={x.name} className="card">
              <div className="flex flex-wrap items-center gap-2">
                <b className="flex-1">{x.name} <span className="muted text-xs font-normal">{x.type} · {x.type === "stdio" ? [x.command, ...(x.args ?? [])].join(" ") : x.url}</span></b>
                <label className="flex items-center gap-1 text-sm"><input type="checkbox" checked={!!x.enabled} onChange={(e) => en.mutate({ name: x.name, enabled: e.target.checked })} />{t("common.enabled")}</label>
                <button type="button" className="btn btn-sm" onClick={async () => { try { const r = await api.connectors.test(x.name); setRes((p) => ({ ...p, [x.name]: String(r.detail ?? r.message ?? (r.ok ? "OK" : "")) })); } catch (e) { setRes((p) => ({ ...p, [x.name]: e instanceof Error ? e.message : String(e) })); } }}>{t("common.test")}</button>
                <button type="button" className="btn-danger btn-sm" onClick={() => { if (window.confirm(t("common.confirmDelete"))) del.mutate(x.name); }}>{t("common.delete")}</button>
              </div>
              {secrets.length > 0 && <p className="muted mt-1 text-xs">{secrets.join(" · ")}</p>}
              {res[x.name] && <p role="status" className="mt-1 text-sm">{res[x.name]}</p>}
            </li>
          );
        })}
      </ul>
      <h2 className="mb-2 font-semibold">{t("connectors.catalog")}</h2>
      <V1List path="/connectors/catalog" description={t("shell.catalog")} />
    </Screen>
  );
}

/** Routed shell for a §7.1 resource whose backend is not in this build: real typed call, honest empty state. */
export function Shell({ titleKey, path, descKey }: { titleKey: string; path: string; descKey: string }) {
  const { t } = useTranslation();
  return (
    <Screen title={t(titleKey)}>
      <V1List path={path} description={t(descKey)} />
    </Screen>
  );
}
