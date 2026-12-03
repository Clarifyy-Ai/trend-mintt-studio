/** Settings, Usage/Budgets, Diagnostics, Updates. */
import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api } from "../api/adapter";
import type { BudgetRow, DiagRow } from "../api/types";
import { ErrorLine, Loading, Screen, fmtInr, fmtUsd, fmtWhen } from "../components/common";

export function Settings() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const s = useQuery({ queryKey: ["settings"], queryFn: api.settings.get });
  const [msg, setMsg] = useState("");
  const save = useMutation({ mutationFn: api.settings.save, onSuccess: (v) => { qc.setQueryData(["settings"], v); setMsg(t("common.saved")); } });

  const onGeneral = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    save.mutate({ settings: {
      TMI_PROVIDER_MODE: String(f.get("mode") ?? "mock"),
      TMI_OLLAMA_MODEL: String(f.get("ollama_model") ?? ""),
      TMI_OLLAMA_FALLBACK: f.get("ollama_fallback") ? "1" : "0",
      TMI_CHAT_PROVIDER: String(f.get("chat_provider") ?? "openai"),
      TMI_OPENAI_MODEL: String(f.get("openai_model") ?? ""),
      TMI_GEMINI_MODEL: String(f.get("gemini_model") ?? ""),
      TMI_SUPABASE_URL: String(f.get("supabase_url") ?? ""),
      TMI_SUPABASE_MODE: String(f.get("supabase_mode") ?? "off"),
    } });
  };
  // Keys are write-only: read the password fields once, send, then wipe the form. Nothing is kept in state.
  const onKeys = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    const keys: Record<string, string> = {};
    new FormData(form).forEach((v, k) => { const val = String(v).trim(); if (val) keys[k] = val; });
    form.reset();
    if (Object.keys(keys).length) save.mutate({ keys });
  };

  return (
    <Screen title={t("settings.title")}>
      {s.isLoading && <Loading />}
      <ErrorLine error={s.error ?? save.error} />
      {msg && <p role="status" className="mb-2 text-sm text-accent">{msg}</p>}
      {s.data && (
        <div className="grid gap-4 md:grid-cols-2">
          <form className="card space-y-3" onSubmit={onGeneral} aria-labelledby="set-general">
            <h2 id="set-general" className="font-semibold">{t("settings.general")}</h2>
            <div>
              <label htmlFor="mode" className="text-sm">{t("settings.mode")}</label>
              <select id="mode" name="mode" className="input mt-1" defaultValue={s.data.provider_mode}>
                <option value="mock">{t("settings.mock")}</option>
                <option value="live">{t("settings.live")}</option>
              </select>
            </div>
            <div>
              <label htmlFor="chat_provider" className="text-sm">Chat provider</label>
              <select id="chat_provider" name="chat_provider" className="input mt-1" defaultValue={s.data.chat_provider ?? "openai"}>
                <option value="openai">OpenAI — you pay OpenAI</option>
                <option value="gemini">Google Gemini — you pay Google</option>
              </select>
            </div>
            <div>
              <label htmlFor="openai_model" className="text-sm">OpenAI model</label>
              <input id="openai_model" name="openai_model" className="input mt-1 font-mono" defaultValue={s.data.models?.openai_chat ?? ""} />
            </div>
            <div>
              <label htmlFor="gemini_model" className="text-sm">Gemini model</label>
              <input id="gemini_model" name="gemini_model" className="input mt-1 font-mono" defaultValue={s.data.models?.gemini_chat ?? ""} />
            </div>
            <div>
              <label htmlFor="supabase_mode" className="text-sm">Supabase</label>
              <select id="supabase_mode" name="supabase_mode" className="input mt-1" defaultValue={s.data.supabase_mode ?? "off"}>
                <option value="off">Off — SQLite only</option>
                <option value="sync">Sync JSON records, SQLite stays</option>
                <option value="primary">Read Supabase first, fall back to SQLite</option>
              </select>
              <input id="supabase_url" name="supabase_url" className="input mt-1" placeholder="https://your-project.supabase.co" defaultValue={s.data.supabase_url ?? ""} />
            </div>
            <div>
              <label htmlFor="ollama_model" className="text-sm">{t("settings.ollamaModel")}</label>
              <input id="ollama_model" name="ollama_model" className="input mt-1" defaultValue={s.data.ollama_model ?? ""} />
            </div>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="ollama_fallback" defaultChecked={!!s.data.ollama_fallback} /> {t("settings.ollamaFallback")}</label>
            <p className="muted text-sm">{t("settings.budget")}: {fmtUsd(s.data.budget_usd, 2)}{s.data.budget_inr ? ` · ${fmtInr(s.data.budget_inr)}` : ""}</p>
            {s.data.data_dir && <p className="muted break-all text-xs">{t("settings.dataDir")}: {s.data.data_dir}</p>}
            <button type="submit" className="btn-primary" disabled={save.isPending}>{t("common.save")}</button>
          </form>
          <form className="card space-y-2" onSubmit={onKeys} autoComplete="off" aria-labelledby="set-keys">
            <h2 id="set-keys" className="font-semibold">{t("settings.keys")}</h2>
            <p className="muted text-xs">{t("settings.keysHint")}</p>
            {Object.entries(s.data.keys).map(([name, k]) => (
              <div key={name} className="flex flex-wrap items-center gap-2">
                <span className="w-48 font-mono text-xs">{name}</span>
                <span className={`badge ${k.set ? "text-accent" : "muted"}`}>{k.set ? t("settings.keySet") : t("settings.keyUnset")}</span>
                <label className="sr-only" htmlFor={`key-${name}`}>{t("settings.newValue", { name })}</label>
                <input id={`key-${name}`} name={name} type="password" className="input min-w-[140px] flex-1 font-mono" autoComplete="new-password" spellCheck={false} placeholder={k.set ? t("settings.replace") : ""} />
              </div>
            ))}
            <button type="submit" className="btn-primary" disabled={save.isPending}>{t("common.save")}</button>
          </form>
        </div>
      )}
    </Screen>
  );
}

function BudgetTable({ title, rows }: { title: string; rows: Record<string, BudgetRow> }) {
  const { t } = useTranslation();
  const entries = Object.entries(rows);
  if (!entries.length) return null;
  return (
    <div className="card overflow-x-auto">
      <h2 className="mb-2 font-semibold">{title}</h2>
      <table className="table-tm">
        <thead><tr><th>{t("usage.level")}</th><th>{t("usage.limit")}</th><th>{t("usage.spent")}</th><th>{t("usage.remaining")}</th></tr></thead>
        <tbody>
          {entries.map(([k, r]) => {
            const pct = r.limit_usd ? Math.min(100, Math.round((100 * r.spent_usd) / r.limit_usd)) : 0;
            return (
              <tr key={k}>
                <td>{k}</td>
                <td>{r.limit_usd === null ? t("common.none") : fmtUsd(r.limit_usd, 2)}</td>
                <td>{fmtUsd(r.spent_usd)}{r.spent_inr !== undefined && <span className="muted"> · {fmtInr(r.spent_inr)}</span>}
                  {r.limit_usd ? <div className="progress mt-1" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label={k}><div style={{ width: `${pct}%` }} /></div> : null}
                </td>
                <td>{r.remaining_usd === null ? "–" : fmtUsd(r.remaining_usd, 2)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

const numOrNull = (v: FormDataEntryValue | null): number | null => { const s = String(v ?? "").trim(); return s === "" ? null : Number(s); };

export function Usage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const b = useQuery({ queryKey: ["budgets"], queryFn: api.budgets.get });
  const v = useQuery({ queryKey: ["voicePrivacy"], queryFn: api.voicePrivacy.get });
  const saveB = useMutation({ mutationFn: api.budgets.save, onSuccess: (d) => qc.setQueryData(["budgets"], d) });
  const saveV = useMutation({ mutationFn: api.voicePrivacy.save, onSuccess: (d) => qc.setQueryData(["voicePrivacy"], d) });
  const limits = (b.data?.limits ?? {}) as Record<string, number | null | undefined>;
  return (
    <Screen title={t("usage.title")}>
      {b.isLoading && <Loading />}
      <ErrorLine error={b.error ?? saveB.error ?? saveV.error} />
      {b.data && (
        <div className="space-y-4">
          <BudgetTable title={t("usage.application")} rows={{ [t("usage.application")]: b.data.application }} />
          <BudgetTable title={t("usage.provider")} rows={b.data.provider} />
          <BudgetTable title={t("usage.episode")} rows={b.data.episode} />
          <BudgetTable title={t("usage.project")} rows={b.data.project} />
          <BudgetTable title={t("usage.task")} rows={b.data.task} />
          <form className="card grid gap-3 md:grid-cols-3" onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            saveB.mutate({ ...limits, application_usd: numOrNull(f.get("application_usd")), episode_default_inr: numOrNull(f.get("episode_default_inr")), task_default_usd: numOrNull(f.get("task_default_usd")) });
          }}>
            <h2 className="font-semibold md:col-span-3">{t("usage.limits")}</h2>
            <label className="text-sm">{t("usage.appLimit")}<input name="application_usd" inputMode="decimal" className="input mt-1" defaultValue={limits.application_usd ?? ""} /></label>
            <label className="text-sm">{t("usage.episodeLimit")}<input name="episode_default_inr" inputMode="decimal" className="input mt-1" defaultValue={limits.episode_default_inr ?? ""} /></label>
            <label className="text-sm">{t("usage.taskLimit")}<input name="task_default_usd" inputMode="decimal" className="input mt-1" defaultValue={limits.task_default_usd ?? ""} /></label>
            <div><button type="submit" className="btn-primary" disabled={saveB.isPending}>{t("common.save")}</button></div>
          </form>
        </div>
      )}
      {v.data && (
        <form className="card mt-4 space-y-3" onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          saveV.mutate({ keep_recordings_days: Number(f.get("keep") ?? 0), prefer_local: !!f.get("prefer_local") });
        }}>
          <h2 className="font-semibold">{t("usage.voice")}</h2>
          <label className="block text-sm">{t("usage.keepDays")}<input name="keep" type="number" min={0} className="input mt-1 max-w-[160px]" defaultValue={v.data.keep_recordings_days} /></label>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="prefer_local" defaultChecked={v.data.prefer_local} />{t("usage.preferLocal")} ({v.data.local_available ? t("usage.localAvailable") : t("usage.localMissing")})</label>
          <button type="submit" className="btn-primary" disabled={saveV.isPending}>{t("common.save")}</button>
        </form>
      )}
    </Screen>
  );
}

function DiagCard({ row, onTest }: { row: DiagRow; onTest: () => Promise<Record<string, unknown>> }) {
  const { t } = useTranslation();
  const [res, setRes] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const yn = (b: unknown) => (b ? t("common.yes") : t("common.no"));
  return (
    <li className="card">
      <div className="flex items-center gap-2"><b className="flex-1">{String(row.name ?? row.id ?? "")}</b>
        <button type="button" className="btn btn-sm" disabled={busy} onClick={async () => { setBusy(true); try { const r = await onTest(); setRes(String(r.detail ?? r.message ?? (r.ok ? "OK" : JSON.stringify(r)))); } catch (e) { setRes(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); } }}>{t("common.test")}</button>
      </div>
      <p className="muted text-sm">{t("common.enabled")}: {yn(row.enabled)} · {t("diag.runtime")}: {String(row.runtime ?? "–")} ({yn(row.runtime_available)}) · {t("diag.auth")}: {String(row.auth ?? "–")}</p>
      <p className="muted text-sm">{t("diag.lastOk")}: {fmtWhen(row.last_ok as string | null)}{row.last_error ? ` · ${t("diag.lastError")}: ${row.last_error}` : ""}</p>
      {res && <p className="mt-1 text-sm" role="status">{t("diag.testResult")}: {res}</p>}
    </li>
  );
}

export function Diagnostics() {
  const { t } = useTranslation();
  const d = useQuery({ queryKey: ["diagnostics"], queryFn: api.diagnostics.get });
  return (
    <Screen title={t("diag.title")} actions={<button type="button" className="btn" onClick={() => void d.refetch()}>{t("common.refresh")}</button>}>
      {d.isLoading && <Loading />}
      <ErrorLine error={d.error} />
      {d.data && (
        <div className="space-y-4">
          <div className="card overflow-x-auto">
            <h2 className="mb-2 font-semibold">{t("diag.ports")}</h2>
            <table className="table-tm"><thead><tr><th>{t("diag.port")}</th><th>{t("diag.service")}</th><th>{t("common.status")}</th><th /></tr></thead>
              <tbody>{d.data.ports.map((p) => <tr key={p.port}><td>{p.port}</td><td>{p.service}</td><td>{p.in_use ? t("diag.inUse") : t("diag.free")}</td><td className="muted">{p.note}</td></tr>)}</tbody></table>
          </div>
          <h2 className="font-semibold">{t("diag.providers")}</h2>
          <ul className="grid gap-2 md:grid-cols-2">{d.data.providers.map((p, i) => <DiagCard key={String(p.id ?? i)} row={p} onTest={() => api.diagnostics.testProvider(String(p.id ?? p.name))} />)}</ul>
          <h2 className="font-semibold">{t("diag.connectors")}</h2>
          <ul className="grid gap-2 md:grid-cols-2">{d.data.connectors.map((c, i) => <DiagCard key={String(c.name ?? i)} row={c} onTest={() => api.diagnostics.testConnector(String(c.name ?? c.id))} />)}</ul>
        </div>
      )}
    </Screen>
  );
}

export function Updates() {
  const { t } = useTranslation();
  const u = useQuery({ queryKey: ["updates"], queryFn: api.updates.check, enabled: false });
  const download = useMutation({ mutationFn: () => api.updates.download() });
  const launch = useMutation({ mutationFn: (file: string) => api.updates.launch(file) });
  const newer = u.data?.available && u.data.file;
  const fromGitHub = u.data?.source === "github";
  return (
    <Screen title={t("updates.title")}>
      <div className="card space-y-3">
        <button type="button" className="btn-primary" onClick={() => void u.refetch()} disabled={u.isFetching}>{t("updates.check")}</button>
        <ErrorLine error={u.error ?? download.error ?? launch.error} />
        {u.data && (
          <div role="status">
            <p>{t("updates.current")}: <b>{u.data.current}</b></p>
            <p className="muted">{u.data.offline ? t("updates.offline") : u.data.configured ? u.data.message : t("updates.notConfigured")}</p>
            {u.data.html_url && <p className="text-sm"><a href={u.data.html_url}>{u.data.html_url}</a></p>}
            {newer && fromGitHub && <button type="button" className="btn mt-2" onClick={() => download.mutate()} disabled={download.isPending}>{t("updates.download", { version: u.data.latest })}</button>}
            {newer && !fromGitHub && <button type="button" className="btn mt-2" onClick={() => launch.mutate(u.data!.file!)}>{t("updates.install", { version: u.data.latest })}</button>}
            {download.data && <button type="button" className="btn mt-2" onClick={() => launch.mutate(download.data.file)}>{t("updates.install", { version: u.data?.latest })}</button>}
            {launch.data && <p className="muted mt-1 text-sm">{String(launch.data.message ?? launch.data.launched ?? "")}</p>}
          </div>
        )}
      </div>
    </Screen>
  );
}
