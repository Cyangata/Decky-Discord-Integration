import { Router } from "@decky/ui";
import { apiReportRunningGame, apiReportSteamAccount } from "./api";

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
  App?: {
    m_CurrentUser?: { strSteamID?: string; bLoggedIn?: boolean };
    m_strSteamID?: string;
  };
  loginStore?: {
    m_strAccountName?: string;
    accountName?: string;
  };
  appStore?: {
    GetAppOverviewByAppID?: (appId: number) => RunningAppLike | undefined;
    GetVerticalCapsuleURLForApp?: (overview: RunningAppLike) => string | undefined;
    BIsAppPrivate?: (appId: number) => boolean;
  };
  collectionStore?: {
    BIsHidden?: (appId: number) => boolean;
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
  iconUrl: string;
  isPrivate: boolean;
}

/**
 * Check Steam's live UI stores to determine whether an app is marked as
 * Private (`appStore.BIsAppPrivate`) or Hidden (`collectionStore.BIsHidden`).
 */
function isAppPrivateOrHidden(numericId: number, globals: SteamWindowGlobals): boolean {
  if (!Number.isFinite(numericId) || numericId <= 0) {
    return false;
  }
  try {
    if (globals.appStore?.BIsAppPrivate?.(numericId) === true) {
      return true;
    }
  } catch {
    // Ignore SteamUI store access errors
  }
  try {
    if (globals.collectionStore?.BIsHidden?.(numericId) === true) {
      return true;
    }
  } catch {
    // Ignore SteamUI store access errors
  }
  return false;
}

function detectSteamAccountLoggedIn(): boolean | null {
  try {
    const globals = window as unknown as SteamWindowGlobals;
    const curUser = globals.App?.m_CurrentUser;
    if (curUser) {
      if (typeof curUser.bLoggedIn === "boolean") {
        return curUser.bLoggedIn;
      }
      if (typeof curUser.strSteamID === "string") {
        return curUser.strSteamID.length > 0 && curUser.strSteamID !== "0";
      }
    }
    if (typeof globals.App?.m_strSteamID === "string") {
      return globals.App.m_strSteamID.length > 0 && globals.App.m_strSteamID !== "0";
    }
    const acct = globals.loginStore?.m_strAccountName || globals.loginStore?.accountName;
    if (typeof acct === "string") {
      return acct.trim().length > 0;
    }
  } catch {
    // Fall back to backend loginusers.vdf detection
  }
  return null;
}

const IGNORED_SHORTCUT_TITLES = new Set([
  "discord",
  "discord ptb",
  "discord canary",
  "vesktop",
]);

function readVerticalCapsuleUrl(
  overview: RunningAppLike | undefined,
  globals: SteamWindowGlobals
): string {
  try {
    if (overview && typeof globals.appStore?.GetVerticalCapsuleURLForApp === "function") {
      const candidate = globals.appStore.GetVerticalCapsuleURLForApp(overview);
      if (
        typeof candidate === "string" &&
        (candidate.startsWith("https://") || candidate.startsWith("/"))
      ) {
        return candidate;
      }
    }
  } catch {
    // Ignore Steam store helper errors
  }
  return "";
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

    if (!isSteamGame && IGNORED_SHORTCUT_TITLES.has(title.trim().toLowerCase())) {
      return null;
    }

    const iconUrl = readVerticalCapsuleUrl(overview, globals);

    return {
      appId: String(rawId),
      title,
      isSteamGame,
      iconUrl,
      isPrivate: isAppPrivateOrHidden(numericId, globals),
    };
  } catch {
    return null;
  }
}

/**
 * Tracks active Steam & Non-Steam apps and Steam account login state via
 * SteamClient lifetime notifications plus a lightweight reconciliation timer.
 */
export function startGameTracker(): () => void {
  let lastReportedKey = "";
  let lastSteamLoggedIn: boolean | null = null;
  let ticksSinceReconcile = 0;
  let disposed = false;

  const syncSteamAccount = async () => {
    if (disposed) return;
    const loggedIn = detectSteamAccountLoggedIn();
    if (loggedIn === null || loggedIn === lastSteamLoggedIn) return;
    try {
      await apiReportSteamAccount(loggedIn);
      lastSteamLoggedIn = loggedIn;
    } catch {
      // Ignore transient startup RPC error
    }
  };

  /**
   * Synchronize local SteamUI running-app state with the backend.
   * When `forceReconcile` is true, sends the current local state even if it
   * matches `lastReportedKey` so the backend can self-heal after reloads or
   * missed events; the backend deduplicates identical states so Discord IPC
   * is never spammed.
   */
  const syncNow = async (override?: TrackedGame | null, forceReconcile = false) => {
    if (disposed) return;
    void syncSteamAccount();
    const current = override !== undefined ? override : readCurrentRunningGame();
    const key = current
      ? `${current.appId}:${current.title}:${current.isPrivate ? "1" : "0"}`
      : "";
    if (!forceReconcile && key === lastReportedKey) return;

    try {
      if (current) {
        await apiReportRunningGame(
          current.appId,
          current.title,
          current.isSteamGame,
          current.iconUrl,
          current.isPrivate
        );
      } else {
        await apiReportRunningGame("", "", true, "", false);
      }
      // Mark as reported ONLY after backend RPC succeeds so startup errors auto-retry
      lastReportedKey = key;
      ticksSinceReconcile = 0;
    } catch (err) {
      console.warn("[DeckyDiscordIntegration] Failed to report running app:", err);
      // Clear lastReportedKey so the next recursive tick automatically retries
      lastReportedKey = "__retry__";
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
            if (!isSteamGame && IGNORED_SHORTCUT_TITLES.has(title.trim().toLowerCase())) {
              return;
            }
            void syncNow({
              appId: String(evt.unAppID),
              title,
              isSteamGame,
              iconUrl: readVerticalCapsuleUrl(overview, globals),
              isPrivate: isAppPrivateOrHidden(evt.unAppID, globals),
            });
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

  // Initial sync + resilient local check every 4s + recursive backend reconciliation every 20s
  void syncNow(undefined, true);
  const intervalId = window.setInterval(() => {
    ticksSinceReconcile += 1;
    const shouldForce = ticksSinceReconcile >= 5;
    void syncNow(undefined, shouldForce);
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
