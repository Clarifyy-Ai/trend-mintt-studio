/** Full-page Computer view (same live view + Stop all as the side panel). */
import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import ComputerPanel from "../components/ComputerPanel";
import { Screen } from "../components/common";
import { useUi } from "../state/ui";

export default function ComputerScreen() {
  const { t } = useTranslation();
  const setPanel = useUi((s) => s.setPanel);
  useEffect(() => { if (useUi.getState().panel === "computer") setPanel(null); }, [setPanel]);
  return (
    <Screen wide title={t("dash.n_computer")} subtitle={t("dash.computerSubtitle")}>
      <div className="panel mx-auto h-[calc(100vh-210px)] min-h-[480px] max-w-[980px] overflow-hidden"><ComputerPanel embedded /></div>
    </Screen>
  );
}
