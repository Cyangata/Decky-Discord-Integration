import { toaster } from "@decky/api";
import { FaDiscord, FaPhoneAlt } from "react-icons/fa";
import type { DiscordNotificationPayload } from "../types/plugin";

/**
 * Displays a native Steam Gaming Mode toast notification:
 *  - Strictly silent (`playSound: false`)
 *  - Strictly non-interactive (`onClick` is a no-op; never launches or focuses Discord)
 *  - Large, centered Discord icon (or green incoming-call badge for calls)
 */
export function showSilentDiscordToast(payload: DiscordNotificationPayload): void {
  const isCall = Boolean(payload.is_call);
  try {
    toaster.toast({
      title: payload.title || "Discord",
      body: payload.body || "",
      duration: Math.max(2000, Math.min(15000, payload.duration_ms || 5000)),
      playSound: false,
      showToast: true,
      logo: (
        <div
          style={{
            width: "100%",
            height: "100%",
            minWidth: "42px",
            minHeight: "42px",
            borderRadius: "10px",
            background: isCall ? "#23A55A" : "#5865F2",
            color: "#FFFFFF",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          {isCall ? <FaPhoneAlt size={22} /> : <FaDiscord size={28} />}
        </div>
      ),
      onClick: () => {
        // Intentionally non-interactive: Discord's desktop UI is not gamepad-friendly
      },
    });
  } catch (err) {
    console.warn("[DeckyDiscordIntegration] Failed to display Steam toast:", err);
  }
}
