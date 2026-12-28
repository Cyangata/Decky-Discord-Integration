<p align="center">
  <img src="assets/readme-icon.png" alt="Decky Discord Integration icon" width="128" height="128" />
</p>

<h1 align="center">Decky Discord Integration</h1>

<p align="center">
  A Decky Loader plugin for <strong>SteamOS</strong> and <strong>Bazzite</strong> that runs Flatpak Discord headlessly in Steam Gaming Mode, reports the active game via Discord Rich Presence, and forwards Discord notifications as silent Steam toasts.
</p>

<p align="center">
  <img alt="Version" src="https://img.shields.io/badge/version-1.2.1-5865F2" />
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-green" />
  <img alt="Platforms" src="https://img.shields.io/badge/OS-SteamOS%20%7C%20Bazzite-blue" />
  <img alt="Backend" src="https://img.shields.io/badge/backend-Python%20stdlib-yellow" />
</p>

---

## Overview

In Steam Gaming Mode (Gamescope), running desktop Discord normally either opens an unnavigable desktop window or requires manual workarounds in Desktop Mode. **Decky Discord Integration** handles that lifecycle inside Decky Loader without modifying the Discord client or requiring terminal configuration:

- Launches the official **Flatpak Discord** (`com.discordapp.Discord`, `PTB`, or `Canary`) inside an isolated headless display compositor so no Discord window ever renders on top of Steam.
- Detects the currently running Steam or Non-Steam game and reports it over Discord's official **Local IPC** socket (`discord-ipc-0..9`) along with the game's cover art and a monochrome platform/distro badge.
- Captures Discord desktop notifications over **D-Bus** and renders them as native, silent, non-interactive Steam Gaming Mode toasts.
- Automatically stops only its own headless Discord instance when switching to **Desktop Mode** (KDE Plasma / GNOME) so you can use Discord normally on the desktop while Rich Presence stays active.

---

## How It Works

```mermaid
flowchart LR
    Steam["Steam Gaming Mode\n(QAM + Game Events)"] --> Frontend["Decky Frontend\n(React / @decky/api)"]
    Frontend <--> Backend["Python Backend\n(main.py + ddi/*)"]

    Backend --> Launcher["Headless Launcher\ngamescope --backend headless\n-> Xvfb -> Xwayland"]
    Launcher --> Discord["Flatpak Discord\n(com.discordapp.Discord)"]

    Backend <--> IPC["Discord Local IPC\n(discord-ipc-0..9)"]
    IPC <--> Discord

    Discord -- "Notify / Portal AddNotification" --> DBus["Dual D-Bus Bridge\n(org.freedesktop.Notifications\n+ BecomeMonitor)"]
    DBus --> Backend
    Backend -- "ddi_notification\n(silent, non-interactive)" --> Frontend
```

### Core Components

| Module | Responsibility |
| --- | --- |
| `py_modules/ddi/launcher.py` | Discovers user/system Flatpak Discord installations, runs Discord inside an isolated headless compositor (`gamescope --backend headless`, falling back to `Xvfb` or `Xwayland`), passes `--talk-name=org.freedesktop.Notifications` and `NOTIFY_IGNORE_PORTAL=1`, and locks down Gaming Mode audio at the Flatpak sandbox level (`--nosocket=pulseaudio`, `--nofilesystem=xdg-run/pipewire-0`, `--mute-audio`, ALSA/SDL nulling) while leaving Desktop Mode untouched. |
| `py_modules/ddi/session.py` | Distinguishes **Gaming Mode** (`gamescope-session`) from **Desktop Mode** (`plasmashell`, `kwin_wayland`, `gnome-shell`), tagging only the plugin's own wrapper (`DDI_HEADLESS_DISCORD=1`) so Desktop Mode handoff never kills a user-opened Discord window. |
| `py_modules/ddi/steam_detector.py` | Fallback `/proc` and Steam `libraryfolders.vdf` / `appmanifest_*.acf` scanner that detects running games even if Steam UI frontend events were missed (e.g., launching a game right after boot), filtering out Proton and Steam Linux Runtime helper apps. |
| `py_modules/ddi/catalog.py` & `presence.py` | Matches games against Discord's official `/api/v10/applications/detectable` catalog (cached on disk for 7 days) so Rich Presence works with **zero Client ID setup**. Resolves game artwork via Steam CDN / Steam Store API (with optional SteamGridDB fallback) and platform badges via `assets/icons/`. |
| `py_modules/ddi/ipc.py` | Pure-Python asyncio client for Discord's local Unix socket IPC (`discord-ipc-0..9`), supporting Flatpak, native, and future Phoenix socket paths. |
| `py_modules/ddi/notifications.py` | Pure-Python D-Bus wire-protocol bridge with two parallel channels: an owner connection (`org.freedesktop.Notifications` + virtual `org.kde.StatusNotifierWatcher` with `DO_NOT_QUEUE`) and a `BecomeMonitor` connection capturing both `Notify` and `org.freedesktop.portal.Notification.AddNotification`. |
| `py_modules/ddi/tls.py` & `updater.py` | Cross-distro PEM CA bundle discovery for Decky Loader's PyInstaller OpenSSL runtime plus a hardened GitHub Releases self-updater (verified TLS 1.2+, strict host/redirect allowlisting, Zip-Slip/symlink/size guards, Python AST checks, and atomic updates). |
| `src/utils/qamTab.tsx` & `src/components/PluginPanel.tsx` | Registers an optional dedicated Discord icon tab in Steam's Quick Access Menu sidebar via `@decky/api`'s `tabsHook`, provides local quick-mode controls, GitHub update checks/installs, and exposes per-module settings. |

---

## Features (v1.2.1)

### 1. Headless Background Discord
- Automatically detects Flatpak Discord installed via **Discover** (SteamOS) or **Bazaar** (Bazzite).
- Displays live RAM usage (MB) and allows starting or stopping background Discord at any time.
- Automatically pauses background management and closes the headless instance when switching to Desktop Mode.

### 2. Discord Rich Presence by Distro or Device
Formats your Discord activity using `status_display_type: 2` (`DETAILS`) with five selectable modes:
- **Linux Distro (auto-detected):** e.g. `Playing Fields of Mistria on Bazzite` / `Jugando Fields of Mistria en Bazzite`
- **Steam Deck:** `Playing {game} on Steam Deck`
- **Steam Machine:** `Playing {game} on Steam Machine`
- **HTPC:** `Playing {game} on HTPC`
- **Game title only:** `Playing {game}`

Includes original monochrome platform icons bundled in `assets/icons/`:

| Bazzite | SteamOS | Steam Deck | Steam Machine | HTPC | Linux |
| :---: | :---: | :---: | :---: | :---: | :---: |
| <img src="assets/icons/bazzite.svg" alt="Bazzite icon" width="44" /> | <img src="assets/icons/steamos.svg" alt="SteamOS icon" width="44" /> | <img src="assets/icons/steam-deck.svg" alt="Steam Deck icon" width="44" /> | <img src="assets/icons/steam-machine.svg" alt="Steam Machine icon" width="44" /> | <img src="assets/icons/htpc.svg" alt="HTPC icon" width="44" /> | <img src="assets/icons/linux.svg" alt="Linux icon" width="44" /> |

> **Zero-config by default:** You do not need to create an application in the Discord Developer Portal. A custom **Discord Application Client ID** remains available as an optional secondary setting under *Advanced Settings* and can be disabled or cleared at any time.

### 3. Silent Gaming Mode Notifications & Call Detection
- Forwards Discord DMs and server mentions as native Steam toasts (`playSound: false`, `onClick` disabled so pressing **A** never opens desktop Discord).
- Strips markup and truncates long messages cleanly to prevent breaking Steam's toast layout.
- Detects incoming private or group calls across multiple languages and displays a dedicated notice reminding you that calls cannot be answered in Gaming Mode and to check Discord on mobile or Desktop Mode.
- Blocks Discord audio completely in Gaming Mode at the Flatpak sandbox level (PulseAudio/PipeWire sockets removed + `--mute-audio` + ALSA/SDL disabled) so incoming call ringtones and notification sounds never interrupt gameplay, while Desktop Mode keeps full normal audio.

### 4. Dedicated QAM Tab & Local Quick-Mode Controls
- Adds a dedicated Discord tab icon directly in Steam's QAM sidebar (toggleable in settings).
- Provides four **local** quick-mode buttons at the top of the panel:
  - **Active** — Background Discord, Rich Presence, and Gaming Mode notifications enabled.
  - **Do Not Disturb (Local)** — Pauses Steam toast notifications while keeping Rich Presence active.
  - **Hide Game (Local)** — Pauses Rich Presence while keeping notifications active.
  - **Disconnect** — Stops background Discord to free RAM.
- *Note:* These buttons control local plugin behavior only. They do not alter your global Discord account status (*Online / Idle / DND / Invisible*), because Discord does not provide an official local IPC API for account status changes and this plugin never reads user tokens or modifies the Discord client.

### 5. Handheld Resilience
- Recovers automatically after **suspend/resume** (`S3`/`s2idle`), **Wi-Fi dropouts**, **fast boot + immediate game launch**, and **multi-hour sessions** with bounded memory caches and periodic `SET_ACTIVITY` keepalives.

---

## Requirements & Installation

### Requirements
1. **SteamOS** or **Bazzite** with **Decky Loader** installed.
2. **Discord (Flatpak)** installed from **Discover** (SteamOS) or **Bazaar** (Bazzite).
3. Sign in to Discord once in **Desktop Mode**, and make sure your Discord account is not set to *Do Not Disturb* if you want desktop notifications forwarded.

### Installing from GitHub Releases
1. Download `Decky Discord Integration.zip` from the [**Releases**](https://github.com/Cyangata/Decky-Discord-Integration/releases) page.
2. In Steam Gaming Mode, open the **QAM** → **Decky** → **Settings** (gear icon) → **General** → enable **Developer Mode**.
3. Open the **Developer** tab, select **Install Plugin from ZIP**, and pick `Decky Discord Integration.zip`.
4. **Restart Steam** after installing, reinstalling, or updating so Steam reloads the Quick Access Menu cleanly without cached tab icons.

### Built-in GitHub Updater
Once installed, you can check for and install future stable releases directly from **Section 5 (Actualizaciones)** inside the Discord QAM panel. Updates are fetched exclusively from `Cyangata/Decky-Discord-Integration` over verified TLS 1.2+ using system CA certificates across Bazzite, SteamOS, Fedora, Arch, and Debian/Ubuntu.

---

## Security & Discord ToS Notes

For the full security model, threat analysis, and vulnerability disclosure instructions, see [SECURITY.md](SECURITY.md).

- **No root privileges:** `plugin.json` sets `"flags": []`; the backend runs strictly as the normal session user.
- **No client modification or token access:** The plugin never injects code into Electron, never opens remote debugging ports, and never reads Discord auth tokens.
- **Minimal Flatpak bus exposure:** Only `org.freedesktop.Notifications` and `org.kde.StatusNotifierWatcher` are passed to `flatpak run`; the Flatpak filesystem and privileged portals remain sandboxed.
- **Strict input boundaries:** Notification text is rendered as plain React text (auto-escaped), D-Bus frame sizes are bounded, external image URLs enforce public HTTPS (blocking loopback/LAN SSRF), IPC socket overrides are path-allowlisted, and `settings.json` is written atomically with `0600` permissions.

---

## Discord Phoenix Compatibility

Because the plugin relies only on external OS interfaces (**Gamescope headless**, **Discord Local IPC**, **D-Bus / XDG Notification Portal**, and **PipeWire/PulseAudio**) rather than Electron internals, it is architected to remain compatible with **Discord Phoenix** (Rust + GPUI + Wayland). See [docs/FEASIBILITY_AND_PHOENIX.md](docs/FEASIBILITY_AND_PHOENIX.md) for the technical breakdown.

---

## Changelog

### v1.2.1
- Fixed non-root self-updater `[Errno 13] Permission denied` when a release adds new root-level documentation files (such as `SECURITY.md`) inside Decky Loader's root-owned plugin folder, and added full transactional rollback on write failures.
- Added a resilient Flatpak Discord auto-installer (`py_modules/ddi/flatpak_installer.py`) that automatically installs `com.discordapp.Discord` from Flathub (`--user`) if missing, resumes interrupted/slow OSTree downloads recursively, and runs `flatpak repair --user` if corruption is detected.
- Polished QAM UI margins, header (`Discord Integration` with monochrome project gamepad icon), live game cover art + platform badge overlay in the preview card, optional RAM display toggle (disabled by default in Advanced Options), and clean monochrome transparent gamepad icon for the easter egg toast.

### v1.2.0
- Redesigned the QAM interface with a Discord-integrated live status card (`ESTADO EN VIVO`), 4-position local status slider (`ACTIVO`, `NO MOLESTAR`, `OCULTAR JUEGO`, `DESCONECTAR`), collapsible advanced options drawer, and clean updater footer.
- Fixed Steam Gaming Mode toast icon clipping and sizing across stock SteamOS and CSS Loader themes using full-bleed `overflow: hidden` toast styling across all Steam CEF windows.
- Redesigned the monochrome `steam-deck` icon (`assets/icons/steam-deck.svg` & `.png`, plus QAM preview) into a centered, larger minimalist Steam Deck emblem matching `steamos.svg`.
- Added [SECURITY.md](SECURITY.md) documenting the security model and vulnerability disclosure policy.
- Added the 3-press updater easter egg with the project gamepad emblem toast and integrated GamepadUI browser navigation.

### v1.1.0
- Added a built-in GitHub Releases self-updater with verified TLS 1.2+ across distros (Bazzite/Fedora, SteamOS/Arch, Debian/Ubuntu), strict ZIP/AST/manifest validation, and SemVer fallback parsing from release titles.
- Upgraded Gaming Mode audio suppression to a 4-layer Flatpak sandbox lockdown (`--nosocket=pulseaudio`, `--nofilesystem=xdg-run/pipewire-0`, ALSA/SDL nulling, and `--mute-audio`) so Discord never plays ringtones or sounds in Gaming Mode while keeping Desktop Mode audio untouched.
- Removed the placeholder Voice Channels TBA UI section since Discord does not provide an open, ToS-compliant local API for voice/call joining.
- Unified verified TLS context handling across Discord's detectable games catalog and artwork lookups.

---

## Development & Testing

The Python backend uses only the Python standard library (zero pip/C dependencies).

```bash
# Install frontend build dependencies
npm install

# Run all backend unit and integration tests
npm run test:backend

# Type-check and build the Decky frontend bundle
npm run typecheck
npm run build

# Build releases/Decky Discord Integration.zip
npm run package
```

---

## License

Licensed under the **MIT License** — see [LICENSE](LICENSE).

*Trademark notice:* Discord is a registered trademark of Discord Inc. Steam, SteamOS, Steam Deck, and Steam Machine are registered trademarks of Valve Corporation. This is an independent, community-maintained open-source project with no official affiliation with either company.
