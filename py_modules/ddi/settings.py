"""Atomic, schema-validated settings storage for Decky Discord Integration."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, asdict
import ipaddress
import json
import logging
import os
import re
import tempfile
import time
import urllib.parse
from typing import Any, Dict, Optional

SCHEMA_VERSION = 3

VALID_HEADLESS_BACKENDS = ("auto", "gamescope", "xvfb", "xwayland")
VALID_FLATPAK_IDS = (
    "auto",
    "com.discordapp.Discord",
    "com.discordapp.DiscordPTB",
    "com.discordapp.DiscordCanary",
)
VALID_PHOENIX_MODES = ("auto", "electron", "phoenix")
VALID_PRESENCE_MODES = (
    "distro",
    "steamos",
    "bazzite",
    "steam_deck",
    "steam_machine",
    "htpc",
    "ubuntu",
    "kubuntu",
    "ubuntustudio",
    "arch",
    "cachyos",
    "pop",
    "deepin",
    "fedora",
    "debian",
    "linux",
    "app_only",
)
VALID_PREPOSITIONS = ("en", "on")
VALID_ICON_ASSET_MODES = ("asset_key", "external_url")

DEFAULT_ICON_BASE_URL = (
    "https://cdn.jsdelivr.net/gh/Cyangata/"
    "Decky-Discord-Integration@main/assets/icons"
)
LEGACY_ICON_BASE_URLS = (
    "https://raw.githubusercontent.com/Cyangata/"
    "Decky-Discord-Integration/main/assets/icons",
)
# Legacy placeholder/removed IDs that must never be forced onto users
RETIRED_CLIENT_IDS = ("1319428571048296448", "1586535849888055419")
# Primary mode uses Discord's official detectable games catalog (zero config).
# Custom Client ID is strictly an optional secondary override (empty by default).
DEFAULT_DISCORD_CLIENT_ID = ""


def is_safe_public_https_url(url: str) -> bool:
    """
    Validate that a URL uses HTTPS and does not target loopback, link-local,
    or private LAN IP addresses (prevents local SSRF and plaintext MITM).
    """
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urllib.parse.urlparse(url.strip())
    except ValueError:
        return False
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.strip().lower().rstrip(".")
    if host in ("localhost", "ip6-localhost", "ip6-loopback") or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return False
    except ValueError:
        # Domain name (not an IP literal)
        if "." not in host:
            return False
    return True


def is_safe_ipc_socket_path(path: str) -> bool:
    """
    Restrict custom IPC socket overrides to legitimate Discord IPC socket paths
    under /run/user/ or /tmp/ (prevents connecting to unrelated system sockets).
    """
    if not path:
        return True
    expanded = os.path.abspath(os.path.expanduser(path.strip()))
    base = os.path.basename(expanded)
    if not base.startswith("discord-ipc-"):
        return False
    allowed_prefixes = ("/run/user/", "/tmp/", "/var/tmp/")
    return expanded.startswith(allowed_prefixes)


@dataclass
class PluginSettings:
    schema_version: int = SCHEMA_VERSION

    # 0. Master integration switch
    integration_enabled: bool = True

    # 1. Background Discord runner
    background_enabled: bool = True
    auto_start_discord: bool = True
    headless_backend: str = "auto"
    flatpak_app_id: str = "auto"
    phoenix_compatibility_mode: str = "auto"

    # 2. Discord Rich Presence & Privacy
    presence_enabled: bool = True
    presence_mode: str = "distro"  # distro | steamos | bazzite | steam_deck | steam_machine | htpc | linux | app_only
    presence_preposition: str = "en"  # en | on
    report_home_menu: bool = False
    hide_private_apps: bool = True
    streamer_mode: bool = False
    user_pronouns: str = ""  # local-only display badge next to username
    user_tag: str = ""  # local-only display tag (max 4 letters)
    show_game_icon: bool = True
    show_platform_icon: bool = True
    show_elapsed_time: bool = True
    use_custom_client_id: bool = False
    discord_client_id: str = DEFAULT_DISCORD_CLIENT_ID
    icon_asset_mode: str = "asset_key"  # asset_key | external_url
    icon_base_url: str = DEFAULT_ICON_BASE_URL
    steamgriddb_api_key: str = ""
    custom_ipc_socket_path: str = ""

    # 3. Gaming Mode silent notifications
    notifications_enabled: bool = True
    notification_duration_ms: int = 5000
    suppress_discord_sounds: bool = True
    notification_rate_limit_ms: int = 1200

    # 4. System
    show_ram_usage: bool = False
    include_prereleases: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Optional[Dict[str, Any]]) -> "PluginSettings":
        if not isinstance(raw, dict):
            return cls()

        defaults = cls()

        def _bool(key: str) -> bool:
            val = raw.get(key, getattr(defaults, key))
            return bool(val) if isinstance(val, bool) else getattr(defaults, key)

        def _choice(key: str, allowed: tuple[str, ...]) -> str:
            val = raw.get(key, getattr(defaults, key))
            return val if isinstance(val, str) and val in allowed else getattr(defaults, key)

        def _str(key: str, max_len: int = 512) -> str:
            val = raw.get(key, getattr(defaults, key))
            if not isinstance(val, str):
                return getattr(defaults, key)
            return val.strip()[:max_len]

        def _int_clamped(key: str, low: int, high: int) -> int:
            val = raw.get(key, getattr(defaults, key))
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                return getattr(defaults, key)
            return max(low, min(high, int(val)))

        client_id = _str("discord_client_id", 32)
        if client_id in RETIRED_CLIENT_IDS or (client_id and not client_id.isdigit()):
            client_id = ""

        # Allow explicitly disabling or clearing custom client ID without snapping back
        use_custom_client_id = _bool("use_custom_client_id") and bool(client_id)

        icon_base_url = _str("icon_base_url", 512).rstrip("/")
        if icon_base_url in LEGACY_ICON_BASE_URLS or (
            icon_base_url and not is_safe_public_https_url(icon_base_url)
        ):
            icon_base_url = defaults.icon_base_url

        custom_ipc_socket = _str("custom_ipc_socket_path", 512)
        if custom_ipc_socket and not is_safe_ipc_socket_path(custom_ipc_socket):
            custom_ipc_socket = ""

        # Migrate legacy "game_only" -> "app_only" cleanly
        raw_mode = raw.get("presence_mode", defaults.presence_mode)
        if raw_mode == "game_only":
            presence_mode = "app_only"
        elif isinstance(raw_mode, str) and raw_mode in VALID_PRESENCE_MODES:
            presence_mode = raw_mode
        else:
            presence_mode = defaults.presence_mode

        # Local-only pronouns (single-line, trimmed, max 32 chars)
        raw_pronouns = _str("user_pronouns", 32)
        user_pronouns = re.sub(r"[\r\n\t]+", " ", raw_pronouns).strip()

        # Local-only personal tag (strictly max 4 letters; whitespace/symbols stripped)
        raw_tag = _str("user_tag", 16)
        user_tag = "".join(ch for ch in raw_tag if ch.isalpha())[:4]

        raw_schema = raw.get("schema_version", 1)
        if isinstance(raw_schema, bool) or not isinstance(raw_schema, int):
            raw_schema = 1

        # One-time migration from v1 (1.2.1 and earlier): enable auto_start_discord
        # once even if previously saved as False; for schema_version >= 2 always
        # respect the user's persisted choice across restarts and future updates.
        auto_start_discord = True if raw_schema < 2 else _bool("auto_start_discord")

        # One-time migration from v2 (1.3.0-1.3.2): reset report_home_menu to False
        # by default; for schema_version >= 3 preserve user choice.
        report_home_menu = False if raw_schema < 3 else _bool("report_home_menu")

        return cls(
            schema_version=SCHEMA_VERSION,
            integration_enabled=_bool("integration_enabled"),
            background_enabled=_bool("background_enabled"),
            auto_start_discord=auto_start_discord,
            headless_backend=_choice("headless_backend", VALID_HEADLESS_BACKENDS),
            flatpak_app_id=_choice("flatpak_app_id", VALID_FLATPAK_IDS),
            phoenix_compatibility_mode=_choice("phoenix_compatibility_mode", VALID_PHOENIX_MODES),
            presence_enabled=_bool("presence_enabled"),
            presence_mode=presence_mode,
            presence_preposition=_choice("presence_preposition", VALID_PREPOSITIONS),
            report_home_menu=report_home_menu,
            hide_private_apps=_bool("hide_private_apps"),
            streamer_mode=_bool("streamer_mode"),
            user_pronouns=user_pronouns,
            user_tag=user_tag,
            show_game_icon=_bool("show_game_icon"),
            show_platform_icon=_bool("show_platform_icon"),
            show_elapsed_time=_bool("show_elapsed_time"),
            use_custom_client_id=use_custom_client_id,
            discord_client_id=client_id,
            icon_asset_mode=_choice("icon_asset_mode", VALID_ICON_ASSET_MODES),
            icon_base_url=icon_base_url or defaults.icon_base_url,
            steamgriddb_api_key=_str("steamgriddb_api_key", 128),
            custom_ipc_socket_path=custom_ipc_socket,
            notifications_enabled=_bool("notifications_enabled"),
            notification_duration_ms=_int_clamped("notification_duration_ms", 2000, 15000),
            suppress_discord_sounds=_bool("suppress_discord_sounds"),
            notification_rate_limit_ms=_int_clamped("notification_rate_limit_ms", 250, 10000),
            show_ram_usage=_bool("show_ram_usage"),
            include_prereleases=_bool("include_prereleases"),
        )


class SettingsManager:
    """Thread/async-safe atomic JSON settings store with corruption recovery."""

    def __init__(self, settings_dir: str, logger: Optional[logging.Logger] = None) -> None:
        self.settings_dir = settings_dir
        self.settings_path = os.path.join(settings_dir, "settings.json")
        self.logger = logger or logging.getLogger("ddi.settings")
        self._settings = PluginSettings()

    @property
    def current(self) -> PluginSettings:
        return self._settings

    def load(self) -> PluginSettings:
        os.makedirs(self.settings_dir, exist_ok=True)
        if not os.path.exists(self.settings_path):
            self._settings = PluginSettings()
            self.save()
            return self._settings

        try:
            with open(self.settings_path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            raw_schema = raw.get("schema_version", 1) if isinstance(raw, dict) else 1
            self._settings = PluginSettings.from_dict(raw)
            # Persist one-time schema migrations immediately so they never re-trigger
            if not isinstance(raw_schema, int) or isinstance(raw_schema, bool) or raw_schema < SCHEMA_VERSION:
                self.save()
        except Exception as exc:
            self.logger.warning(
                "Corrupted settings file %s (%s); backing up and restoring defaults.",
                self.settings_path,
                exc,
            )
            backup_path = f"{self.settings_path}.corrupt.{int(time.time())}"
            try:
                os.replace(self.settings_path, backup_path)
            except OSError:
                pass
            self._settings = PluginSettings()
            self.save()

        return self._settings

    def update(self, patch: Dict[str, Any]) -> PluginSettings:
        if not isinstance(patch, dict):
            return self._settings
        merged = self._settings.to_dict()
        merged.update(patch)
        self._settings = PluginSettings.from_dict(merged)
        self.save()
        return self._settings

    def reset(self) -> PluginSettings:
        self._settings = PluginSettings()
        self.save()
        return self._settings

    def save(self) -> None:
        if not os.path.exists(self.settings_dir):
            os.makedirs(self.settings_dir, mode=0o700, exist_ok=True)
        payload = json.dumps(self._settings.to_dict(), indent=2, ensure_ascii=False)
        fd, tmp_path = tempfile.mkstemp(
            prefix=".settings-", suffix=".tmp", dir=self.settings_dir
        )
        try:
            os.chmod(tmp_path, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as tmp_fh:
                tmp_fh.write(payload)
                tmp_fh.flush()
                os.fsync(tmp_fh.fileno())
            os.replace(tmp_path, self.settings_path)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
