import { addEventListener, definePlugin, removeEventListener } from "@decky/api";
import { staticClasses } from "@decky/ui";
import { FaDiscord } from "react-icons/fa";
import { ProjectGamepadIcon } from "./components/MonochromeIcons";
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
    title: "Discord Integration",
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
        style={{
          display: "flex",
          alignItems: "center",
          gap: "8px",
          whiteSpace: "nowrap",
          overflow: "hidden",
          textOverflow: "ellipsis",
          fontSize: "17px",
          lineHeight: 1.2,
          padding: 0,
          margin: 0,
        }}
      >
        <ProjectGamepadIcon size={24} style={{ flexShrink: 0 }} />
        <span>Discord Integration</span>
      </div>
    ),
    content: <PluginPanel />,
    icon: <ProjectGamepadIcon size={20} />,
    onDismount() {
      dismounted = true;
      stopTracker();
      removeEventListener("ddi_notification", notificationListener);
      removeEventListener("ddi_status", statusListener);
      qamTab.unregister();
    },
  };
});
