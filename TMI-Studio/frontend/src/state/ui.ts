import { create } from "zustand";

export type Theme = "dark" | "light";
export type Lang = "en" | "te";
export type Panel = "computer" | "task" | null;
export type ChatMode = "chat" | "task";

function read(key: string, fallback: string): string {
  try { return localStorage.getItem(key) ?? fallback; } catch { return fallback; }
}
function write(key: string, value: string): void {
  try { localStorage.setItem(key, value); } catch { /* private window */ }
}

interface UiState {
  theme: Theme;
  lang: Lang;
  sidebarOpen: boolean;
  /** Desktop left nav collapsed to icons (persisted UI preference). */
  navCollapsed: boolean;
  paletteOpen: boolean;
  helpOpen: boolean;
  activeConversation: string | null;
  /** Right-hand side panel (computer live view or task timeline). */
  panel: Panel;
  /** Orchestrator task shown in the task panel. */
  activeTask: string | null;
  /** Composer mode: classic chat run or a multi-agent task. */
  chatMode: ChatMode;
  /** Teammate (orchestrator agent id) the composer targets in task mode; null = Chief of Staff decides. */
  taskAgent: string | null;
  setTheme: (t: Theme) => void;
  setLang: (l: Lang) => void;
  setSidebar: (open: boolean) => void;
  setNavCollapsed: (v: boolean) => void;
  setPalette: (open: boolean) => void;
  setHelp: (open: boolean) => void;
  setConversation: (id: string | null) => void;
  setPanel: (p: Panel) => void;
  openTask: (id: string) => void;
  setChatMode: (m: ChatMode) => void;
  setTaskAgent: (id: string | null) => void;
}

/** UI preferences only. Never put secrets, keys or form values in this store. */
export const useUi = create<UiState>((set) => ({
  theme: (read("tmi.theme", "dark") === "light" ? "light" : "dark"),
  lang: (read("tmi.lang", "en") === "te" ? "te" : "en"),
  sidebarOpen: false,
  navCollapsed: read("tmi.navCollapsed", "0") === "1",
  paletteOpen: false,
  helpOpen: false,
  activeConversation: null,
  panel: null,
  activeTask: null,
  chatMode: "chat",
  taskAgent: null,
  setTheme: (theme) => { write("tmi.theme", theme); set({ theme }); },
  setLang: (lang) => { write("tmi.lang", lang); set({ lang }); },
  setSidebar: (sidebarOpen) => set({ sidebarOpen }),
  setNavCollapsed: (navCollapsed) => { write("tmi.navCollapsed", navCollapsed ? "1" : "0"); set({ navCollapsed }); },
  setPalette: (paletteOpen) => set({ paletteOpen }),
  setHelp: (helpOpen) => set({ helpOpen }),
  setConversation: (activeConversation) => set({ activeConversation }),
  setPanel: (panel) => set({ panel }),
  openTask: (activeTask) => set({ activeTask, panel: "task" }),
  setChatMode: (chatMode) => set({ chatMode }),
  setTaskAgent: (taskAgent) => set({ taskAgent }),
}));

/** Live tool activity (chat runs + orchestrator tasks) shown in the Computer panel. */
export interface Activity {
  key: string;
  ts: number;
  source: "run" | "task";
  sourceId: string;
  tool: string;
  status: string;
  detail: string;
  media: string[];
}

interface ActivityState {
  items: Activity[];
  liveRuns: string[];
  liveTasks: string[];
  push: (a: Omit<Activity, "ts"> & { ts?: number }) => void;
  setRunLive: (id: string, live: boolean) => void;
  setTaskLive: (id: string, live: boolean) => void;
  clear: () => void;
}

export const useActivity = create<ActivityState>((set) => ({
  items: [],
  liveRuns: [],
  liveTasks: [],
  push: (a) => set((s) => {
    const entry: Activity = { ...a, ts: a.ts ?? Date.now() };
    const idx = s.items.findIndex((x) => x.key === a.key);
    if (idx >= 0) {
      const items = s.items.slice();
      items[idx] = { ...items[idx]!, ...entry, ts: items[idx]!.ts, media: entry.media.length ? entry.media : items[idx]!.media };
      return { items };
    }
    return { items: [entry, ...s.items].slice(0, 200) };
  }),
  setRunLive: (id, live) => set((s) => ({ liveRuns: live ? Array.from(new Set([...s.liveRuns, id])) : s.liveRuns.filter((x) => x !== id) })),
  setTaskLive: (id, live) => set((s) => ({ liveTasks: live ? Array.from(new Set([...s.liveTasks, id])) : s.liveTasks.filter((x) => x !== id) })),
  clear: () => set({ items: [] }),
}));

export const CONTROL_TOOL = /^(browser|desktop)_/;
