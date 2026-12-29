"""OS distribution, hardware device detection, and Rich Presence identity formatting."""

from __future__ import annotations

from dataclasses import dataclass, asdict
import os
import re
from typing import Dict, Optional, Tuple


KNOWN_DISTRO_LABELS: Dict[str, Tuple[str, str]] = {
    # os-release ID -> (clean display name, icon key)
    "bazzite": ("Bazzite", "bazzite"),
    "steamos": ("SteamOS", "steamos"),
    "chimeraos": ("ChimeraOS", "linux"),
    "cachyos": ("CachyOS", "cachyos"),
    "nobara": ("Nobara", "fedora"),
    "arch": ("Arch Linux", "arch"),
    "fedora": ("Fedora", "fedora"),
    "ubuntu": ("Ubuntu", "ubuntu"),
    "kubuntu": ("Kubuntu", "kubuntu"),
    "ubuntustudio": ("Ubuntu Studio", "ubuntustudio"),
    "debian": ("Debian", "debian"),
    "pop": ("Pop!_OS", "pop"),
    "deepin": ("Deepin", "deepin"),
    "garuda": ("Garuda Linux", "arch"),
    "endeavouros": ("EndeavourOS", "arch"),
    "opensuse-tumbleweed": ("openSUSE", "linux"),
    "manjaro": ("Manjaro", "arch"),
    "nix": ("NixOS", "linux"),
    "nixos": ("NixOS", "linux"),
}

DEVICE_LABELS: Dict[str, Tuple[str, str]] = {
    "steamos": ("SteamOS", "steamos"),
    "bazzite": ("Bazzite", "bazzite"),
    "steam_deck": ("Steam Deck", "steam-deck"),
    "steam_machine": ("Steam Machine", "steam-machine"),
    "htpc": ("PC", "htpc"),
    "ubuntu": ("Ubuntu", "ubuntu"),
    "kubuntu": ("Kubuntu", "kubuntu"),
    "ubuntustudio": ("Ubuntu Studio", "ubuntustudio"),
    "arch": ("Arch Linux", "arch"),
    "cachyos": ("CachyOS", "cachyos"),
    "pop": ("Pop!_OS", "pop"),
    "deepin": ("Deepin", "deepin"),
    "fedora": ("Fedora", "fedora"),
    "debian": ("Debian", "debian"),
    "linux": ("Linux", "linux"),
}

ASSET_KEYS: Dict[str, str] = {
    "bazzite": "distro_bazzite",
    "steamos": "distro_steamos",
    "ubuntu": "distro_ubuntu",
    "kubuntu": "distro_kubuntu",
    "ubuntustudio": "distro_ubuntustudio",
    "arch": "distro_arch",
    "cachyos": "distro_cachyos",
    "pop": "distro_pop",
    "deepin": "distro_deepin",
    "fedora": "distro_fedora",
    "debian": "distro_debian",
    "linux": "distro_linux",
    "steam-deck": "device_steam_deck",
    "steam-machine": "device_steam_machine",
    "htpc": "device_htpc",
    "discord-mark": "discord_mark",
}


@dataclass(frozen=True)
class SystemIdentity:
    distro_id: str
    distro_name: str
    distro_icon_slug: str
    hardware_hint: str  # steam_deck | steam_machine | htpc
    product_name: str
    is_steamos: bool
    is_bazzite: bool

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


def parse_os_release(content: str) -> Dict[str, str]:
    """Parse /etc/os-release key=value lines safely."""
    data: Dict[str, str] = {}
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        data[key] = val
    return data


def _normalize_distro(os_info: Dict[str, str]) -> Tuple[str, str, str]:
    raw_id = os_info.get("ID", "").strip().lower()
    variant_id = os_info.get("VARIANT_ID", "").strip().lower()
    name = os_info.get("NAME", "").strip()
    pretty = os_info.get("PRETTY_NAME", "").strip()

    # Bazzite sometimes reports ID=bazzite or ID=fedora with Bazzite in NAME/PRETTY_NAME
    combined_lower = f"{raw_id} {variant_id} {name} {pretty}".lower()
    if "bazzite" in combined_lower:
        return ("bazzite", "Bazzite", "bazzite")
    if "steamos" in combined_lower or raw_id == "holo":
        return ("steamos", "SteamOS", "steamos")

    if raw_id in KNOWN_DISTRO_LABELS:
        clean_name, slug = KNOWN_DISTRO_LABELS[raw_id]
        return (raw_id, clean_name, slug)

    # Clean up verbose names like "Fedora Linux 41 (Kinoite)" -> "Fedora Linux"
    candidate = name or pretty or "Linux"
    candidate = re.sub(r"\s*\([^)]*\)", "", candidate).strip()
    candidate = re.sub(r"\s+\d+(?:\.\d+)*.*$", "", candidate).strip()
    if not candidate:
        candidate = "Linux"
    return (raw_id or "linux", candidate[:32], "linux")


def _detect_hardware_hint(product_name: str, board_name: str, is_steamos: bool) -> str:
    combined = f"{product_name} {board_name}".lower()
    if any(token in combined for token in ("jupiter", "galileo", "steam deck", "steamdeck")):
        return "steam_deck"
    if any(token in combined for token in ("steam machine", "steammachine", "fremont")):
        return "steam_machine"
    if is_steamos and not product_name:
        return "steam_deck"
    return "htpc"


def detect_system_identity(
    os_release_paths: Tuple[str, ...] = ("/etc/os-release", "/run/host/etc/os-release"),
    dmi_product_path: str = "/sys/devices/virtual/dmi/id/product_name",
    dmi_board_path: str = "/sys/devices/virtual/dmi/id/board_name",
) -> SystemIdentity:
    """Detect Linux distro and Valve/HTPC hardware profile without external tools."""
    os_info: Dict[str, str] = {}
    for path in os_release_paths:
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    os_info = parse_os_release(fh.read())
                if os_info:
                    break
            except OSError:
                continue

    distro_id, distro_name, distro_slug = _normalize_distro(os_info)

    def _read_dmi(path: str) -> str:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                return fh.read().strip()
        except OSError:
            return ""

    product_name = _read_dmi(dmi_product_path)
    board_name = _read_dmi(dmi_board_path)
    is_steamos = distro_id == "steamos"
    is_bazzite = distro_id == "bazzite"
    hw_hint = _detect_hardware_hint(product_name, board_name, is_steamos)

    return SystemIdentity(
        distro_id=distro_id,
        distro_name=distro_name,
        distro_icon_slug=distro_slug,
        hardware_hint=hw_hint,
        product_name=product_name,
        is_steamos=is_steamos,
        is_bazzite=is_bazzite,
    )


def resolve_platform_badge(
    mode: str,
    identity: SystemIdentity,
    icon_asset_mode: str = "asset_key",
    icon_base_url: str = "",
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """
    Return (label, small_image_value, icon_slug) for the selected presence_mode.
    """
    if mode in ("app_only", "game_only"):
        return (None, None, None)

    if mode == "distro":
        label = identity.distro_name
        slug = identity.distro_icon_slug
    elif mode in DEVICE_LABELS:
        label, slug = DEVICE_LABELS[mode]
    else:
        label = identity.distro_name
        slug = identity.distro_icon_slug

    if icon_asset_mode == "external_url" and icon_base_url:
        small_image = f"{icon_base_url.rstrip('/')}/{slug}.png"
    else:
        small_image = ASSET_KEYS.get(slug, "distro_linux")

    return (label, small_image, slug)


def sanitize_discord_text(text: str, max_len: int = 128) -> str:
    """Enforce Discord Rich Presence 2..128 char text rules."""
    cleaned = re.sub(r"[\r\n\t]+", " ", text).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1].rstrip() + "…"
    if len(cleaned) == 1:
        cleaned = cleaned + " "
    return cleaned


def format_presence_texts(
    game_title: str,
    mode: str,
    identity: SystemIdentity,
    preposition: str = "en",
    *,
    app_name_matches_title: bool = False,
    session_mode: str = "gaming",
    activity_text: Optional[str] = None,
) -> Tuple[str, Optional[str]]:
    """
    Build (details, state) for Discord Rich Presence without duplicating the
    application title or distro label.

    - When Discord's matched Application ID already displays the app title on
      Line 1 (`app_name_matches_title=True`):
        * details = "en Bazzite" (or the app's own activity_text if present)
        * state   = "Modo Juego" / "Gaming Mode" (or "en Bazzite" if activity_text took details)
    - When using a generic fallback Client ID (e.g. Steam):
        * details = "Ejecutando {title}" / "Running {title}"
        * state   = "en {platform}" / "on {platform}"
    """
    clean_title = sanitize_discord_text(game_title or "Steam App", max_len=96)
    prep = "on" if preposition == "on" else "en"
    is_desktop = session_mode == "desktop"
    session_label = (
        ("Desktop Mode" if prep == "on" else "Modo Escritorio")
        if is_desktop
        else ("Gaming Mode" if prep == "on" else "Modo Juego")
    )

    clean_activity = (
        sanitize_discord_text(activity_text, max_len=128)
        if activity_text and activity_text.strip()
        else None
    )

    if mode in ("app_only", "game_only"):
        if app_name_matches_title:
            return (clean_activity or session_label, None)
        return (clean_title, clean_activity)

    if mode == "distro":
        platform_label = identity.distro_name
    elif mode in DEVICE_LABELS:
        platform_label = DEVICE_LABELS[mode][0]
    else:
        platform_label = identity.distro_name

    platform_phrase = sanitize_discord_text(f"{prep} {platform_label}", max_len=128)

    if app_name_matches_title:
        if clean_activity:
            return (clean_activity, platform_phrase)
        return (platform_phrase, session_label)

    running_prefix = "Running" if prep == "on" else "Ejecutando"
    details = sanitize_discord_text(f"{running_prefix} {clean_title}", max_len=128)
    state = clean_activity or platform_phrase
    return (details, state)
