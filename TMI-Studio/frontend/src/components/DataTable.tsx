/** Generic fintech-style table: sortable headers, text filter, toolbar filters, pagination, row detail drawer and loading/error/empty states. */
import { useEffect, useMemo, useState, type ReactNode } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { useTranslation } from "react-i18next";
import { ErrorLine } from "./common";
import { Icon } from "./Icon";

export interface Col<T> {
  key: string;
  header: ReactNode;
  cell: (row: T) => ReactNode;
  /** Sort value; omit to make the column unsortable. */
  sort?: (row: T) => string | number | null | undefined;
  align?: "left" | "right";
  className?: string;
  /** Hide on narrow screens. */
  hide?: "sm" | "md" | "lg" | "xl";
}

type Dir = "asc" | "desc";
const HIDE = { sm: "hidden sm:table-cell", md: "hidden md:table-cell", lg: "hidden lg:table-cell", xl: "hidden xl:table-cell" } as const;
const INTERACTIVE = "button,a,input,select,textarea,label,[role=radio],[role=switch]";

export function DataTable<T>({
  rows, columns, rowKey, label, loading, error, onRetry, search, searchPlaceholder, toolbar, pageSize = 15,
  initialSort, empty, detail, detailTitle, detailActions, onRowClick, selectedKey, footer,
}: {
  rows: T[] | undefined; columns: Col<T>[]; rowKey: (r: T) => string; label: string;
  loading?: boolean; error?: unknown; onRetry?: () => void;
  search?: (r: T) => string; searchPlaceholder?: string; toolbar?: ReactNode; pageSize?: number;
  initialSort?: { key: string; dir: Dir }; empty?: ReactNode;
  detail?: (r: T) => ReactNode; detailTitle?: (r: T) => ReactNode; detailActions?: (r: T) => ReactNode;
  onRowClick?: (r: T) => void; selectedKey?: string | null; footer?: ReactNode;
}) {
  const { t } = useTranslation();
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<{ key: string; dir: Dir } | null>(initialSort ?? null);
  const [page, setPage] = useState(0);
  const [openKey, setOpenKey] = useState<string | null>(null);

  const filtered = useMemo(() => {
    let out = rows ?? [];
    const ql = q.trim().toLowerCase();
    if (ql && search) out = out.filter((r) => search(r).toLowerCase().includes(ql));
    const col = sort && columns.find((c) => c.key === sort.key);
    if (col?.sort) {
      const f = col.sort;
      out = [...out].sort((a, b) => {
        const va = f(a), vb = f(b);
        if (va === vb) return 0;
        if (va === null || va === undefined) return 1;
        if (vb === null || vb === undefined) return -1;
        const c = typeof va === "number" && typeof vb === "number" ? va - vb : String(va).localeCompare(String(vb));
        return sort!.dir === "asc" ? c : -c;
      });
    }
    return out;
  }, [rows, q, search, sort, columns]);

  const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
  useEffect(() => { if (page >= pages) setPage(pages - 1); }, [page, pages]);
  useEffect(() => { setPage(0); }, [q]);
  const visible = filtered.slice(page * pageSize, page * pageSize + pageSize);
  const open = openKey !== null ? (rows ?? []).find((r) => rowKey(r) === openKey) : undefined;
  const clickable = !!(detail || onRowClick);

  const activate = (r: T) => { if (detail) setOpenKey(rowKey(r)); onRowClick?.(r); };
  const toggleSort = (key: string) => setSort((s) => (s?.key === key ? (s.dir === "desc" ? { key, dir: "asc" } : null) : { key, dir: "desc" }));

  return (
    <div className="panel overflow-hidden">
      {(search || toolbar) && (
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-2.5">
          {search && (
            <div className="relative w-full max-w-[280px]">
              <span className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--faint)]"><Icon name="search" size={14} /></span>
              <input type="search" className="input !pl-8" aria-label={searchPlaceholder ?? t("common.search")} placeholder={searchPlaceholder ?? t("common.search")} value={q} onChange={(e) => setQ(e.target.value)} />
            </div>
          )}
          {toolbar}
          <span className="ml-auto text-[12px] text-[var(--muted)] tnum">{loading ? "" : t("dash.rows", { n: filtered.length })}</span>
        </div>
      )}
      <div className="overflow-x-auto">
        <table className="dt" aria-label={label} aria-busy={loading || undefined}>
          <thead>
            <tr>
              {columns.map((c) => {
                const active = sort?.key === c.key;
                return (
                  <th key={c.key} scope="col" className={`${c.align === "right" ? "!text-right" : ""} ${c.hide ? HIDE[c.hide] : ""}`}
                    aria-sort={active ? (sort!.dir === "asc" ? "ascending" : "descending") : undefined}>
                    {c.sort ? (
                      <button type="button" onClick={() => toggleSort(c.key)} className={c.align === "right" ? "flex-row-reverse" : ""}>
                        {c.header}
                        <span aria-hidden="true" className={active ? "text-[var(--text)]" : "opacity-40"}>{active ? (sort!.dir === "asc" ? "↑" : "↓") : "↕"}</span>
                      </button>
                    ) : c.header}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {loading && Array.from({ length: 5 }, (_, i) => (
              <tr key={`sk${i}`} aria-hidden="true">{columns.map((c) => <td key={c.key} className={c.hide ? HIDE[c.hide] : ""}><div className="skeleton h-3.5" style={{ width: `${50 + ((i * 17 + c.key.length * 7) % 45)}%` }} /></td>)}</tr>
            ))}
            {!loading && visible.map((r) => {
              const k = rowKey(r);
              return (
                <tr key={k} className={`${clickable ? "clickable" : ""} ${selectedKey === k || openKey === k ? "selected" : ""}`}
                  tabIndex={clickable ? 0 : undefined}
                  onClick={clickable ? (e) => { if (!(e.target as HTMLElement).closest(INTERACTIVE)) activate(r); } : undefined}
                  onKeyDown={clickable ? (e) => { if ((e.key === "Enter" || e.key === " ") && e.target === e.currentTarget) { e.preventDefault(); activate(r); } } : undefined}>
                  {columns.map((c) => <td key={c.key} className={`${c.align === "right" ? "num" : ""} ${c.hide ? HIDE[c.hide] : ""} ${c.className ?? ""}`}>{c.cell(r)}</td>)}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {!loading && !!error && (
        <div className="flex items-center gap-3 border-t border-line p-4"><ErrorLine error={error} />{onRetry && <button type="button" className="btn btn-sm" onClick={onRetry}>{t("common.retry")}</button>}</div>
      )}
      {!loading && !error && filtered.length === 0 && (
        <div className="border-t border-line p-8 text-center text-[13px] text-[var(--muted)]">{q && (rows ?? []).length ? t("dash.noMatches") : (empty ?? t("common.empty"))}</div>
      )}
      {(pages > 1 || footer) && (
        <div className="flex flex-wrap items-center gap-2 border-t border-line px-3 py-2 text-[12px] text-[var(--muted)]">
          {footer}
          {pages > 1 && <>
            <span className="ml-auto tnum">{t("dash.pageOf", { from: page * pageSize + 1, to: Math.min(filtered.length, (page + 1) * pageSize), n: filtered.length })}</span>
            <button type="button" className="btn btn-sm" disabled={page === 0} onClick={() => setPage(page - 1)} aria-label={t("dash.prev")}><Icon name="chevron" size={13} className="rotate-180" /></button>
            <button type="button" className="btn btn-sm" disabled={page >= pages - 1} onClick={() => setPage(page + 1)} aria-label={t("dash.next")}><Icon name="chevron" size={13} /></button>
          </>}
        </div>
      )}
      {detail && (
        <Drawer open={!!open} onOpenChange={(v) => { if (!v) setOpenKey(null); }} title={open ? (detailTitle?.(open) ?? label) : label} actions={open && detailActions?.(open)}>
          {open && detail(open)}
        </Drawer>
      )}
    </div>
  );
}

/** Right-hand sheet used for row details (transaction-detail style). */
export function Drawer({ open, onOpenChange, title, actions, children }: { open: boolean; onOpenChange: (v: boolean) => void; title: ReactNode; actions?: ReactNode; children: ReactNode }) {
  const { t } = useTranslation();
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-black/40" />
        <Dialog.Content className="drawer" aria-describedby={undefined}>
          <div className="flex h-14 shrink-0 items-center gap-2 border-b border-line px-4">
            <Dialog.Title className="min-w-0 flex-1 truncate text-[15px] font-semibold">{title}</Dialog.Title>
            {actions}
            <Dialog.Close className="icon-btn" aria-label={t("common.close")}><Icon name="close" /></Dialog.Close>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto p-4">{children}</div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/** Label/value grid for drawers. */
export function DetailList({ items }: { items: [ReactNode, ReactNode][] }) {
  return <dl className="dl-grid">{items.map(([k, v], i) => <div key={i} className="contents"><dt>{k}</dt><dd>{v ?? "–"}</dd></div>)}</dl>;
}

/** Small select used in table toolbars. */
export function FilterSelect({ label, value, onChange, options }: { label: string; value: string; onChange: (v: string) => void; options: { value: string; label: string }[] }) {
  return (
    <label className="flex items-center gap-1.5 text-[12px] text-[var(--muted)]">
      <span>{label}</span>
      <select className="input !h-8 !w-auto !py-0" value={value} onChange={(e) => onChange(e.target.value)}>
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </label>
  );
}
