import { isValidElement, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Icon } from "./Icon";

const KW = new Set(("abstract as async await break case catch class const continue def default del delete do elif else enum export extends " +
  "false finally for from function if implements import in instanceof interface is lambda let new None not null or pass private protected " +
  "public raise return self static super switch this throw True False true try type typeof undefined var void while with yield fn pub use mod " +
  "struct impl match mut select insert update where join and package func go defer chan map range echo fi then done esac local").split(" "));

type Tok = { t: string; c: string };

/** Tiny dependency-free highlighter: strings, comments, numbers, keywords. Text only, never HTML. */
export function tokenize(src: string): Tok[] {
  const out: Tok[] = [];
  const re = /(\/\/[^\n]*|#[^\n]*|\/\*[\s\S]*?\*\/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\b\d[\d_.]*(?:e[+-]?\d+)?\b|\b[A-Za-z_][\w]*\b)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(src))) {
    if (m.index > last) out.push({ t: src.slice(last, m.index), c: "" });
    const s = m[0];
    let c = "";
    if (s.startsWith("//") || s.startsWith("/*") || s.startsWith("#")) c = "tok-com";
    else if (/^["'`]/.test(s)) c = "tok-str";
    else if (/^\d/.test(s)) c = "tok-num";
    else if (KW.has(s)) c = "tok-kw";
    else if (src[re.lastIndex] === "(") c = "tok-fn";
    out.push({ t: s, c });
    last = re.lastIndex;
  }
  if (last < src.length) out.push({ t: src.slice(last), c: "" });
  return out;
}

function textOf(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (isValidElement(node)) return textOf((node.props as { children?: ReactNode }).children);
  return "";
}

export function CodeBlock({ children }: { children?: ReactNode }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  const child = Array.isArray(children) ? children[0] : children;
  const cls = isValidElement(child) ? String((child.props as { className?: string }).className ?? "") : "";
  const lang = /language-([\w+-]+)/.exec(cls)?.[1] ?? "";
  const code = textOf(children).replace(/\n$/, "");
  const copy = async () => {
    try { await navigator.clipboard.writeText(code); setCopied(true); setTimeout(() => setCopied(false), 1500); } catch { /* clipboard blocked */ }
  };
  return (
    <div className="code-block my-3 overflow-hidden rounded-xl border border-line">
      <div className="flex items-center justify-between bg-code px-3 py-1.5 text-xs text-[#9db0a6]">
        <span className="font-mono">{lang || t("ui.code")}</span>
        <button type="button" className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 hover:text-white" onClick={() => void copy()} aria-label={t("ui.copyCode")}>
          <Icon name={copied ? "check" : "copy"} size={13} />{copied ? t("ui.copied") : t("ui.copy")}
        </button>
      </div>
      <pre className="m-0 overflow-x-auto bg-code p-3 font-mono text-[13px] leading-relaxed text-[#e9f1ec]" tabIndex={0}>
        <code>{tokenize(code).map((tk, i) => (tk.c ? <span key={i} className={tk.c}>{tk.t}</span> : tk.t))}</code>
      </pre>
    </div>
  );
}
