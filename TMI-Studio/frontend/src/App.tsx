import { Component, lazy, Suspense, useEffect, type ComponentType, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { HashRouter, Route, Routes } from "react-router-dom";
import { api } from "./api/adapter";
import { ApiError } from "./api/http";
import { Layout } from "./components/Layout";
import { Loading } from "./components/common";
import i18n from "./i18n";
import { useUi } from "./state/ui";
import Chat from "./screens/Chat";

type Mod = Record<string, unknown>;
const pick = <M extends Mod>(load: () => Promise<M>, name: keyof M) => lazy(() => load().then((m) => ({ default: m[name] as ComponentType })));

const Ops = () => import("./screens/Ops");
const System = () => import("./screens/System");
const Studio = () => import("./screens/Studio");
const Agents = () => import("./screens/Agents");
const F = () => import("./screens/Features");
const H = () => import("./screens/Hubs");
const TC = () => import("./screens/TaskCenter");

const Jobs = pick(Ops, "Jobs");
const ApprovalHistory = pick(Ops, "Approvals");
const Settings = pick(System, "Settings");
const Usage = pick(System, "Usage");
const Diagnostics = pick(System, "Diagnostics");
const Updates = pick(System, "Updates");
const Code = pick(Studio, "Code");
const Documentary = pick(Studio, "Documentary");
const Connectors = pick(Agents, "Connectors");
const ApprovalCenter = pick(H, "ApprovalCenter");
const FilesScreen = pick(H, "FilesScreen");
const HealthScreen = pick(H, "HealthScreen");
const StudioHub = pick(H, "StudioHub");
const MoreHub = pick(H, "MoreHub");
const AboutCard = pick(H, "AboutCard");
const WithSettingsTabs = lazy(() => H().then((m) => ({ default: m.WithSettingsTabs })));
const TaskCenter = pick(TC, "TaskCenter");
const TaskHistory = pick(TC, "TaskHistory");
const AgentsDirectory = lazy(() => import("./screens/AgentsDirectory"));
const Home = lazy(() => import("./screens/Home"));
const Spend = lazy(() => import("./screens/Spend"));
const ComputerScreen = lazy(() => import("./screens/ComputerScreen"));
const Welcome = lazy(() => import("./screens/Guide").then((m) => ({ default: m.Welcome })));
const Help = lazy(() => import("./screens/Guide").then((m) => ({ default: m.Help })));

const FEATURES: [string, string][] = [
  ["/approvals/actions", "ApprovalsInbox"], ["/memory", "MemoryScreen"], ["/skills", "SkillsScreen"], ["/routines", "RoutinesScreen"],
  ["/library", "LibraryScreen"], ["/notifications", "NotificationsScreen"], ["/pages", "PagesScreen"], ["/box", "BoxScreen"],
  ["/machines", "MachinesScreen"], ["/email", "CommsScreen"], ["/voice", "VoiceScreen"], ["/rooms", "TeammatesScreen"],
  ["/coding", "CodingScreen"], ["/shop", "CommerceScreen"], ["/account", "AccountScreen"],
];
const FEATURE_EL = FEATURES.map(([path, name]) => ({ path, C: pick(F, name as never) }));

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

/** Keeps the shell alive when a screen throws (e.g. a stale chunk after an app update). */
class ScreenBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  componentDidCatch(error: Error) { console.warn("Screen failed:", error.message); }
  render() {
    if (!this.state.error) return this.props.children;
    const stale = /dynamically imported module|Loading chunk/i.test(this.state.error.message);
    return (
      <div className="mx-auto max-w-lg p-8 text-center" role="alert">
        <p className="text-lg font-semibold">{i18n.t(stale ? "ui.updatedTitle" : "ui.crashTitle")}</p>
        <p className="muted mt-1 text-sm">{stale ? i18n.t("ui.updatedBody") : this.state.error.message}</p>
        <div className="mt-4 flex justify-center gap-2">
          <button type="button" className="btn-primary" onClick={() => window.location.reload()}>{i18n.t("ui.reload")}</button>
          {!stale && <button type="button" className="btn" onClick={() => this.setState({ error: null })}>{i18n.t("common.retry")}</button>}
          <button type="button" className="btn" onClick={() => void api.product.openLogs()}>{i18n.t("ui.openLogs")}</button>
        </div>
      </div>
    );
  }
}

const tabbed = (C: ComponentType) => <WithSettingsTabs><C /></WithSettingsTabs>;

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <Prefs />
      <HashRouter>
        <Layout>
          <ScreenBoundary>
          <Suspense fallback={<div className="p-6"><Loading /></div>}>
            <Routes>
              <Route path="/" element={<Home />} />
              <Route path="/chat" element={<Chat />} />
              <Route path="/spend" element={<Spend />} />
              <Route path="/computer" element={<ComputerScreen />} />
              <Route path="/agents" element={<AgentsDirectory />} />
              <Route path="/tasks" element={<TaskCenter />} />
              <Route path="/tasks/history" element={<TaskHistory />} />
              <Route path="/jobs" element={<Jobs />} />
              <Route path="/approvals" element={<ApprovalCenter />} />
              <Route path="/approvals/history" element={<ApprovalHistory />} />
              <Route path="/files" element={<FilesScreen />} />
              <Route path="/health" element={<HealthScreen />} />
              <Route path="/studio" element={<StudioHub />} />
              <Route path="/more" element={<MoreHub />} />
              <Route path="/connectors" element={tabbed(Connectors)} />
              <Route path="/usage" element={tabbed(Usage)} />
              <Route path="/settings" element={<WithSettingsTabs><Settings /><AboutCard /></WithSettingsTabs>} />
              <Route path="/diagnostics" element={tabbed(Diagnostics)} />
              <Route path="/updates" element={tabbed(Updates)} />
              <Route path="/code" element={<Code />} />
              <Route path="/documentary" element={<Documentary />} />
              {FEATURE_EL.map(({ path, C }) => <Route key={path} path={path} element={<C />} />)}
              <Route path="/welcome" element={<Welcome />} />
              <Route path="/help" element={<Help />} />
              <Route path="/onboarding" element={<Welcome />} />
              <Route path="*" element={<Home />} />
            </Routes>
          </Suspense>
          </ScreenBoundary>
        </Layout>
      </HashRouter>
    </QueryClientProvider>
  );
}
