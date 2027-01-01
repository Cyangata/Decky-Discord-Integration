<p align="center">
  <img src="assets/readme-icon.png" alt="Decky Discord Integration icon" width="128" height="128" />
</p>

<h1 align="center">Decky Discord Integration</h1>

<p align="center">
  A Decky Loader plugin for <strong>SteamOS</strong>, <strong>Bazzite</strong>, <strong>CachyOS</strong>, and Linux systems with Flathub that runs Flatpak Discord headlessly in Steam Gaming Mode, reports the running application via Discord Rich Presence, and forwards Discord notifications as silent Steam toasts.
</p>

<p align="center">
  <img alt="Version" src="https://img.shields.io/badge/version-1.3.5-5865F2" />
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-green" />
  <img alt="Platforms" src="https://img.shields.io/badge/OS-SteamOS%20%7C%20Bazzite%20%7C%20CachyOS-blue" />
  <img alt="Backend" src="https://img.shields.io/badge/backend-Python%20stdlib-yellow" />
</p>

---

## Overview

In Steam Gaming Mode (Gamescope), launching desktop Discord normally opens an unnavigable desktop window on top of Steam. **Decky Discord Integration** manages Discord cleanly in the background inside Decky Loader without modifying Discord or requiring manual configuration:

- Runs the official **Flatpak Discord** (`com.discordapp.Discord`, `PTB`, or `Canary`) inside an isolated headless compositor so no Discord window ever renders in Gaming Mode.
- Automatically installs Flatpak Discord from Flathub (`--user`) if missing, with disk-space verification, power-loss/reboot resume, and OSTree corruption repair.
- Reports the running Steam or Non-Steam application over Discord's official **Local IPC** socket (`discord-ipc-0..9`) with cover art, elapsed time, and a monochrome platform/distro badge — while respecting Steam **Private** and **Hidden** applications by default.
- Captures Discord desktop notifications over **D-Bus** and renders them as native, silent, non-interactive Steam toasts, locking down Discord's audio in Gaming Mode so ringtones and pings never interrupt gameplay.
- Hands Discord back cleanly in **Desktop Mode** (KDE Plasma / GNOME), shutting down only its own headless wrapper while keeping Rich Presence active when you run Discord on the desktop.

---

## Quick Installation (One-Line Konsole Command)

Open **Konsole** (or any terminal in Desktop Mode) and run:

```bash
curl -fsSL https://raw.githubusercontent.com/Cyangata/Decky-Discord-Integration/main/scripts/install.sh | bash
```

To install a release candidate (`1.3.0-rc.1`), pass `--prerelease`:

```bash
curl -fsSL https://raw.githubusercontent.com/Cyangata/Decky-Discord-Integration/main/scripts/install.sh | bash -s -- --prerelease
```

What the installer does:
1. Checks whether **Decky Loader** is installed. If missing, it runs `ujust setup-decky` on **Bazzite** or the official [SteamDeckHomebrew/decky-installer](https://github.com/SteamDeckHomebrew/decky-installer) on **SteamOS / CachyOS / Linux**.
2. Downloads the latest verified `.zip` and `.sha256` from [GitHub Releases](https://github.com/Cyangata/Decky-Discord-Integration/releases) over TLS 1.2+ and verifies the **SHA-256 checksum** before extracting.
3. Installs idempotently into `~/homebrew/plugins/decky-discord-integration` (preserving existing settings), requesting `sudo` interactively **only** when required and never storing passwords.

### Manual Installation from GitHub Releases
1. Download `Decky Discord Integration.zip` from the [**Releases**](https://github.com/Cyangata/Decky-Discord-Integration/releases) page.
2. In Steam Gaming Mode, open **QAM → Decky → Settings → General** and enable **Developer Mode**.
3. Open the **Developer** tab, choose **Install Plugin from ZIP**, select `Decky Discord Integration.zip`, and restart Steam.

---

## How It Works

```mermaid
flowchart LR
    Steam["Steam Gaming Mode / Desktop Big Picture\n(QAM + App Events + Private/Hidden State)"] --> Frontend["Decky Frontend\n(React / @decky/ui)"]
    Frontend <--> Backend["Python Backend\n(main.py + ddi/*)"]

    Backend --> Launcher["Headless Launcher\ngamescope --backend headless\n-> Xvfb -> Xwayland"]
    Launcher --> Discord["Flatpak Discord\n(com.discordapp.Discord)"]

    Backend <--> IPC["Discord Local IPC\n(discord-ipc-0..9)"]
    IPC <--> Discord

    Discord -- "Notify / Portal AddNotification" --> DBus["Dual D-Bus Bridge\n(org.freedesktop.Notifications\n+ BecomeMonitor)"]
    DBus --> Backend
    Backend -- "ddi_notification\n(silent, non-interactive)" --> Frontend
```

### Core Modules

| Module | Responsibility |
| :--- | :--- |
| `py_modules/ddi/launcher.py` | Discovers user/system Flatpak Discord installations and Flathub availability (with PyInstaller `LD_LIBRARY_PATH` sanitization + filesystem fallback), launches Discord headlessly (`gamescope --backend headless` → `Xvfb` → `Xwayland`), and locks down Gaming Mode audio at the Flatpak sandbox level (`--nosocket=pulseaudio`, `--nofilesystem=xdg-run/pipewire-0`, `--mute-audio`, ALSA/SDL nulling). |
| `py_modules/ddi/flatpak_installer.py` | Resilient Flathub `--user` installer with 600 MiB free-space check, persistent resume marker across reboots/power cuts, exponential retry backoff, `flatpak repair --user` on OSTree corruption, and clear guidance if Flathub is not configured. |
| `py_modules/ddi/session.py` | Distinguishes **Gaming Mode** (`gamescope-session`) from **Desktop Mode** (`plasmashell`, `kwin_wayland`, `gnome-shell`), tagging only the plugin's own wrapper (`DDI_HEADLESS_DISCORD=1`) so Desktop Mode never closes a user-launched Discord window. |
| `py_modules/ddi/steam_detector.py` | Fallback `/proc` + Steam `libraryfolders.vdf` / `appmanifest_*.acf` detector, Steam account login check (`loginusers.vdf`), and local hidden-app parser (`cloud-storage-namespace-1.json` + `sharedconfig.vdf`). |
| `py_modules/ddi/catalog.py` & `presence.py` | Matches apps against Discord's official `/api/v10/applications/detectable` catalog (7-day disk cache) for zero-config Rich Presence, resolves Steam & zero-key Non-Steam artwork (Discord catalog icon → Steam Store search → optional SteamGridDB), builds official Discord CDN avatar URLs from `READY`, and suppresses private/hidden Steam apps when enabled. |
| `py_modules/ddi/ipc.py` | Pure-Python asyncio client for Discord's local Unix socket IPC (`discord-ipc-0..9`), supporting Flatpak, native, and Discord Phoenix socket paths. |
| `py_modules/ddi/notifications.py` | Pure-Python D-Bus bridge combining an owner connection (`org.freedesktop.Notifications` + `org.kde.StatusNotifierWatcher`) with `BecomeMonitor` for `Notify` and `org.freedesktop.portal.Notification.AddNotification`. |
| `py_modules/ddi/tls.py` & `updater.py` | Cross-distro PEM CA bundle discovery for Decky's PyInstaller runtime plus a hardened GitHub Releases self-updater with **mandatory SHA-256 verification**, SemVer 2.0.0 pre-release support, ZIP/AST/manifest validation, obsolete file cleanup, and transactional rollback. |
| `src/components/PluginPanel.tsx` & `src/i18n/index.ts` | Native `@decky/ui` QAM panel (Spanish & English, theme-compatible with CSS Loader), 3-mode local slider with 5.5 s non-resetting debounce window, Discord avatar + username (with Streamer Mode), Steam/Discord login alerts, and hidden Advanced Options. |

---

## Features (v1.3.0)

### 1. Native QAM Interface & Privacy Controls
- **Master switch** (*Turn off* / *Turn on*) controlling the entire integration.
- **Live application card:** full `2:3` Steam capsule (or monochrome gamepad fallback), monochrome platform badge in the bottom-right corner, your Discord avatar & handle (hideable via **Streamer Mode**), optional local-only pronouns and 4-letter personal tag, and live elapsed timer.
- **3-mode local slider** (*Hide App* | *Do Not Disturb* | *Active*, default *Active*) with a fixed 5.5 s non-resetting debounce window and a clear notice that it does not alter your global Discord account status.
- **Steam Private & Hidden app protection (enabled by default):** automatically detects applications marked as **Private** (`appStore.BIsAppPrivate`) or **Hidden** (`collectionStore.BIsHidden` + local Steam userdata) and suppresses them from Discord and the QAM unless you explicitly disable *Hide private or hidden applications* in Advanced Options.
- **Account & environment alerts:** non-looping notifications and QAM banners when no Steam account is signed in, when Discord requires first-time sign-in in Desktop Mode, or when Flathub is missing.
- **Hidden Advanced Options:** revealed by pressing **Update** three times when already up to date (when an update is available, **Update** installs it directly).

### 2. Discord Rich Presence by Distro or Device
- Supports auto-detected Linux distro, **SteamOS**, **Bazzite**, **Steam Deck**, **Steam Machine**, **PC**, **Linux**, or **Application name only** — without repeating the application title.
- Bundles original monochrome platform badges (`assets/icons/`):

| Bazzite | SteamOS | Steam Deck | Steam Machine | PC | Linux |
| :---: | :---: | :---: | :---: | :---: | :---: |
| <img src="assets/icons/bazzite.svg" alt="Bazzite icon" width="44" /> | <img src="assets/icons/steamos.svg" alt="SteamOS icon" width="44" /> | <img src="assets/icons/steam-deck.svg" alt="Steam Deck icon" width="44" /> | <img src="assets/icons/steam-machine.svg" alt="Steam Machine icon" width="44" /> | <img src="assets/icons/htpc.svg" alt="PC icon" width="44" /> | <img src="assets/icons/linux.svg" alt="Linux icon" width="44" /> |

### 3. Silent Gaming Mode Notifications & Handheld Resilience
- Forwards Discord DMs, server mentions, and call alerts as silent, non-interactive Steam toasts while blocking Discord audio in Gaming Mode.
- Recovers automatically after **suspend/resume** (`S3`/`s2idle`), **Wi-Fi dropouts**, **fast boot + immediate app launch**, and **multi-hour sessions**.

---

## Security & Discord Phoenix Compatibility

- **Security:** See [SECURITY.md](SECURITY.md) for the full threat model, non-root permissions (`"flags": []`), mandatory SHA-256 verification, and vulnerability reporting instructions.
- **Discord Phoenix:** Because the plugin uses only external OS interfaces (Gamescope headless, Discord Local IPC, D-Bus / XDG Portal, PipeWire/PulseAudio) rather than Electron internals, it is architected to remain compatible with **Discord Phoenix** (Rust + GPUI + Wayland). See [docs/FEASIBILITY_AND_PHOENIX.md](docs/FEASIBILITY_AND_PHOENIX.md).

---

## Changelog

### v1.3.5
- Maintenance release verifying end-to-end SHA-256 self-updater and pending-reload version tracking.

### v1.3.4
- **Subtle 3D Right-Stick `(R)` Capsule Tilt:** Moving the Right Stick `(R)` inside the QAM gently tilts the application capsule together with its monochrome platform badge in subtle, margin-safe 3D (with a soft specular sheen). Powered by event-driven `SteamClient.Input.RegisterForControllerAnalogInputMessages` (plus Web Gamepad fallback) with `IntersectionObserver` and `visibilitychange` pausing so it uses **zero CPU/GPU** when hidden or idle.

### v1.3.3
- **Fixed Self-Updater Re-Download Loop:** `PluginUpdater` now compares GitHub Releases against both the in-memory loaded version and `package.json` on disk (and updates its tracked version immediately after installing). If an update is already installed on disk awaiting a Decky plugin reload, pressing **Update** reports `pending_reload` with clear reload instructions instead of re-downloading the same release repeatedly.
- **Visible Advanced Options Button:** Added a dedicated collapsible **Advanced Options** button directly below **Update** (closed by default).
- **Home Menu Reporting Off by Default (Schema v3):** One-time migration ensures `report_home_menu` defaults to disabled on upgrade while preserving future user changes.

### v1.3.2
- **Replaced Indie "Steam" Fallback with Official Project App (`Decky Integration`):** Unlisted apps and Home Menu now use the dedicated public project Discord Application (`1588317358739558512`) instead of Discord catalog entry `1441992353979170936` (an unrelated indie game named "Steam"). Zero Developer Portal setup required for end users.
- **Minimalist Discord Rich Presence Card:** Catalog-matched games now display only the real game title, cover art, monochrome platform badge, `en {platform}`, and elapsed time (removing extra `Modo Juego` / `Modo Escritorio` clutter).
- **Exact Cover Art for 21,900+ Games & Smarter Non-Steam Matching:** Fixed `catalog.py` to index Discord's real `cover_image_hash` and `icon_hash` fields (bumping cache schema to v3), added 3-tier matching (`steam_sku` → `exact` → `normalized`) with bare-dict `third_party_skus` and collision protection, stripped emulator/region/edition brackets (`(Wii U)`, `[Cemu]`, `(USA)`, etc.), tightened Steam Store fallback matching to prevent false-positive indie covers, and passed `GetVerticalCapsuleURLForApp` on the fast launch path while ignoring Discord shortcuts.

### v1.3.1
- **Orphaned & Stopped Process Filtering:** `SteamProcessDetector` now ignores stopped/frozen (`T`/`t`), zombie (`Z`), and dead (`X`) processes as well as orphaned Steam `reaper` trees reparented to `systemd --user` or PID 1 after switching from Gaming Mode to Desktop Mode. Live SteamUI idle reports are treated as authoritative over `/proc` fallback.
- **Anti-Spam App Launch/Close Cooldown:** Rapidly opening, closing, or switching applications is now coalesced inside a fixed 5-second non-resetting window before pushing to Discord IPC, preventing race conditions and rate-limit spam.
- **One-Line Installer Fix:** Fixed Python 3 `map` unpacking in `scripts/install.sh`.

### v1.3.0
- **Steam Private & Hidden App Protection (enabled by default):** Detects Steam Private (`BIsAppPrivate`) and Hidden (`BIsHidden` + local Steam userdata fallback) apps and prevents them from being reported to Discord or shown in the QAM; configurable via *Hide private or hidden applications* in Advanced Options.
- **Redesigned Native `@decky/ui` QAM Interface:** Full Spanish/English localization (`src/i18n/index.ts`), bold header, *Turn off*/*Turn on* master switch, full `2:3` Steam capsule with monochrome platform badge, Discord profile avatar + status indicator + display name with **Streamer Mode**, optional local-only pronouns and 4-letter tag, 3-mode local slider (*Hide App* | *Do Not Disturb* | *Active*) with a 5.5 s non-resetting debounce window, and Desktop Mode status banner.
- **Faithful Monochrome Distro & Device Icons:** Dedicated *Device / Mode* and *Operating System (Distro)* selectors with faithful monochrome circular badges for SteamOS, Bazzite, Steam Deck, Steam Machine, PC, CachyOS, Arch Linux, Ubuntu, Kubuntu, Ubuntu Studio, Pop!_OS, Deepin, Fedora, Debian, and Linux.
- **Self-Healing Recursive App Detection:** Periodic local state reconciliation verifies the running Steam/Non-Steam app (or Home Menu when enabled) and recovers automatically from missed events without spamming Discord IPC.
- **Hardened Self-Updater, Post-Update Restart & One-Line Installer:** Mandatory `.sha256` verification, SemVer 2.0.0 pre-release channel support, automatic cleanup of obsolete runtime files with transactional rollback, one-click **Restart Decky / Steam** button after updating, non-blocking background settings reconciliation, and `scripts/install.sh` one-line Konsole installer.

### v1.2.1
- Fixed non-root self-updater permission handling for root-level documentation files and added transactional rollback on write failures.
- Added resilient Flatpak Discord auto-installer (`py_modules/ddi/flatpak_installer.py`) with OSTree repair and retries.
- Polished QAM margins, live cover art preview, and monochrome toast icon.

### v1.2.0
- Redesigned QAM interface with live status card, local status slider, and collapsible advanced options.
- Fixed Steam Gaming Mode toast icon clipping across stock SteamOS and CSS Loader themes.
- Redesigned monochrome `steam-deck` icon.

### v1.1.0
- Added built-in GitHub Releases self-updater with verified cross-distro TLS 1.2+ and ZIP/AST/manifest validation.
- Upgraded Gaming Mode audio suppression to a 4-layer Flatpak sandbox lockdown.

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

# Build releases/Decky Discord Integration.zip and .sha256
npm run package
```

---

## License

Licensed under the **MIT License** — see [LICENSE](LICENSE).

*This software is open source (MIT) and has no affiliation with Discord Inc., Decky Loader, or Valve Corporation. It does not inject code into the official Discord client or read session tokens.*
