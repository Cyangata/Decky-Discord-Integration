import { addEventListener, removeEventListener } from "@decky/api";
import {
  ButtonItem,
  ConfirmModal,
  DropdownItem,
  Field,
  PanelSection,
  PanelSectionRow,
  ProgressBarWithInfo,
  SliderField,
  TextField,
  ToggleField,
  showModal,
} from "@decky/ui";
import { useCallback, useEffect, useRef, useState, type FC } from "react";
import {
  FaChevronDown,
  FaChevronUp,
  FaExclamationCircle,
  FaExclamationTriangle,
  FaGamepad,
} from "react-icons/fa";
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
  triggerSteamSoftRestart,
} from "../utils/notifications";
import { writeStoredQamTabPreference } from "../utils/qamTab";
import { ProjectGamepadIcon } from "./MonochromeIcons";
import { ColorPlatformBadge } from "./PlatformLogos";

type LocalQuickMode = "hide_app" | "dnd" | "active";

// Strictly left-to-right per 1.3.0-rc.1 spec: Hide App | Do Not Disturb | Active (default = right)
const MODE_ORDER: LocalQuickMode[] = ["hide_app", "dnd", "active"];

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

export const PluginPanel: FC = () => {
  const [status, setStatus] = useState<PluginStatus | null>(null);
  const [busy, setBusy] = useState<boolean>(false);
  const [feedback, setFeedback] = useState<string>("");
  const [showAdvanced, setShowAdvanced] = useState<boolean>(false);
  const [showSoftRestartBtn, setShowSoftRestartBtn] = useState<boolean>(false);
  const [gameArtErrorUrl, setGameArtErrorUrl] = useState<string>("");
  const [nowSec, setNowSec] = useState<number>(() => Math.floor(Date.now() / 1000));

  const [pronounsDraft, setPronounsDraft] = useState<string>("");
  const [tagDraft, setTagDraft] = useState<string>("");
  const [updateChecking, setUpdateChecking] = useState<boolean>(false);
  const [updateInstalling, setUpdateInstalling] = useState<boolean>(false);
  const [updateInfo, setUpdateInfo] = useState<UpdateCheckResult | null>(null);
  const [updateInstallState, setUpdateInstallState] = useState<UpdateInstallResult | null>(null);

  const draftsInitializedRef = useRef<boolean>(false);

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
    };
  }, [refreshStatus]);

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

  const patchSettings = async (patch: Partial<PluginSettings>) => {
    setBusy(true);
    setFeedback("");
    try {
      const saved = await apiUpdateSettings(patch);
      if (typeof patch.dedicated_qam_tab === "boolean") {
        writeStoredQamTabPreference(patch.dedicated_qam_tab);
      }
      if (patch.user_pronouns !== undefined || patch.user_tag !== undefined) {
        syncDraftsFromSettings(saved);
      }
      await refreshStatus();
    } catch (err) {
      setFeedback(String(err));
    } finally {
      setBusy(false);
    }
  };

  const getCurrentLocalMode = (): LocalQuickMode => {
    if (!status) return "active";
    if (!status.settings.presence_enabled) return "hide_app";
    if (!status.settings.notifications_enabled) return "dnd";
    return "active";
  };

  const applyLocalQuickMode = async (mode: LocalQuickMode) => {
    if (!status || busy || !status.settings.integration_enabled || status.session.is_desktop) {
      return;
    }
    setBusy(true);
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
    } finally {
      setBusy(false);
    }
  };

  const handleToggleDiscord = async () => {
    if (!status) return;
    setBusy(true);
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
      setBusy(false);
    }
  };

  const handleInstallDiscordFlatpak = async () => {
    setBusy(true);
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
      setBusy(false);
    }
  };

  const handleCancelDiscordInstall = async () => {
    setBusy(true);
    try {
      await apiCancelDiscordFlatpakInstall();
      await refreshStatus();
    } finally {
      setBusy(false);
    }
  };

  const handleCheckForUpdates = async () => {
    if (!status) return;
    setUpdateChecking(true);
    setUpdateInstallState(null);
    try {
      const res = await apiCheckForUpdates(status.settings.include_prereleases);
      setUpdateInfo(res);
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

  const handleSoftRestartRequest = () => {
    showModal(
      <ConfirmModal
        strTitle={t("softRestartConfirmTitle")}
        strDescription={t("softRestartConfirmDesc")}
        strOKButtonText={t("softRestartConfirmOk")}
        strCancelButtonText={t("softRestartConfirmCancel")}
        bDestructiveWarning={true}
        onOK={() => {
          triggerSteamSoftRestart();
        }}
      />
    );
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
  const currentMode = getCurrentLocalMode();
  const currentModeIdx = MODE_ORDER.indexOf(currentMode);
  const sliderDisabled = busy || !integrationEnabled || isDesktopMode;

  const modeDotColor = !integrationEnabled || !discord.running
    ? "var(--gpSystemLightGrey, #80848E)"
    : currentMode === "active"
      ? "var(--gpColor-Green, #23A55A)"
      : currentMode === "dnd"
        ? "var(--gpColor-Red, #F23F43)"
        : "var(--gpSystemLightGrey, #80848E)";

  const modeDescription =
    currentMode === "active"
      ? t("modeActiveDesc")
      : currentMode === "dnd"
        ? t("modeDndDesc")
        : t("modeHideAppDesc");

  const displayUsername = !integrationEnabled
    ? t("discordDisabled")
    : discord.running
      ? presence.discord_display_name || presence.discord_user || t("discordRunningNoUser")
      : t("discordNotConnected");

  const cleanPronouns = (settings.user_pronouns || "").trim();
  const cleanTag = sanitizeTagInput(settings.user_tag || "");

  const currentApp = presence.current_game;
  const gameIconUrl = currentApp?.icon_url || "";
  const canShowGameArt = Boolean(
    settings.show_game_icon && gameIconUrl && gameIconUrl !== gameArtErrorUrl
  );

  const platformLabel = presence.preview.platform_label || system.distro_name;
  const platformSlug = presence.preview.platform_icon_slug || system.distro_icon_slug;
  const showPlatformDecor = settings.presence_mode !== "app_only";
  const currentActivity = (presence.current_activity || "").trim();
  const installer = discord.installer;
  const showInstallerBlock = !discord.flatpak_installed || Boolean(installer && installer.active);

  const platformOptions: Array<{ data: PresenceMode; label: string }> = [
    { data: "distro", label: t("platformAutoDetected", { distro: system.distro_name }) },
    { data: "steamos", label: "SteamOS" },
    { data: "bazzite", label: "Bazzite" },
    { data: "steam_deck", label: "Steam Deck" },
    { data: "steam_machine", label: "Steam Machine" },
    { data: "htpc", label: "HTPC" },
    { data: "linux", label: "Linux" },
    { data: "app_only", label: t("platformAppOnly") },
  ];

  const badgePillStyle = {
    fontSize: "10.5px",
    fontWeight: 500,
    lineHeight: 1.25,
    padding: "2px 6px",
    borderRadius: "4px",
    background: "var(--gpBackground-LightSoft, rgba(255, 255, 255, 0.1))",
    color: "var(--gpSystemLightestGrey, #DCDEDF)",
    flexShrink: 0,
    maxWidth: "36%",
    overflow: "hidden" as const,
    textOverflow: "ellipsis" as const,
    whiteSpace: "nowrap" as const,
  };

  return (
    <div style={{ paddingBottom: "16px" }}>
      {/* 1. Master Switch: "Discord Integration" */}
      <PanelSection>
        <PanelSectionRow>
          <ToggleField
            label={t("masterSwitchLabel")}
            checked={integrationEnabled}
            disabled={busy}
            onChange={(val) => void patchSettings({ integration_enabled: val })}
          />
        </PanelSectionRow>
      </PanelSection>

      {/* 2. ESTADO: dot + user + optional local pronouns + optional local tag (max 4 letters) */}
      <PanelSection title={t("statusSectionTitle")}>
        <PanelSectionRow>
          <div
            style={{
              width: "100%",
              display: "flex",
              alignItems: "center",
              gap: "8px",
              minWidth: 0,
            }}
          >
            <span
              style={{
                width: "10px",
                height: "10px",
                borderRadius: "50%",
                background: modeDotColor,
                flexShrink: 0,
              }}
            />
            <span
              style={{
                fontWeight: 600,
                fontSize: "14px",
                color:
                  integrationEnabled && discord.running
                    ? modeDotColor
                    : "var(--gpSystemLightGrey, #949BA4)",
                minWidth: 0,
                flex: "0 1 auto",
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
              }}
            >
              {displayUsername}
            </span>
            {cleanPronouns && <span style={badgePillStyle}>{cleanPronouns}</span>}
            {cleanTag && <span style={badgePillStyle}>{cleanTag}</span>}
          </div>
        </PanelSectionRow>

        {/* 3. Application card */}
        <PanelSectionRow>
          <div
            style={{
              width: "100%",
              display: "flex",
              alignItems: "center",
              gap: "12px",
              padding: "4px 0",
              opacity: integrationEnabled ? 1 : 0.55,
            }}
          >
            {/* App icon: very slightly rounded corners (6px) + bottom-right color distro badge */}
            <div
              style={{
                position: "relative",
                width: "64px",
                height: "64px",
                flexShrink: 0,
              }}
            >
              {canShowGameArt ? (
                <img
                  src={gameIconUrl}
                  alt={currentApp?.title || t("homeMenuTitle")}
                  onError={() => setGameArtErrorUrl(gameIconUrl)}
                  style={{
                    width: "64px",
                    height: "64px",
                    borderRadius: "6px",
                    objectFit: "cover",
                    display: "block",
                    background: "var(--gpBackground-LightSoft, rgba(255, 255, 255, 0.08))",
                  }}
                />
              ) : (
                <div
                  style={{
                    width: "64px",
                    height: "64px",
                    borderRadius: "6px",
                    background: "var(--gpBackground-LightSoft, rgba(255, 255, 255, 0.08))",
                    color: "var(--gpSystemLightGrey, #B5BAC1)",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                  }}
                >
                  <ProjectGamepadIcon size={36} />
                </div>
              )}

              {showPlatformDecor && settings.show_platform_icon && (
                <div
                  style={{
                    position: "absolute",
                    right: "-5px",
                    bottom: "-5px",
                    width: "26px",
                    height: "26px",
                    borderRadius: "50%",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    filter: "drop-shadow(0 1px 3px rgba(0, 0, 0, 0.55))",
                  }}
                >
                  <ColorPlatformBadge slug={platformSlug} size={26} />
                </div>
              )}
            </div>

            {/* App title, platform label, and live elapsed duration */}
            <div style={{ minWidth: 0, flex: 1 }}>
              <div
                style={{
                  fontSize: "14px",
                  fontWeight: 700,
                  color: "var(--gpSystemLightestGrey, #F2F3F5)",
                  lineHeight: 1.25,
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
                    fontSize: "12px",
                    color: "var(--gpSystemLightGrey, #949BA4)",
                    marginTop: "2px",
                    lineHeight: 1.3,
                  }}
                >
                  {t("onPlatformPrefix")} {platformLabel}
                </div>
              )}
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "6px",
                  marginTop: "4px",
                  fontSize: "11.5px",
                  color: currentApp
                    ? "var(--gpColor-Green, #23A55A)"
                    : "var(--gpSystemLightGrey, #8E9297)",
                  fontVariantNumeric: "tabular-nums",
                  lineHeight: 1.25,
                }}
              >
                <FaGamepad size={13} style={{ flexShrink: 0 }} />
                <span>
                  {currentApp && currentApp.started_at > 0
                    ? formatElapsedDuration(currentApp.started_at, nowSec)
                    : t("homeMenuIdleSubtitle")}
                </span>
              </div>
            </div>
          </div>
        </PanelSectionRow>

        {/* 4. Activities (shown ONLY when the running app publishes its own Rich Presence) */}
        {currentActivity && (
          <PanelSectionRow>
            <div
              style={{
                width: "100%",
                padding: "8px 10px",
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
                  fontSize: "12px",
                  color: "var(--gpSystemLightestGrey, #F2F3F5)",
                  lineHeight: 1.3,
                }}
              >
                {currentActivity}
              </div>
            </div>
          </PanelSectionRow>
        )}

        {/* Tiny yellow theme-compatible disclaimer directly below app/activities cards */}
        <PanelSectionRow>
          <div
            style={{
              width: "100%",
              fontSize: "10.5px",
              color: "var(--gpColor-Yellow, #F0B232)",
              lineHeight: 1.3,
              opacity: 0.92,
            }}
          >
            {t("localStatusDisclaimer")}
          </div>
        </PanelSectionRow>

        {/* 6. Desktop Mode contextual notice (truthful about Discord running vs closed) */}
        {isDesktopMode && (
          <PanelSectionRow>
            <div
              style={{
                width: "100%",
                padding: "10px 12px",
                borderRadius: "6px",
                borderLeft: "4px solid var(--gpColor-Yellow, #F0B232)",
                background: "var(--gpBackground-LightSoft, rgba(255, 255, 255, 0.08))",
                display: "flex",
                alignItems: "center",
                gap: "10px",
              }}
            >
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

        {/* 5. Mode description + 3-position slider (Hide App | Do Not Disturb | Active) */}
        <PanelSectionRow>
          <div
            style={{
              width: "100%",
              fontSize: "11.5px",
              color: "var(--gpSystemLightGrey, #B5BAC1)",
              lineHeight: 1.38,
              opacity: sliderDisabled ? 0.5 : 1,
            }}
          >
            {modeDescription}
          </div>
        </PanelSectionRow>

        <PanelSectionRow>
          <div
            style={{
              width: "100%",
              boxSizing: "border-box",
              padding: "0 6px",
              opacity: sliderDisabled ? 0.45 : 1,
            }}
          >
            <SliderField
              value={currentModeIdx >= 0 ? currentModeIdx : 2}
              min={0}
              max={2}
              step={1}
              notchCount={3}
              notchTicksVisible={true}
              disabled={sliderDisabled}
              onChange={(val) => {
                const idx = Math.max(0, Math.min(2, Math.round(val)));
                const nextMode = MODE_ORDER[idx];
                if (nextMode && nextMode !== currentMode) {
                  void applyLocalQuickMode(nextMode);
                }
              }}
            />
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(3, minmax(0, 1fr))",
                gap: "4px",
                marginTop: "-4px",
                width: "100%",
              }}
            >
              {(
                [
                  { key: "hide_app", label: t("modeHideAppLabel"), align: "left" as const },
                  { key: "dnd", label: t("modeDndLabel"), align: "center" as const },
                  { key: "active", label: t("modeActiveLabel"), align: "right" as const },
                ] as const
              ).map((item) => {
                const isSelected = currentMode === item.key;
                return (
                  <div
                    key={item.key}
                    style={{
                      textAlign: item.align,
                      fontSize: "10px",
                      fontWeight: isSelected ? 700 : 500,
                      color: isSelected
                        ? "var(--gpSystemLightestGrey, #FFFFFF)"
                        : "var(--gpSystemLightGrey, #8E9297)",
                      lineHeight: 1.2,
                      letterSpacing: "0.02em",
                      overflowWrap: "break-word",
                    }}
                  >
                    {item.label}
                  </div>
                );
              })}
            </div>
          </div>
        </PanelSectionRow>

        {/* Compact warning when Discord is closed while integration is ON */}
        {integrationEnabled && !discord.running && !installer?.active && (
          <PanelSectionRow>
            <div
              style={{
                width: "100%",
                display: "flex",
                alignItems: "center",
                gap: "8px",
                fontSize: "11px",
                color: "var(--gpColor-Yellow, #F0B232)",
                lineHeight: 1.35,
              }}
            >
              <FaExclamationTriangle size={13} style={{ flexShrink: 0 }} />
              <span>{t("discordClosedWarning")}</span>
            </div>
          </PanelSectionRow>
        )}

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
                fontSize: "11px",
                color: "var(--gpColor-Yellow, #F0B232)",
                lineHeight: 1.35,
              }}
            >
              {feedback}
            </div>
          </PanelSectionRow>
        )}
      </PanelSection>

      {/* 7. ACTUALIZACIONES */}
      <PanelSection title={t("updatesSectionTitle")}>
        <PanelSectionRow>
          <ButtonItem
            layout="below"
            disabled={busy || updateChecking || updateInstalling}
            onClick={() => void handleCheckForUpdates()}
          >
            {updateChecking ? t("checkingUpdates") : t("updateButton")}
          </ButtonItem>
        </PanelSectionRow>

        {updateInfo?.ok && updateInfo.update_available && !updateInstallState?.reload_required && (
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              disabled={busy || updateChecking || updateInstalling}
              onClick={() => void handleInstallUpdate(false)}
            >
              {updateInstalling
                ? t("installingUpdate", { version: updateInfo.latest_version || "" })
                : t("installUpdateButton", { version: updateInfo.latest_version || "" })}
            </ButtonItem>
          </PanelSectionRow>
        )}

        {(updateInstallState || updateInfo) && (
          <PanelSectionRow>
            <div
              style={{
                width: "100%",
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
                      : t("upToDate", {
                          version: updateInfo.latest_version || status.version,
                        })
                    : t("updateCheckError", { error: updateInfo?.error || "" })}
            </div>
          </PanelSectionRow>
        )}
      </PanelSection>

      {/* 8. FUNCIONES AVANZADAS (closed by default) */}
      <PanelSection>
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={() => setShowAdvanced((v) => !v)}>
            <span
              style={{
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                gap: "8px",
              }}
            >
              {showAdvanced ? <FaChevronUp size={11} /> : <FaChevronDown size={11} />}
              <span>{showAdvanced ? t("hideAdvanced") : t("showAdvanced")}</span>
            </span>
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>

      {showAdvanced && (
        <>
          {/* A. Discord */}
          <PanelSection title={t("advDiscordSection")}>
            <PanelSectionRow>
              <Field
                label="Discord (Flatpak)"
                description={
                  discord.running ? t("discordStateRunning") : t("discordStateClosed")
                }
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={
                  busy ||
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
                disabled={busy}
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
                    disabled={busy}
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
                label={t("reportHomeMenuLabel")}
                description={t("reportHomeMenuDesc")}
                checked={settings.report_home_menu}
                disabled={busy}
                onChange={(val) => void patchSettings({ report_home_menu: val })}
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <DropdownItem
                label={t("platformSelectorLabel")}
                rgOptions={platformOptions}
                selectedOption={settings.presence_mode}
                disabled={busy}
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
                disabled={busy}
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

          {/* C. Sistema */}
          <PanelSection title={t("advSystemSection")}>
            <PanelSectionRow>
              <ToggleField
                label={t("addToQamLabel")}
                description={t("addToQamDesc")}
                checked={settings.dedicated_qam_tab}
                disabled={busy}
                onChange={async (val) => {
                  await patchSettings({ dedicated_qam_tab: val });
                  setShowSoftRestartBtn(true);
                }}
              />
            </PanelSectionRow>

            {showSoftRestartBtn && (
              <PanelSectionRow>
                <ButtonItem layout="below" disabled={busy} onClick={handleSoftRestartRequest}>
                  {t("softRestartSteamBtn")}
                </ButtonItem>
              </PanelSectionRow>
            )}

            <PanelSectionRow>
              <ToggleField
                label={t("includePrereleasesLabel")}
                description={t("includePrereleasesDesc")}
                checked={settings.include_prereleases}
                disabled={busy}
                onChange={(val) => void patchSettings({ include_prereleases: val })}
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={busy || updateChecking || updateInstalling}
                onClick={() => void handleInstallUpdate(true)}
              >
                {t("reinstallLatestBtn")}
              </ButtonItem>
            </PanelSectionRow>

            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  try {
                    await apiReconnectIpc();
                    await refreshStatus();
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                {t("reconnectIpcBtn")}
              </ButtonItem>
            </PanelSectionRow>

            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  try {
                    const res = await apiSendTestNotification();
                    if (!res.ok && res.message) setFeedback(res.message);
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                {t("testNotificationBtn")}
              </ButtonItem>
            </PanelSectionRow>

            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  try {
                    const reset = await apiResetSettings();
                    writeStoredQamTabPreference(Boolean(reset.dedicated_qam_tab));
                    syncDraftsFromSettings(reset);
                    await refreshStatus();
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                {t("resetSettingsBtn")}
              </ButtonItem>
            </PanelSectionRow>
          </PanelSection>
        </>
      )}

      {/* 9. Legal notice & non-focusable touch/mouse-only version footer (new Easter Egg) */}
      <PanelSection>
        <PanelSectionRow>
          <div
            style={{
              width: "100%",
              textAlign: "center",
              fontSize: "10px",
              color: "var(--gpSystemLightGrey, #7E848E)",
              lineHeight: 1.4,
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
  );
};
