import { addEventListener, removeEventListener } from "@decky/api";
import {
  ButtonItem,
  ConfirmModal,
  DropdownItem,
  Field,
  PanelSection,
  PanelSectionRow,
  ProgressBarWithInfo,
  showModal,
  SliderField,
  TextField,
  ToggleField,
} from "@decky/ui";
import { useCallback, useEffect, useRef, useState, type FC } from "react";
import { FaExclamationCircle, FaGamepad } from "react-icons/fa";
import { t } from "../i18n";
import type {
  PluginSettings,
  PluginStatus,
  PresenceMode,
  UpdateCheckResult,
  UpdateInstallResult,
} from "../types/plugin";
import {
  apiCancelDiscordFlatpakInstall,
  apiCheckForUpdates,
  apiGetSettings,
  apiGetStatus,
  apiInstallDiscordFlatpak,
  apiInstallLatestUpdate,
  apiReconnectIpc,
  apiResetSettings,
  apiSendTestNotification,
  apiStartDiscord,
  apiStopDiscord,
  apiUpdateSettings,
} from "../utils/api";
import {
  openGalaxiaGataSteamProfile,
  showEasterEggToast,
  showSilentInfoToast,
} from "../utils/notifications";
import { useRightStickTilt } from "../utils/useRightStickTilt";
import { PlatformIconBySlug, ProjectGamepadIcon } from "./MonochromeIcons";

type LocalQuickMode = "hide_app" | "dnd" | "active";

// Left-to-right order: Hide App | Do Not Disturb | Active (default = right, full blue bar)
const MODE_ORDER: LocalQuickMode[] = ["hide_app", "dnd", "active"];
const MODE_DEBOUNCE_WINDOW_MS = 5500;

function formatElapsedDuration(startedAtSec: number, nowSec: number): string {
  const diff = Math.max(0, Math.floor(nowSec - startedAtSec));
  const hours = Math.floor(diff / 3600);
  const mins = Math.floor((diff % 3600) / 60);
  const secs = diff % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  return hours > 0 ? `${hours}:${pad(mins)}:${pad(secs)}` : `${mins}:${pad(secs)}`;
}

function sanitizeTagInput(raw: string): string {
  return Array.from(raw)
    .filter((ch) => /\p{L}/u.test(ch))
    .slice(0, 4)
    .join("");
}

function triggerSteamSoftRestart(): void {
  try {
    const win = window as unknown as {
      SteamClient?: { User?: { StartRestart?: (bPrompt?: boolean) => void } };
    };
    win.SteamClient?.User?.StartRestart?.(false);
  } catch {
    // Ignore if SteamClient restart helper is unavailable in test environments
  }
}

export const PluginPanel: FC = () => {
  const [status, setStatus] = useState<PluginStatus | null>(null);
  const [actionBusy, setActionBusy] = useState<boolean>(false);
  const [feedback, setFeedback] = useState<string>("");
  const [showAdvanced, setShowAdvanced] = useState<boolean>(false);
  const [gameArtErrorUrl, setGameArtErrorUrl] = useState<string>("");
  const [avatarErrorUrl, setAvatarErrorUrl] = useState<string>("");
  const [nowSec, setNowSec] = useState<number>(() => Math.floor(Date.now() / 1000));

  // Fixed 5.5s non-resetting mode-change window state
  const [pendingMode, setPendingMode] = useState<LocalQuickMode | null>(null);
  const [isModeChanging, setIsModeChanging] = useState<boolean>(false);
  const modeWindowTimerRef = useRef<number | null>(null);
  const latestTargetModeRef = useRef<LocalQuickMode | null>(null);
  const originModeRef = useRef<LocalQuickMode | null>(null);

  const [pronounsDraft, setPronounsDraft] = useState<string>("");
  const [tagDraft, setTagDraft] = useState<string>("");
  const [updateChecking, setUpdateChecking] = useState<boolean>(false);
  const [updateInstalling, setUpdateInstalling] = useState<boolean>(false);
  const [updateInfo, setUpdateInfo] = useState<UpdateCheckResult | null>(null);
  const [updateInstallState, setUpdateInstallState] = useState<UpdateInstallResult | null>(null);

  const draftsInitializedRef = useRef<boolean>(false);
  const steamNoAccountToastedRef = useRef<boolean>(false);
  const discordLoginToastedRef = useRef<boolean>(false);
  const capsuleTiltRef = useRef<HTMLDivElement | null>(null);
  const capsuleSheenRef = useRef<HTMLDivElement | null>(null);

  useRightStickTilt(capsuleTiltRef, capsuleSheenRef, Boolean(status));

  const syncDraftsFromSettings = (s: PluginSettings) => {
    setPronounsDraft(s.user_pronouns || "");
    setTagDraft(s.user_tag || "");
  };

  const refreshStatus = useCallback(async () => {
    try {
      const next = await apiGetStatus();
      setStatus(next);
      if (!draftsInitializedRef.current) {
        draftsInitializedRef.current = true;
        try {
          const fullSettings = await apiGetSettings();
          syncDraftsFromSettings(fullSettings);
        } catch {
          syncDraftsFromSettings(next.settings);
        }
      }
    } catch (err) {
      setFeedback(String(err));
    }
  }, []);

  useEffect(() => {
    void refreshStatus();
    const listener = addEventListener<[PluginStatus]>("ddi_status", (next) => {
      if (next) setStatus(next);
    });
    const pollTimer = window.setInterval(() => {
      void refreshStatus();
    }, 6000);
    return () => {
      window.clearInterval(pollTimer);
      removeEventListener("ddi_status", listener);
      if (modeWindowTimerRef.current !== null) {
        window.clearTimeout(modeWindowTimerRef.current);
        modeWindowTimerRef.current = null;
      }
    };
  }, [refreshStatus]);

  // One-shot (non-looping) silent toast notices when Steam or Discord account is not signed in
  const steamLoggedIn = status?.accounts?.steam_logged_in ?? true;
  const discordLoginRequired = Boolean(status?.accounts?.discord_login_required);
  useEffect(() => {
    if (!status) return;
    if (!steamLoggedIn) {
      if (!steamNoAccountToastedRef.current) {
        steamNoAccountToastedRef.current = true;
        showSilentInfoToast(t("noSteamAccountTitle"), t("noSteamAccountBody"));
      }
    } else {
      steamNoAccountToastedRef.current = false;
    }
  }, [status, steamLoggedIn]);

  useEffect(() => {
    if (!status) return;
    if (discordLoginRequired) {
      if (!discordLoginToastedRef.current) {
        discordLoginToastedRef.current = true;
        showSilentInfoToast(t("discordLoginRequiredTitle"), t("discordLoginRequiredBody"));
      }
    } else if (status.accounts?.discord_logged_in) {
      discordLoginToastedRef.current = false;
    }
  }, [status, discordLoginRequired]);

  // Live 1-second timer only while an application is running
  const activeStartTs = status?.presence?.current_game?.started_at || 0;
  useEffect(() => {
    if (!activeStartTs) return;
    setNowSec(Math.floor(Date.now() / 1000));
    const tick = window.setInterval(() => {
      setNowSec(Math.floor(Date.now() / 1000));
    }, 1000);
    return () => window.clearInterval(tick);
  }, [activeStartTs]);

  /**
   * Non-blocking optimistic settings patch: updates UI state immediately and
   * never disables DropdownItem/ToggleField while Steam's FocusNav closes popups,
   * preventing Steam GamepadUI focus deadlocks/hangs.
   */
  const patchSettings = async (patch: Partial<PluginSettings>) => {
    setFeedback("");
    setStatus((prev) =>
      prev ? { ...prev, settings: { ...prev.settings, ...patch } } : prev
    );
    try {
      const saved = await apiUpdateSettings(patch);
      if (patch.user_pronouns !== undefined || patch.user_tag !== undefined) {
        syncDraftsFromSettings(saved);
      }
      setStatus((prev) => (prev ? { ...prev, settings: { ...prev.settings, ...saved } } : prev));
    } catch (err) {
      setFeedback(String(err));
      void refreshStatus();
    }
  };

  const getCommittedLocalMode = (): LocalQuickMode => {
    if (!status) return "active";
    if (!status.settings.presence_enabled) return "hide_app";
    if (!status.settings.notifications_enabled) return "dnd";
    return "active";
  };

  const commitLocalMode = useCallback(
    async (mode: LocalQuickMode) => {
      setFeedback("");
      try {
        if (mode === "active") {
          await apiUpdateSettings({
            presence_enabled: true,
            notifications_enabled: true,
          });
        } else if (mode === "dnd") {
          await apiUpdateSettings({
            presence_enabled: true,
            notifications_enabled: false,
          });
        } else if (mode === "hide_app") {
          await apiUpdateSettings({
            presence_enabled: false,
            notifications_enabled: true,
          });
        }
        await refreshStatus();
      } catch (err) {
        setFeedback(String(err));
      }
    },
    [refreshStatus]
  );

  /**
   * Fixed 5.5s non-resetting debounce window:
   *  - First move opens a fixed 5500ms timer and shows "Cambiando...".
   *  - Subsequent moves update only the target position WITHOUT resetting the timer.
   *  - When the window expires, sends only the final position (or nothing if it
   *    matches the active mode at window start) and clears "Cambiando...".
   */
  const handleSliderModeChange = (nextMode: LocalQuickMode) => {
    if (!status || !status.settings.integration_enabled) {
      return;
    }

    const activeMode = getCommittedLocalMode();
    if (modeWindowTimerRef.current === null) {
      if (nextMode === activeMode) {
        return;
      }
      originModeRef.current = activeMode;
      latestTargetModeRef.current = nextMode;
      setPendingMode(nextMode);
      setIsModeChanging(true);

      modeWindowTimerRef.current = window.setTimeout(() => {
        modeWindowTimerRef.current = null;
        const finalTarget = latestTargetModeRef.current;
        const origin = originModeRef.current;
        latestTargetModeRef.current = null;
        originModeRef.current = null;

        void (async () => {
          try {
            if (finalTarget && finalTarget !== origin) {
              await commitLocalMode(finalTarget);
            }
          } finally {
            setPendingMode(null);
            setIsModeChanging(false);
          }
        })();
      }, MODE_DEBOUNCE_WINDOW_MS);
    } else {
      // Window already open: update final target ONLY, do NOT restart the 5.5s timer
      latestTargetModeRef.current = nextMode;
      setPendingMode(nextMode);
    }
  };

  const handleToggleDiscord = async () => {
    if (!status) return;
    setActionBusy(true);
    setFeedback("");
    try {
      const res = status.discord.running ? await apiStopDiscord() : await apiStartDiscord();
      if (!res.ok && res.error) {
        setFeedback(res.error);
      }
      await refreshStatus();
    } catch (err) {
      setFeedback(String(err));
    } finally {
      setActionBusy(false);
    }
  };

  const handleInstallDiscordFlatpak = async () => {
    setActionBusy(true);
    setFeedback("");
    try {
      const res = await apiInstallDiscordFlatpak();
      if (!res.ok && res.error) {
        setFeedback(res.error);
      }
      await refreshStatus();
    } catch (err) {
      setFeedback(String(err));
    } finally {
      setActionBusy(false);
    }
  };

  const handleCancelDiscordInstall = async () => {
    setActionBusy(true);
    try {
      await apiCancelDiscordFlatpakInstall();
      await refreshStatus();
    } finally {
      setActionBusy(false);
    }
  };

  const handleInstallUpdate = async (force = false) => {
    if (!status) return;
    setUpdateInstalling(true);
    try {
      const res = await apiInstallLatestUpdate(status.settings.include_prereleases, force);
      setUpdateInstallState(res);
    } catch (err) {
      setUpdateInstallState({
        ok: false,
        installed_version: null,
        files_updated: 0,
        reload_required: false,
        error: String(err),
      });
    } finally {
      setUpdateInstalling(false);
    }
  };

  /**
   * "Actualizar" button behavior:
   *  - Checks GitHub Releases (comparing against both in-memory and on-disk versions).
   *  - If a newer version is available, installs it directly.
   *  - If already installed on disk awaiting Decky backend reload, tells the user clearly
   *    without re-downloading in a loop.
   */
  const handleUpdateButtonClick = async () => {
    if (!status) return;
    setUpdateChecking(true);
    setUpdateInstallState(null);
    try {
      const res = await apiCheckForUpdates(status.settings.include_prereleases);
      setUpdateInfo(res);
      if (res.ok && res.update_available) {
        setUpdateChecking(false);
        await handleInstallUpdate(false);
        return;
      }
    } catch (err) {
      setUpdateInfo({
        ok: false,
        current_version: status.version,
        latest_version: null,
        tag_name: null,
        release_name: null,
        release_url: "https://github.com/Cyangata/Decky-Discord-Integration/releases",
        download_url: null,
        asset_name: null,
        asset_size: 0,
        update_available: false,
        error: String(err),
      });
    } finally {
      setUpdateChecking(false);
    }
  };

  const handleFooterEasterEggClick = () => {
    showEasterEggToast();
    window.setTimeout(() => openGalaxiaGataSteamProfile(), 180);
  };

  if (!status) {
    return (
      <PanelSection title={t("statusSectionTitle")}>
        <PanelSectionRow>
          <Field label={t("loadingTitle")} description={t("loadingDesc")} />
        </PanelSectionRow>
      </PanelSection>
    );
  }

  const { settings, discord, presence, system, session } = status;
  const isDesktopMode = Boolean(session?.is_desktop);
  const integrationEnabled = Boolean(settings.integration_enabled);
  const committedMode = getCommittedLocalMode();
  const displayedMode = pendingMode ?? committedMode;
  const displayedModeIdx = MODE_ORDER.indexOf(displayedMode);
  const sliderDisabled = !integrationEnabled;

  const discordLoggedIn = Boolean(
    status.accounts?.discord_logged_in ?? presence.discord_logged_in
  );

  const modeDotColor =
    !integrationEnabled || !discord.running
      ? "var(--gpSystemLightGrey, #80848E)"
      : !discordLoggedIn
        ? "var(--gpColor-Yellow, #F0B232)"
        : displayedMode === "active"
          ? "var(--gpColor-Green, #23A55A)"
          : displayedMode === "dnd"
            ? "var(--gpColor-Red, #F23F43)"
            : "var(--gpSystemLightGrey, #80848E)";

  const modeDescription =
    displayedMode === "active"
      ? isDesktopMode
        ? t("modeActiveDescDesktop")
        : t("modeActiveDesc")
      : displayedMode === "dnd"
        ? t("modeDndDesc")
        : isDesktopMode
          ? t("modeHideAppDescDesktop")
          : t("modeHideAppDesc");

  const displayUsername = !integrationEnabled
    ? t("discordDisabled")
    : !discord.running
      ? t("discordNotConnected")
      : discordLoggedIn
        ? presence.discord_display_name || presence.discord_user || t("discordRunningNoUser")
        : discordLoginRequired
          ? t("discordNoAccount")
          : t("discordRunningNoUser");

  const cleanPronouns = (settings.user_pronouns || "").trim();
  const cleanTag = sanitizeTagInput(settings.user_tag || "");

  const currentApp = presence.current_game;
  const gameIconUrl = currentApp?.local_icon_url || currentApp?.icon_url || "";
  const canShowGameArt = Boolean(
    settings.show_game_icon && gameIconUrl && gameIconUrl !== gameArtErrorUrl
  );
  const avatarUrl = presence.discord_avatar_url || "";
  const canShowAvatar = Boolean(
    integrationEnabled && discordLoggedIn && avatarUrl && avatarUrl !== avatarErrorUrl
  );
  const showDisplayUsername = !settings.streamer_mode;

  const DISTRO_LABEL_MAP: Record<string, { label: string; slug: string }> = {
    steamos: { label: "SteamOS", slug: "steamos" },
    bazzite: { label: "Bazzite", slug: "bazzite" },
    steam_deck: { label: "Steam Deck", slug: "steam-deck" },
    steam_machine: { label: "Steam Machine", slug: "steam-machine" },
    htpc: { label: "PC", slug: "htpc" },
    ubuntu: { label: "Ubuntu", slug: "ubuntu" },
    kubuntu: { label: "Kubuntu", slug: "kubuntu" },
    ubuntustudio: { label: "Ubuntu Studio", slug: "ubuntustudio" },
    arch: { label: "Arch Linux", slug: "arch" },
    cachyos: { label: "CachyOS", slug: "cachyos" },
    pop: { label: "Pop!_OS", slug: "pop" },
    deepin: { label: "Deepin", slug: "deepin" },
    fedora: { label: "Fedora", slug: "fedora" },
    debian: { label: "Debian", slug: "debian" },
    linux: { label: "Linux", slug: "linux" },
  };

  const platformLabel =
    settings.presence_mode === "distro"
      ? system.distro_name
      : DISTRO_LABEL_MAP[settings.presence_mode]?.label ||
        presence.preview.platform_label ||
        system.distro_name;

  const platformSlug =
    settings.presence_mode === "distro"
      ? system.distro_icon_slug
      : DISTRO_LABEL_MAP[settings.presence_mode]?.slug ||
        presence.preview.platform_icon_slug ||
        system.distro_icon_slug;

  const showPlatformDecor = settings.presence_mode !== "app_only";
  const currentActivity = (presence.current_activity || "").trim();
  const installer = discord.installer;
  const showInstallerBlock = !discord.flatpak_installed || Boolean(installer && installer.active);
  const flathubMissing =
    !discord.flatpak_installed &&
    (installer?.state === "flathub_missing" ||
      discord.flatpak_available === false ||
      discord.flathub_configured === false);

  const platformOptions: Array<{ data: PresenceMode; label: string }> = [
    { data: "distro", label: t("platformAutoDetected", { distro: system.distro_name }) },
    { data: "steam_deck", label: "Steam Deck" },
    { data: "steam_machine", label: "Steam Machine" },
    { data: "htpc", label: "PC" },
    { data: "app_only", label: t("platformAppOnly") },
  ];

  const osDistroOptions: Array<{ data: PresenceMode; label: string }> = [
    { data: "distro", label: t("platformAutoDetected", { distro: system.distro_name }) },
    { data: "steamos", label: "SteamOS" },
    { data: "bazzite", label: "Bazzite" },
    { data: "cachyos", label: "CachyOS" },
    { data: "arch", label: "Arch Linux" },
    { data: "ubuntu", label: "Ubuntu" },
    { data: "kubuntu", label: "Kubuntu" },
    { data: "ubuntustudio", label: "Ubuntu Studio" },
    { data: "pop", label: "Pop!_OS" },
    { data: "deepin", label: "Deepin" },
    { data: "fedora", label: "Fedora" },
    { data: "debian", label: "Debian" },
    { data: "linux", label: "Linux" },
  ];

  const badgePillStyle = {
    fontSize: "10.5px",
    fontWeight: 600,
    lineHeight: 1.3,
    padding: "2px 8px",
    borderRadius: "999px",
    background: "var(--gpBackground-LightSoft, rgba(255, 255, 255, 0.12))",
    color: "var(--gpSystemLightestGrey, #DCDEDF)",
    flexShrink: 0,
    whiteSpace: "nowrap" as const,
    boxSizing: "border-box" as const,
  };

  const alertCardStyle = {
    width: "100%",
    maxWidth: "100%",
    boxSizing: "border-box" as const,
    margin: "4px 0 10px 0",
    padding: "10px 12px",
    borderRadius: "6px",
    borderLeft: "4px solid var(--gpColor-Yellow, #F0B232)",
    background: "var(--gpBackground-LightSoft, rgba(255, 255, 255, 0.08))",
    display: "flex",
    alignItems: "center",
    gap: "10px",
  };

  return (
    <div style={{ paddingBottom: "16px", boxSizing: "border-box", width: "100%" }}>
      {/* Master Switch: "Apagar" when ON, "Encender" when OFF */}
      <PanelSection>
        <PanelSectionRow>
          <ToggleField
            label={integrationEnabled ? t("masterSwitchTurnOff") : t("masterSwitchTurnOn")}
            checked={integrationEnabled}
            onChange={(val) => void patchSettings({ integration_enabled: val })}
          />
        </PanelSectionRow>
      </PanelSection>

      {/* ESTADO — tightened top gap below Apagar switch */}
      <div style={{ marginTop: "-14px" }}>
        <PanelSection title={t("statusSectionTitle")}>
        {/* Optional local pronouns & personal tag pills above capsule (zero gap when empty) */}
        {(cleanPronouns || cleanTag) && (
          <PanelSectionRow>
            <div
              style={{
                width: "100%",
                maxWidth: "100%",
                boxSizing: "border-box",
                display: "flex",
                alignItems: "center",
                gap: "6px",
                padding: "2px 0",
                minWidth: 0,
              }}
            >
              {cleanPronouns && (
                <span
                  style={{
                    ...badgePillStyle,
                    maxWidth: "60%",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                  }}
                >
                  {cleanPronouns}
                </span>
              )}
              {cleanTag && <span style={badgePillStyle}>{cleanTag}</span>}
            </div>
          </PanelSectionRow>
        )}

        {/* Full Steam capsule (84x126, 2:3) + scaled avatar/username/title/platform/timer inside safe margins */}
        <PanelSectionRow>
          <div
            style={{
              width: "100%",
              maxWidth: "100%",
              boxSizing: "border-box",
              display: "flex",
              alignItems: "stretch",
              gap: "16px",
              padding: "6px 0 10px 0",
              opacity: integrationEnabled ? 1 : 0.55,
            }}
          >
            <div
              style={{
                width: "84px",
                height: "126px",
                flexShrink: 0,
                marginBottom: "6px",
                perspective: "480px",
              }}
            >
              <div
                ref={capsuleTiltRef}
                style={{
                  position: "relative",
                  width: "84px",
                  height: "126px",
                  transformStyle: "preserve-3d",
                }}
              >
                {canShowGameArt ? (
                  <div
                    style={{
                      position: "relative",
                      width: "84px",
                      height: "126px",
                      borderRadius: "6px",
                      overflow: "hidden",
                      background: "var(--gpBackground-LightSoft, rgba(255, 255, 255, 0.08))",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                    }}
                  >
                    <img
                      src={gameIconUrl}
                      alt={currentApp?.title || t("homeMenuTitle")}
                      onError={() => setGameArtErrorUrl(gameIconUrl)}
                      style={{
                        width: "100%",
                        height: "100%",
                        objectFit: "contain",
                        display: "block",
                      }}
                    />
                    <div
                      ref={capsuleSheenRef}
                      style={{
                        position: "absolute",
                        inset: 0,
                        pointerEvents: "none",
                        opacity: 0,
                        borderRadius: "6px",
                      }}
                    />
                  </div>
                ) : (
                  <div
                    style={{
                      position: "relative",
                      width: "84px",
                      height: "126px",
                      borderRadius: "6px",
                      overflow: "hidden",
                      background: "var(--gpBackground-LightSoft, rgba(255, 255, 255, 0.08))",
                      color: "var(--gpSystemLightGrey, #B5BAC1)",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                    }}
                  >
                    <ProjectGamepadIcon size={50} />
                    <div
                      ref={capsuleSheenRef}
                      style={{
                        position: "absolute",
                        inset: 0,
                        pointerEvents: "none",
                        opacity: 0,
                        borderRadius: "6px",
                      }}
                    />
                  </div>
                )}

                {/* Monochrome platform logo moves together with the 3D capsule */}
                {showPlatformDecor && (
                  <div
                    style={{
                      position: "absolute",
                      right: "-6px",
                      bottom: "-6px",
                      width: "34px",
                      height: "34px",
                      borderRadius: "50%",
                      background: "#18191C",
                      border: "2px solid #FFFFFF",
                      color: "#FFFFFF",
                      zIndex: 2,
                      transform: "translateZ(6px)",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      boxSizing: "border-box",
                    }}
                  >
                    <PlatformIconBySlug slug={platformSlug} size={25} />
                  </div>
                )}
              </div>
            </div>

            {/* Right column: harmoniously scaled avatar + username, title, platform, and timer */}
            <div
              style={{
                minWidth: 0,
                flex: 1,
                display: "flex",
                flexDirection: "column",
                justifyContent: "center",
                overflow: "hidden",
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "8px",
                  marginBottom: "8px",
                  minWidth: 0,
                }}
              >
                {canShowAvatar && (
                  <img
                    src={avatarUrl}
                    alt=""
                    onError={() => setAvatarErrorUrl(avatarUrl)}
                    style={{
                      width: "34px",
                      height: "34px",
                      borderRadius: "50%",
                      objectFit: "cover",
                      display: "block",
                      flexShrink: 0,
                      background: "var(--gpBackground-LightSoft, rgba(255, 255, 255, 0.12))",
                    }}
                  />
                )}
                <span
                  style={{
                    width: "10px",
                    height: "10px",
                    borderRadius: "2.5px",
                    background: modeDotColor,
                    flexShrink: 0,
                  }}
                />
                {showDisplayUsername && (
                  <span
                    style={{
                      fontSize: "15px",
                      fontWeight: 600,
                      color:
                        integrationEnabled && discord.running
                          ? modeDotColor
                          : "var(--gpSystemLightGrey, #949BA4)",
                      minWidth: 0,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {displayUsername}
                  </span>
                )}
              </div>

              <div
                style={{
                  fontSize: "18px",
                  fontWeight: 700,
                  color: "var(--gpSystemLightestGrey, #F2F3F5)",
                  lineHeight: 1.2,
                  overflow: "hidden",
                  display: "-webkit-box",
                  WebkitLineClamp: 2,
                  WebkitBoxOrient: "vertical",
                }}
              >
                {currentApp ? currentApp.title : t("homeMenuTitle")}
              </div>
              {showPlatformDecor && (
                <div
                  style={{
                    fontSize: "14px",
                    color: "var(--gpSystemLightGrey, #949BA4)",
                    marginTop: "4px",
                    lineHeight: 1.25,
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                  }}
                >
                  {t("onPlatformPrefix")} {platformLabel}
                </div>
              )}
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: currentApp ? "8px" : "6px",
                  marginTop: "6px",
                  fontSize: currentApp ? "14px" : "11.5px",
                  color: currentApp
                    ? "var(--gpColor-Green, #23A55A)"
                    : "var(--gpSystemLightGrey, #8E9297)",
                  fontVariantNumeric: "tabular-nums",
                  lineHeight: 1.25,
                }}
              >
                <FaGamepad size={currentApp ? 20 : 15} style={{ flexShrink: 0 }} />
                <span
                  style={{
                    minWidth: 0,
                    overflow: "hidden",
                    overflowWrap: "break-word",
                  }}
                >
                  {currentApp && currentApp.started_at > 0
                    ? formatElapsedDuration(currentApp.started_at, nowSec)
                    : t("homeMenuIdleSubtitle")}
                </span>
              </div>
            </div>
          </div>
        </PanelSectionRow>

        {/* Activities (rendered ONLY when the running app publishes its own Rich Presence) */}
        {currentActivity && (
          <PanelSectionRow>
            <div
              style={{
                width: "100%",
                maxWidth: "100%",
                boxSizing: "border-box",
                padding: "8px 10px",
                marginBottom: "8px",
                borderRadius: "6px",
                background: "var(--gpBackground-LightSoft, rgba(255, 255, 255, 0.06))",
                display: "flex",
                flexDirection: "column",
                gap: "2px",
              }}
            >
              <div
                style={{
                  fontSize: "10px",
                  fontWeight: 700,
                  letterSpacing: "0.06em",
                  color: "var(--gpSystemLightGrey, #949BA4)",
                }}
              >
                {t("activitiesSectionTitle")}
              </div>
              <div
                style={{
                  fontSize: "12.5px",
                  color: "var(--gpSystemLightestGrey, #F2F3F5)",
                  lineHeight: 1.35,
                }}
              >
                {currentActivity}
              </div>
            </div>
          </PanelSectionRow>
        )}

        {/* Steam account not signed in warning */}
        {!steamLoggedIn && (
          <PanelSectionRow>
            <div style={alertCardStyle}>
              <FaExclamationCircle
                size={18}
                style={{ color: "var(--gpColor-Yellow, #F0B232)", flexShrink: 0 }}
              />
              <div style={{ minWidth: 0, flex: 1 }}>
                <div
                  style={{
                    fontSize: "12px",
                    fontWeight: 700,
                    color: "var(--gpSystemLightestGrey, #F2F3F5)",
                    lineHeight: 1.3,
                  }}
                >
                  {t("noSteamAccountTitle")}
                </div>
                <div
                  style={{
                    fontSize: "11px",
                    color: "var(--gpSystemLightGrey, #C4C9CE)",
                    lineHeight: 1.35,
                    marginTop: "2px",
                  }}
                >
                  {t("noSteamAccountBody")}
                </div>
              </div>
            </div>
          </PanelSectionRow>
        )}

        {/* Discord not signed in warning */}
        {integrationEnabled && discordLoginRequired && (
          <PanelSectionRow>
            <div style={alertCardStyle}>
              <FaExclamationCircle
                size={18}
                style={{ color: "var(--gpColor-Yellow, #F0B232)", flexShrink: 0 }}
              />
              <div style={{ minWidth: 0, flex: 1 }}>
                <div
                  style={{
                    fontSize: "12px",
                    fontWeight: 700,
                    color: "var(--gpSystemLightestGrey, #F2F3F5)",
                    lineHeight: 1.3,
                  }}
                >
                  {t("discordLoginRequiredTitle")}
                </div>
                <div
                  style={{
                    fontSize: "11px",
                    color: "var(--gpSystemLightGrey, #C4C9CE)",
                    lineHeight: 1.35,
                    marginTop: "2px",
                  }}
                >
                  {t("discordLoginRequiredBody")}
                </div>
              </div>
            </div>
          </PanelSectionRow>
        )}

        {/* Flathub missing notice */}
        {integrationEnabled && flathubMissing && !installer?.active && (
          <PanelSectionRow>
            <div style={alertCardStyle}>
              <FaExclamationCircle
                size={18}
                style={{ color: "var(--gpColor-Yellow, #F0B232)", flexShrink: 0 }}
              />
              <div style={{ minWidth: 0, flex: 1 }}>
                <div
                  style={{
                    fontSize: "12px",
                    fontWeight: 700,
                    color: "var(--gpSystemLightestGrey, #F2F3F5)",
                    lineHeight: 1.3,
                  }}
                >
                  {t("flathubMissingTitle")}
                </div>
                <div
                  style={{
                    fontSize: "11px",
                    color: "var(--gpSystemLightGrey, #C4C9CE)",
                    lineHeight: 1.35,
                    marginTop: "2px",
                  }}
                >
                  {installer?.message || t("flathubMissingBody")}
                </div>
              </div>
            </div>
          </PanelSectionRow>
        )}

        {/* Desktop Mode notice: strictly within margins + clear breathing room below */}
        {isDesktopMode && (
          <PanelSectionRow>
            <div style={{ ...alertCardStyle, margin: "4px 0 12px 0" }}>
              <FaExclamationCircle
                size={20}
                style={{ color: "var(--gpColor-Yellow, #F0B232)", flexShrink: 0 }}
              />
              <div style={{ minWidth: 0, flex: 1 }}>
                <div
                  style={{
                    fontSize: "12.5px",
                    fontWeight: 700,
                    color: "var(--gpSystemLightestGrey, #F2F3F5)",
                    lineHeight: 1.3,
                  }}
                >
                  {t("desktopModeTitle", { desktopEnv: session.desktop_env })}
                </div>
                <div
                  style={{
                    fontSize: "11.5px",
                    color: "var(--gpSystemLightGrey, #C4C9CE)",
                    lineHeight: 1.35,
                    marginTop: "2px",
                  }}
                >
                  {discord.running
                    ? t("desktopModeDiscordRunning")
                    : t("desktopModeDiscordClosed")}
                </div>
              </div>
            </div>
          </PanelSectionRow>
        )}

        {/* Mode description above slider (justified) */}
        <PanelSectionRow>
          <div
            style={{
              width: "100%",
              maxWidth: "100%",
              boxSizing: "border-box",
              paddingTop: "4px",
              fontSize: "11.5px",
              color: "var(--gpSystemLightGrey, #B5BAC1)",
              lineHeight: 1.4,
              textAlign: "justify",
              opacity: sliderDisabled ? 0.5 : 1,
            }}
          >
            {modeDescription}
          </div>
        </PanelSectionRow>

        {/* 3-position slider aligned flush to the text box edges (thumb inset 8px, labels full width) */}
        <PanelSectionRow>
          <div
            style={{
              width: "100%",
              maxWidth: "100%",
              boxSizing: "border-box",
              padding: 0,
              opacity: sliderDisabled ? 0.45 : 1,
            }}
          >
            <div style={{ width: "100%", boxSizing: "border-box", padding: "0 12px" }}>
              <SliderField
                layout="below"
                childrenContainerWidth="max"
                value={displayedModeIdx >= 0 ? displayedModeIdx : 2}
                min={0}
                max={2}
                step={1}
                notchCount={3}
                notchTicksVisible={true}
                bottomSeparator="none"
                disabled={sliderDisabled}
                onChange={(val) => {
                  const idx = Math.max(0, Math.min(2, Math.round(val)));
                  const nextMode = MODE_ORDER[idx];
                  if (nextMode && nextMode !== displayedMode) {
                    handleSliderModeChange(nextMode);
                  }
                }}
              />
            </div>
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(3, minmax(0, 1fr))",
                columnGap: "6px",
                marginTop: "6px",
                paddingBottom: "8px",
                width: "100%",
                boxSizing: "border-box",
              }}
            >
              {(
                [
                  { key: "hide_app", label: t("modeHideAppLabel"), align: "left" as const },
                  { key: "dnd", label: t("modeDndLabel"), align: "center" as const },
                  { key: "active", label: t("modeActiveLabel"), align: "right" as const },
                ] as const
              ).map((item) => {
                const isSelected = displayedMode === item.key;
                return (
                  <div
                    key={item.key}
                    style={{
                      textAlign: item.align,
                      fontSize: "9.5px",
                      fontWeight: isSelected ? 700 : 500,
                      color: isSelected
                        ? "var(--gpSystemLightestGrey, #FFFFFF)"
                        : "var(--gpSystemLightGrey, #8E9297)",
                      lineHeight: 1.25,
                      letterSpacing: "0.02em",
                      overflowWrap: "break-word",
                      wordBreak: "keep-all",
                    }}
                  >
                    {item.label}
                  </div>
                );
              })}
            </div>

            {isModeChanging && (
              <div
                style={{
                  marginTop: "2px",
                  marginBottom: "6px",
                  fontSize: "11px",
                  fontWeight: 600,
                  color: "var(--gpStoreBlue, #1A9FFF)",
                  textAlign: "center",
                }}
              >
                {t("modeChanging")}
              </div>
            )}
          </div>
        </PanelSectionRow>

        {/* Clean separator below slider labels + centered yellow disclaimer with breathing room */}
        <PanelSectionRow>
          <div
            style={{
              width: "100%",
              maxWidth: "100%",
              boxSizing: "border-box",
              borderTop: "1px solid rgba(255, 255, 255, 0.08)",
              padding: "10px 4px 2px 4px",
              fontSize: "10.5px",
              color: "var(--gpColor-Yellow, #F0B232)",
              lineHeight: 1.35,
              textAlign: "center",
              opacity: 0.92,
            }}
          >
            {t("localStatusDisclaimer")}
          </div>
        </PanelSectionRow>

        {/* Active Flatpak download progress bar right on main panel if installing */}
        {installer?.active && (
          <PanelSectionRow>
            <ProgressBarWithInfo
              nProgress={Math.max(4, Math.min(100, installer.progress))}
              sOperationText={installer.message}
              indeterminate={installer.progress <= 0}
            />
          </PanelSectionRow>
        )}

        {feedback && (
          <PanelSectionRow>
            <div
              style={{
                width: "100%",
                maxWidth: "100%",
                boxSizing: "border-box",
                paddingTop: "4px",
                fontSize: "11px",
                color: "var(--gpColor-Yellow, #F0B232)",
                lineHeight: 1.35,
                textAlign: "center",
              }}
            >
              {feedback}
            </div>
          </PanelSectionRow>
        )}
        </PanelSection>
      </div>

      {/* ACTUALIZACIONES — Direct updater + visible "Funciones avanzadas" toggle below */}
      <PanelSection title={t("updatesSectionTitle")}>
        <PanelSectionRow>
          <ButtonItem
            layout="below"
            bottomSeparator="none"
            disabled={actionBusy || updateChecking || updateInstalling}
            onClick={() => void handleUpdateButtonClick()}
          >
            {updateInstalling
              ? t("installingUpdate", { version: updateInfo?.latest_version || "" })
              : updateChecking
                ? t("checkingUpdates")
                : t("updateButton")}
          </ButtonItem>
        </PanelSectionRow>

        {(updateInstallState || updateInfo) && (
          <PanelSectionRow>
            <div
              style={{
                width: "100%",
                maxWidth: "100%",
                boxSizing: "border-box",
                padding: "8px 4px 2px 4px",
                fontSize: "11px",
                color: "var(--gpSystemLightGrey, #B5BAC1)",
                lineHeight: 1.35,
                textAlign: "center",
              }}
            >
              {updateInstallState?.ok && updateInstallState.reload_required
                ? t("updateInstalledRestart", {
                    version: updateInstallState.installed_version || "",
                  })
                : updateInstallState?.error
                  ? t("updateInstallError", { error: updateInstallState.error })
                  : updateInfo?.ok
                    ? updateInfo.update_available
                      ? t("updateAvailable", { version: updateInfo.latest_version || "" })
                      : updateInfo.pending_reload
                        ? t("updatePendingReload", {
                            version: updateInfo.current_version || status.version,
                          })
                        : t("upToDate", {
                            version: updateInfo.current_version || status.version,
                          })
                    : t("updateCheckError", { error: updateInfo?.error || "" })}
            </div>
          </PanelSectionRow>
        )}

        {((updateInstallState?.ok && updateInstallState.reload_required) ||
          Boolean(updateInfo?.ok && updateInfo.pending_reload)) && (
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              bottomSeparator="none"
              onClick={() => {
                showModal(
                  <ConfirmModal
                    strTitle={t("restartAfterUpdateConfirmTitle")}
                    strDescription={t("restartAfterUpdateConfirmDesc")}
                    strOKButtonText={t("softRestartConfirmOk")}
                    strCancelButtonText={t("softRestartConfirmCancel")}
                    onOK={() => triggerSteamSoftRestart()}
                  />
                );
              }}
            >
              {t("restartAfterUpdateBtn")}
            </ButtonItem>
          </PanelSectionRow>
        )}

        <PanelSectionRow>
          <ButtonItem
            layout="below"
            bottomSeparator="none"
            onClick={() => setShowAdvanced((prev) => !prev)}
          >
            {showAdvanced ? t("hideAdvanced") : t("showAdvanced")}
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>

      {/* Collapsible Advanced Options (closed by default, toggled via button above) */}
      {showAdvanced && (
        <>
          {/* A. Discord */}
          <PanelSection title={t("advDiscordSection")}>
            <PanelSectionRow>
              <Field
                label="Discord (Flatpak)"
                description={
                  !discord.flatpak_installed
                    ? t("flathubMissingTitle")
                    : discord.running
                      ? t("discordStateRunning")
                      : t("discordStateClosed")
                }
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={
                  actionBusy ||
                  isDesktopMode ||
                  !integrationEnabled ||
                  (!discord.flatpak_installed && !discord.running)
                }
                onClick={() => void handleToggleDiscord()}
              >
                {discord.running ? t("closeDiscordBtn") : t("openDiscordBtn")}
              </ButtonItem>
            </PanelSectionRow>

            <PanelSectionRow>
              <ToggleField
                label={t("autoStartDiscordLabel")}
                description={t("autoStartDiscordDesc")}
                checked={settings.auto_start_discord}
                onChange={(val) => void patchSettings({ auto_start_discord: val })}
              />
            </PanelSectionRow>

            {showInstallerBlock && (
              <>
                {installer?.message && (
                  <PanelSectionRow>
                    <Field label="Flatpak" description={installer.message} />
                  </PanelSectionRow>
                )}
                <PanelSectionRow>
                  <ButtonItem
                    layout="below"
                    disabled={actionBusy}
                    onClick={() =>
                      void (installer?.active
                        ? handleCancelDiscordInstall()
                        : handleInstallDiscordFlatpak())
                    }
                  >
                    {installer?.active
                      ? t("pauseInstallDiscordBtn")
                      : installer?.state === "cancelled" || installer?.state === "error"
                        ? t("resumeInstallDiscordBtn")
                        : t("installDiscordBtn")}
                  </ButtonItem>
                </PanelSectionRow>
              </>
            )}
          </PanelSection>

          {/* B. Privacidad y presentación */}
          <PanelSection title={t("advPrivacySection")}>
            <PanelSectionRow>
              <ToggleField
                label={t("hidePrivateAppsLabel")}
                description={t("hidePrivateAppsDesc")}
                checked={settings.hide_private_apps}
                onChange={(val) => void patchSettings({ hide_private_apps: val })}
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <ToggleField
                label={t("reportHomeMenuLabel")}
                description={t("reportHomeMenuDesc")}
                checked={settings.report_home_menu}
                onChange={(val) => void patchSettings({ report_home_menu: val })}
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <ToggleField
                label={t("streamerModeLabel")}
                description={t("streamerModeDesc")}
                checked={settings.streamer_mode}
                onChange={(val) => void patchSettings({ streamer_mode: val })}
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <DropdownItem
                label={t("platformSelectorLabel")}
                rgOptions={platformOptions}
                selectedOption={
                  platformOptions.some((o) => o.data === settings.presence_mode)
                    ? settings.presence_mode
                    : "distro"
                }
                onChange={(opt) =>
                  void patchSettings({ presence_mode: opt.data as PresenceMode })
                }
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <DropdownItem
                label={t("osSelectorLabel")}
                rgOptions={osDistroOptions}
                selectedOption={
                  osDistroOptions.some((o) => o.data === settings.presence_mode)
                    ? settings.presence_mode
                    : "distro"
                }
                onChange={(opt) =>
                  void patchSettings({ presence_mode: opt.data as PresenceMode })
                }
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <TextField
                label={t("pronounsLabel")}
                description={t("pronounsPlaceholder")}
                value={pronounsDraft}
                onChange={(e) => setPronounsDraft(e.target.value.slice(0, 32))}
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <TextField
                label={t("tagLabel")}
                description={t("tagPlaceholder")}
                value={tagDraft}
                onChange={(e) => setTagDraft(sanitizeTagInput(e.target.value))}
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={actionBusy}
                onClick={async () => {
                  await patchSettings({
                    user_pronouns: pronounsDraft.trim(),
                    user_tag: sanitizeTagInput(tagDraft),
                  });
                  setFeedback(t("localProfileSaved"));
                }}
              >
                {t("saveLocalProfileBtn")}
              </ButtonItem>
            </PanelSectionRow>
          </PanelSection>

          {/* C. Sistema ("Añadir a QAM" deprecated) */}
          <PanelSection title={t("advSystemSection")}>
            <PanelSectionRow>
              <ToggleField
                label={t("includePrereleasesLabel")}
                description={t("includePrereleasesDesc")}
                checked={settings.include_prereleases}
                onChange={(val) => void patchSettings({ include_prereleases: val })}
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={actionBusy || updateChecking || updateInstalling}
                onClick={() => void handleInstallUpdate(true)}
              >
                {t("reinstallLatestBtn")}
              </ButtonItem>
            </PanelSectionRow>

            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={actionBusy}
                onClick={async () => {
                  setActionBusy(true);
                  try {
                    await apiReconnectIpc();
                    await refreshStatus();
                  } finally {
                    setActionBusy(false);
                  }
                }}
              >
                {t("reconnectIpcBtn")}
              </ButtonItem>
            </PanelSectionRow>

            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={actionBusy}
                onClick={async () => {
                  setActionBusy(true);
                  try {
                    const res = await apiSendTestNotification();
                    if (!res.ok && res.message) setFeedback(res.message);
                  } finally {
                    setActionBusy(false);
                  }
                }}
              >
                {t("testNotificationBtn")}
              </ButtonItem>
            </PanelSectionRow>

            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={actionBusy}
                onClick={async () => {
                  setActionBusy(true);
                  try {
                    const reset = await apiResetSettings();
                    syncDraftsFromSettings(reset);
                    await refreshStatus();
                  } finally {
                    setActionBusy(false);
                  }
                }}
              >
                {t("resetSettingsBtn")}
              </ButtonItem>
            </PanelSectionRow>

            <PanelSectionRow>
              <ButtonItem layout="below" onClick={() => setShowAdvanced(false)}>
                {t("hideAdvanced")}
              </ButtonItem>
            </PanelSectionRow>
          </PanelSection>
        </>
      )}

      {/* Exact legal notice (justified) + non-focusable touch/mouse-only version footer (Easter Egg) */}
      <div style={{ marginTop: "-14px" }}>
      <PanelSection>
        <PanelSectionRow>
          <div
            style={{
              width: "100%",
              maxWidth: "100%",
              boxSizing: "border-box",
              textAlign: "justify",
              fontSize: "10px",
              color: "var(--gpSystemLightGrey, #7E848E)",
              lineHeight: 1.45,
              paddingTop: "8px",
              borderTop: "1px solid rgba(255, 255, 255, 0.08)",
            }}
          >
            {t("legalNotice")}
          </div>
        </PanelSectionRow>

        <PanelSectionRow>
          <div
            tabIndex={-1}
            onClick={handleFooterEasterEggClick}
            style={{
              width: "100%",
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: "4px",
              padding: "6px 0 2px",
              color: "var(--gpSystemLightGrey, #7E848E)",
              userSelect: "none",
              cursor: "pointer",
            }}
          >
            <ProjectGamepadIcon size={28} style={{ opacity: 0.7 }} />
            <span style={{ fontSize: "11px", fontWeight: 500 }}>
              {t("footerVersion", { version: status.version })}
            </span>
          </div>
        </PanelSectionRow>
      </PanelSection>
      </div>
    </div>
  );
};
