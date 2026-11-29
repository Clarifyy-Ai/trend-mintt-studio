import { lazy, Suspense, useEffect } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { HashRouter, Route, Routes } from "react-router-dom";
import { ApiError } from "./api/http";
import { Layout } from "./components/Layout";
import { Loading } from "./components/common";
import i18n from "./i18n";
import { useUi } from "./state/ui";
import Chat from "./screens/Chat";

const Ops = () => import("./screens/Ops");
const System = () => import("./screens/System");
const Studio = () => import("./screens/Studio");
const Agents = () => import("./screens/Agents");
const Jobs = lazy(() => Ops().then((m) => ({ default: m.Jobs })));
const Tasks = lazy(() => Ops().then((m) => ({ default: m.Tasks })));
const Settings = lazy(() => System().then((m) => ({ default: m.Settings })));
const Usage = lazy(() => System().then((m) => ({ default: m.Usage })));
const Diagnostics = lazy(() => System().then((m) => ({ default: m.Diagnostics })));
const Updates = lazy(() => System().then((m) => ({ default: m.Updates })));
const Code = lazy(() => Studio().then((m) => ({ default: m.Code })));
const Documentary = lazy(() => Studio().then((m) => ({ default: m.Documentary })));
const Connectors = lazy(() => Agents().then((m) => ({ default: m.Connectors })));
const F = () => import("./screens/Features");
const FEATURES: [string, keyof Awaited<ReturnType<typeof F>>][] = [
  ["/approvals", "ApprovalsInbox"], ["/memory", "MemoryScreen"], ["/skills", "SkillsScreen"], ["/routines", "RoutinesScreen"],
  ["/library", "LibraryScreen"], ["/notifications", "NotificationsScreen"], ["/pages", "PagesScreen"], ["/box", "BoxScreen"],
  ["/machines", "MachinesScreen"], ["/email", "CommsScreen"], ["/voice", "VoiceScreen"], ["/rooms", "TeammatesScreen"],
  ["/coding", "CodingScreen"], ["/shop", "CommerceScreen"], ["/account", "AccountScreen"],
];
const FEATURE_EL = FEATURES.map(([path, name]) => {
  const C = lazy(() => F().then((m) => ({ default: m[name] as () => JSX.Element })));
  return { path, C };
});
const Shell = lazy(() => Agents().then((m) => ({ default: m.Shell })));

const SHELLS: { path: string; titleKey: string; api: string; descKey: string }[] = [
  { path: "/library", titleKey: "nav.library", api: "/library", descKey: "shell.library" },
  { path: "/pages", titleKey: "nav.pages", api: "/pages", descKey: "shell.pages" },
  { path: "/skills", titleKey: "nav.skills", api: "/skills", descKey: "shell.skills" },
  { path: "/machines", titleKey: "nav.machines", api: "/machines", descKey: "shell.machines" },
  { path: "/box", titleKey: "nav.box", api: "/box", descKey: "shell.box" },
  { path: "/email", titleKey: "nav.email", api: "/email/inboxes", descKey: "shell.email" },
  { path: "/rooms", titleKey: "nav.rooms", api: "/rooms", descKey: "shell.rooms" },
  { path: "/coding", titleKey: "nav.coding", api: "/coding/runs", descKey: "shell.coding" },
  { path: "/onboarding", titleKey: "nav.onboarding", api: "/me", descKey: "shell.onboarding" },
];

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 2000,
      refetchOnWindowFocus: false,
      retry: (n, e) => !(e instanceof ApiError && (e.status < 500)) && n < 2,
    },
  },
});

function Prefs() {
  const theme = useUi((s) => s.theme);
  const lang = useUi((s) => s.lang);
  useEffect(() => { document.documentElement.dataset.theme = theme; }, [theme]);
  useEffect(() => { document.documentElement.lang = lang; void i18n.changeLanguage(lang); }, [lang]);
  return null;
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <Prefs />
      <HashRouter>
        <Layout>
          <Suspense fallback={<div className="p-6"><Loading /></div>}>
            <Routes>
              <Route path="/" element={<Chat />} />
              <Route path="/jobs" element={<Jobs />} />
              <Route path="/tasks" element={<Tasks />} />
              <Route path="/connectors" element={<Connectors />} />
              <Route path="/usage" element={<Usage />} />
              <Route path="/settings" element={<Settings />} />
              <Route path="/diagnostics" element={<Diagnostics />} />
              <Route path="/updates" element={<Updates />} />
              <Route path="/code" element={<Code />} />
              <Route path="/documentary" element={<Documentary />} />
              {FEATURE_EL.map(({ path, C }) => <Route key={path} path={path} element={<C />} />)}
              {SHELLS.map((s) => <Route key={s.path} path={s.path} element={<Shell titleKey={s.titleKey} path={s.api} descKey={s.descKey} />} />)}
              <Route path="*" element={<Chat />} />
            </Routes>
          </Suspense>
        </Layout>
      </HashRouter>
    </QueryClientProvider>
  );
}
