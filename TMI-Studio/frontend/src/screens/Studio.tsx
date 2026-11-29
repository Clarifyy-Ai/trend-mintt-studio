/** Code workspace diffs, Documentary episode board + timeline editor (port of timeline.js). */
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api } from "../api/adapter";
import type { TimelineDoc, TimelineOp } from "../api/types";
import { DiffView } from "../components/cards";
import { Empty, ErrorLine, Loading, Screen, StatusPill } from "../components/common";

export function Code() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const ws = useQuery({ queryKey: ["code", "ws"], queryFn: api.code.workspace });
  const edits = useQuery({ queryKey: ["code", "edits"], queryFn: api.code.edits, refetchInterval: 3000, retry: false });
  const [root, setRoot] = useState("");
  const [note, setNote] = useState("");
  const refresh = () => qc.invalidateQueries({ queryKey: ["code"] });
  const open = useMutation({ mutationFn: () => api.code.open(root), onSuccess: refresh });
  const decide = useMutation({ mutationFn: ({ id, d }: { id: string; d: "accept" | "reject" }) => api.code.decide(id, d), onSettled: refresh });
  const undo = useMutation({ mutationFn: api.code.undo, onSuccess: (r) => { setNote(r.files.join(", ")); void refresh(); } });
  const pending = (edits.data ?? []).filter((e) => e.status === "pending");
  const wsRoot = String((ws.data as { root?: string } | undefined)?.root ?? "");
  return (
    <Screen title={t("code.title")}>
      <form className="card mb-4 flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); open.mutate(); }}>
        <label className="flex-1 text-sm">{t("code.root")}<input className="input mt-1 font-mono" value={root} placeholder={wsRoot} onChange={(e) => setRoot(e.target.value)} /></label>
        <button type="submit" className="btn-primary" disabled={!root.trim()}>{t("code.open")}</button>
        <button type="button" className="btn" onClick={() => undo.mutate()}>{t("code.undo")}</button>
      </form>
      <ErrorLine error={open.error ?? decide.error ?? undo.error} />
      {note && <p role="status" className="muted mb-2 text-sm">{note}</p>}
      <h2 className="mb-2 font-semibold">{t("code.edits")}</h2>
      {edits.isLoading && <Loading />}
      {edits.data && pending.length === 0 && <Empty>{t("code.noEdits")}</Empty>}
      {pending.map((e) => (
        <div key={e.id} className="card mb-3">
          <div className="flex flex-wrap items-center gap-2">
            <b className="flex-1 break-all font-mono text-sm">{e.path}</b>
            {e.is_new && <span className="badge">{t("code.newFile")}</span>}
            <StatusPill status={e.status} />
          </div>
          {e.note && <p className="muted text-sm">{e.note}</p>}
          <DiffView diff={e.diff} />
          <div className="flex gap-2">
            <button type="button" className="btn" onClick={() => decide.mutate({ id: e.id, d: "reject" })}>{t("code.reject")}</button>
            <button type="button" className="btn-primary" onClick={() => decide.mutate({ id: e.id, d: "accept" })}>{t("code.accept")}</button>
          </div>
        </div>
      ))}
    </Screen>
  );
}

function EpisodeBoard() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const p = useQuery({ queryKey: ["projects"], queryFn: api.projects.list });
  const open = useMutation({ mutationFn: api.projects.open, onSuccess: () => qc.invalidateQueries({ queryKey: ["projects"] }) });
  return (
    <section aria-labelledby="eps" className="mb-6">
      <h2 id="eps" className="mb-2 font-semibold">{t("doc.episodes")}</h2>
      <ErrorLine error={p.error} />
      {p.data && p.data.projects.length === 0 && <Empty>{t("doc.noEpisodes")}</Empty>}
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {p.data?.projects.map((e) => (
          <div key={e.id} className={`card ${p.data?.active === e.id ? "ring-1 ring-accent" : ""}`}>
            <div className="break-all font-mono text-sm font-semibold">{e.id}</div>
            <div className="muted text-xs">{e.archived ? t("doc.archived") : p.data?.active === e.id ? t("doc.active") : ""}</div>
            <button type="button" className="btn btn-sm mt-2" onClick={() => open.mutate(e.id)} disabled={p.data?.active === e.id}>{t("doc.openEpisode")}</button>
          </div>
        ))}
      </div>
    </section>
  );
}

const fmtS = (n: number) => n.toFixed(1);

function TimelineEditor() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const meta = useQuery({ queryKey: ["timelines"], queryFn: api.timelines.meta });
  const media = useQuery({ queryKey: ["media", "av"], queryFn: () => api.media.list(300).then((m) => m.filter((x) => x.kind === "video" || x.kind === "audio")) });
  const [tid, setTid] = useState<string>("");
  const [doc, setDoc] = useState<TimelineDoc | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [job, setJob] = useState<string>("");
  const [jobMsg, setJobMsg] = useState("");

  useEffect(() => { if (!tid && meta.data?.timelines[0]) setTid(meta.data.timelines[0].id); }, [meta.data, tid]);
  useEffect(() => { if (tid) api.timelines.get(tid).then(setDoc, setErr); }, [tid]);
  useEffect(() => {
    if (!job) return;
    let stop = false;
    const tick = async () => {
      if (stop) return;
      try {
        const j = await api.timelines.job(job);
        setJobMsg(`${j.progress_message ?? j.status}${j.progress_total ? ` (${j.progress_done}/${j.progress_total})` : ""}`);
        if (["done", "error", "failed", "cancelled", "interrupted"].includes(j.status)) {
          setJob("");
          setJobMsg(j.status === "done" ? t("doc.renderDone") : `${j.status}${j.error ? `: ${j.error}` : ""}`);
          void qc.invalidateQueries({ queryKey: ["media"] });
          return;
        }
      } catch (e) { setErr(e); setJob(""); return; }
      setTimeout(() => void tick(), 1000);
    };
    void tick();
    return () => { stop = true; };
  }, [job, qc, t]);

  const op = async (o: TimelineOp) => {
    if (!doc) return;
    setErr(null);
    try { setDoc({ ...doc, ...(await api.timelines.op(doc.id, o)) }); void qc.invalidateQueries({ queryKey: ["timelines"] }); } catch (e) { setErr(e); }
  };
  const hist = async (k: "undo" | "redo") => { if (doc) try { setDoc({ ...doc, ...(await api.timelines[k](doc.id)) }); } catch (e) { setErr(e); } };
  const create = async () => { try { const d = await api.timelines.create(`Timeline ${new Date().toLocaleString()}`); await qc.invalidateQueries({ queryKey: ["timelines"] }); setTid(d.id); } catch (e) { setErr(e); } };
  const upload = async (f: File | undefined) => { if (!f) return; try { await api.timelines.upload(f); await qc.invalidateQueries({ queryKey: ["media"] }); } catch (e) { setErr(e); } };

  if (meta.isLoading) return <Loading />;
  const st = doc?.state;
  const total = Math.max(doc?.duration ?? 0, 0.001);
  return (
    <section aria-labelledby="tl" className="space-y-3">
      <h2 id="tl" className="font-semibold">{t("doc.timeline")}</h2>
      <div className="card flex flex-wrap items-end gap-2">
        <label className="text-sm">{t("doc.pick")}
          <select className="input mt-1" value={tid} onChange={(e) => setTid(e.target.value)}>
            {meta.data?.timelines.map((x) => <option key={x.id} value={x.id}>{x.name} ({x.clips})</option>)}
          </select>
        </label>
        <button type="button" className="btn" onClick={() => void create()}>＋ {t("doc.newTimeline")}</button>
        {st && <label className="text-sm">{t("doc.name")}<input key={doc!.id} className="input mt-1" defaultValue={st.name} onBlur={(e) => e.target.value !== st.name && void op({ op: "rename", name: e.target.value })} /></label>}
        <button type="button" className="btn" disabled={!doc?.can_undo} onClick={() => void hist("undo")}>↶ {t("doc.undo")}</button>
        <button type="button" className="btn" disabled={!doc?.can_redo} onClick={() => void hist("redo")}>↷ {t("doc.redo")}</button>
        <span className="muted ml-auto text-sm">{t("doc.total", { s: fmtS(doc?.duration ?? 0) })}</span>
      </div>
      <ErrorLine error={err} />
      {st && (
        <>
          <div className="card" aria-label={t("doc.clips")}>
            <div className="flex h-14 w-full overflow-hidden rounded-lg border border-line" role="list">
              {st.clips.map((c, i) => (
                <div role="listitem" key={c.id} className="flex items-center justify-center truncate border-r border-line bg-glass px-1 text-xs"
                  style={{ width: `${(100 * (c.out - c.in)) / total}%` }} title={`${c.path} ${fmtS(c.in)}–${fmtS(c.out)}`}>
                  {i + 1}. {c.path.split("/").pop()}{st.transitions[i] ? ` ⟩ ${st.transitions[i]!.type}` : ""}
                </div>
              ))}
              {!st.clips.length && <div className="muted m-auto text-sm">{t("doc.noClips")}</div>}
            </div>
          </div>
          <div className="grid gap-3 lg:grid-cols-[1fr_1.4fr]">
            <div className="card">
              <div className="mb-2 flex items-center gap-2"><h3 className="flex-1 font-semibold">{t("doc.mediaBin")}</h3>
                <label className="btn btn-sm cursor-pointer">{t("doc.upload")}<input type="file" accept="video/*,audio/*" className="sr-only" onChange={(e) => { void upload(e.target.files?.[0]); e.target.value = ""; }} /></label>
              </div>
              <ul className="max-h-80 space-y-1 overflow-y-auto">
                {media.data?.map((m) => (
                  <li key={m.path} className="flex items-center gap-2 text-sm">
                    <span className="flex-1 truncate" title={m.path}>{m.kind === "audio" ? "♪" : "▶"} {m.name}</span>
                    {m.kind === "video"
                      ? <button type="button" className="btn btn-sm" onClick={() => void op({ op: "add_clip", path: m.path })} aria-label={`${t("doc.addClip")}: ${m.name}`}>{t("doc.addClip")}</button>
                      : <button type="button" className="btn btn-sm" onClick={() => void op({ op: "set_music", path: m.path, license: "", duck_db: -12 })} aria-label={`${t("doc.music")}: ${m.name}`}>{t("doc.music")}</button>}
                  </li>
                ))}
              </ul>
            </div>
            <div className="card space-y-2">
              <h3 className="font-semibold">{t("doc.clips")}</h3>
              {!st.clips.length && <Empty>{t("doc.noClips")}</Empty>}
              {st.clips.map((c, i) => (
                <div key={c.id} className="rounded-lg border border-line p-2">
                  <div className="flex flex-wrap items-center gap-1 text-sm">
                    <span className="flex-1 truncate font-mono text-xs" title={c.path}>{i + 1}. {c.path}</span>
                    <button type="button" className="btn btn-sm" disabled={!i} aria-label={t("doc.moveUp")} onClick={() => void op({ op: "move_clip", clip_id: c.id, index: i - 1 })}>↑</button>
                    <button type="button" className="btn btn-sm" disabled={i === st.clips.length - 1} aria-label={t("doc.moveDown")} onClick={() => void op({ op: "move_clip", clip_id: c.id, index: i + 1 })}>↓</button>
                    <button type="button" className="btn-danger btn-sm" aria-label={t("doc.remove")} onClick={() => void op({ op: "remove_clip", clip_id: c.id })}>✕</button>
                  </div>
                  <form className="mt-1 flex flex-wrap items-end gap-2 text-xs" onSubmit={(e) => { e.preventDefault(); const f = new FormData(e.currentTarget); void op({ op: "trim_clip", clip_id: c.id, in: Number(f.get("in")), out: Number(f.get("out")) }); }}>
                    <label>{t("doc.in")}<input name="in" type="number" step="0.1" min={0} max={c.source_duration} defaultValue={c.in} key={`${c.id}-in-${c.in}`} className="input w-20" /></label>
                    <label>{t("doc.out")}<input name="out" type="number" step="0.1" min={0} max={c.source_duration} defaultValue={c.out} key={`${c.id}-out-${c.out}`} className="input w-20" /></label>
                    <button type="submit" className="btn btn-sm">{t("doc.apply")}</button>
                  </form>
                  {i < st.clips.length - 1 && (
                    <label className="mt-1 block text-xs">{t("doc.transition", { n: i + 1 })}
                      <select className="input mt-0.5" value={st.transitions[i]?.type ?? ""} onChange={(e) => void op({ op: "set_transition", index: i, transition: e.target.value ? { type: e.target.value, duration: st.transitions[i]?.duration ?? 0.5 } : null })}>
                        <option value="">{t("doc.noTransition")}</option>
                        {meta.data?.transitions.map((x) => <option key={x} value={x}>{x}</option>)}
                      </select>
                    </label>
                  )}
                </div>
              ))}
              <h3 className="pt-2 font-semibold">{t("doc.texts")}</h3>
              {st.texts.map((x) => (
                <form key={x.id} className="flex flex-wrap items-end gap-2 text-xs" onSubmit={(e) => { e.preventDefault(); const f = new FormData(e.currentTarget); void op({ op: "update_text", text_id: x.id, text: String(f.get("text")), start: Number(f.get("start")), duration: Number(f.get("duration")) }); }}>
                  <label className="flex-1">{t("doc.text")}<input name="text" className="input" defaultValue={x.text} key={`${x.id}-${x.text}`} /></label>
                  <label>{t("doc.start")}<input name="start" type="number" step="0.1" className="input w-20" defaultValue={x.start} key={`${x.id}-s-${x.start}`} /></label>
                  <label>{t("doc.duration")}<input name="duration" type="number" step="0.1" className="input w-20" defaultValue={x.duration} key={`${x.id}-d-${x.duration}`} /></label>
                  <button type="submit" className="btn btn-sm">{t("doc.apply")}</button>
                  <button type="button" className="btn-danger btn-sm" aria-label={t("doc.remove")} onClick={() => void op({ op: "remove_text", text_id: x.id })}>✕</button>
                </form>
              ))}
              <button type="button" className="btn btn-sm" onClick={() => void op({ op: "add_text", text: "Title", start: 0, duration: 3 })}>＋ {t("doc.addText")}</button>
            </div>
          </div>
          <div className="card grid gap-3 md:grid-cols-3">
            <label className="text-sm">{t("doc.preset")}
              <select className="input mt-1" value={st.output.preset} onChange={(e) => void op({ op: "set_output", preset: e.target.value })}>
                {meta.data?.presets.map((x) => <option key={x}>{x}</option>)}
              </select>
            </label>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={st.output.use_gpu} onChange={(e) => void op({ op: "set_output", use_gpu: e.target.checked })} />{t("doc.gpu")}</label>
            <div className="text-sm">
              <div className="font-semibold">{t("doc.music")}</div>
              {st.music ? <><span className="break-all font-mono text-xs">{st.music.path}</span> <button type="button" className="btn btn-sm" onClick={() => void op({ op: "remove_music" })}>{t("doc.removeMusic")}</button></> : <span className="muted">{t("common.none")}</span>}
            </div>
            <label className="text-sm">{t("doc.grade")}
              <select className="input mt-1" value={String(st.look.grade ?? "")} onChange={(e) => void op({ op: "set_look", look: { ...st.look, grade: e.target.value || undefined } })}>
                <option value="">{t("common.none")}</option>{meta.data?.grades.map((x) => <option key={x}>{x}</option>)}
              </select>
            </label>
            <label className="text-sm">{t("doc.lut")}
              <select className="input mt-1" value={String(st.look.lut ?? "")} onChange={(e) => void op({ op: "set_look", look: { ...st.look, lut: e.target.value || undefined } })}>
                <option value="">{t("common.none")}</option>{meta.data?.luts.map((x) => <option key={x}>{x}</option>)}
              </select>
            </label>
            <div className="flex items-end gap-2">
              <button type="button" className="btn-primary" disabled={!!job || !st.clips.length} onClick={async () => { try { setJob((await api.timelines.render(doc!.id)).job_id); } catch (e) { setErr(e); } }}>{t("doc.render")}</button>
              {job && <button type="button" className="btn" onClick={() => void api.timelines.cancelJob(job).catch(setErr)}>{t("doc.cancelRender")}</button>}
            </div>
            {jobMsg && <p role="status" aria-live="polite" className="muted text-sm md:col-span-3">{job ? t("doc.renderProgress", { msg: jobMsg }) : jobMsg}</p>}
          </div>
        </>
      )}
    </section>
  );
}

export function Documentary() {
  const { t } = useTranslation();
  return (
    <Screen title={t("doc.title")}>
      <EpisodeBoard />
      <TimelineEditor />
    </Screen>
  );
}
