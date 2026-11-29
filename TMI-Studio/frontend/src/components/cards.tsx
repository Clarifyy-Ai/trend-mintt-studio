import { useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { Approval, Pending, RunStep } from "../api/types";
import { fmtInr, fmtUsd, safeUrl } from "./common";

export type Decide = (decision: "approve" | "deny", value?: string) => Promise<unknown>;

function useBusy() {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const wrap = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setErr("");
    try { await fn(); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  return { busy, err, wrap };
}

/** Spend approval: always shows the cost in ₹ and $ before the owner decides. */
export function ApprovalCard({ approval, onDecide, remainingUsd }: { approval: Approval; onDecide: Decide; remainingUsd?: number }) {
  const { t } = useTranslation();
  const { busy, err, wrap } = useBusy();
  const titleId = useId();
  const inr = approval.amount_inr ?? undefined;
  return (
    <div role="group" aria-labelledby={titleId} className="card my-2 border-accent/40" data-testid="approval-card">
      <p id={titleId} className="font-semibold">{t("approval.paidTitle", { provider: approval.provider ?? approval.kind, operation: approval.operation ?? approval.stage ?? "" })}</p>
      {approval.note && <p className="muted mt-1 text-sm">{approval.note}</p>}
      <p className="mt-2 text-lg font-bold" aria-label={t("approval.cost")}>
        <span>{fmtInr(inr)}</span> <span className="muted text-sm font-normal">≈ {fmtUsd(approval.amount_usd)}</span>
      </p>
      {remainingUsd !== undefined && <p className="muted text-xs">{t("approval.budgetLeft", { amount: fmtUsd(remainingUsd, 2) })}</p>}
      <div className="mt-3 flex gap-2">
        <button type="button" className="btn" disabled={busy} onClick={() => void wrap(() => onDecide("deny"))}>{t("common.deny")}</button>
        <button type="button" className="btn-primary" disabled={busy} onClick={() => void wrap(() => onDecide("approve"))}>{t("common.approve")}</button>
      </div>
      {err && <p role="alert" className="mt-2 text-sm text-danger">{err}</p>}
    </div>
  );
}

export function DiffView({ diff }: { diff: string }) {
  return (
    <pre className="my-2 max-h-80 overflow-auto rounded-lg bg-code p-3 font-mono text-xs text-[#e9f1ec]" tabIndex={0}>
      {diff.split("\n").map((line, i) => (
        <div key={i} className={line.startsWith("+") && !line.startsWith("+++") ? "diff-add" : line.startsWith("-") && !line.startsWith("---") ? "diff-del" : line.startsWith("@@") ? "diff-hunk" : ""}>{line || " "}</div>
      ))}
    </pre>
  );
}

export function ConfirmCard({ title, detail, onDecide }: { title?: string; detail?: string; onDecide: Decide }) {
  const { t } = useTranslation();
  const { busy, err, wrap } = useBusy();
  const titleId = useId();
  return (
    <div role="group" aria-labelledby={titleId} className="card my-2" data-testid="confirm-card">
      <p id={titleId} className="font-semibold">{title || t("approval.confirmTitle")}</p>
      {detail && <DiffView diff={detail} />}
      <div className="mt-3 flex gap-2">
        <button type="button" className="btn" disabled={busy} onClick={() => void wrap(() => onDecide("deny"))}>{t("common.deny")}</button>
        <button type="button" className="btn-primary" disabled={busy} onClick={() => void wrap(() => onDecide("approve"))}>{t("common.approve")}</button>
      </div>
      {err && <p role="alert" className="mt-2 text-sm text-danger">{err}</p>}
    </div>
  );
}

/**
 * Secure secret card. The value lives only in the DOM input (uncontrolled, read through a ref at
 * submit time), is posted once, and the input is cleared right after. It is never put in React
 * state, a store, a log or an error message.
 */
export function SecretCard({ keyName, title, reason, onDecide }: { keyName: string; title?: string; reason?: string; onDecide: Decide }) {
  const { t } = useTranslation();
  const ref = useRef<HTMLInputElement>(null);
  const { busy, err, wrap } = useBusy();
  const [missing, setMissing] = useState(false);
  const inputId = useId();
  const submit = () => {
    const el = ref.current;
    if (!el) return;
    if (!el.value.trim()) { setMissing(true); el.focus(); return; }
    setMissing(false);
    const value = el.value;
    el.value = "";
    void wrap(() => onDecide("approve", value));
  };
  return (
    <form
      className="card my-2"
      data-testid="secret-card"
      autoComplete="off"
      onSubmit={(e) => { e.preventDefault(); submit(); }}
    >
      <p className="font-semibold">{title || t("secret.title")}</p>
      {reason && <p className="muted mt-1 text-sm">{reason}</p>}
      <label htmlFor={inputId} className="mt-2 block text-sm">{t("secret.label", { name: keyName })}</label>
      <input
        id={inputId}
        ref={ref}
        type="password"
        name="secret-value"
        className="input mt-1 font-mono"
        autoComplete="new-password"
        spellCheck={false}
        autoCapitalize="off"
        autoCorrect="off"
        placeholder={t("secret.placeholder")}
        aria-invalid={missing}
        aria-describedby={`${inputId}-hint`}
        data-1p-ignore
        data-lpignore="true"
      />
      <p id={`${inputId}-hint`} className="muted mt-1 text-xs">{t("secret.privacy")}</p>
      {missing && <p role="alert" className="text-sm text-danger">{t("secret.required")}</p>}
      <div className="mt-3 flex gap-2">
        <button type="button" className="btn" disabled={busy} onClick={() => { if (ref.current) ref.current.value = ""; void wrap(() => onDecide("deny")); }}>{t("secret.skip")}</button>
        <button type="submit" className="btn-primary" disabled={busy}>{t("secret.save")}</button>
      </div>
      {err && <p role="alert" className="mt-2 text-sm text-danger">{err}</p>}
    </form>
  );
}

export function PendingCard({ pending, onDecide }: { pending: Pending; onDecide: Decide }) {
  switch (pending.kind) {
    case "secret": return <SecretCard keyName={pending.key_name} title={pending.title} reason={pending.reason} onDecide={onDecide} />;
    case "spend": return <ApprovalCard approval={pending.approval} onDecide={onDecide} />;
    default: return <ConfirmCard title={pending.title} detail={pending.detail} onDecide={onDecide} />;
  }
}

export function MediaCard({ urls }: { urls: string[] }) {
  const { t } = useTranslation();
  const safe = urls
    .filter((u) => !/^[a-z][a-z0-9+.-]*:/i.test(u) || /^https?:/i.test(u)) // drop javascript:, data:, file: …
    .map((u) => (/^(https?:|\/)/.test(u) ? u : `/media/${u.replace(/\\/g, "/")}`)).map(safeUrl).filter((u): u is string => !!u);
  if (!safe.length) return null;
  return (
    <div className="my-2 grid gap-2 sm:grid-cols-2" data-testid="media-card">
      {safe.map((u) =>
        /\.(mp4|webm|mov)$/i.test(u) ? (
          <video key={u} src={u} controls className="w-full rounded-lg" aria-label={t("media.video")} />
        ) : (
          <a key={u} href={u} target="_blank" rel="noopener noreferrer" aria-label={t("media.open")}>
            <img src={u} alt={t("media.image")} className="w-full rounded-lg" loading="lazy" />
          </a>
        ),
      )}
    </div>
  );
}

const STEP_ICON: Record<string, string> = { running: "⏳", done: "✓", error: "⚠", denied: "✕", awaiting_approval: "✋" };

export function ToolStepChip({ step }: { step: RunStep }) {
  const { t } = useTranslation();
  return (
    <details className="my-1 rounded-lg border border-line bg-glass px-2 py-1 text-sm" data-testid="tool-step">
      <summary className="cursor-pointer list-none">
        <span aria-hidden="true" className="mr-1">{STEP_ICON[step.status] ?? "•"}</span>
        <b>{step.name}</b>
        <span className="sr-only"> — {t(`step.${step.status}`, { defaultValue: step.status })}</span>
        {step.args && <span className="muted ml-1 truncate">{step.args.slice(0, 80)}</span>}
      </summary>
      <div className="mt-1 space-y-1">
        {step.args && <div><span className="muted text-xs">{t("chat.toolArgs")}</span><pre className="whitespace-pre-wrap break-all font-mono text-xs">{step.args}</pre></div>}
        {step.result && <div><span className="muted text-xs">{t("chat.toolResult")}</span><p className="whitespace-pre-wrap">{step.result}</p></div>}
        {step.ui?.job_id && <p className="muted text-xs">{t("chat.jobQueued", { id: step.ui.job_id })}</p>}
        {step.media && <MediaCard urls={step.media} />}
      </div>
    </details>
  );
}
