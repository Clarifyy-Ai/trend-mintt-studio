/**
 * Local document deliverables (/api/documents, tmi/web/routes_documents.py): build validated Word / Excel /
 * PowerPoint / PDF files from a spec, convert between formats and list or download the results.
 */
import { request } from "./http";

export type DocFormat = "word" | "excel" | "pptx" | "pdf" | "markdown" | "csv" | "json";

export interface DocRecord {
  id: string; name: string; slug?: string; version: number; kind: string; format: string; file: string;
  relative_path?: string; size?: number; created_at?: string;
  validation?: { ok?: boolean; error?: string; [k: string]: unknown }; meta?: Record<string, unknown>; download_url: string;
}

export const documents = {
  create: (format: DocFormat, name: string, spec: Record<string, unknown>) =>
    request<DocRecord>("/api/documents/create", { method: "POST", body: { format, name, spec } }),
  /** `source`: deliverable id, upload id or a data-dir path; `to`: pdf | docx | md | csv | xlsx | json. */
  convert: (source: string, to: string, name?: string) =>
    request<DocRecord>("/api/documents/convert", { method: "POST", body: { source, to, name } }),
  list: () => request<{ deliverables: DocRecord[] }>("/api/documents/deliverables").then((d) => d.deliverables ?? []),
  downloadUrl: (id: string) => `/api/documents/deliverables/${encodeURIComponent(id)}/download`,
};

/** Every GFM table in markdown as rows of cells. */
export function markdownTables(md: string): string[][][] {
  const lines = md.split(/\r?\n/);
  const tables: string[][][] = [];
  const isRow = (l: string | undefined) => !!l && /^\s*\|.*\|\s*$/.test(l);
  const isSep = (l: string | undefined) => !!l && /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(l);
  for (let i = 0; i < lines.length; i++) {
    if (!isRow(lines[i]) || !isSep(lines[i + 1])) continue;
    const rows: string[][] = [];
    let j = i;
    for (; j < lines.length && isRow(lines[j]); j++) {
      if (j === i + 1) continue;
      rows.push(lines[j]!.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim()));
    }
    tables.push(rows);
    i = j;
  }
  return tables;
}

const strip = (s: string) => s.replace(/\*\*|__|`/g, "").replace(/\[([^\]]+)\]\([^)]*\)/g, "$1").trim();

/** Markdown → deck spec: one slide per heading section (bullets / paragraph / table). */
export function markdownToDeck(title: string, md: string): Record<string, unknown> {
  const slides: Record<string, unknown>[] = [];
  let cur: { title: string; lines: string[] } | null = null;
  const flush = () => {
    if (!cur) return;
    const body = cur.lines.join("\n");
    const tbl = markdownTables(body)[0];
    if (tbl && tbl.length) slides.push({ layout: "table", title: cur.title, rows: tbl.slice(0, 15) });
    const bullets = cur.lines.filter((l) => /^\s*([-*+]|\d+[.)])\s+/.test(l)).map((l) => strip(l.replace(/^\s*([-*+]|\d+[.)])\s+/, "")));
    const text = cur.lines.filter((l) => l.trim() && !/^\s*([-*+]|\d+[.)])\s+/.test(l) && !/^\s*\|/.test(l)).map(strip).join(" ");
    if (bullets.length || text) slides.push({ layout: "content", title: cur.title, bullets: bullets.slice(0, 8), text: bullets.length ? "" : text.slice(0, 600) });
    cur = null;
  };
  for (const line of md.split(/\r?\n/)) {
    const h = /^#{1,3}\s+(.*)$/.exec(line);
    if (h) { flush(); cur = { title: strip(h[1]!), lines: [] }; continue; }
    (cur ??= { title, lines: [] }).lines.push(line);
  }
  flush();
  return { title, slides: slides.slice(0, 60) };
}

/** Markdown → workbook spec (one sheet per table), or null when the text has no table. */
export function markdownToWorkbook(md: string): Record<string, unknown> | null {
  const tables = markdownTables(md).filter((t) => t.length > 0);
  if (!tables.length) return null;
  return { sheets: tables.map((rows, i) => ({ name: `Table ${i + 1}`, rows: rows.map((r) => r.map(strip)), header: true })) };
}
