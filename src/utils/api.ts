import { callable } from "@decky/api";
import type {
  FlatpakInstallerStatus,
  PluginSettings,
  PluginStatus,
  UpdateCheckResult,
  UpdateInstallResult,
  VoiceStatus,
} from "../types/plugin";

export const apiGetStatus = callable<[], PluginStatus>("get_status");
export const apiGetSettings = callable<[], PluginSettings>("get_settings");
export const apiUpdateSettings = callable<[patch: Partial<PluginSettings>], PluginSettings>(
  "update_settings"
);
export const apiResetSettings = callable<[], PluginSettings>("reset_settings");

export const apiStartDiscord = callable<
  [],
  { ok: boolean; error?: string; message?: string; desktop_mode?: boolean }
>("start_discord");
export const apiStopDiscord = callable<
  [],
  { ok: boolean; stopped?: boolean; error?: string; desktop_mode?: boolean }
>("stop_discord");
export const apiReconnectIpc = callable<[], { ok: boolean }>("reconnect_ipc");

export const apiReportRunningGame = callable<
  [app_id: string, title: string, is_steam_game: boolean, icon_url?: string],
  { ok: boolean }
>("report_running_game");

export const apiSendTestNotification = callable<[], { ok: boolean; message?: string }>(
  "send_test_notification"
);

export const apiInstallDiscordFlatpak = callable<
  [],
  { ok: boolean; error?: string; installer?: FlatpakInstallerStatus }
>("install_discord_flatpak");
export const apiCancelDiscordFlatpakInstall = callable<
  [],
  { ok: boolean; installer?: FlatpakInstallerStatus }
>("cancel_discord_flatpak_install");

export const apiCheckForUpdates = callable<[], UpdateCheckResult>("check_for_updates");
export const apiInstallLatestUpdate = callable<[], UpdateInstallResult>(
  "install_latest_update"
);

export const apiGetVoiceState = callable<[], VoiceStatus>("get_voice_state");
export const apiVoiceAction = callable<
  [action: string, payload?: Record<string, unknown>],
  { ok: boolean; tba?: boolean; target_version?: string; message?: string }
>("voice_action");
