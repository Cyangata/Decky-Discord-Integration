import { addEventListener, definePlugin, removeEventListener } from "@decky/api";
import { staticClasses } from "@decky/ui";
import { ProjectGamepadIcon } from "./components/MonochromeIcons";
import { PluginPanel } from "./components/PluginPanel";
import type { DiscordNotificationPayload } from "./types/plugin";
import { startGameTracker } from "./utils/gameTracker";
import { showSilentDiscordToast } from "./utils/notifications";

export default definePlugin(() => {
  const stopTracker = startGameTracker();

  const notificationListener = addEventListener<[DiscordNotificationPayload]>(
    "ddi_notification",
    (payload) => {
      if (payload) {
        showSilentDiscordToast(payload);
      }
    }
  );

  return {
    name: "Decky Discord Integration",
    titleView: (
      <div
        className={staticClasses.Title}
        style={{
          fontSize: "20px",
          fontWeight: 700,
          lineHeight: 1.2,
          color: "var(--gpSystemLightestGrey, #FFFFFF)",
          whiteSpace: "nowrap",
          overflow: "hidden",
          textOverflow: "ellipsis",
          padding: "0 4px",
          margin: 0,
        }}
      >
        Discord Integration
      </div>
    ),
    content: <PluginPanel />,
    icon: <ProjectGamepadIcon size={20} />,
    onDismount() {
      stopTracker();
      removeEventListener("ddi_notification", notificationListener);
    },
  };
});
