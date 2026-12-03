import { lazy, Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { NavLink, useLocation, useNavigate } from "react-router-dom";
import { api } from "../api/adapter";
import { orch, useOrchestrator } from "../api/orchestrator";
import { approvals as approvalsV1 } from "../api/v1";
import { ROUTES } from "../routes";
import { CONTROL_TOOL, useActivity, useUi } from "../state/ui";
import { ApiError } from "../api/http";
import { BrandLockup, BrandMark } from "./Brand";
import { Avatar, fmtAgo } from "./common";
import { NotificationBell } from "./feature";
import { Icon } from "./Icon";

const ComputerPanel = lazy(() => import("./ComputerPanel"));
const TaskPanel = lazy(() => import("../screens/TaskCenter").then((m) => ({ default: m.TaskPanel })));

/** Pending approvals across legacy spend, v1 action cards and orchestrator tasks (for the rail badge). */
export function usePendingCount(): number {
  const legacy = useQuery({ queryKey: ["approvals", "pending"], queryFn: () => api.approvals.list("pending"), refetchInterval: 8000, retry: false });
  const v1 = useQuery({ queryKey: ["v1", "approvals", "pending"], queryFn: () => approvalsV1.all("pending"), refetchInterval: 12000, retry: false });
  const { available } = useOrchestrator();
  const tasks = useQuery({ queryKey: ["orch", "tasks", "awaiting_approval"], queryFn: () => orch.tasks("awaiting_approval"), enabled: available, refetchInterval: 8000, retry: false });
  return (legacy.data?.approvals.length ?? 0) + (v1.data?.items.length ?? 0) + (tasks.data?.length ?? 0);
}

interface NavItem { to: string; key: string; icon: string; badge?: "approvals"; end?: boolean; onClick?: () => void }
const NAV: { group: string; items: NavItem[] }[] = [
  { group: "workspace", items: [{ to: "/", key: "home", icon: "home", end: true }, { to: "/chat", key: "chat", icon: "chat" }, { to: "/tasks", key: "tasks", icon: "tasks" }, { to: "/approvals", key: "approvals", icon: "shield", badge: "approvals" }] },
  { group: "agents", items: [{ to: "/agents", key: "team", icon: "agents" }, { to: "/skills", key: "skills", icon: "wrench" }, { to: "/routines", key: "routines", icon: "repeat" }, { to: "/memory", key: "memory", icon: "brain" }] },
  { group: "studio", items: [{ to: "/files", key: "documents", icon: "file" }, { to: "/studio", key: "media", icon: "film" }, { to: "/code", key: "code", icon: "code" }, { to: "/computer", key: "computer", icon: "monitor" }] },
  { group: "admin", items: [{ to: "/spend", key: "spend", icon: "dollar" }, { to: "/connectors", key: "connections", icon: "plug" }, { to: "/health", key: "health", icon: "pulse" }, { to: "/help", key: "help", icon: "book" }, { to: "/settings", key: "settings", icon: "settings" }] },
];
/** Which nav label owns a path (for the top-bar breadcrumb). */
function navFor(path: string): { group: string; key: string } | null {
  for (const g of NAV) for (const it of g.items) if (it.end ? path === it.to : path === it.to || path.startsWith(`${it.to}/`)) return { group: g.group, key: it.key };
  return null;
}

function Sidebar({ collapsed = false, onNavigate }: { collapsed?: boolean; onNavigate?: () => void }) {
  const { t } = useTranslation();
  const n = usePendingCount();
  const { setNavCollapsed } = useUi();
  return (
    <div className="flex h-full flex-col">
      <div className={`flex h-14 shrink-0 items-center border-b border-line ${collapsed ? "justify-center px-2" : "gap-2 px-4"}`}>
        <NavLink to="/" className="flex min-w-0 items-center gap-2" aria-label={t("app.name")} onClick={onNavigate}>
          <BrandMark width={collapsed ? 34 : 38} />
          {!collapsed && <span className="min-w-0 leading-tight"><span className="block truncate text-[13px] font-semibold">{t("app.name")}</span><span className="block truncate text-[11px] text-[var(--faint)]">{t("app.tagline")}</span></span>}
        </NavLink>
      </div>
      <nav aria-label={t("nav.main")} className={`min-h-0 flex-1 overflow-y-auto pb-3 ${collapsed ? "px-2" : "px-3"}`}>
        {NAV.map((g) => (
          <div key={g.group} role="group" aria-label={t(`dash.g_${g.group}`)}>
            {collapsed ? <div className="mx-auto my-2.5 h-px w-6 bg-[var(--line)]" aria-hidden="true" /> : <div className="side-group">{t(`dash.g_${g.group}`)}</div>}
            <ul className="space-y-0.5">
              {g.items.map((it) => {
                const label = t(`dash.n_${it.key}`);
                return (
                  <li key={it.to}>
                    <NavLink to={it.to} end={it.end} title={collapsed ? label : undefined} aria-label={collapsed ? label : undefined} onClick={onNavigate}
                      className={({ isActive }) => `side-link ${isActive ? "active" : ""} ${collapsed ? "!justify-center !px-0" : ""}`}>
                      <Icon name={it.icon} size={16} />
                      {!collapsed && <span className="truncate">{label}</span>}
                      {it.badge && n > 0 && <span className={`count ${collapsed ? "absolute -right-1 -top-1" : ""}`} aria-label={t("ui.pendingCount", { count: n })}>{n}</span>}
                    </NavLink>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </nav>
      <div className={`shrink-0 border-t border-line p-2 ${collapsed ? "flex justify-center" : ""}`}>
        <NavLink to="/more" onClick={onNavigate} title={t("ui.allTools")} className={({ isActive }) => `side-link ${isActive ? "active" : ""} ${collapsed ? "!justify-center !px-0 w-8" : ""}`}>
          <Icon name="grid" size={16} />{!collapsed && <span>{t("ui.allTools")}</span>}
        </NavLink>
        {!onNavigate && (
          <button type="button" className={`side-link w-full ${collapsed ? "!justify-center !px-0 w-8" : ""}`} onClick={() => setNavCollapsed(!collapsed)}
            aria-label={collapsed ? t("dash.expandNav") : t("dash.collapseNav")} title={collapsed ? t("dash.expandNav") : t("dash.collapseNav")}>
            <Icon name="sidebar" size={16} />{!collapsed && <span>{t("dash.collapseNav")}</span>}
          </button>
        )}
      </div>
    </div>
  );
}

/** Grok-style list: AI teammates (orchestrator agents) with last activity, then chats. */
function ContextList() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const nav = useNavigate();
  const loc = useLocation();
  const [q, setQ] = useState("");
  const [allAgents, setAllAgents] = useState(false);
  const { activeConversation: active, setConversation, setSidebar, taskAgent, setTaskAgent, chatMode, setChatMode } = useUi();
  const convs = useQuery({ queryKey: ["conversations", q], queryFn: () => api.conversations.list(q) });
  const o = useOrchestrator();
  const tasks = useQuery({ queryKey: ["orch", "tasks", ""], queryFn: () => orch.tasks("", 60), enabled: o.available, refetchInterval: 10000 });
  const liveTasks = useActivity((s) => s.liveTasks);

  useEffect(() => {
    if (!active && convs.data?.active) setConversation(convs.data.active);
  }, [active, convs.data, setConversation]);

  const refresh = () => qc.invalidateQueries({ queryKey: ["conversations"] });
  const create = useMutation({ mutationFn: () => api.conversations.create(), onSuccess: (c) => { setConversation(c.id); void refresh(); nav("/chat"); setSidebar(false); } });
  const rename = useMutation({ mutationFn: ({ id, title }: { id: string; title: string }) => api.conversations.rename(id, title), onSuccess: refresh });
  const remove = useMutation({ mutationFn: (id: string) => api.conversations.remove(id), onSuccess: (r) => { setConversation(r.active); void refresh(); } });

  const pick = (id: string) => {
    setConversation(id);
    void api.conversations.select(id).catch(() => undefined);
    if (loc.pathname !== "/chat") nav("/chat");
    setSidebar(false);
  };
  const pickAgent = (id: string | null) => {
    setTaskAgent(id);
    setChatMode(id ? "task" : "chat");
    if (loc.pathname !== "/chat") nav("/chat");
    setSidebar(false);
  };

  const lastFor = useMemo(() => {
    const m = new Map<string, { text: string; at?: number; live: boolean }>();
    for (const tk of tasks.data ?? []) {
      for (const a of tk.agents ?? []) {
        if (!m.has(a)) m.set(a, { text: tk.request, at: tk.updated_at, live: liveTasks.includes(tk.id) || ["executing", "planning", "validating"].includes(String(tk.status)) });
      }
    }
    return m;
  }, [tasks.data, liveTasks]);
  const agents = [...o.agents].sort((a, b) => (lastFor.get(b.id)?.at ?? 0) - (lastFor.get(a.id)?.at ?? 0));
  const ql = q.toLowerCase();

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-2 px-3 pb-2 pt-3">
        <button type="button" className="btn-primary flex-1" onClick={() => create.mutate()}><Icon name="plus" size={15} />{t("sidebar.newChat")}</button>
        <button type="button" className="icon-btn md:hidden" aria-label={t("nav.closeMenu")} onClick={() => setSidebar(false)}><Icon name="close" /></button>
      </div>
      <div className="px-3 pb-2">
        <label className="sr-only" htmlFor="chat-search">{t("sidebar.searchChats")}</label>
        <div className="relative">
          <span className="muted pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2"><Icon name="search" size={15} /></span>
          <input id="chat-search" className="input pl-8" type="search" placeholder={t("sidebar.searchChats")} value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        <h2 className="muted flex items-center justify-between px-2 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-wider">
          {t("ui.teammates")}
          {o.available && <NavLink to="/agents" className="normal-case tracking-normal hover:underline" onClick={() => setSidebar(false)}>{t("ui.manage")}</NavLink>}
        </h2>
        {o.loading && <div className="px-2 py-1"><span className="spinner" aria-hidden="true" /></div>}
        {o.missing && <p className="muted px-2 pb-2 text-xs" title={t("ui.orchMissing")}>{t("ui.teammatesOff")}</p>}
        {o.available && (
          <ul aria-label={t("ui.teammates")} className="space-y-0.5">
            <li>
              <button type="button" className={`list-row ${taskAgent === null && chatMode === "task" ? "active" : ""}`} onClick={() => pickAgent(null)}>
                <Avatar name="Auto" emoji="✨" color="linear-gradient(135deg,var(--accent),var(--accent-2))" />
                <span className="min-w-0 flex-1"><span className="block truncate text-sm font-medium">{t("ui.autoTeam")}</span><span className="muted block truncate text-xs">{t("ui.autoTeamHint")}</span></span>
              </button>
            </li>
            {agents.filter((a) => !ql || a.name.toLowerCase().includes(ql)).slice(0, allAgents || ql ? undefined : 5).map((a) => {
              const last = lastFor.get(a.id);
              return (
                <li key={a.id}>
                  <button type="button" className={`list-row ${taskAgent === a.id ? "active" : ""}`} onClick={() => pickAgent(a.id)} aria-current={taskAgent === a.id ? "true" : undefined}>
                    <Avatar name={a.name} emoji={a.avatar} color={a.color} live={last?.live} />
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-1"><span className="truncate text-sm font-medium">{a.name}</span><span className="muted ml-auto text-[11px]">{fmtAgo(last?.at)}</span></span>
                      <span className="muted block truncate text-xs">{last?.text ?? a.description ?? a.role}</span>
                    </span>
                  </button>
                </li>
              );
            })}
            {!ql && agents.length > 5 && (
              <li><button type="button" className="btn-ghost w-full justify-start text-xs muted" aria-expanded={allAgents} onClick={() => setAllAgents(!allAgents)}>
                <Icon name="chevronDown" size={14} className={allAgents ? "rotate-180" : ""} />{allAgents ? t("ui.showLess") : t("ui.showAll", { n: agents.length })}</button></li>
            )}
          </ul>
        )}
        <h2 className="muted px-2 pb-1 pt-4 text-[11px] font-semibold uppercase tracking-wider">{t("sidebar.chats")}</h2>
        <ul aria-label={t("sidebar.chats")} className="space-y-0.5">
          {convs.isPending && <li className="px-2"><span className="spinner" aria-hidden="true" /></li>}
          {convs.data?.conversations.length === 0 && <li className="muted px-2 text-sm">{t("sidebar.noChats")}</li>}
          {convs.data?.conversations.map((c) => (
            <li key={c.id} className={`group list-row !py-1 ${c.id === active && loc.pathname === "/chat" ? "active" : ""}`}>
              <button type="button" className="flex min-w-0 flex-1 items-center gap-2 py-1 text-left" aria-current={c.id === active ? "true" : undefined} onClick={() => pick(c.id)}>
                <Icon name="chat" size={15} className="muted" />
                <span className="min-w-0 flex-1 truncate text-sm">{c.title}</span>
                <span className="muted text-[11px] group-hover:hidden">{fmtAgo(c.updated_at)}</span>
              </button>
              <span className="hidden gap-0.5 group-focus-within:flex group-hover:flex">
                <button type="button" className="icon-btn !h-7 !w-7" aria-label={`${t("common.rename")}: ${c.title}`}
                  onClick={() => { const title = window.prompt(t("sidebar.renamePrompt"), c.title); if (title && title.trim()) rename.mutate({ id: c.id, title: title.trim() }); }}><Icon name="edit" size={14} /></button>
                <button type="button" className="icon-btn !h-7 !w-7 hover:!text-danger" aria-label={`${t("common.delete")}: ${c.title}`}
                  onClick={() => { if (window.confirm(t("common.confirmDelete"))) remove.mutate(c.id); }}><Icon name="trash" size={14} /></button>
              </span>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

function ModelPicker() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const setConversation = useUi((s) => s.setConversation);
  const a = useQuery({ queryKey: ["agents"], queryFn: api.agents.list, retry: false });
  const sel = useMutation({
    mutationFn: api.agents.select,
    onSuccess: () => { setConversation(null); void qc.invalidateQueries({ queryKey: ["agents"] }); void qc.invalidateQueries({ queryKey: ["conversations"] }); },
  });
  if (!a.data || a.data.agents.length === 0) return null;
  return (
    <>
      <label className="sr-only" htmlFor="model-picker">{t("ui.model")}</label>
      <select id="model-picker" className="input !w-auto max-w-[220px] !py-1.5 text-xs" value={a.data.active} disabled={sel.isPending}
        onChange={(e) => sel.mutate(e.target.value)} title={t("ui.modelHint")}>
        {a.data.agents.map((x) => <option key={x.id} value={x.id}>{x.name}{x.model ? ` · ${x.model}` : x.provider ? ` · ${x.provider}` : ""}</option>)}
      </select>
    </>
  );
}

function EnvPill() {
  const { t } = useTranslation();
  const h = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 30000, retry: false });
  if (!h.data) return null;
  const live = String(h.data.mode).toLowerCase() === "live";
  return (
    <NavLink to="/settings" className={`env-pill ${live ? "env-live" : "env-mock"}`} title={live ? t("dash.liveHint") : t("dash.mockHint")}>
      <span className="h-1.5 w-1.5 rounded-full bg-current" aria-hidden="true" />{live ? t("dash.live") : t("dash.mock")}
    </NavLink>
  );
}

function ProfileMenu() {
  const { t } = useTranslation();
  const { theme, setTheme, lang, setLang, setHelp } = useUi();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const u = useQuery({ queryKey: ["update"], queryFn: api.updates.check, retry: false, staleTime: 60000, enabled: open });
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", close);
    window.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", close); window.removeEventListener("keydown", esc); };
  }, [open]);
  return (
    <div className="relative" ref={ref}>
      <button type="button" className="flex h-8 items-center gap-2 rounded-lg pl-1 pr-1.5 transition hover:bg-[var(--hover)]" aria-haspopup="menu" aria-expanded={open} aria-label={t("dash.profile")} onClick={() => setOpen(!open)}>
        <span className="grid h-6 w-6 place-items-center rounded-full bg-[var(--accent)] text-[11px] font-bold text-ink" aria-hidden="true">TM</span>
        <Icon name="chevronDown" size={13} className="hidden text-[var(--muted)] sm:block" />
      </button>
      {open && (
        <div className="menu" role="menu">
          <div className="flex items-center gap-3 border-b border-line px-2.5 pb-2.5 pt-1.5">
            <BrandMark width={34} />
            <div className="min-w-0"><p className="truncate text-[13px] font-semibold">{t("dash.owner")}</p><p className="truncate text-[11px] text-[var(--muted)]">{t("app.name")} · {u.data?.current ?? "–"}</p></div>
          </div>
          <div className="py-1">
            <button type="button" role="menuitem" className="menu-item" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}><Icon name={theme === "dark" ? "sun" : "moon"} size={15} />{t("palette.toggleTheme")}</button>
            <div className="menu-item"><Icon name="globe" size={15} />
              <label className="sr-only" htmlFor="lang-select">{t("sidebar.language")}</label>
              <select id="lang-select" className="input !h-7 !py-0" value={lang} onChange={(e) => setLang(e.target.value === "te" ? "te" : "en")}>
                <option value="en">English</option><option value="te">తెలుగు</option>
              </select>
            </div>
            <button type="button" role="menuitem" className="menu-item" onClick={() => { setOpen(false); setHelp(true); }}><Icon name="keyboard" size={15} />{t("ui.shortcuts")}<span className="kbd ml-auto">Ctrl /</span></button>
          </div>
          <div className="border-t border-line py-1">
            <NavLink role="menuitem" to="/settings" className="menu-item" onClick={() => setOpen(false)}><Icon name="settings" size={15} />{t("nav.settings")}</NavLink>
            <NavLink role="menuitem" to="/settings" className="menu-item" onClick={() => setOpen(false)}><Icon name="info" size={15} />{t("ui.about")}</NavLink>
            <NavLink role="menuitem" to="/updates" className="menu-item" onClick={() => setOpen(false)}><Icon name="download2" size={15} />{t("nav.updates")}{u.data?.available && <span className="count">1</span>}</NavLink>
          </div>
        </div>
      )}
    </div>
  );
}

function TopBar({ onToggleList }: { onToggleList: () => void }) {
  const { t } = useTranslation();
  const loc = useLocation();
  const { panel, setPanel, setSidebar, setPalette } = useUi();
  const items = useActivity((s) => s.items);
  const controlling = items.some((x) => CONTROL_TOOL.test(x.tool) && x.status === "running");
  const here = navFor(loc.pathname);
  const route = ROUTES.find((r) => r.path !== "/" && loc.pathname.startsWith(r.path));
  const isChat = loc.pathname === "/chat";
  return (
    <header className="flex h-14 shrink-0 items-center gap-2 border-b border-line bg-[var(--bg-2)] px-3 md:px-4">
      <button type="button" className="icon-btn md:hidden" aria-label={t("nav.openMenu")} onClick={() => setSidebar(true)}><Icon name="menu" /></button>
      {isChat && <button type="button" className="icon-btn hidden lg:inline-grid" aria-label={t("ui.kSidebar")} title={`${t("ui.kSidebar")} (Ctrl+B)`} onClick={onToggleList}><Icon name="sidebar" size={16} /></button>}
      <div className="flex min-w-0 items-center gap-1.5 text-[13px]">
        {here && <span className="hidden text-[var(--faint)] sm:inline">{t(`dash.g_${here.group}`)}</span>}
        {here && <span className="hidden text-[var(--faint)] sm:inline" aria-hidden="true">/</span>}
        <span className="truncate font-semibold">{here ? t(`dash.n_${here.key}`) : route ? t(`nav.${route.key}`) : t("dash.n_home")}</span>
        {isChat && <span className="ml-2 hidden md:inline"><ModelPicker /></span>}
      </div>
      <div className="flex flex-1 justify-center px-2">
        <button type="button" className="search-trigger hidden sm:flex" onClick={() => setPalette(true)} aria-label={t("palette.title")}>
          <Icon name="search" size={14} /><span className="flex-1 truncate text-left">{t("dash.searchPlaceholder")}</span><span className="kbd">Ctrl K</span>
        </button>
      </div>
      <button type="button" className="icon-btn sm:hidden" onClick={() => setPalette(true)} aria-label={t("palette.title")}><Icon name="search" /></button>
      <EnvPill />
      {controlling && (
        <button type="button" className="badge control-banner hidden font-semibold sm:inline-flex" onClick={() => setPanel("computer")}>
          <span className="live-dot h-2 w-2 rounded-full" aria-hidden="true" />{t("ui.aiControlling")}
        </button>
      )}
      <button type="button" className={`btn btn-sm ${panel === "computer" ? "!border-[var(--accent-text)]" : ""}`} aria-pressed={panel === "computer"} onClick={() => setPanel(panel === "computer" ? null : "computer")} title={`${t("ui.screen")} (Ctrl+.)`}>
        <Icon name="monitor" size={14} /><span className="hidden lg:inline">{t("ui.screen")}</span>
      </button>
      <button type="button" className={`icon-btn ${panel === "task" ? "!text-[var(--accent-text)]" : ""}`} aria-pressed={panel === "task"} aria-label={t("ui.taskPanel")} title={t("ui.taskPanel")} onClick={() => setPanel(panel === "task" ? null : "task")}>
        <Icon name="panel" size={17} />
      </button>
      <NotificationBell />
      <ProfileMenu />
    </header>
  );
}

function BottomNav() {
  const { t } = useTranslation();
  const n = usePendingCount();
  return (
    <nav aria-label={t("ui.quickNav")} className="flex justify-around border-t border-line bg-[var(--bg-2)] px-1 py-1 md:hidden">
      {ROUTES.filter((r) => r.bottom).map((r) => (
        <NavLink key={r.path} to={r.path} end={r.path === "/"}
          className={({ isActive }) => `relative flex min-w-[56px] flex-col items-center gap-0.5 rounded-lg px-2 py-1 text-[11px] ${isActive ? "font-semibold text-[var(--text)]" : "muted"}`}>
          <Icon name={r.icon} size={19} />
          <span>{t(`nav.${r.key}`)}</span>
          {r.key === "approvals" && n > 0 && <span className="count absolute right-2 top-0">{n}</span>}
        </NavLink>
      ))}
    </nav>
  );
}

interface Command { id: string; label: string; icon: string; hint?: string; run: () => void }

export function CommandPalette() {
  const { t } = useTranslation();
  const open = useUi((s) => s.paletteOpen);
  const setOpen = useUi((s) => s.setPalette);
  const { theme, setTheme, lang, setLang, setConversation, setPanel, setChatMode, setHelp } = useUi();
  const nav = useNavigate();
  const [q, setQ] = useState("");
  const [idx, setIdx] = useState(0);

  const commands: Command[] = useMemo(() => [
    { id: "new", icon: "plus", label: t("sidebar.newChat"), hint: "Alt N", run: () => { void api.conversations.create().then((c) => { setConversation(c.id); nav("/chat"); }); } },
    { id: "task", icon: "tasks", label: t("ui.newTask"), run: () => { setChatMode("task"); nav("/chat"); } },
    { id: "screen", icon: "monitor", label: t("ui.openScreen"), hint: "Ctrl .", run: () => setPanel("computer") },
    ...NAV.flatMap((g) => g.items.map((it) => ({ id: it.to, icon: it.icon, label: t(`dash.n_${it.key}`), hint: t(`dash.g_${g.group}`), run: () => nav(it.to) }))),
    ...ROUTES.filter((r) => !navFor(r.path)).map((r) => ({ id: r.path, icon: r.icon, label: t(`nav.${r.key}`, { defaultValue: r.key }), run: () => nav(r.path) })),
    { id: "theme", icon: theme === "dark" ? "sun" : "moon", label: t("palette.toggleTheme"), run: () => setTheme(theme === "dark" ? "light" : "dark") },
    { id: "lang", icon: "globe", label: `${t("palette.switchLang")} (${lang === "en" ? "తెలుగు" : "English"})`, run: () => setLang(lang === "en" ? "te" : "en") },
    { id: "help", icon: "keyboard", label: t("ui.shortcuts"), hint: "Ctrl /", run: () => setHelp(true) },
  ], [t, nav, theme, setTheme, lang, setLang, setConversation, setPanel, setChatMode, setHelp]);

  const convs = useQuery({ queryKey: ["conversations", "palette", q], queryFn: () => api.conversations.list(q), enabled: open && q.trim().length > 1, retry: false });
  const convCmds: Command[] = (convs.data?.conversations ?? []).slice(0, 6).map((c) => ({ id: `conv:${c.id}`, icon: "chat", label: c.title, hint: t("sidebar.chats"),
    run: () => { setConversation(c.id); void api.conversations.select(c.id).catch(() => undefined); nav("/chat"); } }));
  const filtered = [...commands.filter((c) => c.label.toLowerCase().includes(q.toLowerCase())), ...convCmds];
  useEffect(() => { setIdx(0); }, [q, open]);
  const choose = (c: Command | undefined) => { if (!c) return; setOpen(false); setQ(""); c.run(); };

  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-black/40" />
        <Dialog.Content className="fixed left-1/2 top-[12vh] z-50 w-[min(600px,calc(100vw-32px))] -translate-x-1/2 overflow-hidden rounded-tm border border-line bg-panel shadow-tm" aria-describedby={undefined}>
          <Dialog.Title className="sr-only">{t("palette.title")}</Dialog.Title>
          <div className="flex items-center gap-2 border-b border-line px-3">
            <Icon name="search" className="muted" />
            <input autoFocus className="w-full bg-transparent py-3 text-sm outline-none" role="combobox" aria-expanded="true" aria-controls="palette-list"
              aria-activedescendant={filtered[idx] ? `cmd-${idx}` : undefined} aria-label={t("palette.title")} placeholder={t("palette.placeholder")} value={q}
              onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "ArrowDown") { e.preventDefault(); setIdx((i) => Math.min(filtered.length - 1, i + 1)); }
                else if (e.key === "ArrowUp") { e.preventDefault(); setIdx((i) => Math.max(0, i - 1)); }
                else if (e.key === "Enter") { e.preventDefault(); choose(filtered[idx]); }
              }} />
          </div>
          <ul id="palette-list" role="listbox" className="max-h-[60vh] overflow-y-auto p-2">
            {filtered.length === 0 && <li className="muted p-2 text-sm">{t("palette.noResults")}</li>}
            {filtered.map((c, i) => (
              <li key={c.id} id={`cmd-${i}`} role="option" aria-selected={i === idx}
                className={`flex cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm ${i === idx ? "bg-[var(--hover)]" : ""}`}
                onMouseEnter={() => setIdx(i)} onClick={() => choose(c)}>
                <Icon name={c.icon} size={16} className="muted" /><span className="flex-1 truncate">{c.label}</span>{c.hint && <span className="text-[11px] text-[var(--faint)]">{c.hint}</span>}
              </li>
            ))}
          </ul>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function ShortcutsHelp() {
  const { t } = useTranslation();
  const open = useUi((s) => s.helpOpen);
  const setOpen = useUi((s) => s.setHelp);
  const rows: [string, string][] = [
    ["Ctrl K", t("palette.title")], ["Ctrl Space", t("ui.kVoice")], ["Alt N", t("sidebar.newChat")], ["Ctrl .", t("ui.kScreen")],
    ["Ctrl B", t("ui.kSidebar")], ["Ctrl /", t("ui.shortcuts")], ["Enter", t("chat.send")], ["Shift Enter", t("ui.kNewline")], ["Esc", t("ui.kClose")],
  ];
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-black/40" />
        <Dialog.Content className="fixed left-1/2 top-[15vh] z-50 w-[min(440px,calc(100vw-32px))] -translate-x-1/2 rounded-tm border border-line bg-panel p-5 shadow-tm" aria-describedby={undefined}>
          <Dialog.Title className="mb-3 text-lg font-bold">{t("ui.shortcuts")}</Dialog.Title>
          <dl className="space-y-2 text-sm">
            {rows.map(([k, v]) => <div key={k} className="flex items-center justify-between gap-4"><dt>{v}</dt><dd><span className="kbd">{k}</span></dd></div>)}
          </dl>
          <Dialog.Close className="btn mt-4 w-full">{t("common.close")}</Dialog.Close>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function useGlobalKeys() {
  const nav = useNavigate();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const s = useUi.getState();
      const k = e.key.toLowerCase();
      if ((e.ctrlKey || e.metaKey) && k === "k") { e.preventDefault(); s.setPalette(!s.paletteOpen); }
      else if ((e.ctrlKey || e.metaKey) && k === "/") { e.preventDefault(); s.setHelp(!s.helpOpen); }
      else if ((e.ctrlKey || e.metaKey) && k === ".") { e.preventDefault(); s.setPanel(s.panel === "computer" ? null : "computer"); }
      else if ((e.ctrlKey || e.metaKey) && k === "b") { e.preventDefault(); s.setSidebar(!s.sidebarOpen); listToggle(); }
      else if (e.altKey && k === "n") {
        e.preventDefault();
        void api.conversations.create().then((c) => { s.setConversation(c.id); nav("/chat"); }).catch(() => undefined);
      } else if (e.key === "Escape" && s.panel && !s.paletteOpen && !s.helpOpen) s.setPanel(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [nav]);
}

let listToggle: () => void = () => undefined;

/** Shown when the window has no local session cookie (opened outside the desktop window / bootstrap link used). */
function SessionGate() {
  const { t } = useTranslation();
  return (
    <div className="grid h-full place-items-center bg-bg p-6 text-center">
      <div className="max-w-md">
        <div className="mb-6 flex justify-center"><BrandLockup width={220} /></div>
        <h1 className="text-xl font-bold">{t("ui.sessionTitle")}</h1>
        <p className="muted mt-2 text-sm">{t("ui.sessionBody")}</p>
        <button type="button" className="btn-primary mt-5" onClick={() => window.location.reload()}>{t("ui.reload")}</button>
      </div>
    </div>
  );
}

function FirstRun() {
  const nav = useNavigate();
  const loc = useLocation();
  const status = useQuery({ queryKey: ["product-status"], queryFn: () => api.product.status(), retry: false, staleTime: 30_000 });
  useEffect(() => {
    if (status.data && !status.data.onboarding_complete && loc.pathname !== "/welcome") nav("/welcome");
  }, [status.data, loc.pathname, nav]);
  return null;
}

export function Layout({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  const loc = useLocation();
  const open = useUi((s) => s.sidebarOpen);
  const setSidebar = useUi((s) => s.setSidebar);
  const collapsed = useUi((s) => s.navCollapsed);
  const panel = useUi((s) => s.panel);
  const setPanel = useUi((s) => s.setPanel);
  const [listHidden, setListHidden] = useState(false);
  listToggle = () => setListHidden((h) => !h);
  useGlobalKeys();
  const isChat = loc.pathname === "/chat";
  const session = useQuery({ queryKey: ["conversations", ""], queryFn: () => api.conversations.list(""), retry: false });
  if (session.error instanceof ApiError && session.error.status === 401) return <SessionGate />;
  return (
    <>
    <FirstRun />
    <div className="flex h-full overflow-hidden bg-bg">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:m-2 focus:rounded focus:bg-bg2 focus:p-2">{t("app.skip")}</a>
      <aside className={`hidden shrink-0 border-r border-line bg-[var(--rail)] transition-[width] md:block ${collapsed ? "w-[60px]" : "w-[236px]"}`}>
        <Sidebar collapsed={collapsed} />
      </aside>
      {open && <div className="fixed inset-0 z-20 bg-black/50 md:hidden" onClick={() => setSidebar(false)} aria-hidden="true" />}
      <aside className={`fixed inset-y-0 left-0 z-30 flex w-[290px] flex-col border-r border-line bg-[var(--rail)] transition-transform md:hidden ${open ? "translate-x-0" : "-translate-x-full"}`}
        aria-label={t("nav.main")} aria-hidden={!open || undefined}>
        {open && <>
          <div className={isChat ? "max-h-[55%] shrink-0 overflow-hidden" : "min-h-0 flex-1"}><Sidebar onNavigate={() => setSidebar(false)} /></div>
          {isChat && <div className="min-h-0 flex-1 border-t border-line" aria-label={t("ui.teammatesAndChats")}><ContextList /></div>}
        </>}
      </aside>
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <TopBar onToggleList={() => setListHidden((h) => !h)} />
        <div className="flex min-h-0 flex-1">
          {isChat && !listHidden && (
            <aside className="hidden w-[272px] shrink-0 border-r border-line bg-[var(--bg-2)] md:block" aria-label={t("ui.teammatesAndChats")}>
              <ContextList />
            </aside>
          )}
          <main id="main" className="min-h-0 min-w-0 flex-1 overflow-y-auto" tabIndex={-1}>{children}</main>
          {panel && (
            <>
              <div className="fixed inset-0 z-20 bg-black/50 xl:hidden" onClick={() => setPanel(null)} aria-hidden="true" />
              <aside className="fixed inset-y-0 right-0 z-30 w-[min(480px,100vw)] border-l border-line bg-[var(--bg-2)] xl:static xl:z-auto xl:w-[440px] 2xl:w-[520px]"
                aria-label={panel === "computer" ? t("ui.computer") : t("ui.taskPanel")}>
                <Suspense fallback={<div className="p-4"><span className="spinner" /></div>}>
                  {panel === "computer" ? <ComputerPanel /> : <TaskPanel />}
                </Suspense>
              </aside>
            </>
          )}
        </div>
        <BottomNav />
      </div>
      <CommandPalette />
      <ShortcutsHelp />
    </div>
    </>
  );
}
