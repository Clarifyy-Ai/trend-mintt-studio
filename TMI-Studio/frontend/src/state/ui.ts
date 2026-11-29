import { create } from "zustand";

export type Theme = "dark" | "light";
export type Lang = "en" | "te";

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
  paletteOpen: boolean;
  activeConversation: string | null;
  setTheme: (t: Theme) => void;
  setLang: (l: Lang) => void;
  setSidebar: (open: boolean) => void;
  setPalette: (open: boolean) => void;
  setConversation: (id: string | null) => void;
}

/** UI preferences only. Never put secrets, keys or form values in this store. */
export const useUi = create<UiState>((set) => ({
  theme: (read("tmi.theme", "dark") === "light" ? "light" : "dark"),
  lang: (read("tmi.lang", "en") === "te" ? "te" : "en"),
  sidebarOpen: false,
  paletteOpen: false,
  activeConversation: null,
  setTheme: (theme) => { write("tmi.theme", theme); set({ theme }); },
  setLang: (lang) => { write("tmi.lang", lang); set({ lang }); },
  setSidebar: (sidebarOpen) => set({ sidebarOpen }),
  setPalette: (paletteOpen) => set({ paletteOpen }),
  setConversation: (activeConversation) => set({ activeConversation }),
}));
