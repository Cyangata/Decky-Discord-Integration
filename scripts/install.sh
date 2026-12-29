#!/usr/bin/env bash
# Official idempotent installer for Decky Discord Integration.
# - Installs Decky Loader first if missing (uses `ujust setup-decky` on Bazzite,
#   or the official SteamDeckHomebrew/decky-installer on SteamOS / CachyOS / Linux).
# - Downloads the latest verified GitHub Release (.zip + .sha256) and verifies the
#   SHA-256 checksum before extracting.
# - Requests `sudo` interactively ONLY when required and never stores passwords.
# - Safe to re-run (idempotent); preserves existing plugin settings and runtime data.

set -euo pipefail
umask 022

REPO="Cyangata/Decky-Discord-Integration"
PLUGIN_DIR_NAME="decky-discord-integration"
PLUGINS_ROOT="${HOME}/homebrew/plugins"
TARGET_DIR="${PLUGINS_ROOT}/${PLUGIN_DIR_NAME}"
INCLUDE_PRERELEASES="${DDI_INCLUDE_PRERELEASES:-0}"

for arg in "$@"; do
  case "${arg}" in
    --prerelease|--rc) INCLUDE_PRERELEASES="1" ;;
    -h|--help)
      echo "Usage: $0 [--prerelease]"
      echo "Installs or updates Decky Discord Integration from verified GitHub Releases."
      exit 0
      ;;
  esac
done

log()  { printf '[Decky Discord Integration] %s\n' "$*"; }
warn() { printf '[Decky Discord Integration] WARNING: %s\n' "$*" >&2; }
die()  { printf '[Decky Discord Integration] ERROR: %s\n' "$*" >&2; exit 1; }

if [[ "$(id -u)" -eq 0 ]]; then
  die "Run this script as your normal desktop user (not as root). sudo will be requested only if needed."
fi

for cmd in curl python3; do
  command -v "${cmd}" >/dev/null 2>&1 || die "Required command '${cmd}' is not installed."
done

TMP_DIR="$(mktemp -d -t ddi-install.XXXXXX)"
cleanup() { rm -rf "${TMP_DIR}"; }
trap cleanup EXIT

is_bazzite() {
  [[ -r /etc/os-release ]] && grep -qiE '^(ID|NAME|PRETTY_NAME)=.*bazzite' /etc/os-release
}

decky_installed() {
  [[ -x "${HOME}/homebrew/services/PluginLoader" ]] && return 0
  command -v systemctl >/dev/null 2>&1 && systemctl list-unit-files plugin_loader.service 2>/dev/null | grep -q 'plugin_loader.service' && return 0
  return 1
}

install_decky_if_missing() {
  if decky_installed; then
    log "Decky Loader detected."
    return 0
  fi

  log "Decky Loader was not detected. Installing Decky Loader first..."
  if is_bazzite && command -v ujust >/dev/null 2>&1; then
    log "Bazzite detected: running official 'ujust setup-decky'..."
    ujust setup-decky
  else
    log "Running official SteamDeckHomebrew/decky-installer..."
    curl -fsSL --proto '=https' --tlsv1.2 \
      "https://github.com/SteamDeckHomebrew/decky-installer/releases/latest/download/install_release.sh" \
      -o "${TMP_DIR}/install_decky.sh"
    bash "${TMP_DIR}/install_decky.sh"
  fi
}

fetch_release_urls() {
  local api_url
  if [[ "${INCLUDE_PRERELEASES}" == "1" ]]; then
    api_url="https://api.github.com/repos/${REPO}/releases?per_page=15"
  else
    api_url="https://api.github.com/repos/${REPO}/releases/latest"
  fi

  local json_file="${TMP_DIR}/release.json"
  curl -fsSL --proto '=https' --tlsv1.2 \
    -H "Accept: application/vnd.github+json" \
    -H "X-GitHub-Api-Version: 2022-11-28" \
    -A "Decky-Discord-Integration-Installer/1.3" \
    "${api_url}" -o "${json_file}"

  python3 - "${json_file}" "${REPO}" "${INCLUDE_PRERELEASES}" <<'PYEOF'
import json, re, sys

json_path, repo, include_pre = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
prefix = f"https://github.com/{repo}/releases/download/"
semver_rx = re.compile(r"(?<![0-9A-Za-z])v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?![0-9A-Za-z])")

def semver_key(text):
    m = semver_rx.search(text or "")
    if not m:
        return None
    pre = m.group(4)
    parts = tuple((0, int(p)) if p.isdigit() else (1, p.lower()) for p in pre.split(".")) if pre else ()
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), 0 if pre else 1, parts)

def extract(rel):
    if not isinstance(rel, dict) or rel.get("draft"):
        return None
    if not include_pre and rel.get("prerelease"):
        return None
    zip_url = sha_url = ""
    for a in rel.get("assets") or []:
        if not isinstance(a, dict):
            continue
        name = str(a.get("name", ""))
        url = str(a.get("browser_download_url", ""))
        if not url.startswith(prefix):
            continue
        if not zip_url and name.lower().endswith(".zip"):
            zip_url = url
        elif not sha_url and name.lower().endswith(".sha256"):
            sha_url = url
    tag = str(rel.get("tag_name") or rel.get("name") or "")
    key = semver_key(tag) or semver_key(str(rel.get("name") or ""))
    if not zip_url or key is None:
        return None
    return (key, tag, zip_url, sha_url)

raw = json.load(open(json_path, "r", encoding="utf-8"))
entries = raw if isinstance(raw, list) else [raw]
parsed = [p for p in (extract(e) for e in entries) if p is not None]
if not parsed:
    sys.exit("No installable GitHub Release found.")
parsed.sort(key=lambda x: x[0], reverse=True)
_, tag, zip_url, sha_url = parsed[0]
if not sha_url:
    sys.exit(f"Release {tag} does not include a mandatory .sha256 checksum file. Aborting for security.")
print(tag)
print(zip_url)
print(sha_url)
PYEOF
}

verify_and_extract() {
  local zip_path="$1"
  local sha_path="$2"
  local stage_dir="$3"

  python3 - "${zip_path}" "${sha_path}" "${stage_dir}" "${PLUGIN_DIR_NAME}" <<'PYEOF'
import hashlib, json, os, re, stat, sys, zipfile
from pathlib import Path

zip_path, sha_path, stage_dir, folder_name = map(Path, sys.argv[1:4]) + (sys.argv[4],)
sha_text = sha_path.read_text(encoding="utf-8", errors="ignore")
m = re.search(r"\b([0-9a-fA-F]{64})\b", sha_text)
if not m:
    sys.exit("Invalid .sha256 checksum file.")
expected = m.group(1).lower()
actual = hashlib.sha256(zip_path.read_bytes()).hexdigest().lower()
if actual != expected:
    sys.exit(f"SHA-256 mismatch! expected={expected} actual={actual}")

stage_root = stage_dir.resolve()
with zipfile.ZipFile(zip_path, "r") as zf:
    if zf.testzip() is not None:
        sys.exit("Corrupted ZIP archive.")
    for info in zf.infolist():
        name = info.filename
        if not name or "\x00" in name or "\\" in name or name.startswith("/"):
            sys.exit(f"Unsafe ZIP path: {name}")
        mode = (info.external_attr >> 16) & 0xFFFF
        if mode and (stat.S_ISLNK(mode) or stat.S_ISFIFO(mode) or stat.S_ISCHR(mode) or stat.S_ISBLK(mode)):
            sys.exit(f"Blocked special file in ZIP: {name}")
        dest = (stage_root / name).resolve()
        if stage_root not in dest.parents and dest != stage_root:
            sys.exit(f"Path traversal detected: {name}")
        if info.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info, "r") as src, dest.open("wb") as dst:
            dst.write(src.read())
        os.chmod(dest, 0o644)

plugin_root = stage_root / folder_name
manifest = plugin_root / "plugin.json"
if not manifest.is_file():
    sys.exit("Extracted archive is missing plugin.json.")
meta = json.loads(manifest.read_text(encoding="utf-8"))
if meta.get("name") != "Decky Discord Integration":
    sys.exit(f"Unexpected plugin name: {meta.get('name')!r}")
print(f"Verified SHA-256 ({actual[:12]}...) and extracted cleanly.")
PYEOF
}

install_plugin_dir() {
  local staged_plugin="$1"
  local user_name user_group
  user_name="$(id -un)"
  user_group="$(id -gn)"

  if [[ -d "${PLUGINS_ROOT}" && -w "${PLUGINS_ROOT}" && ( ! -e "${TARGET_DIR}" || -w "${TARGET_DIR}" ) ]]; then
    local backup="${PLUGINS_ROOT}/.${PLUGIN_DIR_NAME}.bak.$$"
    rm -rf "${backup}"
    if [[ -d "${TARGET_DIR}" ]]; then
      mv "${TARGET_DIR}" "${backup}"
    fi
    if cp -a "${staged_plugin}" "${TARGET_DIR}"; then
      rm -rf "${backup}"
    else
      [[ -d "${backup}" ]] && mv "${backup}" "${TARGET_DIR}"
      die "Failed to copy plugin files."
    fi
  else
    log "Administrator permission (sudo) is required to write into ${PLUGINS_ROOT} (Decky Loader plugins directory)."
    sudo mkdir -p "${PLUGINS_ROOT}"
    local backup="${PLUGINS_ROOT}/.${PLUGIN_DIR_NAME}.bak.$$"
    sudo rm -rf "${backup}"
    if [[ -d "${TARGET_DIR}" ]]; then
      sudo mv "${TARGET_DIR}" "${backup}"
    fi
    if sudo cp -a "${staged_plugin}" "${TARGET_DIR}"; then
      # Match Decky Loader's standard non-root ownership layout so the in-app updater works cleanly
      sudo chown -R "${user_name}:${user_group}" "${TARGET_DIR}"
      sudo chown root:root "${TARGET_DIR}" "${TARGET_DIR}/plugin.json"
      sudo chmod 755 "${TARGET_DIR}"
      sudo rm -rf "${backup}"
    else
      [[ -d "${backup}" ]] && sudo mv "${backup}" "${TARGET_DIR}"
      die "Failed to install plugin into ${TARGET_DIR}."
    fi
  fi
}

restart_decky_if_running() {
  if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet plugin_loader.service 2>/dev/null; then
    log "Restarting Decky Loader (plugin_loader.service) to load the plugin..."
    sudo systemctl restart plugin_loader.service || warn "Could not restart plugin_loader.service automatically; please restart Steam."
  else
    log "Installation complete. Restart Steam (or switch to Gaming Mode) to load Decky Discord Integration."
  fi
}

main() {
  install_decky_if_missing

  log "Checking latest verified release from GitHub (${REPO})..."
  mapfile -t RELEASE_META < <(fetch_release_urls)
  local tag="${RELEASE_META[0]}"
  local zip_url="${RELEASE_META[1]}"
  local sha_url="${RELEASE_META[2]}"

  log "Downloading ${tag} and its SHA-256 checksum..."
  curl -fsSL --proto '=https' --tlsv1.2 "${zip_url}" -o "${TMP_DIR}/plugin.zip"
  curl -fsSL --proto '=https' --tlsv1.2 "${sha_url}" -o "${TMP_DIR}/plugin.zip.sha256"

  mkdir -p "${TMP_DIR}/stage"
  verify_and_extract "${TMP_DIR}/plugin.zip" "${TMP_DIR}/plugin.zip.sha256" "${TMP_DIR}/stage"

  log "Installing into ${TARGET_DIR} (existing settings are preserved)..."
  install_plugin_dir "${TMP_DIR}/stage/${PLUGIN_DIR_NAME}"

  restart_decky_if_running
  log "Done! Decky Discord Integration ${tag} is installed."
}

main "$@"
