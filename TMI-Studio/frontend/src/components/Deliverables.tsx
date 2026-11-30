/**
 * Gemini-style deliverable cards. Exports go through the local documents API (/api/documents/create and
 * /convert), which builds and re-validates real Word / Excel / PowerPoint / PDF files.
 */
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { documents, markdownToDeck, markdownToWorkbook, type DocFormat, type DocRecord } from "../api/documents";
import type { Deliverable } from "../api/orchestrator";
import { DisabledHint, ErrorLine, fmtAgo, fmtBytes, safeUrl } from "./common";
import { Icon } from "./Icon";

export function fileKind(name: string, kind = ""): { icon: string; label: string; color: string } {
  const ext = (/\.([a-z0-9]+)$/i.exec(name)?.[1] ?? kind).toLowerCase();
  if (["pdf"].includes(ext)) return { icon: "file", label: "PDF", color: "#e5484d" };
  if (["doc", "docx", "odt", "rtf", "word"].includes(ext)) return { icon: "file", label: "Word", color: "#3b82f6" };
  if (["xls", "xlsx", "csv", "ods", "excel"].includes(ext)) return { icon: "table", label: ext === "csv" ? "CSV" : "Excel", color: "#16a34a" };
  if (["ppt", "pptx", "odp", "key"].includes(ext)) return { icon: "slides", label: "Slides", color: "#ea580c" };
  if (["png", "jpg", "jpeg", "webp", "gif", "svg", "image"].includes(ext)) return { icon: "image", label: ext === "image" ? "Image" : ext.toUpperCase(), color: "#7c3aed" };
  if (["mp4", "webm", "mov", "video"].includes(ext)) return { icon: "video", label: ext === "video" ? "Video" : ext.toUpperCase(), color: "#db2777" };
  if (["mp3", "wav", "m4a", "audio"].includes(ext)) return { icon: "audio", label: ext === "audio" ? "Audio" : ext.toUpperCase(), color: "#0891b2" };
  if (["md", "markdown", "txt", "text"].includes(ext)) return { icon: "file", label: ext === "text" ? "Text" : ext === "markdown" ? "MD" : ext.toUpperCase(), color: "#64748b" };
  if (["py", "ts", "tsx", "js", "json", "html", "css"].includes(ext)) return { icon: "code", label: ext.toUpperCase(), color: "#0d9488" };
  return { icon: "file", label: ext.toUpperCase() || "File", color: "#64748b" };
}

function download(name: string, body: string, type: string) {
  const blob = new Blob([body], { type });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/** Start a same-origin download of a built document (cookie-authenticated). */
function fetchDownload(url: string, file: string) {
  const a = document.createElement("a");
  a.href = url;
  a.download = file;
  document.body.appendChild(a);
  a.click();
  a.remove();
}

/** First GFM table in markdown → CSV, or null. */
export function tableToCsv(md: string): string | null {
  const lines = md.split("\n");
  const start = lines.findIndex((l, i) => /^\s*\|.*\|\s*$/.test(l) && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1] ?? ""));
  if (start < 0) return null;
  const rows: string[][] = [];
  for (let i = start; i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i]!); i++) {
    if (i === start + 1) continue;
    rows.push(lines[i]!.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim()));
  }
  return rows.map((r) => r.map((c) => (/[",\n]/.test(c) ? `"${c.replace(/"/g, '""')}"` : c)).join(",")).join("\r\n");
}

const slug = (s: string) => s.replace(/[^\wఀ-౿-]+/g, "_").slice(0, 60) || "deliverable";

type Target = { key: string; label: string; icon: string; format: DocFormat };
const TARGETS: Target[] = [
  { key: "pdf", label: "PDF", icon: "file", format: "pdf" },
  { key: "word", label: "Word", icon: "file", format: "word" },
  { key: "excel", label: "Excel", icon: "table", format: "excel" },
  { key: "slides", label: "Slides", icon: "slides", format: "pptx" },
];

/** Built-document chip shown after an export succeeds. */
function Built({ rec }: { rec: DocRecord }) {
  const { t } = useTranslation();
  const fk = fileKind(rec.file);
  return (
    <a href={safeUrl(rec.download_url) ?? documents.downloadUrl(rec.id)} download={rec.file} className="chip !py-1 hover:underline" title={rec.validation?.ok === false ? String(rec.validation.error ?? "") : t("ui.validated")}>
      <span className="grid h-4 w-4 place-items-center rounded text-white" style={{ background: fk.color }}><Icon name={fk.icon} size={10} /></span>
      {rec.file}<Icon name="download" size={11} />
    </a>
  );
}

/** Export buttons for a text deliverable: builds real files through /api/documents/create. */
export function ExportBar({ title, text }: { title: string; text: string }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [built, setBuilt] = useState<DocRecord[]>([]);
  const [busy, setBusy] = useState("");
  const workbook = markdownToWorkbook(text);
  const make = useMutation({
    mutationFn: async (tg: Target) => {
      setBusy(tg.key);
      const name = slug(title);
      const spec: Record<string, unknown> = tg.format === "excel" ? workbook! : tg.format === "pptx" ? markdownToDeck(title, text) : { title, markdown: text };
      return documents.create(tg.format, name, spec);
    },
    onSuccess: (rec) => {
      setBuilt((b) => [rec, ...b.filter((x) => x.id !== rec.id)]);
      void qc.invalidateQueries({ queryKey: ["documents"] });
      fetchDownload(safeUrl(rec.download_url) ?? documents.downloadUrl(rec.id), rec.file);
    },
    onSettled: () => setBusy(""),
  });
  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap gap-1.5" role="group" aria-label={t("ui.exportAs")}>
        {TARGETS.map((tg) => (tg.format === "excel" && !workbook
          ? <DisabledHint key={tg.key} small icon={tg.icon} label={tg.label} reason={t("ui.noTable")} />
          : <button key={tg.key} type="button" className="btn btn-sm" disabled={make.isPending} title={t("ui.exportTo", { format: tg.label })} onClick={() => make.mutate(tg)}>
              {busy === tg.key ? <span className="spinner !h-3 !w-3" aria-hidden="true" /> : <Icon name={tg.icon} size={13} />}{tg.label}
            </button>))}
        <button type="button" className="btn btn-sm" onClick={() => download(`${slug(title)}.md`, text, "text/markdown")}><Icon name="download" size={13} />MD</button>
      </div>
      {built.length > 0 && <div className="flex flex-wrap gap-1">{built.map((r) => <Built key={r.id} rec={r} />)}</div>}
      <ErrorLine error={make.error} />
    </div>
  );
}

export function DeliverableCard({ d }: { d: Deliverable }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  const name = d.path ? d.path.split(/[\\/]/).pop()! : d.title;
  const fk = fileKind(name, d.kind === "text" ? "text" : d.kind);
  const url = d.url ? safeUrl(d.url) : null;
  const text = d.text ?? "";
  return (
    <article className="card-hover flex flex-col gap-3 !p-3" aria-label={d.title}>
      <div className="flex items-start gap-3">
        <span className="grid h-11 w-11 shrink-0 place-items-center rounded-xl text-white" style={{ background: fk.color }}><Icon name={fk.icon} size={20} /></span>
        <div className="min-w-0 flex-1">
          <p className="truncate font-semibold">{d.title || name}</p>
          <p className="muted text-xs">{fk.label}{d.created_at ? ` · ${fmtAgo(d.created_at)}` : ""}{d.subtask_id ? ` · ${d.subtask_id}` : ""}</p>
        </div>
        {text && <button type="button" className="icon-btn !h-8 !w-8" aria-label={t("ui.copy")} onClick={() => { void navigator.clipboard?.writeText(text).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1200); }); }}>
          <Icon name={copied ? "check" : "copy"} size={14} /></button>}
      </div>
      {url && /\.(png|jpe?g|webp|gif)$/i.test(url) && <img src={url} alt={d.title} className="max-h-40 w-full rounded-lg object-cover" loading="lazy" />}
      {text && <p className="muted line-clamp-3 whitespace-pre-wrap text-sm">{text}</p>}
      {url && <div className="flex flex-wrap gap-1.5">
        <a className="btn btn-sm" href={url} target="_blank" rel="noopener noreferrer"><Icon name="external" size={13} />{t("common.open")}</a>
        <a className="btn btn-sm" href={url} download={name}><Icon name="download" size={13} />{t("ui.download")}</a>
      </div>}
      {text && <ExportBar title={d.title || name} text={text} />}
    </article>
  );
}

/** A file built by the documents API (Files → Documents). */
export function DocumentCard({ rec }: { rec: DocRecord }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const fk = fileKind(rec.file, rec.format);
  const url = safeUrl(rec.download_url) ?? documents.downloadUrl(rec.id);
  const targets: Record<string, string[]> = { docx: ["pdf", "md"], md: ["docx", "pdf"], pptx: ["pdf", "docx"], xlsx: ["csv", "md"], csv: ["xlsx", "json"], json: ["csv", "xlsx"] };
  const conv = useMutation({
    mutationFn: (to: string) => documents.convert(rec.id, to),
    onSuccess: (r) => { void qc.invalidateQueries({ queryKey: ["documents"] }); fetchDownload(safeUrl(r.download_url) ?? documents.downloadUrl(r.id), r.file); },
  });
  const ok = rec.validation?.ok;
  return (
    <article className="card-hover flex flex-col gap-2 !p-3" aria-label={rec.name}>
      <div className="flex items-start gap-3">
        <span className="grid h-11 w-11 shrink-0 place-items-center rounded-xl text-white" style={{ background: fk.color }}><Icon name={fk.icon} size={20} /></span>
        <div className="min-w-0 flex-1">
          <p className="truncate font-semibold" title={rec.file}>{rec.name}</p>
          <p className="muted text-xs">{fk.label} · v{rec.version}{rec.size !== undefined ? ` · ${fmtBytes(rec.size)}` : ""}{rec.created_at ? ` · ${fmtAgo(rec.created_at)}` : ""}</p>
        </div>
        {ok !== undefined && <span className={`status-pill ${ok ? "tone-ok" : "tone-bad"}`} title={ok ? t("ui.validated") : String(rec.validation?.error ?? "")}><span className="dot" />{ok ? t("ui.validated") : t("ui.invalid")}</span>}
      </div>
      <div className="flex flex-wrap gap-1.5">
        <a className="btn btn-sm" href={url} download={rec.file}><Icon name="download" size={13} />{t("ui.download")}</a>
        {(targets[rec.format] ?? []).map((to) => (
          <button key={to} type="button" className="btn btn-sm" disabled={conv.isPending} onClick={() => conv.mutate(to)} title={t("ui.convertTo", { format: to.toUpperCase() })}>
            <Icon name="refresh" size={12} />{to.toUpperCase()}
          </button>
        ))}
      </div>
      <ErrorLine error={conv.error} />
    </article>
  );
}

export function MediaFileCard({ name, url, kind, size }: { name: string; url: string; kind: string; size?: number }) {
  const { t } = useTranslation();
  const fk = fileKind(name, kind);
  const safe = safeUrl(url);
  return (
    <article className="card-hover flex flex-col gap-2 !p-3" aria-label={name}>
      {safe && kind === "image" ? <img src={safe} alt={name} className="aspect-video w-full rounded-lg bg-code object-cover" loading="lazy" />
        : <span className="grid aspect-video w-full place-items-center rounded-lg text-white" style={{ background: fk.color }}><Icon name={fk.icon} size={28} /></span>}
      <p className="truncate text-sm font-medium" title={name}>{name}</p>
      <p className="muted text-xs">{fk.label}{size !== undefined ? ` · ${fmtBytes(size)}` : ""}</p>
      {safe && <div className="flex gap-1.5">
        <a className="btn btn-sm flex-1" href={safe} target="_blank" rel="noopener noreferrer"><Icon name="external" size={13} />{t("common.open")}</a>
        <a className="btn btn-sm flex-1" href={safe} download={name}><Icon name="download" size={13} />{t("ui.download")}</a>
      </div>}
    </article>
  );
}
