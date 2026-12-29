"""
Zero-config Discord official Detectable Applications catalog resolver.

Uses Discord's public, unauthenticated `/api/v10/applications/detectable`
catalog (cached compactly on disk for 7 days) so EVERY Steam & Non-Steam game
reports Rich Presence out of the box using Discord's own official Application
IDs — with ZERO Developer Portal setup required by the user.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import os
import re
import tempfile
import time
import urllib.request
from typing import Dict, Optional, Tuple

from .tls import build_verified_ssl_context


DETECTABLE_API_URL = "https://discord.com/api/v10/applications/detectable"
# Official Discord detectable Application ID for "Steam" (universal fallback
# when a game is not individually listed or when offline before first sync).
OFFICIAL_STEAM_APP_ID = "1441992353979170936"
CACHE_TTL_SECONDS = 7 * 24 * 3600  # 7 days
FAILURE_RETRY_COOLDOWN_SECONDS = 300  # 5 min offline backoff
MAX_COMPRESSED_BYTES = 16 * 1024 * 1024  # 16 MiB download ceiling
MAX_DECOMPRESSED_BYTES = 32 * 1024 * 1024  # 32 MiB anti-gzip-bomb ceiling
CACHE_SCHEMA_VERSION = 2


def normalize_game_title(title: str) -> str:
    """Normalize game titles for fuzzy lookup (strips ®, ™, ©, punctuation, Demo)."""
    text = (title or "").strip().lower()
    for ch in ("®", "™", "©"):
        text = text.replace(ch, "")
    text = re.sub(r"[^a-z0-9\s]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _strip_demo_suffix(norm_title: str) -> str:
    cleaned = norm_title
    for prefix in ("heroic ", "lutris ", "bottles ", "epic ", "gog "):
        if cleaned.startswith(prefix) and len(cleaned) > len(prefix) + 2:
            cleaned = cleaned[len(prefix) :].strip()
    for suffix in (
        " demo",
        " trial",
        " prologue",
        " playtest",
        " beta",
        " launcher",
        " epic",
        " epic games",
        " gog",
        " heroic",
        " lutris",
        " non steam",
        " battle net",
        " ubisoft connect",
        " ea app",
    ):
        if cleaned.endswith(suffix) and len(cleaned) > len(suffix) + 1:
            cleaned = cleaned[: -len(suffix)].strip()
    return cleaned


class DiscordAppCatalog:
    """
    Resolves Steam AppIDs and game titles to Discord's official detectable
    Application IDs without needing any user-created Client ID.
    """

    def __init__(
        self,
        cache_dir: str,
        allow_network: bool = True,
        timeout: float = 12.0,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.cache_dir = cache_dir
        self.cache_path = os.path.join(cache_dir, "discord_detectable_index.json")
        self.allow_network = allow_network
        self.timeout = timeout
        self.logger = logger or logging.getLogger("ddi.catalog")

        self._steam_id_map: Dict[str, str] = {}
        self._name_map: Dict[str, str] = {}
        self._icon_map: Dict[str, str] = {}
        self._steam_fallback_id: str = OFFICIAL_STEAM_APP_ID
        self._loaded_at: float = 0.0
        self._last_failed_at: float = 0.0
        self._fetch_lock = asyncio.Lock()
        self._loaded_from_disk = False

    def reset_failure_cooldown(self) -> None:
        """Allow immediate catalog retry after waking from suspend or reconnecting."""
        self._last_failed_at = 0.0

    def _load_disk_cache(self) -> bool:
        if self._loaded_from_disk:
            return bool(self._steam_id_map or self._name_map)
        self._loaded_from_disk = True
        if not os.path.isfile(self.cache_path):
            return False
        try:
            with open(self.cache_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if data.get("version") != CACHE_SCHEMA_VERSION:
                return False
            self._steam_id_map = dict(data.get("steam_ids") or {})
            self._name_map = dict(data.get("names") or {})
            self._icon_map = dict(data.get("icons") or {})
            fb = data.get("steam_fallback_id")
            if isinstance(fb, str) and fb.isdigit():
                self._steam_fallback_id = fb
            self._loaded_at = float(data.get("fetched_at") or 0.0)
            return bool(self._steam_id_map or self._name_map)
        except Exception as exc:
            self.logger.debug("Ignoring invalid catalog cache: %s", exc)
            return False

    def _save_disk_cache(self) -> None:
        os.makedirs(self.cache_dir, exist_ok=True)
        payload = json.dumps(
            {
                "version": CACHE_SCHEMA_VERSION,
                "fetched_at": self._loaded_at,
                "steam_fallback_id": self._steam_fallback_id,
                "steam_ids": self._steam_id_map,
                "names": self._name_map,
                "icons": self._icon_map,
            },
            separators=(",", ":"),
        )
        fd, tmp_path = tempfile.mkstemp(
            prefix=".catalog-", suffix=".tmp", dir=self.cache_dir
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp_path, self.cache_path)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    def _index_raw_entries(self, raw_apps: list) -> None:
        steam_ids: Dict[str, str] = {}
        names: Dict[str, str] = {}
        icons: Dict[str, str] = {}
        steam_fb = OFFICIAL_STEAM_APP_ID

        for entry in raw_apps:
            if not isinstance(entry, dict):
                continue
            app_id = str(entry.get("id") or "").strip()
            if not app_id.isdigit():
                continue
            icon_hash = str(entry.get("icon") or "").strip()
            if icon_hash and re.fullmatch(r"[A-Za-z0-9_-]{8,64}", icon_hash):
                icons[app_id] = icon_hash

            name = (entry.get("name") or "").strip()
            norm = normalize_game_title(name)
            if norm == "steam":
                steam_fb = app_id
            if norm and norm not in names:
                names[norm] = app_id

            for alias in entry.get("aliases") or []:
                anorm = normalize_game_title(str(alias))
                if anorm and anorm not in names:
                    names[anorm] = app_id

            for sku in entry.get("third_party_skus") or []:
                if not isinstance(sku, dict):
                    continue
                if str(sku.get("distributor") or "").lower() == "steam":
                    sid = str(sku.get("id") or "").strip()
                    if sid.isdigit() and sid not in steam_ids:
                        steam_ids[sid] = app_id

        self._steam_id_map = steam_ids
        self._name_map = names
        self._icon_map = icons
        self._steam_fallback_id = steam_fb
        self._loaded_at = time.time()

    def _fetch_sync(self) -> bool:
        req = urllib.request.Request(
            DETECTABLE_API_URL,
            headers={
                "User-Agent": "DeckyDiscordIntegration/1.0.0",
                "Accept-Encoding": "gzip",
            },
        )
        try:
            with urllib.request.urlopen(
                req, timeout=self.timeout, context=build_verified_ssl_context()
            ) as resp:
                raw_bytes = resp.read(MAX_COMPRESSED_BYTES + 1)
                if len(raw_bytes) > MAX_COMPRESSED_BYTES:
                    raise ValueError("Discord catalog payload exceeds 16 MiB safety bound")
                if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
                    with gzip.GzipFile(fileobj=__import__("io").BytesIO(raw_bytes)) as gz:
                        raw_bytes = gz.read(MAX_DECOMPRESSED_BYTES + 1)
                    if len(raw_bytes) > MAX_DECOMPRESSED_BYTES:
                        raise ValueError("Decompressed catalog exceeds 32 MiB safety bound")
                raw_apps = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(raw_apps, list) or not raw_apps:
                self._last_failed_at = time.monotonic()
                return False
            self._index_raw_entries(raw_apps)
            self._save_disk_cache()
            self._last_failed_at = 0.0
            self.logger.info(
                "Synced Discord official catalog (%d Steam SKUs, %d titles)",
                len(self._steam_id_map),
                len(self._name_map),
            )
            return True
        except Exception as exc:
            self._last_failed_at = time.monotonic()
            self.logger.debug("Discord detectable catalog fetch failed: %s", exc)
            return False

    async def ensure_loaded(self) -> None:
        self._load_disk_cache()
        is_fresh = (
            bool(self._steam_id_map or self._name_map)
            and (time.time() - self._loaded_at) < CACHE_TTL_SECONDS
        )
        if is_fresh or not self.allow_network:
            return
        if (
            self._last_failed_at > 0.0
            and (time.monotonic() - self._last_failed_at) < FAILURE_RETRY_COOLDOWN_SECONDS
        ):
            return
        async with self._fetch_lock:
            is_fresh = (
                bool(self._steam_id_map or self._name_map)
                and (time.time() - self._loaded_at) < CACHE_TTL_SECONDS
            )
            if is_fresh:
                return
            if (
                self._last_failed_at > 0.0
                and (time.monotonic() - self._last_failed_at) < FAILURE_RETRY_COOLDOWN_SECONDS
            ):
                return
            await asyncio.to_thread(self._fetch_sync)

    @property
    def idle_client_id(self) -> str:
        """Official Discord Steam App ID used for idle IPC health checks & fallback."""
        self._load_disk_cache()
        return self._steam_fallback_id

    def resolve_icon_url(self, discord_app_id: str) -> Optional[str]:
        """
        Return the official public Discord CDN icon URL for a catalog-matched
        application (works for both Steam and Non-Steam apps with zero API keys).
        """
        self._load_disk_cache()
        icon_hash = self._icon_map.get(str(discord_app_id or "").strip())
        if not icon_hash:
            return None
        return f"https://cdn.discordapp.com/app-icons/{discord_app_id}/{icon_hash}.png?size=512"

    async def resolve_for_game(
        self, steam_app_id: str, title: str
    ) -> Tuple[str, str]:
        """
        Return (discord_application_id, match_source) where match_source is
        'catalog_steam_sku' | 'catalog_title' | 'catalog_steam_fallback'.
        """
        await self.ensure_loaded()

        sid = str(steam_app_id or "").strip()
        if sid and sid in self._steam_id_map:
            return (self._steam_id_map[sid], "catalog_steam_sku")

        norm = normalize_game_title(title)
        if norm and norm in self._name_map:
            return (self._name_map[norm], "catalog_title")

        stripped = _strip_demo_suffix(norm)
        if stripped and stripped != norm and stripped in self._name_map:
            return (self._name_map[stripped], "catalog_title")

        return (self._steam_fallback_id, "catalog_steam_fallback")
