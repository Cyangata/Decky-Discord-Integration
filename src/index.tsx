import { addEventListener, definePlugin, removeEventListener } from "@decky/api";
import { staticClasses } from "@decky/ui";
import { FaDiscord } from "react-icons/fa";
import { ProjectGamepadIcon } from "./components/MonochromeIcons";
import { PluginPanel } from "./components/PluginPanel";
import type { DiscordNotificationPayload, PluginStatus } from "./types/plugin";
import { apiGetSettings } from "./utils/api";
import { startGameTracker } from "./utils/gameTracker";
import { showSilentDiscordToast } from "./utils/notifications";
import {
  createDedicatedQamTabController,
  readStoredQamTabPreference,
  writeStoredQamTabPreference,
} from "./utils/qamTab";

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

  // Large bold SteamOS-style heading for the dedicated QAM sidebar tab
  const qamTitleNode = (
    <div
      className={staticClasses.Title}
      style={{
        fontSize: "22px",
        fontWeight: 700,
        lineHeight: 1.2,
        color: "var(--gpSystemLightestGrey, #FFFFFF)",
        whiteSpace: "nowrap",
        overflow: "hidden",
        textOverflow: "ellipsis",
        padding: 0,
        margin: 0,
      }}
    >
      Discord Integration
    </div>
  );

  const qamTab = createDedicatedQamTabController({
    title: qamTitleNode,
    icon: <FaDiscord size={20} />,
    content: <PluginPanel />,
  });

  // Register synchronously before Steam mounts the QAM to avoid Decky TabsHook
  // race conditions and duplicate icons; live toggles persist and prompt a soft restart.
  const initialQamEnabled = readStoredQamTabPreference(true);
  if (initialQamEnabled) {
    qamTab.registerAtStartup(true);
  }

  // Keep localStorage mirrored with backend settings for the next Steam startup
  void apiGetSettings()
    .then((settings) => {
      if (!dismounted) {
        writeStoredQamTabPreference(Boolean(settings.dedicated_qam_tab));
      }
    })
    .catch(() => {
      // Ignore transient startup RPC failure
    });

  const statusListener = addEventListener<[PluginStatus]>("ddi_status", (status) => {
    if (!dismounted && status?.settings) {
      writeStoredQamTabPreference(Boolean(status.settings.dedicated_qam_tab));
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
          fontSize: "20px",
          fontWeight: 700,
          lineHeight: 1.2,
          color: "var(--gpSystemLightestGrey, #FFFFFF)",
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
