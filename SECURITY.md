# Security Policy

## Supported Versions

| Version | Supported |
| :--- | :--- |
| `1.3.x` (including `1.3.0-rc.1`) | Yes |
| `1.2.x` | Security fixes only |
| `< 1.2.0` | No |

---

## Security Architecture & Trust Boundaries

**Decky Discord Integration** is designed around minimal privilege, zero client tampering, and strict input/network validation.

### 1. Permissions & `sudo` Usage
- **Non-root Decky plugin (`"flags": []`):** The plugin backend (`main.py` and `py_modules/ddi/*`) always runs as your normal unprivileged desktop session user (e.g., `deck` on SteamOS or your user on Bazzite/CachyOS). It **never** requests Decky's `"root"` flag.
- **Konsole installer (`scripts/install.sh`):** Only requests interactive `sudo` when necessary to install Decky Loader (if missing) or to write into Decky Loader's root-owned `~/homebrew/plugins/` directory and restart `plugin_loader.service`. The installer **never** reads, logs, or stores your `sudo` password.

### 2. Zero Discord Client Injection & Zero Token Access
- The plugin **never** injects JavaScript/CSS into Discord, never patches Electron or Phoenix binaries, never opens remote debugging ports, and never reads Discord authentication tokens or browser cookies.
- All communication with Discord uses official external OS interfaces only:
  - **Discord Local IPC** (`discord-ipc-0..9`) for Rich Presence (`SET_ACTIVITY`) and receiving public `READY` profile fields (`id`, `username`, `global_name`, `avatar`).
  - **D-Bus Desktop Notifications** (`org.freedesktop.Notifications` / `org.freedesktop.portal.Notification`) for forwarding silent toasts in Gaming Mode.
  - **Flatpak Sandbox Isolation** (`gamescope --backend headless` / `Xvfb` / `Xwayland`) with minimal D-Bus talk permissions and sandbox-level audio lockdown in Gaming Mode only.

### 3. Network Surface & Verified TLS / SHA-256
- **No telemetry or analytics:** The plugin makes no tracking requests.
- **Verified TLS 1.2+ across distros:** Inside Decky Loader's PyInstaller runtime, [py_modules/ddi/tls.py](py_modules/ddi/tls.py) discovers the host system's real PEM CA bundle (SteamOS/Arch, Bazzite/Fedora, Debian/Ubuntu) and enforces `CERT_REQUIRED`, hostname verification, and TLS 1.2+. Certificate validation is never disabled.
- **Self-updater hardening ([py_modules/ddi/updater.py](py_modules/ddi/updater.py)):**
  - Strictly hardcoded to `Cyangata/Decky-Discord-Integration`.
  - Strict HTTPS hostname allowlists on both initial requests and HTTP redirects (`api.github.com`, `github.com`, `objects.githubusercontent.com`, `release-assets.githubusercontent.com`, `github-releases.githubusercontent.com`, `codeload.github.com`).
  - **Mandatory SHA-256 verification:** Releases without a matching `.sha256` asset are rejected before extraction.
  - Strict ZIP validation: compressed/uncompressed size caps, entry count cap, Zip-Slip / path-traversal / symlink / FIFO / device-node rejection, CRC integrity check, `plugin.json` manifest validation, Python AST syntax check on `main.py` and `py_modules/ddi/*.py`, and transactional install with automatic rollback on failure.
- **SSRF & plaintext blocking:** External artwork URLs and custom icon base URLs must use public `https://` hosts; loopback, link-local, `.local`, and private LAN IPs are blocked.
- **IPC socket allowlist:** Optional custom IPC socket paths are restricted to `discord-ipc-*` sockets under `/run/user/`, `/tmp/`, or `/var/tmp/`.

### 4. Local Data Read & Privacy Protections
The plugin reads only the minimum local non-sensitive metadata required to function:
- `/proc/<pid>/cmdline` and `/proc/<pid>/environ` (only `SteamAppId` / `SteamGameId`) as a fallback game detector when SteamUI events are missed.
- Steam library manifests (`libraryfolders.vdf`, `appmanifest_*.acf`), local hidden-app lists (`cloud-storage-namespace-1.json` key `user-collections.hidden` and `sharedconfig.vdf` `"Hidden"` flags), and the non-sensitive `"MostRecent"` login flag in `config/loginusers.vdf`.
- Steam's live UI stores (`appStore.BIsAppPrivate`, `collectionStore.BIsHidden`) so apps marked as **Private** or **Hidden** in Steam are **suppressed by default** (`hide_private_apps: true`) and never reported to Discord.
- Discord notification titles and bodies over D-Bus are stripped of control characters/HTML, length-bounded, rate-limited, and rendered strictly as plain React text (auto-escaped; never `dangerouslySetInnerHTML`).
- Local settings (`settings.json`) are saved atomically with `0600` permissions, and optional API keys (e.g., SteamGridDB) are redacted from periodic `ddi_status` broadcasts.

---

## Reporting a Vulnerability

If you discover a security issue, **please do not open a public GitHub issue** with exploit details.

Instead, report it privately via either:
1. **GitHub Private Security Advisories:** [Report a vulnerability](https://github.com/Cyangata/Decky-Discord-Integration/security/advisories/new)
2. **Email:** `cyanmiau@pm.me`

Please include:
- A clear description of the issue and affected component/file.
- Steps to reproduce or a minimal proof of concept.
- Your OS (e.g., SteamOS, Bazzite, CachyOS) and plugin version.

We aim to acknowledge reports within 72 hours and publish a verified fix with a release advisory as quickly as possible.
