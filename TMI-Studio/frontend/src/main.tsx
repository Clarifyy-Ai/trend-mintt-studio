import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { initI18n } from "./i18n";
import { useUi } from "./state/ui";
import "./index.css";

initI18n(useUi.getState().lang);
document.documentElement.dataset.theme = useUi.getState().theme;

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
