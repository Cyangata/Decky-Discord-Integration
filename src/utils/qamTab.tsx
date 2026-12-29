import { tabsHook } from "@decky/api";
import type { ReactNode } from "react";

/**
 * Registers a dedicated top-level Discord icon tab in Steam's Quick Access Menu
 * (QAM) left sidebar using `@decky/api`'s `tabsHook`.
 *
 * Decky Loader's upstream `TabsHook.render()` mutates Steam's `existingTabs`
 * array via `.push()` without removing prior entries at runtime; calling
 * `tabsHook.add()` or `removeById()` after the QAM has already mounted either
 * has no visible effect in Big Picture or duplicates the Decky icon.
 *
 * To avoid race conditions and duplicates completely, we mirror the preference
 * into `localStorage` so `definePlugin()` can register the tab synchronously
 * BEFORE the QAM renders its first frame, and prompt a Steam soft restart when
 * the user toggles "Añadir a QAM" in settings.
 */
export const DISCORD_QAM_TAB_ID = 1001;
const QAM_TAB_STORAGE_KEY = "ddi_dedicated_qam_tab";

export interface QamTabConfig {
  title: ReactNode;
  icon: ReactNode;
  content: ReactNode;
}

export interface QamTabController {
  registerAtStartup: (enabled: boolean) => boolean;
  unregister: () => void;
}

export function readStoredQamTabPreference(defaultValue = true): boolean {
  try {
    const raw = window.localStorage?.getItem(QAM_TAB_STORAGE_KEY);
    if (raw === "1") return true;
    if (raw === "0") return false;
  } catch {
    // Ignore storage access errors in restricted contexts
  }
  return defaultValue;
}

export function writeStoredQamTabPreference(enabled: boolean): void {
  try {
    window.localStorage?.setItem(QAM_TAB_STORAGE_KEY, enabled ? "1" : "0");
  } catch {
    // Ignore storage access errors
  }
}

export function createDedicatedQamTabController(
  config: QamTabConfig
): QamTabController {
  let registered = false;

  const removeSafely = () => {
    try {
      if (typeof tabsHook?.removeById === "function") {
        tabsHook.removeById(DISCORD_QAM_TAB_ID);
      }
    } catch (err) {
      console.warn("[DeckyDiscordIntegration] Failed to remove QAM tab:", err);
    }
    registered = false;
  };

  return {
    registerAtStartup(enabled: boolean): boolean {
      if (!enabled || registered) {
        return registered;
      }
      try {
        if (typeof tabsHook?.add !== "function") {
          return false;
        }
        removeSafely();
        tabsHook.add({
          id: DISCORD_QAM_TAB_ID,
          title: config.title,
          icon: config.icon,
          content: config.content,
        });
        registered = true;
        return true;
      } catch (err) {
        console.warn(
          "[DeckyDiscordIntegration] Dedicated QAM tab fallback to Decky menu:",
          err
        );
        registered = false;
        return false;
      }
    },
    unregister(): void {
      if (registered) {
        removeSafely();
      }
    },
  };
}
