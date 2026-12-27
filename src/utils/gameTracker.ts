import { Router } from "@decky/ui";
import { apiReportRunningGame } from "./api";

interface RunningAppLike {
  appid?: string | number;
  m_unAppID?: string | number;
  display_name?: string;
  strDisplayName?: string;
  app_type?: number;
}

interface SteamWindowGlobals {
  SteamClient?: {
    GameSessions?: {
      RegisterForAppLifetimeNotifications?: (
        cb: (evt: { unAppID: number; bRunning: boolean }) => void
      ) => { unregister?: () => void };
    };
  };
  appStore?: {
    GetAppOverviewByAppID?: (appId: number) => RunningAppLike | undefined;
  };
  SteamUIStore?: {
    MainRunningApp?: RunningAppLike;
    RunningApps?: RunningAppLike[];
  };
}

interface TrackedGame {
  appId: string;
  title: string;
  isSteamGame: boolean;
}

function readCurrentRunningGame(): TrackedGame | null {
  try {
    const globals = window as unknown as SteamWindowGlobals;
    const routerAny = Router as unknown as {
      MainRunningApp?: RunningAppLike;
      RunningApps?: RunningAppLike[];
    };
    const running =
      routerAny?.MainRunningApp ||
      routerAny?.RunningApps?.[0] ||
      globals.SteamUIStore?.MainRunningApp ||
      globals.SteamUIStore?.RunningApps?.[0];

    const rawId = running?.appid ?? running?.m_unAppID;
    if (!running || rawId === undefined || rawId === null || rawId === "") {
      return null;
    }

    const numericId = Number(rawId);
    const overview =
      Number.isFinite(numericId) && globals.appStore?.GetAppOverviewByAppID
        ? globals.appStore.GetAppOverviewByAppID(numericId)
        : undefined;

    const title =
      overview?.display_name ||
      overview?.strDisplayName ||
      running.display_name ||
      running.strDisplayName ||
      "";
    if (!title) {
      return null;
    }

    // Steam shortcuts use app_type === 1073741824 (0x40000000) or IDs >= 2_000_000_000
    const appType = overview?.app_type ?? running.app_type;
    const isSteamGame =
      Number.isFinite(numericId) &&
      numericId > 0 &&
      numericId < 2_000_000_000 &&
      appType !== 1073741824;

    return {
      appId: String(rawId),
      title,
      isSteamGame,
    };
  } catch {
    return null;
  }
}

/**
 * Tracks active Steam & Non-Steam games via SteamClient lifetime notifications
 * plus a lightweight reconciliation timer so game transitions are never missed.
 */
export function startGameTracker(): () => void {
  let lastReportedKey = "";
  let disposed = false;

  const syncNow = async (override?: TrackedGame | null) => {
    if (disposed) return;
    const current = override !== undefined ? override : readCurrentRunningGame();
    const key = current ? `${current.appId}:${current.title}` : "";
    if (key === lastReportedKey) return;

    try {
      if (current) {
        await apiReportRunningGame(current.appId, current.title, current.isSteamGame, "");
      } else {
        await apiReportRunningGame("", "", true, "");
      }
      // Mark as reported ONLY after backend RPC succeeds so startup errors auto-retry
      lastReportedKey = key;
    } catch (err) {
      console.warn("[DeckyDiscordIntegration] Failed to report running game:", err);
    }
  };

  let unregisterLifetime: (() => void) | undefined;
  try {
    const globals = window as unknown as SteamWindowGlobals;
    const reg = globals.SteamClient?.GameSessions?.RegisterForAppLifetimeNotifications?.(
      (evt) => {
        if (!evt) return;
        if (evt.bRunning) {
          const overview = globals.appStore?.GetAppOverviewByAppID?.(evt.unAppID);
          const title = overview?.display_name || Router?.MainRunningApp?.display_name || "";
          if (title) {
            const isSteamGame =
              evt.unAppID > 0 &&
              evt.unAppID < 2_000_000_000 &&
              overview?.app_type !== 1073741824;
            void syncNow({ appId: String(evt.unAppID), title, isSteamGame });
            return;
          }
        }
        // Delay slightly when closing so Router.MainRunningApp updates if another app is active
        window.setTimeout(() => {
          void syncNow();
        }, 600);
      }
    );
    unregisterLifetime = reg?.unregister;
  } catch (err) {
    console.warn("[DeckyDiscordIntegration] Lifetime listener unavailable, using poll:", err);
  }

  // Initial sync + resilient fallback poll every 4 seconds
  void syncNow();
  const intervalId = window.setInterval(() => {
    void syncNow();
  }, 4000);

  return () => {
    disposed = true;
    window.clearInterval(intervalId);
    try {
      unregisterLifetime?.();
    } catch {
      // Ignore cleanup errors on Steam client teardown
    }
  };
}
