import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { NavLink, useNavigate } from "react-router-dom";
import { api } from "../api/adapter";
import { approvals as approvalsV1 } from "../api/v1";
import { ROUTES } from "../routes";
import { useUi } from "../state/ui";
import { NotificationBell } from "./feature";

function Sidebar() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const nav = useNavigate();
  const [q, setQ] = useState("");
  const active = useUi((s) => s.activeConversation);
  const setConversation = useUi((s) => s.setConversation);
  const setSidebar = useUi((s) => s.setSidebar);
  const convs = useQuery({ queryKey: ["conversations", q], queryFn: () => api.conversations.list(q) });

  useEffect(() => {
    if (!active && convs.data?.active) setConversation(convs.data.active);
  }, [active, convs.data, setConversation]);

  const refresh = () => qc.invalidateQueries({ queryKey: ["conversations"] });
  const create = useMutation({ mutationFn: () => api.conversations.create(), onSuccess: (c) => { setConversation(c.id); void refresh(); nav("/"); setSidebar(false); } });
  const rename = useMutation({ mutationFn: ({ id, title }: { id: string; title: string }) => api.conversations.rename(id, title), onSuccess: refresh });
  const remove = useMutation({ mutationFn: (id: string) => api.conversations.remove(id), onSuccess: (r) => { setConversation(r.active); void refresh(); } });

  const pick = (id: string) => {
    setConversation(id);
    void api.conversations.select(id).catch(() => undefined);
    nav("/");
    setSidebar(false);
  };

  return (
    <div className="flex h-full min-h-0 flex-col gap-3">
      <button type="button" className="btn-primary w-full justify-center" onClick={() => create.mutate()}>＋ {t("sidebar.newChat")}</button>
      <label className="sr-only" htmlFor="chat-search">{t("sidebar.searchChats")}</label>
      <input id="chat-search" className="input" type="search" placeholder={t("sidebar.searchChats")} value={q} onChange={(e) => setQ(e.target.value)} />
      <h2 className="muted px-1 text-xs font-semibold uppercase tracking-wide">{t("sidebar.chats")}</h2>
      <ul className="-mx-1 min-h-0 flex-1 overflow-y-auto px-1" aria-label={t("sidebar.chats")}>
        {convs.data?.conversations.length === 0 && <li className="muted px-2 text-sm">{t("sidebar.noChats")}</li>}
        {convs.data?.conversations.map((c) => (
          <li key={c.id} className={`group flex items-center gap-1 rounded-lg ${c.id === active ? "bg-glass ring-1 ring-line" : ""}`}>
            <button type="button" className="min-w-0 flex-1 truncate px-2 py-1.5 text-left text-sm" aria-current={c.id === active ? "true" : undefined} onClick={() => pick(c.id)}>{c.title}</button>
            <button type="button" className="btn-sm rounded opacity-60 hover:opacity-100 focus:opacity-100" aria-label={`${t("common.rename")}: ${c.title}`}
              onClick={() => { const title = window.prompt(t("sidebar.renamePrompt"), c.title); if (title && title.trim()) rename.mutate({ id: c.id, title: title.trim() }); }}>✎</button>
            <button type="button" className="btn-sm rounded text-danger opacity-60 hover:opacity-100 focus:opacity-100" aria-label={`${t("common.delete")}: ${c.title}`}
              onClick={() => { if (window.confirm(t("common.confirmDelete"))) remove.mutate(c.id); }}>🗑</button>
          </li>
        ))}
      </ul>
      <TopLinks />
      <Prefs />
    </div>
  );
}

function TopLinks() {
  const { t } = useTranslation();
  const setSidebar = useUi((s) => s.setSidebar);
  const pending = useQuery({ queryKey: ["v1", "approvals", "pending"], queryFn: () => approvalsV1.all("pending"), refetchInterval: 10000 });
  const n = pending.data?.items.length ?? 0;
  const links = ROUTES.filter((r) => !r.bottom && r.path !== "/");
  return (
    <nav aria-label={t("nav.more")} className="grid grid-cols-2 gap-1 text-sm">
      {links.map((r) => (
        <NavLink key={r.path} to={r.path} onClick={() => setSidebar(false)}
          className={({ isActive }) => `flex items-center gap-1.5 rounded-lg px-2 py-1 ${isActive ? "bg-glass ring-1 ring-line" : "hover:bg-glass"}`}>
          <span aria-hidden="true">{r.icon}</span>{t(`nav.${r.key}`)}
          {r.key === "approvals" && n > 0 && <span className="badge ml-auto" aria-label={`${n}`}>{n}</span>}
        </NavLink>
      ))}
    </nav>
  );
}

function Prefs() {
  const { t } = useTranslation();
  const { theme, setTheme, lang, setLang } = useUi();
  return (
    <div className="flex gap-2 border-t border-line pt-3 text-sm">
      <button type="button" className="btn flex-1 justify-center" aria-label={`${t("sidebar.theme")}: ${theme === "dark" ? t("sidebar.dark") : t("sidebar.light")}`} onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>
        {theme === "dark" ? "☾" : "☀"} {theme === "dark" ? t("sidebar.dark") : t("sidebar.light")}
      </button>
      <label className="sr-only" htmlFor="lang-select">{t("sidebar.language")}</label>
      <select id="lang-select" className="input flex-1" value={lang} onChange={(e) => setLang(e.target.value === "te" ? "te" : "en")}>
        <option value="en">English</option>
        <option value="te">తెలుగు</option>
      </select>
    </div>
  );
}

function BottomNav() {
  const { t } = useTranslation();
  return (
    <nav aria-label={t("nav.main")} className="flex gap-1 overflow-x-auto border-t border-line bg-panel px-2 py-1 backdrop-blur">
      {[ROUTES[0]!, ...ROUTES.filter((r) => r.bottom)].map((r) => (
        <NavLink key={r.path} to={r.path} end={r.path === "/"}
          className={({ isActive }) => `flex min-w-[64px] flex-col items-center rounded-lg px-2 py-1 text-[11px] ${isActive ? "bg-glass text-accent" : "muted hover:bg-glass"}`}>
          <span aria-hidden="true" className="text-base">{r.icon}</span>
          <span>{t(`nav.${r.key}`)}</span>
        </NavLink>
      ))}
    </nav>
  );
}

interface Command { id: string; label: string; run: () => void }

export function CommandPalette() {
  const { t } = useTranslation();
  const open = useUi((s) => s.paletteOpen);
  const setOpen = useUi((s) => s.setPalette);
  const { theme, setTheme, lang, setLang, setConversation } = useUi();
  const nav = useNavigate();
  const [q, setQ] = useState("");
  const [idx, setIdx] = useState(0);
  const listRef = useRef<HTMLUListElement>(null);

  const commands: Command[] = useMemo(() => [
    { id: "new", label: t("sidebar.newChat"), run: () => { void api.conversations.create().then((c) => { setConversation(c.id); nav("/"); }); } },
    ...ROUTES.map((r) => ({ id: r.path, label: `${r.icon} ${t(`nav.${r.key}`)}`, run: () => nav(r.path) })),
    { id: "theme", label: t("palette.toggleTheme"), run: () => setTheme(theme === "dark" ? "light" : "dark") },
    { id: "lang", label: `${t("palette.switchLang")} (${lang === "en" ? "తెలుగు" : "English"})`, run: () => setLang(lang === "en" ? "te" : "en") },
  ], [t, nav, theme, setTheme, lang, setLang, setConversation]);

  const filtered = commands.filter((c) => c.label.toLowerCase().includes(q.toLowerCase()));

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setOpen(!useUi.getState().paletteOpen); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [setOpen]);
  useEffect(() => { setIdx(0); }, [q, open]);

  const choose = (c: Command | undefined) => { if (!c) return; setOpen(false); setQ(""); c.run(); };

  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-black/50" />
        <Dialog.Content className="fixed left-1/2 top-[12vh] z-50 w-[min(560px,calc(100vw-32px))] -translate-x-1/2 rounded-tm border border-line bg-bg2 p-3 shadow-tm" aria-describedby={undefined}>
          <Dialog.Title className="sr-only">{t("palette.title")}</Dialog.Title>
          <input
            autoFocus
            className="input"
            role="combobox"
            aria-expanded="true"
            aria-controls="palette-list"
            aria-activedescendant={filtered[idx] ? `cmd-${idx}` : undefined}
            aria-label={t("palette.title")}
            placeholder={t("palette.placeholder")}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") { e.preventDefault(); setIdx((i) => Math.min(filtered.length - 1, i + 1)); }
              else if (e.key === "ArrowUp") { e.preventDefault(); setIdx((i) => Math.max(0, i - 1)); }
              else if (e.key === "Enter") { e.preventDefault(); choose(filtered[idx]); }
            }}
          />
          <ul id="palette-list" role="listbox" ref={listRef} className="mt-2 max-h-80 overflow-y-auto">
            {filtered.length === 0 && <li className="muted p-2 text-sm">{t("palette.noResults")}</li>}
            {filtered.map((c, i) => (
              <li key={c.id} id={`cmd-${i}`} role="option" aria-selected={i === idx}
                className={`cursor-pointer rounded-lg px-2 py-1.5 text-sm ${i === idx ? "bg-glass ring-1 ring-accent" : ""}`}
                onMouseEnter={() => setIdx(i)} onClick={() => choose(c)}>{c.label}</li>
            ))}
          </ul>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

export function Layout({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  const open = useUi((s) => s.sidebarOpen);
  const setSidebar = useUi((s) => s.setSidebar);
  const setPalette = useUi((s) => s.setPalette);
  return (
    <div className="flex h-full flex-col md:grid md:grid-cols-[280px_1fr]">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:m-2 focus:rounded focus:bg-bg2 focus:p-2">{t("app.skip")}</a>
      {open && <div className="fixed inset-0 z-20 bg-black/40 md:hidden" onClick={() => setSidebar(false)} aria-hidden="true" />}
      <aside
        className={`fixed inset-y-0 left-0 z-30 w-[280px] border-r border-line bg-panel p-3 backdrop-blur-xl transition-transform md:static md:translate-x-0 ${open ? "translate-x-0" : "-translate-x-full"}`}
        aria-label={t("sidebar.chats")}
      >
        <div className="mb-3 flex items-center gap-2">
          <div className="grid h-8 w-8 place-items-center rounded-[10px] font-extrabold text-ink" style={{ background: "linear-gradient(135deg, var(--accent), var(--accent-2))" }} aria-hidden="true">TM</div>
          <div className="flex-1 leading-tight"><div className="font-bold">{t("app.name")}</div><div className="muted text-xs">{t("app.tagline")}</div></div>
          <span className="hidden md:block"><NotificationBell /></span>
          <button type="button" className="btn btn-sm md:hidden" aria-label={t("nav.closeMenu")} onClick={() => setSidebar(false)}>✕</button>
        </div>
        <div className="h-[calc(100%-48px)]"><Sidebar /></div>
      </aside>
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-2 border-b border-line px-3 py-2 md:hidden">
          <button type="button" className="btn btn-sm" aria-label={t("nav.openMenu")} onClick={() => setSidebar(true)}>☰</button>
          <span className="font-bold">{t("app.name")}</span>
          <span className="ml-auto"><NotificationBell /></span>
          <button type="button" className="btn btn-sm" onClick={() => setPalette(true)} aria-label={t("palette.title")}>⌘K</button>
        </header>
        <main id="main" className="min-h-0 flex-1 overflow-y-auto" tabIndex={-1}>{children}</main>
        <BottomNav />
      </div>
      <CommandPalette />
    </div>
  );
}
