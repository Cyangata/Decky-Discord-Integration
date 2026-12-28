export type HeadlessBackend = "auto" | "gamescope" | "xvfb" | "xwayland";
export type FlatpakAppId =
  | "auto"
  | "com.discordapp.Discord"
  | "com.discordapp.DiscordPTB"
  | "com.discordapp.DiscordCanary";
export type PhoenixMode = "auto" | "electron" | "phoenix";
export type PresenceMode =
  | "distro"
  | "steam_deck"
  | "steam_machine"
  | "htpc"
  | "game_only";
export type PresencePreposition = "en" | "on";
export type IconAssetMode = "asset_key" | "external_url";

export interface PluginSettings {
  schema_version: number;
  background_enabled: boolean;
  auto_start_discord: boolean;
  headless_backend: HeadlessBackend;
  flatpak_app_id: FlatpakAppId;
  phoenix_compatibility_mode: PhoenixMode;
  presence_enabled: boolean;
  presence_mode: PresenceMode;
  presence_preposition: PresencePreposition;
  show_game_icon: boolean;
  show_platform_icon: boolean;
  show_elapsed_time: boolean;
  use_custom_client_id: boolean;
  discord_client_id: string;
  icon_asset_mode: IconAssetMode;
  icon_base_url: string;
  steamgriddb_api_key: string;
  custom_ipc_socket_path: string;
  notifications_enabled: boolean;
  notification_duration_ms: number;
  suppress_discord_sounds: boolean;
  notification_rate_limit_ms: number;
  dedicated_qam_tab: boolean;
  show_ram_usage: boolean;
  voice_module_enabled: boolean;
  voice_krisp_preferred: boolean;
}

export interface SystemIdentity {
  distro_id: string;
  distro_name: string;
  distro_icon_slug: string;
  hardware_hint: "steam_deck" | "steam_machine" | "htpc";
  product_name: string;
  is_steamos: boolean;
  is_bazzite: boolean;
}

export interface FlatpakInstallation {
  app_id: string;
  installation: string;
}

export interface FlatpakInstallerStatus {
  state:
    | "idle"
    | "checking_remote"
    | "downloading"
    | "repairing"
    | "retrying"
    | "installed"
    | "error"
    | "cancelled";
  active: boolean;
  progress: number;
  attempt: number;
  max_attempts: number;
  message: string;
  last_error: string | null;
}

export interface DiscordRunnerStatus {
  enabled: boolean;
  running: boolean;
  managed_by_plugin: boolean;
  active_app_id: string | null;
  active_backend: string | null;
  available_backends: string[];
  installed_flatpaks: FlatpakInstallation[];
  flatpak_installed: boolean;
  process_count: number;
  ram_mb: number;
  runtime_flavor: "electron" | "phoenix" | "unknown";
  ipc_sockets_found: string[];
  started_at: number | null;
  audio_tool: string | null;
  last_error: string | null;
  installer?: FlatpakInstallerStatus;
}

export interface GameSession {
  app_id: string;
  title: string;
  is_steam_game: boolean;
  started_at: number;
  icon_url: string | null;
  source?: string;
}

export interface PresencePreview {
  is_sample: boolean;
  headline: string;
  details: string;
  state: string | null;
  game_title: string;
  app_id: string;
  platform_label: string | null;
  platform_icon_slug: string | null;
  small_image: string | null;
}

export interface PresenceStatus {
  enabled: boolean;
  needs_client_id: boolean;
  using_custom_client_id?: boolean;
  active_client_id?: string;
  client_id_source?: string;
  ipc_connected: boolean;
  ipc_socket: string | null;
  discord_user: string | null;
  current_game: GameSession | null;
  last_sync_ok: boolean;
  last_error: string | null;
  preview: PresencePreview;
}

export interface NotificationsStatus {
  enabled: boolean;
  mode: "stopped" | "dbus_owner" | "dbus_monitor" | "unavailable";
  owns_notifications?: boolean;
  owns_sni?: boolean;
  monitor_active?: boolean;
  forwarded_count: number;
  last_error: string | null;
}

export interface VoiceStatus {
  available: boolean;
  target_version: string;
  enabled_in_settings: boolean;
  connected: boolean;
  guild_id: string | null;
  guild_name: string | null;
  channel_id: string | null;
  channel_name: string | null;
  mic_muted: boolean;
  audio_deafened: boolean;
  krisp_enabled: boolean;
  krisp_supported: boolean;
  backend_protocol: string;
  status_message: string;
}

export interface SessionInfo {
  mode: "gaming" | "desktop" | "unknown";
  desktop_env: string;
  reason: string;
  is_desktop: boolean;
  is_gaming: boolean;
}

export interface PluginStatus {
  version: string;
  system: SystemIdentity;
  session: SessionInfo;
  discord: DiscordRunnerStatus;
  presence: PresenceStatus;
  notifications: NotificationsStatus;
  voice: VoiceStatus;
  has_steamgriddb_api_key?: boolean;
  settings: PluginSettings;
}

export interface DiscordNotificationPayload {
  id: number;
  title: string;
  body: string;
  app_name: string;
  timestamp: number;
  is_call?: boolean;
  silent: boolean;
  interactive: boolean;
  duration_ms: number;
}

export interface UpdateCheckResult {
  ok: boolean;
  current_version: string;
  latest_version: string | null;
  tag_name: string | null;
  release_name: string | null;
  release_url: string;
  download_url: string | null;
  asset_name: string | null;
  asset_size: number;
  update_available: boolean;
  error: string | null;
}

export interface UpdateInstallResult {
  ok: boolean;
  installed_version: string | null;
  files_updated: number;
  reload_required: boolean;
  already_up_to_date?: boolean;
  error: string | null;
}
