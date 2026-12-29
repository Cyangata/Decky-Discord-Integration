import { toaster } from "@decky/api";
import { Navigation, Router } from "@decky/ui";
import { FaDiscord, FaPhoneAlt } from "react-icons/fa";
import { t } from "../i18n";
import { ProjectGamepadIcon } from "../components/MonochromeIcons";
import type { DiscordNotificationPayload } from "../types/plugin";

export const GALAXIAGATA_STEAM_URL = "https://steamcommunity.com/id/galaxiagata/";

interface SteamWindowLike {
  NavigateToSteamWeb?: (url: string) => void;
  Navigator?: {
    ExternalWeb?: (url: string) => void;
  };
  SteamClient?: {
    Window?: {
      BringToFront?: () => void;
    };
  };
  BrowserWindow?: {
    document?: Document;
  };
}

const DDI_TOAST_STYLE_ID = "ddi-steam-toast-style";
const DDI_TOAST_CSS = `
.DeckyGamepadUIPopupToast.ddi-steam-toast {
  overflow: hidden !important;
}
.DeckyGamepadUIPopupToast.ddi-steam-toast > div:first-child {
  overflow: hidden !important;
  flex-shrink: 0 !important;
  align-self: stretch !important;
  height: auto !important;
  min-width: 56px !important;
  aspect-ratio: 1 / 1;
  padding: 0 !important;
  margin: 0 !important;
  border-radius: 0 !important;
  display: flex !important;
  align-items: center !important;
  justify-content: center !important;
}
.DeckyGamepadUIPopupToast.ddi-steam-toast > div:first-child > * {
  width: 100% !important;
  height: 100% !important;
  display: flex !important;
  align-items: center !important;
  justify-content: center !important;
  border-radius: 0 !important;
}
.DeckyGamepadUIQAMToast.ddi-steam-toast {
  overflow: hidden !important;
}
.DeckyGamepadUIQAMToast.ddi-steam-toast > div > div:first-child {
  overflow: hidden !important;
  flex-shrink: 0 !important;
  padding: 0 !important;
  border-radius: 6px !important;
}
.DeckyGamepadUIQAMToast.ddi-steam-toast > div > div:first-child > * {
  width: 100% !important;
  height: 100% !important;
  display: flex !important;
  align-items: center !important;
  justify-content: center !important;
}
/* Easter egg toast: clean transparent monochrome gamepad icon with balanced margins */
.DeckyGamepadUIPopupToast.ddi-easter-toast {
  overflow: hidden !important;
}
.DeckyGamepadUIPopupToast.ddi-easter-toast > div:first-child {
  background: transparent !important;
  padding: 0 4px 0 12px !important;
  margin: 0 !important;
  flex-shrink: 0 !important;
  display: flex !important;
  align-items: center !important;
  justify-content: center !important;
}
.DeckyGamepadUIQAMToast.ddi-easter-toast > div > div:first-child {
  background: transparent !important;
  display: flex !important;
  align-items: center !important;
  justify-content: center !important;
}
`;

function injectDdiToastCss(doc: Document | null | undefined): void {
  try {
    if (!doc || !doc.head) return;
    let styleEl = doc.getElementById(DDI_TOAST_STYLE_ID) as HTMLStyleElement | null;
    if (!styleEl) {
      styleEl = doc.createElement("style");
      styleEl.id = DDI_TOAST_STYLE_ID;
      doc.head.appendChild(styleEl);
    }
    if (styleEl.textContent !== DDI_TOAST_CSS) {
      styleEl.textContent = DDI_TOAST_CSS;
    }
  } catch {
    // Graceful no-op if a window document is inaccessible
  }
}

function ensureToastCssInAllSteamWindows(): void {
  injectDdiToastCss(document);
  try {
    const winStore = (
      Router as unknown as {
        WindowStore?: {
          GamepadUIMainWindowInstance?: SteamWindowLike;
          SteamUIWindows?: SteamWindowLike[];
        };
      }
    )?.WindowStore;
    injectDdiToastCss(winStore?.GamepadUIMainWindowInstance?.BrowserWindow?.document);
    if (Array.isArray(winStore?.SteamUIWindows)) {
      for (const w of winStore.SteamUIWindows) {
        injectDdiToastCss(w?.BrowserWindow?.document);
      }
    }
  } catch {
    // Ignore
  }
}

/**
 * Opens GalaxiaGata's Steam profile directly inside Steam's built-in GamepadUI
 * web browser (compatible with both Gaming Mode and Desktop Steam).
 */
export function openGalaxiaGataSteamProfile(): void {
  try {
    Navigation.CloseSideMenus?.();
  } catch {
    // Ignore if side menus are already closed
  }

  try {
    const winStore = (
      Router as unknown as {
        WindowStore?: {
          GamepadUIMainWindowInstance?: SteamWindowLike;
          SteamUIWindows?: SteamWindowLike[];
        };
      }
    )?.WindowStore;

    const focusedWin = (
      window as unknown as {
        SteamUIStore?: { GetFocusedWindowInstance?: () => SteamWindowLike | undefined };
      }
    ).SteamUIStore?.GetFocusedWindowInstance?.();

    const candidates: SteamWindowLike[] = [];
    if (winStore?.GamepadUIMainWindowInstance) {
      candidates.push(winStore.GamepadUIMainWindowInstance);
    }
    if (Array.isArray(winStore?.SteamUIWindows)) {
      for (const w of winStore.SteamUIWindows) {
        if (w && !candidates.includes(w)) {
          candidates.push(w);
        }
      }
    }
    if (focusedWin && !candidates.includes(focusedWin)) {
      candidates.push(focusedWin);
    }

    for (const candidate of candidates) {
      if (typeof candidate?.NavigateToSteamWeb === "function") {
        candidate.SteamClient?.Window?.BringToFront?.();
        candidate.NavigateToSteamWeb(GALAXIAGATA_STEAM_URL);
        return;
      }
    }

    for (const candidate of candidates) {
      if (typeof candidate?.Navigator?.ExternalWeb === "function") {
        candidate.SteamClient?.Window?.BringToFront?.();
        candidate.Navigator.ExternalWeb(GALAXIAGATA_STEAM_URL);
        return;
      }
    }

    if (typeof Navigation?.NavigateToSteamWeb === "function") {
      Navigation.NavigateToSteamWeb(GALAXIAGATA_STEAM_URL);
      return;
    }
    if (typeof Navigation?.NavigateToExternalWeb === "function") {
      Navigation.NavigateToExternalWeb(GALAXIAGATA_STEAM_URL);
      return;
    }
  } catch {
    // Fallback below
  }

  try {
    window.open(`steam://openurl/${GALAXIAGATA_STEAM_URL}`);
  } catch {
    // Ignore
  }
}

/**
 * Displays a native Steam Gaming Mode toast notification:
 *  - Strictly silent (`playSound: false`)
 *  - Strictly non-interactive (`onClick` is a no-op; never launches or focuses Discord)
 *  - Full-bleed edge-clipped icon matching native SteamOS toast geometry (compatible
 *    with stock SteamOS and CSS Loader themes)
 */
export function showSilentDiscordToast(payload: DiscordNotificationPayload): void {
  const isCall = Boolean(payload.is_call);
  try {
    ensureToastCssInAllSteamWindows();
    toaster.toast({
      title: payload.title || "Discord",
      body: payload.body || "",
      className: "ddi-steam-toast",
      duration: Math.max(2000, Math.min(15000, payload.duration_ms || 5000)),
      playSound: false,
      showToast: true,
      logo: (
        <div
          ref={(el) => {
            if (el?.ownerDocument) {
              injectDdiToastCss(el.ownerDocument);
            }
          }}
          style={{
            width: "100%",
            height: "100%",
            background: isCall ? "#23A55A" : "#5865F2",
            color: "#FFFFFF",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          {isCall ? <FaPhoneAlt size={26} /> : <FaDiscord size={36} />}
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

/**
 * Triggers a non-root Steam UI soft restart using SteamClient.User.StartRestart(false),
 * matching DeckyRGB's safe restart flow (never touches plugin_loader or root).
 */
export function triggerSteamSoftRestart(): boolean {
  try {
    Navigation.CloseSideMenus?.();
  } catch {
    // Ignore if side menus are already closed
  }

  try {
    const globalClient = (
      window as unknown as {
        SteamClient?: { User?: { StartRestart?: (force?: boolean) => void } };
      }
    ).SteamClient;
    if (typeof globalClient?.User?.StartRestart === "function") {
      globalClient.User.StartRestart(false);
      return true;
    }

    const winStore = (
      Router as unknown as {
        WindowStore?: {
          GamepadUIMainWindowInstance?: {
            SteamClient?: { User?: { StartRestart?: (force?: boolean) => void } };
          };
          SteamUIWindows?: Array<{
            SteamClient?: { User?: { StartRestart?: (force?: boolean) => void } };
          }>;
        };
      }
    )?.WindowStore;

    const mainStartRestart =
      winStore?.GamepadUIMainWindowInstance?.SteamClient?.User?.StartRestart;
    if (typeof mainStartRestart === "function") {
      mainStartRestart(false);
      return true;
    }

    if (Array.isArray(winStore?.SteamUIWindows)) {
      for (const w of winStore.SteamUIWindows) {
        if (typeof w?.SteamClient?.User?.StartRestart === "function") {
          w.SteamClient.User.StartRestart(false);
          return true;
        }
      }
    }
  } catch {
    // Fallback below
  }

  return false;
}

/**
 * Easter egg toast triggered only by direct touch/mouse click on the version footer.
 * Uses the transparent monochrome project gamepad icon for stock and CSS Loader themes.
 */
export function showEasterEggToast(): void {
  try {
    ensureToastCssInAllSteamWindows();
    toaster.toast({
      title: t("easterEggTitle"),
      body: t("easterEggBody"),
      className: "ddi-easter-toast",
      duration: 6000,
      playSound: false,
      showToast: true,
      logo: (
        <div
          ref={(el) => {
            if (el?.ownerDocument) {
              injectDdiToastCss(el.ownerDocument);
            }
          }}
          style={{
            width: "40px",
            height: "40px",
            color: "#FFFFFF",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            background: "transparent",
          }}
        >
          <ProjectGamepadIcon size={36} />
        </div>
      ),
      onClick: () => openGalaxiaGataSteamProfile(),
    });
  } catch (err) {
    console.warn("[DeckyDiscordIntegration] Failed to display easter egg toast:", err);
  }
}
