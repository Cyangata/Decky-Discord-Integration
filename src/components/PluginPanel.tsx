import { addEventListener, removeEventListener } from "@decky/api";
import {
  ButtonItem,
  DialogButton,
  DropdownItem,
  Field,
  Focusable,
  PanelSection,
  PanelSectionRow,
  SliderField,
  TextField,
  ToggleField,
} from "@decky/ui";
import { useCallback, useEffect, useRef, useState, type FC } from "react";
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
  apiCheckForUpdates,
  apiGetSettings,
  apiGetStatus,
  apiInstallLatestUpdate,
  apiReconnectIpc,
  apiResetSettings,
  apiSendTestNotification,
  apiStartDiscord,
  apiStopDiscord,
  apiUpdateSettings,
} from "../utils/api";
import { PlatformIconBySlug } from "./MonochromeIcons";

export const PluginPanel: FC = () => {
  const [status, setStatus] = useState<PluginStatus | null>(null);
  const [busy, setBusy] = useState<boolean>(false);
  const [feedback, setFeedback] = useState<string>("");
  const [showAdvanced, setShowAdvanced] = useState<boolean>(false);
  const [clientIdDraft, setClientIdDraft] = useState<string>("");
  const [iconBaseUrlDraft, setIconBaseUrlDraft] = useState<string>("");
  const [sgdbKeyDraft, setSgdbKeyDraft] = useState<string>("");
  const [customSocketDraft, setCustomSocketDraft] = useState<string>("");
  const [updateChecking, setUpdateChecking] = useState<boolean>(false);
  const [updateInstalling, setUpdateInstalling] = useState<boolean>(false);
  const [updateInfo, setUpdateInfo] = useState<UpdateCheckResult | null>(null);
  const [updateInstallState, setUpdateInstallState] = useState<UpdateInstallResult | null>(null);
  const draftsInitializedRef = useRef<boolean>(false);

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

  type LocalQuickMode = "active" | "dnd_local" | "hide_game" | "offline_local";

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
          setFeedback(
            res.ok
              ? "Modo Activo: Discord iniciado en segundo plano."
              : res.error || "No se pudo iniciar Discord."
          );
        } else {
          setFeedback("Modo Activo: Rich Presence y notificaciones activadas.");
        }
      } else if (mode === "dnd_local") {
        await apiUpdateSettings({
          notifications_enabled: false,
          presence_enabled: true,
        });
        if (!status.session.is_desktop && !status.discord.running && status.settings.background_enabled) {
          await apiStartDiscord();
        }
        setFeedback("No molestar (local): notificaciones pausadas en Modo Juego.");
      } else if (mode === "hide_game") {
        await apiUpdateSettings({
          presence_enabled: false,
          notifications_enabled: true,
        });
        setFeedback("Ocultar juego (local): Rich Presence pausado, notificaciones activas.");
      } else if (mode === "offline_local") {
        if (status.session.is_desktop) {
          setFeedback(
            `En Modo Escritorio (${status.session.desktop_env}), cierra Discord desde tu escritorio.`
          );
        } else if (status.discord.running) {
          const res = await apiStopDiscord();
          setFeedback(
            res.ok
              ? "Desconectado: Discord detenido y memoria liberada."
              : res.error || "No se pudo detener Discord."
          );
        } else {
          setFeedback("Discord ya está detenido.");
        }
      }
      await refreshStatus();
    } catch (err) {
      setFeedback(`Error al cambiar modo local: ${String(err)}`);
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
        await apiStopDiscord();
        setFeedback("Discord cerrado en segundo plano.");
      } else {
        const res = await apiStartDiscord();
        if (!res.ok) {
          setFeedback(res.error || "No se pudo abrir Discord.");
        } else {
          setFeedback(res.message || "Discord iniciado de forma invisible en segundo plano.");
        }
      }
      await refreshStatus();
    } catch (err) {
      setFeedback(`Error: ${String(err)}`);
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
          ? "Conexión IPC con Discord sincronizada."
          : "No se pudo conectar por IPC. Revisa el aviso en Estado en Vivo."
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
    } catch (err) {
      setUpdateInfo({
        ok: false,
        current_version: status?.version || "1.0.0",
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
      <PanelSection title="Decky Discord Integration">
        <PanelSectionRow>
          <Field label="Cargando estado..." />
        </PanelSectionRow>
      </PanelSection>
    );
  }

  const { settings, discord, presence, notifications, system, session, voice } = status;
  const isDesktopMode = Boolean(session?.is_desktop);

  const presenceModeOptions: Array<{ data: PresenceMode; label: string }> = [
    { data: "distro", label: `Distro automática (${system.distro_name})` },
    { data: "steam_deck", label: "Steam Deck" },
    { data: "steam_machine", label: "Steam Machine" },
    { data: "htpc", label: "HTPC (Monocromático)" },
    { data: "game_only", label: "Solo título del juego" },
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
    { data: "xwayland", label: "Xwayland Aislado" },
  ];

  const phoenixOptions: Array<{ data: PhoenixMode; label: string }> = [
    { data: "auto", label: "Auto (Electron / Phoenix)" },
    { data: "electron", label: "Discord Clásico (Electron)" },
    { data: "phoenix", label: "Discord Phoenix (Rust / GPUI)" },
  ];

  const iconAssetModeOptions: Array<{ data: IconAssetMode; label: string }> = [
    { data: "asset_key", label: "Developer Portal Asset Keys" },
    { data: "external_url", label: "URL HTTPS externa (PNG)" },
  ];

  const runtimeLabel =
    discord.runtime_flavor === "phoenix"
      ? "Phoenix (Rust/GPUI)"
      : discord.runtime_flavor === "electron"
        ? "Clásico (Electron)"
        : "No detectado";

  return (
    <div>
      {/* Estado General y Vista Previa */}
      <PanelSection title="Estado en Vivo">
        <PanelSectionRow>
          <div
            style={{
              background: "rgba(255, 255, 255, 0.06)",
              borderRadius: "8px",
              padding: "10px 12px",
              display: "flex",
              flexDirection: "column",
              gap: "6px",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span style={{ fontWeight: 600, fontSize: "13px" }}>
                Discord: {discord.running ? "Activo (Invisible)" : "Detenido"}
              </span>
              <span style={{ fontSize: "11px", opacity: 0.78 }}>
                {discord.running ? `${discord.ram_mb.toFixed(0)} MB RAM` : "0 MB RAM"}
              </span>
            </div>

            <div style={{ fontSize: "11px", opacity: 0.8 }}>
              Sistema: <strong>{system.distro_name}</strong> · Sesión:{" "}
              <strong>
                {isDesktopMode ? `Escritorio (${session.desktop_env})` : "Modo Juego"}
              </strong>
            </div>

            <div style={{ fontSize: "11px", opacity: 0.8 }}>
              IPC:{" "}
              <strong>
                {presence.ipc_connected
                  ? `Conectado${presence.discord_user ? ` (@${presence.discord_user})` : ""}`
                  : presence.needs_client_id
                    ? "Falta Client ID"
                    : "Esperando"}
              </strong>
              {discord.running ? ` · Motor: ${runtimeLabel}` : ""}
            </div>

            <div style={{ fontSize: "11px", opacity: 0.78 }}>
              Sockets IPC: <strong>{discord.ipc_sockets_found.length}</strong> · Juego:{" "}
              <strong>
                {presence.current_game ? presence.current_game.title : "Ninguno"}
              </strong>
              {" · "}Modo:{" "}
              <strong>
                {presence.using_custom_client_id ? "Client ID manual" : "Automático"}
              </strong>
            </div>

            {presence.enabled && (
              <div
                style={{
                  marginTop: "4px",
                  padding: "8px",
                  borderRadius: "6px",
                  background: "rgba(0, 0, 0, 0.28)",
                  display: "flex",
                  alignItems: "center",
                  gap: "10px",
                }}
              >
                <div style={{ color: "#FFFFFF", flexShrink: 0 }}>
                  <PlatformIconBySlug slug={presence.preview.platform_icon_slug} size={26} />
                </div>
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontSize: "12px", fontWeight: 600 }}>
                    {presence.preview.headline}
                  </div>
                  <div style={{ fontSize: "10px", opacity: 0.7 }}>
                    {presence.preview.is_sample
                      ? "Vista previa (inicia un juego para reportarlo)"
                      : presence.ipc_connected
                        ? "Reportando juego actual en Discord"
                        : "Juego detectado (pendiente de conectar IPC)"}
                  </div>
                </div>
              </div>
            )}

            {presence.needs_client_id && (
              <div
                style={{
                  fontSize: "11px",
                  color: "#ffb74d",
                  background: "rgba(255, 183, 77, 0.12)",
                  padding: "6px 8px",
                  borderRadius: "6px",
                  marginTop: "2px",
                }}
              >
                Configura tu <strong>Discord Application Client ID</strong> en{" "}
                <em>Ajustes avanzados</em> (créalo gratis en discord.com/developers/applications)
                para que Discord acepte tu estado de juego.
              </div>
            )}

            {(feedback || presence.last_error || discord.last_error) && (
              <div style={{ fontSize: "11px", color: "#f5c542", marginTop: "2px" }}>
                {feedback || presence.last_error || discord.last_error}
              </div>
            )}
          </div>
        </PanelSectionRow>
      </PanelSection>

      {/* Control rápido local en Modo Juego */}
      <PanelSection title="Estado rápido (Local)">
        <PanelSectionRow>
          <div style={{ width: "100%", display: "flex", flexDirection: "column", gap: "6px" }}>
            {(
              [
                [
                  { id: "active" as LocalQuickMode, label: "Activo", color: "#23A55A" },
                  { id: "dnd_local" as LocalQuickMode, label: "No molestar", color: "#F23F43" },
                ],
                [
                  { id: "hide_game" as LocalQuickMode, label: "Ocultar juego", color: "#F0B232" },
                  { id: "offline_local" as LocalQuickMode, label: "Desconectar", color: "#80848E" },
                ],
              ] as const
            ).map((row, rowIdx) => {
              const activeMode = getCurrentLocalMode();
              return (
                <Focusable
                  key={rowIdx}
                  flow-children="row"
                  style={{ display: "flex", gap: "6px", width: "100%" }}
                >
                  {row.map((btn) => {
                    const isSelected = activeMode === btn.id;
                    return (
                      <DialogButton
                        key={btn.id}
                        disabled={busy}
                        onClick={() => void applyLocalQuickMode(btn.id)}
                        style={{
                          flex: 1,
                          minWidth: 0,
                          padding: "8px 6px",
                          fontSize: "11px",
                          fontWeight: isSelected ? 700 : 500,
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "center",
                          gap: "6px",
                          borderRadius: "6px",
                          border: isSelected
                            ? `1px solid ${btn.color}`
                            : "1px solid rgba(255,255,255,0.1)",
                          background: isSelected
                            ? "rgba(255,255,255,0.14)"
                            : "rgba(255,255,255,0.06)",
                        }}
                      >
                        <span
                          style={{
                            width: "8px",
                            height: "8px",
                            borderRadius: "50%",
                            background: btn.color,
                            flexShrink: 0,
                          }}
                        />
                        <span
                          style={{
                            overflow: "hidden",
                            textOverflow: "ellipsis",
                            whiteSpace: "nowrap",
                          }}
                        >
                          {btn.label}
                        </span>
                      </DialogButton>
                    );
                  })}
                </Focusable>
              );
            })}
            <div style={{ fontSize: "10px", opacity: 0.65, lineHeight: 1.3 }}>
              Control local en Modo Juego (no modifica el estado global de tu cuenta en Discord).
            </div>
          </div>
        </PanelSectionRow>
      </PanelSection>

      {/* 1. Discord en Segundo Plano (Flatpak Invisible) */}
      <PanelSection title="1. Discord en Segundo Plano">
        <PanelSectionRow>
          <ToggleField
            label="Habilitar módulo en segundo plano"
            description="Permite abrir/cerrar Discord Flatpak invisible en Modo Juego."
            checked={settings.background_enabled}
            disabled={busy}
            onChange={(val) => void patchSettings({ background_enabled: val })}
          />
        </PanelSectionRow>

        {settings.background_enabled && (
          <>
            {isDesktopMode && (
              <PanelSectionRow>
                <Field
                  label="Pausado en Modo Escritorio"
                  description={`En ${session.desktop_env}, gestionas Discord directamente desde el escritorio. Rich Presence sigue activo.`}
                />
              </PanelSectionRow>
            )}

            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={busy || isDesktopMode || (!discord.flatpak_installed && !discord.running)}
                onClick={() => void handleToggleDiscord()}
              >
                {isDesktopMode
                  ? "Gestión desactivada en Modo Escritorio"
                  : discord.running
                    ? "Cerrar Discord (liberar recursos)"
                    : "Abrir Discord en segundo plano"}
              </ButtonItem>
            </PanelSectionRow>

            {!discord.flatpak_installed && (
              <PanelSectionRow>
                <Field
                  label="Flatpak no detectado"
                  description="Instala Discord desde Discover (SteamOS) o Bazaar (Bazzite) e inicia sesión una vez en Modo Escritorio."
                />
              </PanelSectionRow>
            )}

            <PanelSectionRow>
              <ToggleField
                label="Iniciar automáticamente"
                description="Abre Discord invisible al iniciar Modo Juego."
                checked={settings.auto_start_discord}
                disabled={busy}
                onChange={(val) => void patchSettings({ auto_start_discord: val })}
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <DropdownItem
                label="Flatpak de Discord"
                rgOptions={flatpakOptions}
                selectedOption={settings.flatpak_app_id}
                onChange={(opt) => void patchSettings({ flatpak_app_id: opt.data })}
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <DropdownItem
                label="Compositor invisible"
                rgOptions={backendOptions}
                selectedOption={settings.headless_backend}
                onChange={(opt) => void patchSettings({ headless_backend: opt.data })}
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <DropdownItem
                label="Compatibilidad Phoenix"
                rgOptions={phoenixOptions}
                selectedOption={settings.phoenix_compatibility_mode}
                onChange={(opt) =>
                  void patchSettings({ phoenix_compatibility_mode: opt.data })
                }
              />
            </PanelSectionRow>
          </>
        )}
      </PanelSection>

      {/* 2. Discord Rich Presence */}
      <PanelSection title="2. Discord Rich Presence">
        <PanelSectionRow>
          <ToggleField
            label="Activar Discord Presence"
            description="Reporta el juego actual y el dispositivo/distro a tus amigos."
            checked={settings.presence_enabled}
            disabled={busy}
            onChange={(val) => void patchSettings({ presence_enabled: val })}
          />
        </PanelSectionRow>

        {settings.presence_enabled && (
          <>
            <PanelSectionRow>
              <DropdownItem
                label="Mostrar dispositivo / distro"
                rgOptions={presenceModeOptions}
                selectedOption={settings.presence_mode}
                onChange={(opt) => void patchSettings({ presence_mode: opt.data })}
              />
            </PanelSectionRow>

            {settings.presence_mode !== "game_only" && (
              <PanelSectionRow>
                <DropdownItem
                  label="Idioma del texto"
                  rgOptions={prepositionOptions}
                  selectedOption={settings.presence_preposition}
                  onChange={(opt) => void patchSettings({ presence_preposition: opt.data })}
                />
              </PanelSectionRow>
            )}

            <PanelSectionRow>
              <ToggleField
                label="Ícono del juego"
                description="Envía la carátula/ícono oficial del juego actual."
                checked={settings.show_game_icon}
                disabled={busy}
                onChange={(val) => void patchSettings({ show_game_icon: val })}
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <ToggleField
                label="Ícono monocromático de equipo/distro"
                description="Muestra el ícono de Bazzite, SteamOS, Steam Deck, Steam Machine o HTPC."
                checked={settings.show_platform_icon}
                disabled={busy}
                onChange={(val) => void patchSettings({ show_platform_icon: val })}
              />
            </PanelSectionRow>

            <PanelSectionRow>
              <ToggleField
                label="Tiempo jugado"
                description="Muestra el contador de sesión en Discord."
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

      {/* 3. Notificaciones en Modo Juego */}
      <PanelSection title="3. Notificaciones en Modo Juego">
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

      {/* 4. Canales de Voz (TBA v1.1.0) */}
      <PanelSection title="4. Canales de Voz (TBA v1.1.0)">
        <PanelSectionRow>
          <ToggleField
            label="Habilitar módulo de voz (TBA v1.1.0)"
            description="Reserva integración para unirte a canales de voz desde el QAM."
            checked={settings.voice_module_enabled}
            disabled={busy}
            onChange={(val) => void patchSettings({ voice_module_enabled: val })}
          />
        </PanelSectionRow>

        {settings.voice_module_enabled && (
          <>
            <PanelSectionRow>
              <Field
                label={`Próximamente en v${voice.target_version}`}
                description={voice.status_message}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <ButtonItem layout="below" disabled>
                Unirse a canal de voz (TBA v1.1.0)
              </ButtonItem>
            </PanelSectionRow>
            <PanelSectionRow>
              <ToggleField
                label="Silenciar micrófono (TBA v1.1.0)"
                checked={false}
                disabled
                onChange={() => {}}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <ToggleField
                label="Silenciar audio del canal (TBA v1.1.0)"
                checked={false}
                disabled
                onChange={() => {}}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <ToggleField
                label="Preferir supresión de ruido Krisp (v1.1.0)"
                description="Se aplicará automáticamente al llegar soporte de voz en v1.1.0."
                checked={settings.voice_krisp_preferred}
                disabled={busy}
                onChange={(val) => void patchSettings({ voice_krisp_preferred: val })}
              />
            </PanelSectionRow>
          </>
        )}
      </PanelSection>

      {/* 5. QAM y Ajustes Avanzados */}
      <PanelSection title="5. QAM y Avanzado">
        <PanelSectionRow>
          <ToggleField
            label="Casilla dedicada en QAM"
            description="Muestra categoría propia de Discord en el QAM cuando esté disponible."
            checked={settings.dedicated_qam_tab}
            disabled={busy}
            onChange={(val) => void patchSettings({ dedicated_qam_tab: val })}
          />
        </PanelSectionRow>

        <PanelSectionRow>
          <ButtonItem layout="below" onClick={() => setShowAdvanced((v) => !v)}>
            {showAdvanced ? "Ocultar ajustes avanzados" : "Ajustes avanzados (Client ID / Phoenix)"}
          </ButtonItem>
        </PanelSectionRow>

        {showAdvanced && (
          <>
            <PanelSectionRow>
              <ToggleField
                label="Usar Client ID personalizado (secundario)"
                description="Opcional. Por defecto el plugin usa el catálogo oficial de Discord sin configurar nada."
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
                    setFeedback("Introduce un Client ID numérico antes de activarlo.");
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
                    setClientIdDraft("");
                    await patchSettings({
                      use_custom_client_id: false,
                      discord_client_id: "",
                    });
                    setFeedback("Client ID eliminado. Usando modo automático oficial.");
                  }}
                >
                  Borrar Client ID (volver a modo automático)
                </ButtonItem>
              </PanelSectionRow>
            )}
            <PanelSectionRow>
              <DropdownItem
                label="Origen de íconos monocromáticos"
                rgOptions={iconAssetModeOptions}
                selectedOption={settings.icon_asset_mode}
                onChange={(opt) => void patchSettings({ icon_asset_mode: opt.data })}
              />
            </PanelSectionRow>
            {settings.icon_asset_mode === "external_url" && (
              <PanelSectionRow>
                <TextField
                  label="URL base HTTPS de íconos PNG"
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
          </>
        )}
      </PanelSection>

      {/* 6. Actualizaciones (GitHub Releases con TLS verificado) */}
      <PanelSection title="6. Actualizaciones">
        <PanelSectionRow>
          <Field
            label={`Versión instalada: v${status.version}`}
            description={
              updateInstallState?.ok && updateInstallState.reload_required
                ? `v${updateInstallState.installed_version} instalada (${updateInstallState.files_updated} archivos). Reinicia Steam para aplicar los cambios y evitar íconos duplicados en el QAM.`
                : updateInstallState?.error
                  ? `Error al instalar: ${updateInstallState.error}`
                  : updateInfo
                    ? updateInfo.ok
                      ? updateInfo.update_available
                        ? `Nueva versión disponible: v${updateInfo.latest_version} (${updateInfo.asset_name || "ZIP"})`
                        : `Estás en la última versión (v${updateInfo.latest_version}).`
                      : `No se pudo comprobar: ${updateInfo.error || "error de red"}`
                    : "Comprueba y descarga actualizaciones oficiales desde GitHub (TLS verificado)."
            }
          />
        </PanelSectionRow>

        <PanelSectionRow>
          <ButtonItem
            layout="below"
            disabled={busy || updateChecking || updateInstalling}
            onClick={() => void handleCheckForUpdates()}
          >
            {updateChecking ? "Buscando actualizaciones..." : "Buscar actualizaciones (GitHub)"}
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
      </PanelSection>
    </div>
  );
};
