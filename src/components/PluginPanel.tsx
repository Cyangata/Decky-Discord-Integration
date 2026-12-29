import { addEventListener, removeEventListener } from "@decky/api";
import {
  ButtonItem,
  DropdownItem,
  Field,
  PanelSection,
  PanelSectionRow,
  SliderField,
  TextField,
  ToggleField,
} from "@decky/ui";
import { useCallback, useEffect, useRef, useState, type FC } from "react";
import { FaChevronDown, FaChevronUp, FaDownload, FaExclamationTriangle } from "react-icons/fa";
import type {
  FlatpakAppId,
  HeadlessBackend,
  IconAssetMode,
  PhoenixMode,
  PluginSettings,
  PluginStatus,
  PresenceMode,
  PresencePreposition,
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
} from "../utils/notifications";
import { PlatformIconBySlug } from "./MonochromeIcons";

type LocalQuickMode = "active" | "dnd_local" | "hide_game" | "offline_local";

const MODE_ORDER: LocalQuickMode[] = [
  "active",
  "dnd_local",
  "hide_game",
  "offline_local",
];

const MODE_META: Record<LocalQuickMode, { color: string; shortLabel: string }> = {
  active: { color: "#23A55A", shortLabel: "ACTIVO" },
  dnd_local: { color: "#F23F43", shortLabel: "NO MOLESTAR" },
  hide_game: { color: "#F0B232", shortLabel: "OCULTAR JUEGO" },
  offline_local: { color: "#80848E", shortLabel: "APAGAR" },
};

export const PluginPanel: FC = () => {
  const [status, setStatus] = useState<PluginStatus | null>(null);
  const [busy, setBusy] = useState<boolean>(false);
  const [feedback, setFeedback] = useState<string>("");
  const [showAdvanced, setShowAdvanced] = useState<boolean>(false);
  const [gameArtErrorUrl, setGameArtErrorUrl] = useState<string>("");
  const [clientIdDraft, setClientIdDraft] = useState<string>("");
  const [iconBaseUrlDraft, setIconBaseUrlDraft] = useState<string>("");
  const [sgdbKeyDraft, setSgdbKeyDraft] = useState<string>("");
  const [customSocketDraft, setCustomSocketDraft] = useState<string>("");
  const [updateChecking, setUpdateChecking] = useState<boolean>(false);
  const [updateInstalling, setUpdateInstalling] = useState<boolean>(false);
  const [updateInfo, setUpdateInfo] = useState<UpdateCheckResult | null>(null);
  const [updateInstallState, setUpdateInstallState] = useState<UpdateInstallResult | null>(null);
  const draftsInitializedRef = useRef<boolean>(false);
  const noUpdatePressCountRef = useRef<number>(0);

  const syncDraftsFromSettings = (s: PluginSettings) => {
    setClientIdDraft(s.discord_client_id);
    setIconBaseUrlDraft(s.icon_base_url);
    setSgdbKeyDraft(s.steamgriddb_api_key);
    setCustomSocketDraft(s.custom_ipc_socket_path);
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
      setFeedback(`Error al leer estado: ${String(err)}`);
    }
  }, []);

  useEffect(() => {
    void refreshStatus();
    const listener = addEventListener<[PluginStatus]>("ddi_status", (next) => {
      if (next) setStatus(next);
    });
    const timer = window.setInterval(() => {
      void refreshStatus();
    }, 6000);
    return () => {
      window.clearInterval(timer);
      removeEventListener("ddi_status", listener);
    };
  }, [refreshStatus]);

  const patchSettings = async (patch: Partial<PluginSettings>) => {
    setBusy(true);
    try {
      await apiUpdateSettings(patch);
      await refreshStatus();
    } catch (err) {
      setFeedback(`No se pudo guardar: ${String(err)}`);
    } finally {
      setBusy(false);
    }
  };

  const getCurrentLocalMode = (): LocalQuickMode => {
    if (!status) return "active";
    if (!status.discord.running) return "offline_local";
    if (!status.settings.notifications_enabled) return "dnd_local";
    if (!status.settings.presence_enabled) return "hide_game";
    return "active";
  };

  const applyLocalQuickMode = async (mode: LocalQuickMode) => {
    if (!status || busy) return;
    setBusy(true);
    setFeedback("");
    try {
      if (mode === "active") {
        await apiUpdateSettings({
          background_enabled: true,
          presence_enabled: true,
          notifications_enabled: true,
        });
        if (!status.session.is_desktop && !status.discord.running) {
          const res = await apiStartDiscord();
          if (!res.ok && res.error) {
            setFeedback(res.error);
          }
        }
      } else if (mode === "dnd_local") {
        await apiUpdateSettings({
          notifications_enabled: false,
          presence_enabled: true,
        });
        if (
          !status.session.is_desktop &&
          !status.discord.running &&
          status.settings.background_enabled
        ) {
          await apiStartDiscord();
        }
      } else if (mode === "hide_game") {
        await apiUpdateSettings({
          presence_enabled: false,
          notifications_enabled: true,
        });
      } else if (mode === "offline_local") {
        if (status.session.is_desktop) {
          setFeedback(
            `En Modo Escritorio (${status.session.desktop_env}), cierra Discord desde tu escritorio.`
          );
        } else if (status.discord.running) {
          const res = await apiStopDiscord();
          if (!res.ok && res.error) {
            setFeedback(res.error);
          }
        }
      }
      await refreshStatus();
    } catch (err) {
      setFeedback(`Error al cambiar estado: ${String(err)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleToggleDiscord = async () => {
    if (!status) return;
    setBusy(true);
    setFeedback("");
    try {
      if (status.discord.running) {
        const res = await apiStopDiscord();
        setFeedback(
          res.ok
            ? "Discord cerrado en segundo plano (recursos liberados)."
            : res.error || "No se pudo cerrar Discord."
        );
      } else {
        const res = await apiStartDiscord();
        setFeedback(
          res.ok
            ? res.message || "Discord iniciado en segundo plano (invisible)."
            : res.error || "No se pudo iniciar Discord."
        );
      }
      await refreshStatus();
    } catch (err) {
      setFeedback(`Error al controlar Discord: ${String(err)}`);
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
      setFeedback(`No se pudo iniciar la descarga de Discord: ${String(err)}`);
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

  const handleReconnect = async () => {
    setBusy(true);
    setFeedback("");
    try {
      const res = await apiReconnectIpc();
      await refreshStatus();
      setFeedback(
        res.ok
          ? "Conexión con Discord sincronizada."
          : "Esperando a que Discord termine de iniciar..."
      );
    } catch (err) {
      setFeedback(`Error al reconectar: ${String(err)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleTestNotification = async () => {
    setBusy(true);
    try {
      const res = await apiSendTestNotification();
      if (!res.ok && res.message) {
        setFeedback(res.message);
      }
    } finally {
      setBusy(false);
    }
  };

  const handleCheckForUpdates = async () => {
    setUpdateChecking(true);
    setUpdateInstallState(null);
    try {
      const res = await apiCheckForUpdates();
      setUpdateInfo(res);
      if (res.ok && !res.update_available) {
        noUpdatePressCountRef.current += 1;
        if (noUpdatePressCountRef.current >= 3) {
          noUpdatePressCountRef.current = 0;
          showEasterEggToast();
          window.setTimeout(() => openGalaxiaGataSteamProfile(), 180);
        }
      } else {
        noUpdatePressCountRef.current = 0;
      }
    } catch (err) {
      noUpdatePressCountRef.current = 0;
      setUpdateInfo({
        ok: false,
        current_version: status?.version || "1.3.0-rc.1",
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

  const handleInstallUpdate = async () => {
    setUpdateInstalling(true);
    try {
      const res = await apiInstallLatestUpdate();
      setUpdateInstallState(res);
      if (res.ok && res.reload_required) {
        setFeedback(
          `Actualización v${res.installed_version} instalada. Reinicia Steam para aplicarla limpiamente.`
        );
      }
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

  if (!status) {
    return (
      <PanelSection title="ESTADO">
        <PanelSectionRow>
          <Field label="Conectando..." description="Cargando Decky Discord Integration" />
        </PanelSectionRow>
      </PanelSection>
    );
  }

  const { settings, discord, presence, notifications, system, session } = status;
  const isDesktopMode = Boolean(session?.is_desktop);
  const currentMode = getCurrentLocalMode();
  const currentModeIdx = MODE_ORDER.indexOf(currentMode);
  const currentModeColor = MODE_META[currentMode].color;
  const installer = discord.installer;
  const showInstallerCard =
    !discord.flatpak_installed || Boolean(installer && installer.active);

  const gameIconUrl = presence.current_game?.icon_url || "";
  const canShowGameArt =
    Boolean(settings.show_game_icon && gameIconUrl && gameIconUrl !== gameArtErrorUrl);

  // Only show relevant errors (never show IPC socket warning when Discord is intentionally stopped)
  const visibleWarning =
    feedback ||
    discord.last_error ||
    (discord.running && presence.last_error ? presence.last_error : "");

  const presenceModeOptions: Array<{ data: PresenceMode; label: string }> = [
    { data: "distro", label: `Distro automática (${system.distro_name})` },
    { data: "steamos", label: "SteamOS" },
    { data: "bazzite", label: "Bazzite" },
    { data: "steam_deck", label: "Steam Deck" },
    { data: "steam_machine", label: "Steam Machine" },
    { data: "htpc", label: "HTPC" },
    { data: "linux", label: "Linux" },
    { data: "app_only", label: "Solo título de la aplicación" },
  ];

  const prepositionOptions: Array<{ data: PresencePreposition; label: string }> = [
    { data: "en", label: 'Español ("en")' },
    { data: "on", label: 'English ("on")' },
  ];

  const flatpakOptions: Array<{ data: FlatpakAppId; label: string }> = [
    { data: "auto", label: "Automático (Discover / Bazaar)" },
    { data: "com.discordapp.Discord", label: "Discord (Estable)" },
    { data: "com.discordapp.DiscordPTB", label: "Discord PTB" },
    { data: "com.discordapp.DiscordCanary", label: "Discord Canary" },
  ];

  const backendOptions: Array<{ data: HeadlessBackend; label: string }> = [
    { data: "auto", label: "Automático (Recomendado)" },
    { data: "gamescope", label: "Gamescope Headless (SteamOS / Bazzite)" },
    { data: "xvfb", label: "Xvfb Virtual Display" },
    { data: "xwayland", label: "Xwayland Virtual Display" },
  ];

  const phoenixOptions: Array<{ data: PhoenixMode; label: string }> = [
    { data: "auto", label: "Automático (Electron + Phoenix)" },
    { data: "electron", label: "Discord Clásico (Electron)" },
    { data: "phoenix", label: "Discord Phoenix (Wayland / GPUI)" },
  ];

  const iconModeOptions: Array<{ data: IconAssetMode; label: string }> = [
    { data: "asset_key", label: "Discord Art Assets (automático)" },
    { data: "external_url", label: "URL HTTPS personalizada" },
  ];

  const runtimeLabel =
    discord.runtime_flavor === "phoenix"
      ? "Discord Phoenix"
      : discord.runtime_flavor === "electron"
        ? "Electron"
        : "Desconocido";

  return (
    <div style={{ paddingBottom: "18px" }}>
      {/* 1. ESTADO — Tarjeta integrada con estética Discord */}
      <PanelSection title="ESTADO">
        <PanelSectionRow>
          <div
            style={{
              width: "100%",
              boxSizing: "border-box",
              borderRadius: "10px",
              background: "rgba(30, 33, 40, 0.78)",
              border: discord.running
                ? "1px solid rgba(88, 101, 242, 0.35)"
                : "1px solid rgba(255, 255, 255, 0.08)",
              overflow: "hidden",
              display: "flex",
              flexDirection: "column",
            }}
          >
            {/* Barra superior: estado de Discord (+ RAM solo si está activado en Opciones avanzadas) */}
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                padding: "10px 12px",
                borderBottom: "1px solid rgba(255, 255, 255, 0.07)",
                background: "rgba(0, 0, 0, 0.16)",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", gap: "8px", minWidth: 0 }}>
                <span
                  style={{
                    width: "9px",
                    height: "9px",
                    borderRadius: "50%",
                    background: discord.running ? currentModeColor : "#80848E",
                    boxShadow: discord.running ? `0 0 6px ${currentModeColor}` : "none",
                    flexShrink: 0,
                  }}
                />
                <span
                  style={{
                    fontWeight: 600,
                    fontSize: "12.5px",
                    color: "#F2F3F5",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                  }}
                >
                  Discord:{" "}
                  {discord.running
                    ? presence.discord_user
                      ? `@${presence.discord_user}`
                      : "Activo"
                    : "Detenido"}
                </span>
              </div>
              {settings.show_ram_usage && (
                <span
                  style={{
                    fontSize: "11px",
                    color: "#B5BAC1",
                    fontVariantNumeric: "tabular-nums",
                    flexShrink: 0,
                  }}
                >
                  {discord.running ? `${discord.ram_mb.toFixed(0)} MB RAM` : "0 MB RAM"}
                </span>
              )}
            </div>

            {/* Cuerpo de la tarjeta */}
            <div
              style={{
                padding: "10px 12px",
                display: "flex",
                flexDirection: "column",
                gap: "8px",
              }}
            >
              {/* Auto-instalador resiliente de Flatpak Discord cuando no está instalado */}
              {showInstallerCard && (
                <div
                  style={{
                    padding: "9px 10px",
                    borderRadius: "8px",
                    background: "rgba(88, 101, 242, 0.16)",
                    border: "1px solid rgba(88, 101, 242, 0.35)",
                    display: "flex",
                    flexDirection: "column",
                    gap: "6px",
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: "7px",
                      fontSize: "11.5px",
                      fontWeight: 600,
                      color: "#E3E7FF",
                    }}
                  >
                    <FaDownload size={12} style={{ flexShrink: 0 }} />
                    <span>
                      {installer?.active
                        ? "Instalando Discord (Flatpak)"
                        : "Discord (Flatpak) no instalado"}
                    </span>
                  </div>
                  <div style={{ fontSize: "10.5px", color: "#C7CEFF", lineHeight: 1.35 }}>
                    {installer?.message ||
                      "Puedes instalar Discord automáticamente desde Flathub (con reanudación si falla la red)."}
                  </div>
                  {installer?.active && (
                    <div
                      style={{
                        width: "100%",
                        height: "5px",
                        borderRadius: "3px",
                        background: "rgba(0, 0, 0, 0.35)",
                        overflow: "hidden",
                      }}
                    >
                      <div
                        style={{
                          width: `${Math.max(6, Math.min(100, installer.progress))}%`,
                          height: "100%",
                          background: "#5865F2",
                          transition: "width 0.25s ease",
                        }}
                      />
                    </div>
                  )}
                </div>
              )}

              {/* Vista previa de Rich Presence con carátula real del juego + badge de plataforma */}
              {presence.enabled && (
                <div
                  style={{
                    padding: "10px",
                    borderRadius: "8px",
                    background: "rgba(17, 19, 24, 0.78)",
                    border: "1px solid rgba(255, 255, 255, 0.06)",
                    display: "flex",
                    alignItems: "center",
                    gap: "11px",
                  }}
                >
                  <div
                    style={{
                      position: "relative",
                      width: "44px",
                      height: "44px",
                      flexShrink: 0,
                    }}
                  >
                    {canShowGameArt ? (
                      <img
                        src={gameIconUrl}
                        alt={presence.current_game?.title || "Juego"}
                        onError={() => setGameArtErrorUrl(gameIconUrl)}
                        style={{
                          width: "44px",
                          height: "44px",
                          borderRadius: "8px",
                          objectFit: "cover",
                          display: "block",
                          background: "rgba(255, 255, 255, 0.06)",
                        }}
                      />
                    ) : (
                      <div
                        style={{
                          width: "44px",
                          height: "44px",
                          borderRadius: "8px",
                          background: presence.current_game
                            ? "rgba(88, 101, 242, 0.22)"
                            : "rgba(255, 255, 255, 0.06)",
                          color: "#FFFFFF",
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "center",
                        }}
                      >
                        <PlatformIconBySlug slug={presence.preview.platform_icon_slug} size={26} />
                      </div>
                    )}

                    {/* Badge monocromático de distro/dispositivo superpuesto en esquina inferior derecha */}
                    {canShowGameArt &&
                      settings.show_platform_icon &&
                      settings.presence_mode !== "app_only" &&
                      presence.preview.platform_icon_slug && (
                        <div
                          style={{
                            position: "absolute",
                            right: "-4px",
                            bottom: "-4px",
                            width: "20px",
                            height: "20px",
                            borderRadius: "50%",
                            background: "#18191C",
                            border: "2px solid #111318",
                            color: "#FFFFFF",
                            display: "flex",
                            alignItems: "center",
                            justifyContent: "center",
                          }}
                        >
                          <PlatformIconBySlug
                            slug={presence.preview.platform_icon_slug}
                            size={12}
                          />
                        </div>
                      )}
                  </div>

                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div
                      style={{
                        fontSize: "12.5px",
                        fontWeight: 600,
                        color: "#FFFFFF",
                        lineHeight: 1.25,
                      }}
                    >
                      {presence.preview.headline}
                    </div>
                    <div
                      style={{
                        fontSize: "10.5px",
                        color: "#949BA4",
                        marginTop: "2px",
                        lineHeight: 1.3,
                      }}
                    >
                      {presence.preview.is_sample
                        ? "Vista previa (inicia un juego para reportarlo)"
                        : presence.ipc_connected
                          ? "Reportando juego actual en Discord"
                          : "Juego detectado (esperando conexión con Discord)"}
                    </div>
                  </div>
                </div>
              )}

              {/* Aviso contextual compacto */}
              {isDesktopMode ? (
                <div
                  style={{
                    padding: "8px 10px",
                    borderRadius: "7px",
                    background: "rgba(88, 101, 242, 0.14)",
                    border: "1px solid rgba(88, 101, 242, 0.28)",
                    fontSize: "11px",
                    color: "#C9D1FF",
                    lineHeight: 1.35,
                  }}
                >
                  Modo Escritorio ({session.desktop_env}): gestiona Discord desde tu escritorio.
                  Rich Presence sigue activo.
                </div>
              ) : !presence.current_game ? (
                <div
                  style={{
                    padding: "8px 10px",
                    borderRadius: "7px",
                    background: "rgba(240, 178, 50, 0.11)",
                    border: "1px solid rgba(240, 178, 50, 0.22)",
                    display: "flex",
                    alignItems: "center",
                    gap: "8px",
                    fontSize: "11px",
                    color: "#F0C869",
                    lineHeight: 1.35,
                  }}
                >
                  <FaExclamationTriangle size={13} style={{ flexShrink: 0 }} />
                  <span>No se ha detectado ningún juego en ejecución en este momento.</span>
                </div>
              ) : null}

              {visibleWarning && (
                <div
                  style={{
                    fontSize: "11px",
                    color: "#F5C542",
                    padding: "2px 2px 0",
                    lineHeight: 1.3,
                  }}
                >
                  {visibleWarning}
                </div>
              )}
            </div>
          </div>
        </PanelSectionRow>

        {showInstallerCard && (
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
                ? "Pausar descarga de Discord"
                : installer?.state === "cancelled" || installer?.state === "error"
                  ? "Reanudar instalación de Discord (Flatpak)"
                  : "Instalar Discord (Flatpak) automáticamente"}
            </ButtonItem>
          </PanelSectionRow>
        )}
      </PanelSection>

      {/* 2. CONTROL LOCAL — Slider con márgenes respetados */}
      <PanelSection>
        <PanelSectionRow>
          <div style={{ width: "100%", display: "flex", flexDirection: "column", gap: "4px" }}>
            <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
              <span
                style={{
                  width: "10px",
                  height: "10px",
                  borderRadius: "50%",
                  background: currentModeColor,
                  boxShadow: `0 0 6px ${currentModeColor}`,
                  flexShrink: 0,
                }}
              />
              <span
                style={{
                  fontSize: "13px",
                  fontWeight: 700,
                  letterSpacing: "0.06em",
                  color: "#E3E5E8",
                }}
              >
                MODO LOCAL
              </span>
            </div>
            <div style={{ fontSize: "11px", color: "#949BA4", lineHeight: 1.35 }}>
              Oculta el juego actual, pausa avisos o detiene Discord en esta máquina sin modificar
              el estado global de tu cuenta.
            </div>
          </div>
        </PanelSectionRow>

        <PanelSectionRow>
          <div style={{ width: "100%", boxSizing: "border-box", padding: "0 8px" }}>
            <SliderField
              value={currentModeIdx >= 0 ? currentModeIdx : 0}
              min={0}
              max={3}
              step={1}
              notchCount={4}
              notchTicksVisible={true}
              disabled={busy}
              onChange={(val) => {
                const idx = Math.max(0, Math.min(3, Math.round(val)));
                const nextMode = MODE_ORDER[idx];
                if (nextMode && nextMode !== currentMode) {
                  void applyLocalQuickMode(nextMode);
                }
              }}
            />
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(4, minmax(0, 1fr))",
                gap: "4px",
                marginTop: "-4px",
                padding: "0 2px",
                boxSizing: "border-box",
                width: "100%",
              }}
            >
              {MODE_ORDER.map((modeKey, idx) => {
                const isSelected = idx === currentModeIdx;
                return (
                  <div
                    key={modeKey}
                    style={{
                      textAlign: idx === 0 ? "left" : idx === 3 ? "right" : "center",
                      fontSize: "9.5px",
                      fontWeight: isSelected ? 700 : 500,
                      color: isSelected ? "#FFFFFF" : "#8E9297",
                      lineHeight: 1.2,
                      letterSpacing: "0.02em",
                      overflowWrap: "break-word",
                    }}
                  >
                    {MODE_META[modeKey].shortLabel}
                  </div>
                );
              })}
            </div>
          </div>
        </PanelSectionRow>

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
              <span>
                {showAdvanced ? "Ocultar opciones avanzadas" : "Mostrar opciones avanzadas"}
              </span>
            </span>
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>

      {/* Opciones avanzadas plegables */}
      {showAdvanced && (
        <>
          <PanelSection title="DISCORD EN SEGUNDO PLANO">
            <PanelSectionRow>
              <Field
                label="Diagnóstico"
                description={`Sistema: ${system.distro_name} · IPC: ${presence.ipc_connected ? "Conectado" : "Esperando"} · Motor: ${runtimeLabel}`}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <ToggleField
                label="Habilitar módulo en segundo plano"
                description="Ejecuta Discord Flatpak invisible en Modo Juego."
                checked={settings.background_enabled}
                disabled={busy}
                onChange={(val) => void patchSettings({ background_enabled: val })}
              />
            </PanelSectionRow>

            {settings.background_enabled && (
              <>
                <PanelSectionRow>
                  <ButtonItem
                    layout="below"
                    disabled={
                      busy || isDesktopMode || (!discord.flatpak_installed && !discord.running)
                    }
                    onClick={() => void handleToggleDiscord()}
                  >
                    {isDesktopMode
                      ? "Control pausado en Modo Escritorio"
                      : discord.running
                        ? "Cerrar Discord (liberar RAM)"
                        : "Abrir Discord en segundo plano"}
                  </ButtonItem>
                </PanelSectionRow>

                <PanelSectionRow>
                  <ToggleField
                    label="Iniciar automáticamente al entrar"
                    description="Lanza Discord invisible al cargar Decky en Modo Juego."
                    checked={settings.auto_start_discord}
                    disabled={busy}
                    onChange={(val) => void patchSettings({ auto_start_discord: val })}
                  />
                </PanelSectionRow>

                <PanelSectionRow>
                  <ToggleField
                    label="Mostrar consumo de RAM"
                    description="Muestra el uso de memoria de Discord en la tarjeta superior."
                    checked={settings.show_ram_usage}
                    disabled={busy}
                    onChange={(val) => void patchSettings({ show_ram_usage: val })}
                  />
                </PanelSectionRow>

                <PanelSectionRow>
                  <DropdownItem
                    label="Instalación Flatpak"
                    rgOptions={flatpakOptions}
                    selectedOption={settings.flatpak_app_id}
                    disabled={busy}
                    onChange={(opt) =>
                      void patchSettings({ flatpak_app_id: opt.data as FlatpakAppId })
                    }
                  />
                </PanelSectionRow>

                <PanelSectionRow>
                  <DropdownItem
                    label="Compositor invisible"
                    rgOptions={backendOptions}
                    selectedOption={settings.headless_backend}
                    disabled={busy}
                    onChange={(opt) =>
                      void patchSettings({ headless_backend: opt.data as HeadlessBackend })
                    }
                  />
                </PanelSectionRow>
              </>
            )}
          </PanelSection>

          <PanelSection title="DISCORD RICH PRESENCE">
            <PanelSectionRow>
              <ToggleField
                label="Reportar juego actual en Discord"
                checked={settings.presence_enabled}
                disabled={busy}
                onChange={(val) => void patchSettings({ presence_enabled: val })}
              />
            </PanelSectionRow>

            {settings.presence_enabled && (
              <>
                <PanelSectionRow>
                  <DropdownItem
                    label="Formato del estado"
                    rgOptions={presenceModeOptions}
                    selectedOption={settings.presence_mode}
                    disabled={busy}
                    onChange={(opt) =>
                      void patchSettings({ presence_mode: opt.data as PresenceMode })
                    }
                  />
                </PanelSectionRow>

                {settings.presence_mode !== "app_only" && (
                  <PanelSectionRow>
                    <DropdownItem
                      label="Idioma del texto"
                      rgOptions={prepositionOptions}
                      selectedOption={settings.presence_preposition}
                      disabled={busy}
                      onChange={(opt) =>
                        void patchSettings({
                          presence_preposition: opt.data as PresencePreposition,
                        })
                      }
                    />
                  </PanelSectionRow>
                )}

                <PanelSectionRow>
                  <ToggleField
                    label="Mostrar ícono del juego"
                    description="Usa la carátula oficial de Steam (o SteamGridDB si se configura)."
                    checked={settings.show_game_icon}
                    disabled={busy}
                    onChange={(val) => void patchSettings({ show_game_icon: val })}
                  />
                </PanelSectionRow>

                {settings.presence_mode !== "app_only" && (
                  <PanelSectionRow>
                    <ToggleField
                      label="Mostrar ícono de distro / dispositivo"
                      description="Añade el ícono monocromático de Bazzite, SteamOS, Deck, Machine o HTPC."
                      checked={settings.show_platform_icon}
                      disabled={busy}
                      onChange={(val) => void patchSettings({ show_platform_icon: val })}
                    />
                  </PanelSectionRow>
                )}

                <PanelSectionRow>
                  <ToggleField
                    label="Mostrar tiempo jugado"
                    checked={settings.show_elapsed_time}
                    disabled={busy}
                    onChange={(val) => void patchSettings({ show_elapsed_time: val })}
                  />
                </PanelSectionRow>

                <PanelSectionRow>
                  <ButtonItem layout="below" disabled={busy} onClick={() => void handleReconnect()}>
                    Reconectar / Sincronizar Presence ahora
                  </ButtonItem>
                </PanelSectionRow>
              </>
            )}
          </PanelSection>

          <PanelSection title="NOTIFICACIONES EN MODO JUEGO">
            <PanelSectionRow>
              <ToggleField
                label="Notificaciones silenciosas en Steam"
                description="Muestra avisos de Discord sin sonido y sin abrir la interfaz de Discord."
                checked={settings.notifications_enabled}
                disabled={busy}
                onChange={(val) => void patchSettings({ notifications_enabled: val })}
              />
            </PanelSectionRow>

            {settings.notifications_enabled && (
              <>
                <PanelSectionRow>
                  <Field
                    label="Puente D-Bus"
                    description={`Modo: ${notifications.mode} · Enviadas: ${notifications.forwarded_count}`}
                  />
                </PanelSectionRow>

                <PanelSectionRow>
                  <ToggleField
                    label="Bloquear audio de Discord (Modo Juego)"
                    description="Bloquea el audio de Discord en el sandbox de Modo Juego (Escritorio mantiene audio normal)."
                    checked={settings.suppress_discord_sounds}
                    disabled={busy}
                    onChange={(val) => void patchSettings({ suppress_discord_sounds: val })}
                  />
                </PanelSectionRow>

                <PanelSectionRow>
                  <SliderField
                    label="Duración del aviso (segundos)"
                    value={Math.round(settings.notification_duration_ms / 1000)}
                    min={2}
                    max={15}
                    step={1}
                    showValue
                    onChange={(secs) =>
                      void patchSettings({ notification_duration_ms: secs * 1000 })
                    }
                  />
                </PanelSectionRow>

                <PanelSectionRow>
                  <ButtonItem
                    layout="below"
                    disabled={busy}
                    onClick={() => void handleTestNotification()}
                  >
                    Probar notificación silenciosa
                  </ButtonItem>
                </PanelSectionRow>
              </>
            )}
          </PanelSection>

          <PanelSection title="QAM Y CONFIGURACIÓN TÉCNICA">
            <PanelSectionRow>
              <ToggleField
                label="Casilla dedicada en QAM"
                description="Muestra el ícono propio de Discord en la barra lateral del QAM."
                checked={settings.dedicated_qam_tab}
                disabled={busy}
                onChange={(val) => void patchSettings({ dedicated_qam_tab: val })}
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <ToggleField
                label="Usar Client ID personalizado (secundario)"
                description="Opcional. Por defecto se usa el catálogo oficial de Discord sin configurar nada."
                checked={settings.use_custom_client_id}
                disabled={busy}
                onChange={async (val) => {
                  const trimmed = clientIdDraft.trim();
                  if (!val) {
                    await patchSettings({ use_custom_client_id: false });
                  } else if (trimmed) {
                    await patchSettings({
                      use_custom_client_id: true,
                      discord_client_id: trimmed,
                    });
                  } else {
                    setFeedback("Escribe primero un Client ID numérico o déjalo desactivado.");
                  }
                }}
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <TextField
                label="Discord Application Client ID (opcional)"
                value={clientIdDraft}
                onChange={(e) => setClientIdDraft(e.target.value)}
              />
            </PanelSectionRow>

            {(settings.discord_client_id || clientIdDraft) && (
              <PanelSectionRow>
                <ButtonItem
                  layout="below"
                  disabled={busy}
                  onClick={async () => {
                    setBusy(true);
                    try {
                      const saved = await apiUpdateSettings({
                        use_custom_client_id: false,
                        discord_client_id: "",
                      });
                      syncDraftsFromSettings(saved);
                      await refreshStatus();
                      setFeedback("Client ID borrado. Usando catálogo oficial automático.");
                    } finally {
                      setBusy(false);
                    }
                  }}
                >
                  Borrar Client ID y usar modo automático
                </ButtonItem>
              </PanelSectionRow>
            )}

            <PanelSectionRow>
              <DropdownItem
                label="Origen de íconos de plataforma"
                rgOptions={iconModeOptions}
                selectedOption={settings.icon_asset_mode}
                disabled={busy}
                onChange={(opt) =>
                  void patchSettings({ icon_asset_mode: opt.data as IconAssetMode })
                }
              />
            </PanelSectionRow>

            {settings.icon_asset_mode === "external_url" && (
              <PanelSectionRow>
                <TextField
                  label="URL base de íconos PNG"
                  value={iconBaseUrlDraft}
                  onChange={(e) => setIconBaseUrlDraft(e.target.value)}
                />
              </PanelSectionRow>
            )}

            <PanelSectionRow>
              <TextField
                label="SteamGridDB API Key (opcional, No-Steam)"
                value={sgdbKeyDraft}
                onChange={(e) => setSgdbKeyDraft(e.target.value)}
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <DropdownItem
                label="Compatibilidad Discord Phoenix"
                rgOptions={phoenixOptions}
                selectedOption={settings.phoenix_compatibility_mode}
                disabled={busy}
                onChange={(opt) =>
                  void patchSettings({
                    phoenix_compatibility_mode: opt.data as PhoenixMode,
                  })
                }
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <TextField
                label="Socket IPC personalizado (Phoenix)"
                value={customSocketDraft}
                onChange={(e) => setCustomSocketDraft(e.target.value)}
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  try {
                    const trimmedCid = clientIdDraft.trim();
                    const enableCustom = trimmedCid
                      ? settings.use_custom_client_id || trimmedCid !== settings.discord_client_id
                      : false;
                    const saved = await apiUpdateSettings({
                      use_custom_client_id: enableCustom,
                      discord_client_id: trimmedCid,
                      icon_base_url: iconBaseUrlDraft.trim(),
                      steamgriddb_api_key: sgdbKeyDraft.trim(),
                      custom_ipc_socket_path: customSocketDraft.trim(),
                    });
                    syncDraftsFromSettings(saved);
                    await refreshStatus();
                    setFeedback(
                      saved.use_custom_client_id
                        ? "Ajustes avanzados guardados (Client ID personalizado activo)."
                        : "Ajustes avanzados guardados (modo automático oficial activo)."
                    );
                  } catch (err) {
                    setFeedback(`Error al guardar ajustes avanzados: ${String(err)}`);
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                Guardar ajustes avanzados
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
                    syncDraftsFromSettings(reset);
                    await refreshStatus();
                    setFeedback("Ajustes restablecidos a valores por defecto.");
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                Restablecer valores por defecto
              </ButtonItem>
            </PanelSectionRow>
          </PanelSection>
        </>
      )}

      {/* 3. ACTUALIZACIONES Y SISTEMA */}
      <PanelSection title="ACTUALIZACIONES Y SISTEMA">
        <PanelSectionRow>
          <div style={{ width: "100%", display: "flex", flexDirection: "column", gap: "4px" }}>
            <div style={{ fontSize: "14px", fontWeight: 600, color: "#F2F3F5" }}>
              Discord Integration v{status.version}
            </div>
            {(updateInstallState || updateInfo) && (
              <div style={{ fontSize: "11px", color: "#B5BAC1", lineHeight: 1.35 }}>
                {updateInstallState?.ok && updateInstallState.reload_required
                  ? `v${updateInstallState.installed_version} instalada (${updateInstallState.files_updated} archivos). Reinicia Steam para aplicarla limpiamente.`
                  : updateInstallState?.error
                    ? `Error al instalar: ${updateInstallState.error}`
                    : updateInfo?.ok
                      ? updateInfo.update_available
                        ? `Nueva versión disponible: v${updateInfo.latest_version} (${updateInfo.asset_name || "ZIP"})`
                        : `Estás en la última versión (v${updateInfo.latest_version}).`
                      : `No se pudo comprobar: ${updateInfo?.error || "error de red"}`}
              </div>
            )}
          </div>
        </PanelSectionRow>

        <PanelSectionRow>
          <ButtonItem
            layout="below"
            disabled={busy || updateChecking || updateInstalling}
            onClick={() => void handleCheckForUpdates()}
          >
            {updateChecking ? "Buscando actualizaciones..." : "Actualizar"}
          </ButtonItem>
        </PanelSectionRow>

        {updateInfo?.ok && updateInfo.update_available && !updateInstallState?.reload_required && (
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              disabled={busy || updateChecking || updateInstalling}
              onClick={() => void handleInstallUpdate()}
            >
              {updateInstalling
                ? `Instalando v${updateInfo.latest_version}...`
                : `Instalar actualización v${updateInfo.latest_version}`}
            </ButtonItem>
          </PanelSectionRow>
        )}

        <PanelSectionRow>
          <div
            style={{
              width: "100%",
              textAlign: "center",
              fontSize: "10px",
              color: "#7E848E",
              lineHeight: 1.4,
              paddingTop: "8px",
              borderTop: "1px solid rgba(255, 255, 255, 0.07)",
            }}
          >
            Discord Integration (MIT) · Discord es una marca registrada de Discord Inc. Este plugin
            independiente no está afiliado, patrocinado ni avalado por Discord Inc.
          </div>
        </PanelSectionRow>
      </PanelSection>
    </div>
  );
};
