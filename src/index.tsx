import { addEventListener, definePlugin, removeEventListener } from "@decky/api";
import { staticClasses } from "@decky/ui";
import { FaDiscord } from "react-icons/fa";
import { PluginPanel } from "./components/PluginPanel";
import type { DiscordNotificationPayload, PluginStatus } from "./types/plugin";
import { apiGetSettings } from "./utils/api";
import { startGameTracker } from "./utils/gameTracker";
import { showSilentDiscordToast } from "./utils/notifications";
import { createDedicatedQamTabController } from "./utils/qamTab";

export default definePlugin(() => {
  let dismounted = false;
  const stopTracker = startGameTracker();

  const notificationListener = addEventListener<[DiscordNotificationPayload]>(
    "ddi_notification",
    (payload) => {
      if (payload) {
        showSilentDiscordToast(payload);
      }
    }
  );

  const qamTab = createDedicatedQamTabController({
    title: "Discord",
    icon: <FaDiscord size={20} />,
    content: <PluginPanel />,
  });

  // Sync dedicated QAM sidebar icon tab from persisted settings & live updates
  void apiGetSettings()
    .then((settings) => {
      if (!dismounted) {
        qamTab.setEnabled(Boolean(settings.dedicated_qam_tab));
      }
    })
    .catch(() => {
      if (!dismounted) {
        qamTab.setEnabled(true);
      }
    });

  const statusListener = addEventListener<[PluginStatus]>("ddi_status", (status) => {
    if (!dismounted && status?.settings) {
      qamTab.setEnabled(Boolean(status.settings.dedicated_qam_tab));
    }
  });

  return {
    name: "Decky Discord Integration",
    titleView: (
      <div
        className={staticClasses.Title}
        style={{ display: "flex", alignItems: "center", gap: "8px" }}
      >
        <FaDiscord size={20} />
        <span>Discord Integration</span>
      </div>
    ),
    content: <PluginPanel />,
    icon: <FaDiscord size={20} />,
    onDismount() {
      dismounted = true;
      stopTracker();
      removeEventListener("ddi_notification", notificationListener);
      removeEventListener("ddi_status", statusListener);
      qamTab.unregister();
    },
  };
});
