/** Hand-rolled SVG charts (no chart library, no CDN): sparkline, area, stacked bars, bar list, KPI card. */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Icon } from "./Icon";

function useWidth<T extends HTMLElement>(fallback = 600): [React.RefObject<T>, number] {
  const ref = useRef<T>(null);
  const [w, setW] = useState(fallback);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => { const cw = el.clientWidth; if (cw > 0) setW(cw); };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

const niceMax = (v: number) => {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  const n = v / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p;
};
const shortDate = (d: string) => { const x = new Date(`${d}T00:00:00`); return Number.isNaN(x.getTime()) ? d : x.toLocaleDateString(undefined, { month: "short", day: "numeric" }); };

/** Tiny trend line for KPI cards. Decorative: the KPI value carries the number. */
export function Sparkline({ data, width = 96, height = 28, tone = "accent" }: { data: number[]; width?: number; height?: number; tone?: "accent" | "bad" | "neutral" }) {
  if (data.length < 2) return null;
  const max = Math.max(...data, 0);
  const min = Math.min(...data, 0);
  const span = max - min || 1;
  const pts = data.map((v, i) => [(i / (data.length - 1)) * (width - 2) + 1, height - 2 - ((v - min) / span) * (height - 4)] as const);
  const line = pts.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join("");
  const color = tone === "bad" ? "var(--chart-bad)" : tone === "neutral" ? "var(--muted)" : "var(--chart-1)";
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true" className="shrink-0 overflow-visible">
      <path d={`${line}L${width - 1},${height}L1,${height}Z`} fill={color} opacity={0.1} />
      <path d={line} fill="none" stroke={color} strokeWidth={1.5} strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

export function Delta({ now, prev, goodWhenUp = true, suffix = "" }: { now: number; prev: number; goodWhenUp?: boolean; suffix?: string }) {
  if (!prev && !now) return <span className="delta delta-flat">—</span>;
  if (!prev) return <span className="delta delta-flat">new</span>;
  const pct = ((now - prev) / Math.abs(prev)) * 100;
  if (Math.abs(pct) < 0.5) return <span className="delta delta-flat">0%{suffix}</span>;
  const up = pct > 0;
  const good = up === goodWhenUp;
  return <span className={`delta ${good ? "delta-good" : "delta-bad"}`}>{up ? "▲" : "▼"} {Math.abs(pct).toFixed(Math.abs(pct) < 10 ? 1 : 0)}%{suffix}</span>;
}

export function Meter({ pct, label }: { pct: number; label: string }) {
  const v = Math.max(0, Math.min(100, pct));
  return (
    <div className={`meter ${v >= 100 ? "bad" : v >= 80 ? "warn" : ""}`} role="progressbar" aria-label={label} aria-valuenow={Math.round(v)} aria-valuemin={0} aria-valuemax={100}>
      <div style={{ width: `${v}%` }} />
    </div>
  );
}

export function KpiCard({ label, value, icon, delta, sub, spark, sparkTone, footer, to, loading }: {
  label: string; value: ReactNode; icon?: string; delta?: ReactNode; sub?: ReactNode; spark?: number[]; sparkTone?: "accent" | "bad" | "neutral";
  footer?: ReactNode; to?: () => void; loading?: boolean;
}) {
  const body = (
    <>
      <div className="flex items-center gap-2">
        {icon && <span className="grid h-6 w-6 place-items-center rounded-md bg-[var(--glass)] text-[var(--muted)]"><Icon name={icon} size={13} /></span>}
        <span className="kpi-label">{label}</span>
      </div>
      {loading ? <div className="mt-3 space-y-2" aria-hidden="true"><div className="skeleton h-6 w-24" /><div className="skeleton h-3 w-32" /></div> : (
        <div className="mt-2 flex items-end justify-between gap-3">
          <div className="min-w-0">
            <div className="kpi-value tnum">{value}</div>
            <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[12px] text-[var(--muted)]">{delta}{sub}</div>
          </div>
          {spark && <Sparkline data={spark} tone={sparkTone} />}
        </div>
      )}
      {footer && !loading && <div className="mt-3">{footer}</div>}
    </>
  );
  return to
    ? <button type="button" onClick={to} className="panel p-4 text-left transition hover:border-[var(--line-2)]">{body}</button>
    : <div className="panel p-4">{body}</div>;
}

/** Single-series area chart with a recessive grid, sparse x labels and a crosshair tooltip. */
export function AreaChart({ points, format, label, height = 200 }: { points: { date: string; value: number }[]; format: (v: number) => string; label: string; height?: number }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const padL = 52, padR = 8, padT = 10, padB = 24;
  const w = Math.max(200, width), iw = w - padL - padR, ih = height - padT - padB;
  const max = niceMax(Math.max(...points.map((p) => p.value), 0));
  const x = (i: number) => padL + (points.length <= 1 ? iw / 2 : (i / (points.length - 1)) * iw);
  const y = (v: number) => padT + ih - (v / max) * ih;
  const line = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.value).toFixed(1)}`).join("");
  const step = Math.max(1, Math.ceil(points.length / Math.max(2, Math.floor(iw / 70))));
  const hp = hover !== null ? points[hover] : undefined;
  return (
    <div ref={ref} className="relative w-full" onMouseLeave={() => setHover(null)}>
      <svg width={w} height={height} role="img" aria-label={label}
        onMouseMove={(e) => {
          const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
          const i = Math.round(((e.clientX - r.left - padL) / iw) * (points.length - 1));
          setHover(points.length ? Math.max(0, Math.min(points.length - 1, i)) : null);
        }}>
        {[0, 0.5, 1].map((f) => (
          <g key={f}>
            <line x1={padL} x2={w - padR} y1={y(max * f)} y2={y(max * f)} stroke="var(--grid)" strokeWidth={1} />
            <text x={padL - 8} y={y(max * f) + 4} textAnchor="end" fontSize={11} fill="var(--faint)" className="tnum">{format(max * f)}</text>
          </g>
        ))}
        {points.map((p, i) => showTick(i, points.length, step) && (
          <text key={p.date} x={x(i)} y={height - 6} textAnchor={i === 0 ? "start" : i === points.length - 1 ? "end" : "middle"} fontSize={11} fill="var(--faint)">{shortDate(p.date)}</text>
        ))}
        {points.length > 1 && <path d={`${line}L${x(points.length - 1)},${y(0)}L${x(0)},${y(0)}Z`} fill="var(--chart-1)" opacity={0.1} />}
        <path d={line} fill="none" stroke="var(--chart-1)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
        {hp && hover !== null && <>
          <line x1={x(hover)} x2={x(hover)} y1={padT} y2={padT + ih} stroke="var(--line-2)" strokeDasharray="3 3" />
          <circle cx={x(hover)} cy={y(hp.value)} r={4.5} fill="var(--chart-1)" stroke="var(--panel)" strokeWidth={2} />
        </>}
      </svg>
      {hp && hover !== null && (
        <div className="chart-tip" style={{ left: Math.min(w - 140, Math.max(0, x(hover) + 10)), top: 4 }}>
          <div className="text-[var(--muted)]">{shortDate(hp.date)}</div>
          <div className="tnum font-semibold">{format(hp.value)}</div>
        </div>
      )}
    </div>
  );
}

export interface StackSeries { key: string; label: string; color: string }

/** Stacked daily bars (2px surface gaps, rounded top), legend above, per-bar tooltip. */
export function StackedBars({ points, series, label, height = 200, emptyText }: { points: ({ date: string } & Record<string, number | string>)[]; series: StackSeries[]; label: string; height?: number; emptyText?: string }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const padL = 32, padR = 4, padT = 10, padB = 24;
  const w = Math.max(200, width), iw = w - padL - padR, ih = height - padT - padB;
  const total = (p: Record<string, unknown>) => series.reduce((s, se) => s + Number(p[se.key] ?? 0), 0);
  const max = niceMax(Math.max(...points.map(total), 0));
  const slot = iw / Math.max(1, points.length);
  const bw = Math.max(2, Math.min(28, slot - 3));
  const y = (v: number) => (v / max) * ih;
  const step = Math.max(1, Math.ceil(points.length / Math.max(2, Math.floor(iw / 70))));
  const hp = hover !== null ? points[hover] : undefined;
  const empty = points.every((p) => total(p) === 0);
  return (
    <div ref={ref} className="relative w-full" onMouseLeave={() => setHover(null)}>
      {empty && emptyText && <div className="pointer-events-none absolute inset-0 grid place-items-center text-[13px] text-[var(--muted)]">{emptyText}</div>}
      <svg width={w} height={height} role="img" aria-label={label}>
        {[0, 0.5, 1].map((f) => (
          <g key={f}>
            <line x1={padL} x2={w - padR} y1={padT + ih - y(max * f)} y2={padT + ih - y(max * f)} stroke="var(--grid)" />
            <text x={padL - 6} y={padT + ih - y(max * f) + 4} textAnchor="end" fontSize={11} fill="var(--faint)" className="tnum">{Math.round(max * f)}</text>
          </g>
        ))}
        {points.map((p, i) => {
          let acc = 0;
          const cx = padL + slot * i + (slot - bw) / 2;
          const segs = series.map((se) => ({ se, v: Number(p[se.key] ?? 0) })).filter((s) => s.v > 0);
          return (
            <g key={p.date} onMouseEnter={() => setHover(i)}>
              <rect x={padL + slot * i} y={padT} width={slot} height={ih} fill="transparent" />
              {segs.map(({ se, v }, k) => {
                const h = Math.max(1, y(v) - (k > 0 ? 2 : 0));
                const top = padT + ih - y(acc) - y(v);
                acc += v;
                const last = k === segs.length - 1;
                return <path key={se.key} d={barPath(cx, top, bw, h, last ? Math.min(3, bw / 2) : 0)} fill={se.color} opacity={hover === null || hover === i ? 1 : 0.55} />;
              })}
            </g>
          );
        })}
        {points.map((p, i) => showTick(i, points.length, step) && (
          <text key={`l${p.date}`} x={padL + slot * i + slot / 2} y={height - 6} textAnchor="middle" fontSize={11} fill="var(--faint)">{shortDate(String(p.date))}</text>
        ))}
      </svg>
      {hp && hover !== null && (
        <div className="chart-tip" style={{ left: Math.min(w - 150, Math.max(0, padL + slot * hover + slot)), top: 4 }}>
          <div className="mb-1 text-[var(--muted)]">{shortDate(String(hp.date))}</div>
          {series.map((se) => <div key={se.key} className="flex items-center gap-2"><span className="legend-dot" style={{ background: se.color }} /><span className="flex-1">{se.label}</span><span className="tnum font-semibold">{Number(hp[se.key] ?? 0)}</span></div>)}
        </div>
      )}
    </div>
  );
}

/** Evenly spaced x ticks; the last point is always labelled and its crowded neighbour dropped. */
function showTick(i: number, n: number, step: number): boolean {
  if (i === n - 1) return true;
  return i % step === 0 && n - 1 - i >= Math.max(2, step * 0.75);
}

function barPath(x: number, y: number, w: number, h: number, r: number): string {
  if (r <= 0 || h < r) return `M${x},${y}h${w}v${h}h${-w}Z`;
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

export function Legend({ series }: { series: StackSeries[] }) {
  return <div className="flex flex-wrap items-center gap-3 text-[12px] text-[var(--muted)]">{series.map((s) => <span key={s.key} className="inline-flex items-center gap-1.5"><span className="legend-dot" style={{ background: s.color }} />{s.label}</span>)}</div>;
}

/** Horizontal bar list (rank + magnitude); values in text ink, bars carry the magnitude. */
export function BarList({ items, format, empty }: { items: { label: string; value: number; sub?: ReactNode; bad?: number }[]; format: (v: number) => string; empty?: ReactNode }) {
  if (!items.length) return <>{empty}</>;
  const max = Math.max(...items.map((i) => i.value), 0) || 1;
  return (
    <ul className="space-y-2.5">
      {items.map((it) => (
        <li key={it.label} className="text-[13px]">
          <div className="mb-1 flex items-center gap-2"><span className="min-w-0 flex-1 truncate">{it.label}</span>{it.sub}<span className="tnum font-medium">{format(it.value)}</span></div>
          <div className="flex h-1.5 gap-[2px] overflow-hidden rounded-full bg-[var(--grid)]">
            <div className="h-full rounded-full" style={{ width: `${((it.value - (it.bad ?? 0)) / max) * 100}%`, background: "var(--chart-1)" }} />
            {!!it.bad && <div className="h-full rounded-full" style={{ width: `${(it.bad / max) * 100}%`, background: "var(--chart-bad)" }} />}
          </div>
        </li>
      ))}
    </ul>
  );
}

/** Donut for a single share (e.g. success rate). */
export function Ring({ pct, size = 88, label }: { pct: number | null; size?: number; label: string }) {
  const r = size / 2 - 6, c = 2 * Math.PI * r;
  const v = pct === null ? 0 : Math.max(0, Math.min(100, pct));
  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={`${label}: ${pct === null ? "–" : `${v}%`}`}>
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--grid)" strokeWidth={8} />
      {pct !== null && <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--chart-1)" strokeWidth={8} strokeLinecap="round"
        strokeDasharray={`${(v / 100) * c} ${c}`} transform={`rotate(-90 ${size / 2} ${size / 2})`} />}
      <text x="50%" y="50%" dominantBaseline="central" textAnchor="middle" fontSize={16} fontWeight={600} fill="var(--text)" className="tnum">{pct === null ? "–" : `${Math.round(v)}%`}</text>
    </svg>
  );
}
