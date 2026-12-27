import { tabsHook } from "@decky/api";
import type { ReactNode } from "react";

/**
 * Registers a dedicated top-level Discord icon tab in Steam's Quick Access Menu
 * (QAM) left sidebar using `@decky/api`'s official `tabsHook` (`add` / `removeById`).
 *
 * Uses numeric ID `1001` (Steam uses 0..8 and Decky uses 999) so it never collides
 * with Steam or Decky built-in tabs, and degrades gracefully if `tabsHook` is
 * unavailable on a given Decky Loader version.
 *
 * Note: Decky Loader's own `TabsHook` frontend patch can occasionally display a
 * cached/duplicate icon next to Decky's tab after hot-uninstalling and immediately
 * reinstalling a plugin in the same Steam session; restarting Steam clears it cleanly
 * without risking fragile monkey-patches against Steam's internal React fiber tree.
 */
export const DISCORD_QAM_TAB_ID = 1001;

export interface QamTabConfig {
  title: ReactNode;
  icon: ReactNode;
  content: ReactNode;
}

export interface QamTabController {
  setEnabled: (enabled: boolean) => boolean;
  unregister: () => void;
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

  const addSafely = (): boolean => {
    try {
      if (typeof tabsHook?.add !== "function") {
        return false;
      }
      // Always clear any stale registration first before adding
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
  };

  return {
    setEnabled(enabled: boolean): boolean {
      if (enabled) {
        if (registered) return true;
        return addSafely();
      }
      removeSafely();
      return false;
    },
    unregister(): void {
      // Always call removeSafely unconditionally on plugin dismount/uninstall
      removeSafely();
    },
  };
}
