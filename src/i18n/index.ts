/**
 * Lightweight UI localization system for Decky Discord Integration.
 * Detects the active Steam/GamepadUI locale (falling back to navigator.language)
 * and enforces consistent "aplicación" / "application" terminology across the UI.
 */

export type SupportedLocale = "es" | "en";

const ES_STRINGS = {
  // Top switch & status
  masterSwitchLabel: "Discord Integration",
  masterSwitchTurnOff: "Apagar",
  masterSwitchTurnOn: "Encender",
  statusSectionTitle: "ESTADO",
  loadingTitle: "Conectando...",
  loadingDesc: "Cargando Decky Discord Integration",
  discordNotConnected: "Discord cerrado",
  discordNoAccount: "Sin sesión en Discord",
  discordRunningNoUser: "Conectando a Discord...",
  discordDisabled: "Integración desactivada",
  discordLoginRequiredTitle: "Sin sesión en Discord",
  discordLoginRequiredBody:
    "Abre Discord en Modo Escritorio e inicia sesión para activar notificaciones y Rich Presence.",
  flathubMissingTitle: "Flathub no detectado",
  flathubMissingBody:
    "No se detectó Flathub en este sistema. Instala Discord desde Flathub en Modo Escritorio.",

  // App card & Home Menu
  homeMenuTitle: "Menú de inicio",
  homeMenuIdleSubtitle: "No hay ninguna aplicación en este momento",
  runningPrefix: "Ejecutando",
  onPlatformPrefix: "en",
  activitiesSectionTitle: "ACTIVIDADES",

  // Local status disclaimer & modes (left -> right: hide_app | dnd | active)
  localStatusDisclaimer: "Este ajuste no modifica tu estatus real en Discord",
  modeChanging: "Cambiando...",
  modeHideAppLabel: "OCULTAR APLICACIÓN",
  modeDndLabel: "NO MOLESTAR",
  modeActiveLabel: "ACTIVO",
  modeActiveDesc:
    "Recibirás notificaciones de mensajes y menciones, y se reportará la aplicación actual. No podrás contestar llamadas en este dispositivo.",
  modeActiveDescDesktop:
    "Recibirás notificaciones de mensajes y menciones, y se reportará la aplicación actual.",
  modeDndDesc:
    "Se reportará la aplicación actual. No recibirás notificaciones de mensajes ni de llamadas.",
  modeHideAppDesc:
    "Oculta la aplicación actual, pero seguirás recibiendo notificaciones de mensajes, menciones y llamadas. No podrás contestar llamadas en este dispositivo.",
  modeHideAppDescDesktop:
    "Oculta la aplicación actual, pero seguirás recibiendo notificaciones de mensajes, menciones y llamadas.",

  // Desktop mode banner
  desktopModeTitle: "Modo Escritorio ({desktopEnv})",
  desktopModeDiscordRunning:
    "Gestiona Discord desde tu escritorio. Rich Presence sigue activo.",
  desktopModeDiscordClosed:
    "Gestiona Discord desde tu escritorio. Discord está cerrado, así que Rich Presence está detenido.",
  discordClosedWarning:
    "Discord está cerrado y no puedes recibir notificaciones o usar Rich Presence.",

  // Steam account warning
  noSteamAccountTitle: "Sin sesión de Steam",
  noSteamAccountBody:
    "Inicia sesión en una cuenta de Steam para detectar y reportar la aplicación actual.",

  // Updates
  updatesSectionTitle: "ACTUALIZACIONES",
  updateButton: "Actualizar",
  checkingUpdates: "Buscando actualizaciones...",
  installUpdateButton: "Instalar v{version}",
  installingUpdate: "Instalando v{version}...",
  upToDate: "Estás en la última versión (v{version}).",
  updatePendingReload:
    "v{version} ya está instalada en disco. Recarga el plugin en Decky (⚙ → Plugins → ↻) para activar el nuevo backend.",
  updateAvailable: "Nueva versión disponible: v{version}",
  updateInstalledRestart:
    "v{version} instalada. Recarga el plugin en Decky (⚙ → Plugins → ↻) o reinicia el equipo para aplicarla.",
  restartAfterUpdateBtn: "Reiniciar interfaz de Steam",
  restartAfterUpdateConfirmTitle: "Reiniciar interfaz de Steam",
  restartAfterUpdateConfirmDesc:
    "Esto recargará la interfaz de Steam (puede cerrar la aplicación en ejecución). Recuerda recargar también el plugin en Decky (⚙ → Plugins → ↻) para activar el nuevo backend. ¿Deseas continuar?",
  updateCheckError: "No se pudo comprobar: {error}",
  updateInstallError: "Error al instalar: {error}",

  // Advanced options drawer
  showAdvanced: "Funciones avanzadas",
  hideAdvanced: "Ocultar funciones avanzadas",

  // Advanced A: Discord
  advDiscordSection: "DISCORD",
  discordStateRunning: "Corriendo",
  discordStateClosed: "Cerrado",
  openDiscordBtn: "Abrir Discord",
  closeDiscordBtn: "Cerrar Discord",
  autoStartDiscordLabel: "Abrir Discord al arrancar (en segundo plano)",
  autoStartDiscordDesc:
    "Inicia Discord Flatpak en segundo plano automáticamente al entrar en Modo Juego.",
  installDiscordBtn: "Instalar Discord (Flatpak)",
  resumeInstallDiscordBtn: "Reanudar instalación de Discord",
  pauseInstallDiscordBtn: "Pausar descarga de Discord",
  installerLoginHint:
    "Discord instalado. Cambia al Modo Escritorio para iniciar sesión por primera vez.",

  // Advanced B: Privacy & Presentation
  advPrivacySection: "PRIVACIDAD Y PRESENTACIÓN",
  hidePrivateAppsLabel: "Ocultar aplicaciones privadas u ocultas",
  hidePrivateAppsDesc:
    "No reporta en Discord las aplicaciones marcadas como privadas u ocultas en Steam.",
  reportHomeMenuLabel: "Reportar Menú de inicio en Discord",
  reportHomeMenuDesc:
    "Muestra «Menú de inicio» en Discord cuando no haya ninguna aplicación en ejecución.",
  streamerModeLabel: "Modo streamer",
  streamerModeDesc:
    "Oculta tu nombre de usuario (username) de Discord en la interfaz del plugin.",
  platformSelectorLabel: "Dispositivo / Modo",
  osSelectorLabel: "Sistema operativo (Distro)",
  platformAutoDetected: "Distro detectada ({distro})",
  platformAppOnly: "Solo nombre de la aplicación",
  pronounsLabel: "Pronombres (local)",
  pronounsPlaceholder: "Ej. Ella / She/her (vacío = ocultar)",
  tagLabel: "Etiqueta personal (máx. 4 letras, local)",
  tagPlaceholder: "Ej. GATA (vacío = ocultar)",
  saveLocalProfileBtn: "Guardar pronombres y etiqueta",
  localProfileSaved: "Pronombres y etiqueta guardados (solo visibles en este plugin).",

  // Advanced C: System
  advSystemSection: "SISTEMA",
  addToQamLabel: "Añadir a QAM",
  addToQamDesc: "Muestra una pestaña dedicada de Discord en la barra lateral del QAM.",
  softRestartSteamBtn: "Reiniciar Steam (reinicio suave)",
  softRestartConfirmTitle: "Reiniciar Steam (reinicio suave)",
  softRestartConfirmDesc:
    "Esto recargará la interfaz de Steam para aplicar la pestaña en el QAM y puede cerrar la aplicación en ejecución. ¿Deseas continuar?",
  softRestartConfirmOk: "Reiniciar Steam",
  softRestartConfirmCancel: "Cancelar",
  includePrereleasesLabel: "Incluir versiones preliminares (RC)",
  includePrereleasesDesc:
    "Permite comprobar e instalar versiones candidatas (como 1.3.0-rc.1) desde GitHub.",
  reinstallLatestBtn: "Forzar reinstalación de última versión",
  reconnectIpcBtn: "Sincronizar conexión con Discord",
  testNotificationBtn: "Probar notificación silenciosa",
  resetSettingsBtn: "Restablecer valores por defecto",

  // Legal & Footer / Easter Egg
  legalNotice:
    "Este software es de código abierto (MIT) y no tiene ninguna afiliación con Discord Inc., Decky Loader ni Valve Corporation. No inyecta código en el cliente oficial de Discord ni lee tokens de sesión.",
  footerVersion: "Discord Integration v{version}",
  easterEggTitle: "Discord Integration",
  easterEggBody: "Hecho por GalaxiaGata",
} as const;

export type TranslationKey = keyof typeof ES_STRINGS;

const EN_STRINGS: Record<TranslationKey, string> = {
  masterSwitchLabel: "Discord Integration",
  masterSwitchTurnOff: "Turn off",
  masterSwitchTurnOn: "Turn on",
  statusSectionTitle: "STATUS",
  loadingTitle: "Connecting...",
  loadingDesc: "Loading Decky Discord Integration",
  discordNotConnected: "Discord closed",
  discordNoAccount: "Discord not signed in",
  discordRunningNoUser: "Connecting to Discord...",
  discordDisabled: "Integration disabled",
  discordLoginRequiredTitle: "Discord not signed in",
  discordLoginRequiredBody:
    "Open Discord in Desktop Mode and sign in to enable notifications and Rich Presence.",
  flathubMissingTitle: "Flathub not detected",
  flathubMissingBody:
    "Flathub was not detected on this system. Install Discord from Flathub in Desktop Mode.",

  homeMenuTitle: "Home Menu",
  homeMenuIdleSubtitle: "No application is running right now",
  runningPrefix: "Running",
  onPlatformPrefix: "on",
  activitiesSectionTitle: "ACTIVITIES",

  localStatusDisclaimer: "This setting does not change your actual Discord status",
  modeChanging: "Changing...",
  modeHideAppLabel: "HIDE APP",
  modeDndLabel: "DO NOT DISTURB",
  modeActiveLabel: "ACTIVE",
  modeActiveDesc:
    "You will receive message and mention notifications, and the current application will be reported. You cannot answer calls on this device.",
  modeActiveDescDesktop:
    "You will receive message and mention notifications, and the current application will be reported.",
  modeDndDesc:
    "The current application will be reported. You will not receive message or call notifications.",
  modeHideAppDesc:
    "Hides the current application, while you still receive message, mention, and call notifications. You cannot answer calls on this device.",
  modeHideAppDescDesktop:
    "Hides the current application, while you still receive message, mention, and call notifications.",

  desktopModeTitle: "Desktop Mode ({desktopEnv})",
  desktopModeDiscordRunning:
    "Manage Discord from your desktop. Rich Presence remains active.",
  desktopModeDiscordClosed:
    "Manage Discord from your desktop. Discord is closed, so Rich Presence is stopped.",
  discordClosedWarning:
    "Discord is closed and you cannot receive notifications or use Rich Presence.",

  noSteamAccountTitle: "No Steam account signed in",
  noSteamAccountBody:
    "Sign in to a Steam account to detect and report the running application.",

  updatesSectionTitle: "UPDATES",
  updateButton: "Update",
  checkingUpdates: "Checking for updates...",
  installUpdateButton: "Install v{version}",
  installingUpdate: "Installing v{version}...",
  upToDate: "You are on the latest version (v{version}).",
  updatePendingReload:
    "v{version} is already installed on disk. Reload the plugin in Decky (⚙ → Plugins → ↻) to activate the new backend.",
  updateAvailable: "New version available: v{version}",
  updateInstalledRestart:
    "v{version} installed. Reload the plugin in Decky (⚙ → Plugins → ↻) or reboot to apply.",
  restartAfterUpdateBtn: "Restart Steam UI",
  restartAfterUpdateConfirmTitle: "Restart Steam UI",
  restartAfterUpdateConfirmDesc:
    "This will reload the Steam UI (and may close the running application). Remember to also reload the plugin in Decky (⚙ → Plugins → ↻) to load the updated Python backend. Continue?",
  updateCheckError: "Could not check updates: {error}",
  updateInstallError: "Install failed: {error}",

  showAdvanced: "Advanced options",
  hideAdvanced: "Hide advanced options",

  advDiscordSection: "DISCORD",
  discordStateRunning: "Running",
  discordStateClosed: "Closed",
  openDiscordBtn: "Open Discord",
  closeDiscordBtn: "Close Discord",
  autoStartDiscordLabel: "Launch Discord on startup (background)",
  autoStartDiscordDesc:
    "Automatically starts Flatpak Discord headlessly when entering Gaming Mode.",
  installDiscordBtn: "Install Discord (Flatpak)",
  resumeInstallDiscordBtn: "Resume Discord installation",
  pauseInstallDiscordBtn: "Pause Discord download",
  installerLoginHint:
    "Discord installed. Switch to Desktop Mode to sign in for the first time.",

  advPrivacySection: "PRIVACY & PRESENTATION",
  hidePrivateAppsLabel: "Hide private or hidden applications",
  hidePrivateAppsDesc:
    "Does not report applications marked as private or hidden in Steam to Discord.",
  reportHomeMenuLabel: "Report Home Menu on Discord",
  reportHomeMenuDesc:
    "Shows \"Home Menu\" on Discord when no application is running.",
  streamerModeLabel: "Streamer Mode",
  streamerModeDesc:
    "Hides your Discord username handle in the plugin interface.",
  platformSelectorLabel: "Device / Mode",
  osSelectorLabel: "Operating system (Distro)",
  platformAutoDetected: "Detected distro ({distro})",
  platformAppOnly: "Application name only",
  pronounsLabel: "Pronouns (local)",
  pronounsPlaceholder: "e.g. She/her (empty = hidden)",
  tagLabel: "Personal tag (max 4 letters, local)",
  tagPlaceholder: "e.g. GATA (empty = hidden)",
  saveLocalProfileBtn: "Save pronouns & tag",
  localProfileSaved: "Pronouns and tag saved (visible only inside this plugin).",

  advSystemSection: "SYSTEM",
  addToQamLabel: "Add to QAM",
  addToQamDesc: "Shows a dedicated Discord tab in the QAM sidebar.",
  softRestartSteamBtn: "Restart Steam (soft restart)",
  softRestartConfirmTitle: "Restart Steam (soft restart)",
  softRestartConfirmDesc:
    "This will reload the Steam UI to apply the QAM tab and may close the running application. Continue?",
  softRestartConfirmOk: "Restart Steam",
  softRestartConfirmCancel: "Cancel",
  includePrereleasesLabel: "Include pre-releases (RC)",
  includePrereleasesDesc:
    "Allows checking and installing release candidates (such as 1.3.0-rc.1) from GitHub.",
  reinstallLatestBtn: "Force reinstall latest release",
  reconnectIpcBtn: "Sync Discord connection",
  testNotificationBtn: "Send silent test notification",
  resetSettingsBtn: "Reset to defaults",

  legalNotice:
    "This software is open source (MIT) and has no affiliation with Discord Inc., Decky Loader, or Valve Corporation. It does not inject code into the official Discord client or read session tokens.",
  footerVersion: "Discord Integration v{version}",
  easterEggTitle: "Discord Integration",
  easterEggBody: "Hecho por GalaxiaGata",
};

const DICTIONARIES: Record<SupportedLocale, Record<TranslationKey, string>> = {
  es: ES_STRINGS,
  en: EN_STRINGS,
};

interface SteamLocalizationGlobal {
  LocalizationManager?: {
    GetPreferredLocales?: () => string[];
  };
}

/**
 * Detect preferred UI locale from Steam's LocalizationManager or navigator.language.
 */
export function detectLocale(): SupportedLocale {
  try {
    const steamLoc = (
      window as unknown as SteamLocalizationGlobal
    ).LocalizationManager?.GetPreferredLocales?.()?.[0];
    const raw = (steamLoc || navigator.language || "es").toLowerCase();
    if (raw.startsWith("en")) {
      return "en";
    }
    if (raw.startsWith("es") || raw.startsWith("spanish")) {
      return "es";
    }
  } catch {
    // Fallback to Spanish
  }
  return "es";
}

/**
 * Translate a UI key with optional `{placeholder}` interpolation.
 */
export function t(
  key: TranslationKey,
  params?: Record<string, string | number>,
  locale?: SupportedLocale
): string {
  const activeLocale = locale || detectLocale();
  const dict = DICTIONARIES[activeLocale] || ES_STRINGS;
  let template = dict[key] ?? ES_STRINGS[key] ?? key;
  if (params) {
    for (const [k, v] of Object.entries(params)) {
      template = template.replace(new RegExp(`\\{${k}\\}`, "g"), String(v));
    }
  }
  return template;
}
