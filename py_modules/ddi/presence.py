"""Game artwork resolver and Rich Presence coordinator."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, asdict
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional, Tuple

from .catalog import DiscordAppCatalog, OFFICIAL_STEAM_APP_ID
from .identity import (
    ASSET_KEYS,
    SystemIdentity,
    format_presence_texts,
    resolve_platform_badge,
    sanitize_discord_text,
)
from .ipc import DiscordIPCClient, DiscordIPCError
from .settings import PluginSettings, is_safe_public_https_url
from .tls import build_verified_ssl_context

MAX_CACHE_ENTRIES = 256


def _bounded_set(cache: Dict[str, Any], key: str, value: Any) -> None:
    if len(cache) >= MAX_CACHE_ENTRIES and key not in cache:
        cache.pop(next(iter(cache)))
    cache[key] = value


STEAM_CDN_TEMPLATES = (
    "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app_id}/library_600x900.jpg",
    "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app_id}/header.jpg",
    "https://cdn.akamai.steamstatic.com/steam/apps/{app_id}/header.jpg",
)

# Project 8-bit PNG assets hosted via jsDelivr CDN (fast, CORS-clean, reliable
# with Discord's media proxy) so platform badges always render in small_image.
_REPO_CDN_ICONS_BASE = (
    "https://cdn.jsdelivr.net/gh/Cyangata/"
    "Decky-Discord-Integration@main/assets/icons"
)
PUBLIC_FALLBACK_ICON_URLS: Dict[str, str] = {
    "bazzite": f"{_REPO_CDN_ICONS_BASE}/bazzite.png",
    "steamos": f"{_REPO_CDN_ICONS_BASE}/steamos.png",
    "steam-deck": f"{_REPO_CDN_ICONS_BASE}/steam-deck.png",
    "steam-machine": f"{_REPO_CDN_ICONS_BASE}/steam-machine.png",
    "htpc": f"{_REPO_CDN_ICONS_BASE}/htpc.png",
    "ubuntu": f"{_REPO_CDN_ICONS_BASE}/ubuntu.png",
    "kubuntu": f"{_REPO_CDN_ICONS_BASE}/kubuntu.png",
    "ubuntustudio": f"{_REPO_CDN_ICONS_BASE}/ubuntustudio.png",
    "arch": f"{_REPO_CDN_ICONS_BASE}/arch.png",
    "cachyos": f"{_REPO_CDN_ICONS_BASE}/cachyos.png",
    "pop": f"{_REPO_CDN_ICONS_BASE}/pop.png",
    "deepin": f"{_REPO_CDN_ICONS_BASE}/deepin.png",
    "fedora": f"{_REPO_CDN_ICONS_BASE}/fedora.png",
    "debian": f"{_REPO_CDN_ICONS_BASE}/debian.png",
    "linux": f"{_REPO_CDN_ICONS_BASE}/linux.png",
    "project-gamepad": f"{_REPO_CDN_ICONS_BASE}/project-gamepad.png",
    "discord-mark": f"{_REPO_CDN_ICONS_BASE}/project-gamepad.png",
}


@dataclass
class GameSession:
    app_id: str
    title: str
    is_steam_game: bool = True
    started_at: int = 0
    icon_url: Optional[str] = None
    local_icon_url: Optional[str] = None
    source: str = "steam_ui"
    is_private: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def build_discord_avatar_url(user_info: Optional[Dict[str, Any]]) -> Optional[str]:
    """
    Build the official public Discord CDN avatar URL from Local IPC READY
    `data.user` fields (`id`, `avatar`, `discriminator`) without using tokens.
    """
    if not isinstance(user_info, dict):
        return None
    uid = str(user_info.get("id") or "").strip()
    if not uid.isdigit():
        return None
    avatar_hash = str(user_info.get("avatar") or "").strip()
    if avatar_hash and all(c.isalnum() or c in ("_", "-") for c in avatar_hash) and len(avatar_hash) <= 64:
        return f"https://cdn.discordapp.com/avatars/{uid}/{avatar_hash}.png?size=128"
    disc = str(user_info.get("discriminator") or "").strip()
    if disc.isdigit() and disc != "0":
        idx = int(disc) % 5
    else:
        idx = (int(uid) >> 22) % 6
    return f"https://cdn.discordapp.com/embed/avatars/{idx}.png"


class GameArtworkResolver:
    """Resolves game cover/icon HTTPS URLs for Discord Rich Presence `large_image`."""

    def __init__(
        self,
        probe_urls: bool = True,
        timeout: float = 3.0,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.probe_urls = probe_urls
        self.timeout = timeout
        self.logger = logger or logging.getLogger("ddi.artwork")
        self._cache: Dict[str, Optional[str]] = {}
        self._unverified_keys: set[str] = set()

    def clear_unverified(self) -> None:
        """Drop offline/unverified fallback entries so artwork upgrades once Wi-Fi returns."""
        for key in list(self._unverified_keys):
            self._cache.pop(key, None)
        self._unverified_keys.clear()

    def is_unverified(self, app_id: str, title: str, is_steam_game: bool) -> bool:
        return f"{app_id}:{title}:{is_steam_game}" in self._unverified_keys

    def _head_ok(self, url: str) -> bool:
        req = urllib.request.Request(
            url,
            method="HEAD",
            headers={"User-Agent": "DeckyDiscordIntegration/1.0.0"},
        )
        try:
            with urllib.request.urlopen(
                req, timeout=self.timeout, context=build_verified_ssl_context()
            ) as resp:
                return 200 <= resp.status < 400
        except Exception:
            return False

    def _query_steam_store_api(self, app_id: str) -> Optional[str]:
        """Fallback for 2024-2026 Steam apps whose CDN artwork uses content-hashed URLs."""
        url = f"https://store.steampowered.com/api/appdetails?appids={app_id}"
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "DeckyDiscordIntegration/1.0.0"},
        )
        try:
            with urllib.request.urlopen(
                req, timeout=self.timeout, context=build_verified_ssl_context()
            ) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            entry = data.get(str(app_id)) or {}
            if not entry.get("success"):
                return None
            info = entry.get("data") or {}
            for key in ("header_image", "capsule_image", "capsule_imagev5"):
                val = info.get(key)
                if isinstance(val, str) and val.startswith(("https://", "http://")):
                    return val
        except Exception as exc:
            self.logger.debug("Steam Store API artwork lookup failed for %s: %s", app_id, exc)
        return None

    def _query_steam_store_search(self, title: str) -> Optional[str]:
        """
        High-precision public Steam Store search fallback for Non-Steam apps/shortcuts
        (e.g. Epic/Heroic/GOG/Lutris games). Strictly rejects loose substring hits
        so console/Nintendo titles never receive an unrelated Steam indie cover.
        """
        from .catalog import (
            _strip_brackets_and_tags,
            _strip_demo_suffix,
            normalize_game_title,
        )

        clean_query = _strip_demo_suffix(normalize_game_title(_strip_brackets_and_tags(title)))
        if not clean_query or len(clean_query) < 2:
            return None
        query_tokens = [tok for tok in clean_query.split() if len(tok) > 1]
        encoded = urllib.parse.quote(clean_query)
        url = f"https://store.steampowered.com/api/storesearch/?term={encoded}&l=english&cc=US"
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "DeckyDiscordIntegration/1.3.2"},
        )
        try:
            with urllib.request.urlopen(
                req, timeout=self.timeout, context=build_verified_ssl_context()
            ) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            items = data.get("items") or []
            if not isinstance(items, list) or not items:
                return None

            best_id: Optional[str] = None
            for item in items[:6]:
                if not isinstance(item, dict):
                    continue
                raw_name = str(item.get("name") or "")
                item_name = _strip_demo_suffix(normalize_game_title(_strip_brackets_and_tags(raw_name)))
                item_id = str(item.get("id") or "").strip()
                if not item_id.isdigit() or not item_name:
                    continue
                # Exact normalized match
                if item_name == clean_query:
                    best_id = item_id
                    break
                # High-confidence token match (>= 85% Jaccard overlap on multi-word titles)
                if len(query_tokens) >= 2:
                    item_tokens = [tok for tok in item_name.split() if len(tok) > 1]
                    if item_tokens:
                        q_set, i_set = set(query_tokens), set(item_tokens)
                        jaccard = len(q_set & i_set) / len(q_set | i_set)
                        if jaccard >= 0.85:
                            best_id = item_id
                            break
            if not best_id:
                return None

            for tmpl in STEAM_CDN_TEMPLATES:
                candidate = tmpl.format(app_id=best_id)
                if self._head_ok(candidate):
                    return candidate
            tiny = items[0].get("tiny_image")
            if isinstance(tiny, str) and is_safe_public_https_url(tiny):
                return tiny
        except Exception as exc:
            self.logger.debug("Steam Store search artwork lookup failed for %s: %s", title, exc)
        return None

    def _query_steamgriddb(self, title: str, api_key: str) -> Optional[str]:
        if not api_key or not title:
            return None
        headers = {
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "DeckyDiscordIntegration/1.0.0",
        }
        try:
            ssl_ctx = build_verified_ssl_context()
            encoded = urllib.parse.quote(title)
            search_url = f"https://www.steamgriddb.com/api/v2/search/autocomplete/{encoded}"
            req = urllib.request.Request(search_url, headers=headers)
            with urllib.request.urlopen(req, timeout=self.timeout, context=ssl_ctx) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            matches = data.get("data") or []
            if not matches:
                return None
            sgdb_id = matches[0].get("id")
            if not sgdb_id:
                return None

            icons_url = f"https://www.steamgriddb.com/api/v2/icons/game/{sgdb_id}"
            req2 = urllib.request.Request(icons_url, headers=headers)
            with urllib.request.urlopen(req2, timeout=self.timeout, context=ssl_ctx) as resp2:
                icons_data = json.loads(resp2.read().decode("utf-8"))
            for item in icons_data.get("data") or []:
                url = item.get("url")
                if isinstance(url, str) and url.startswith("https://") and not url.endswith(".ico"):
                    return url

            grids_url = f"https://www.steamgriddb.com/api/v2/grids/game/{sgdb_id}"
            req3 = urllib.request.Request(grids_url, headers=headers)
            with urllib.request.urlopen(req3, timeout=self.timeout, context=ssl_ctx) as resp3:
                grids_data = json.loads(resp3.read().decode("utf-8"))
            for item in grids_data.get("data") or []:
                url = item.get("url")
                if isinstance(url, str) and url.startswith("https://"):
                    return url
        except Exception as exc:
            self.logger.debug("SteamGridDB lookup failed for %s: %s", title, exc)
        return None

    async def resolve(
        self,
        app_id: str,
        title: str,
        is_steam_game: bool,
        steamgriddb_api_key: str = "",
        explicit_icon_url: Optional[str] = None,
    ) -> Optional[str]:
        if explicit_icon_url and is_safe_public_https_url(explicit_icon_url):
            return explicit_icon_url

        cache_key = f"{app_id}:{title}:{is_steam_game}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        resolved: Optional[str] = None
        verified = False

        # Official Steam numeric AppIDs (< 2^31; shortcuts use large 32-bit CRC IDs)
        if is_steam_game and app_id.isdigit() and 0 < int(app_id) < 2_000_000_000:
            if self.probe_urls:
                for tmpl in STEAM_CDN_TEMPLATES:
                    candidate = tmpl.format(app_id=app_id)
                    ok = await asyncio.to_thread(self._head_ok, candidate)
                    if ok:
                        resolved = candidate
                        verified = True
                        break
                if resolved is None:
                    resolved = await asyncio.to_thread(self._query_steam_store_api, app_id)
                    if resolved is not None:
                        verified = True
            else:
                verified = True
            # Even offline or if HEAD is blocked, Steam's header.jpg URL is still valid for Discord's proxy
            if resolved is None:
                resolved = STEAM_CDN_TEMPLATES[1].format(app_id=app_id)

        if resolved is None and not is_steam_game and self.probe_urls:
            resolved = await asyncio.to_thread(self._query_steam_store_search, title)
            if resolved is not None:
                verified = True

        if resolved is None and steamgriddb_api_key:
            resolved = await asyncio.to_thread(
                self._query_steamgriddb, title, steamgriddb_api_key
            )
            if resolved is not None:
                verified = True

        _bounded_set(self._cache, cache_key, resolved)
        if not verified:
            self._unverified_keys.add(cache_key)
        else:
            self._unverified_keys.discard(cache_key)
        return resolved


class PlatformIconResolver:
    """
    3-tier smart badge icon resolver so platform/machine icons ALWAYS render:
      1. Uploaded Discord Application Art Asset (if present on client_id)
      2. Hosted HTTPS monochrome PNG at settings.icon_base_url (if HTTP 200)
      3. Built-in verified public PNG fallback URL (zero-config guarantee)
    """

    def __init__(
        self,
        probe_network: bool = True,
        timeout: float = 3.0,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.probe_network = probe_network
        self.timeout = timeout
        self.logger = logger or logging.getLogger("ddi.icon_resolver")
        self._app_assets_cache: Dict[str, set[str]] = {}
        self._url_ok_cache: Dict[str, bool] = {}

    def clear_cache(self) -> None:
        self._app_assets_cache.clear()
        self._url_ok_cache.clear()

    def _fetch_app_asset_names(self, client_id: str) -> set[str]:
        if not client_id or not client_id.isdigit():
            return set()
        if client_id in self._app_assets_cache:
            return self._app_assets_cache[client_id]
        url = f"https://discord.com/api/v10/oauth2/applications/{client_id}/assets"
        req = urllib.request.Request(
            url, headers={"User-Agent": "DeckyDiscordIntegration/1.0.0"}
        )
        names: set[str] = set()
        try:
            with urllib.request.urlopen(
                req, timeout=self.timeout, context=build_verified_ssl_context()
            ) as resp:
                items = json.loads(resp.read().decode("utf-8"))
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict) and isinstance(item.get("name"), str):
                        names.add(item["name"])
        except Exception as exc:
            self.logger.debug("Could not query Discord assets for %s: %s", client_id, exc)
        _bounded_set(self._app_assets_cache, client_id, names)
        return names

    def _check_url_ok(self, url: str) -> bool:
        if not is_safe_public_https_url(url):
            return False
        if url in self._url_ok_cache:
            return self._url_ok_cache[url]
        req = urllib.request.Request(
            url,
            method="HEAD",
            headers={"User-Agent": "DeckyDiscordIntegration/1.0.0"},
        )
        ok = False
        try:
            with urllib.request.urlopen(
                req, timeout=self.timeout, context=build_verified_ssl_context()
            ) as resp:
                ok = 200 <= resp.status < 400
        except Exception:
            ok = False
        # Cache only positive results so transient boot/Wi-Fi timeouts auto-heal
        if ok:
            _bounded_set(self._url_ok_cache, url, True)
        return ok

    async def resolve_small_image(
        self,
        slug: Optional[str],
        settings: PluginSettings,
        active_client_id: Optional[str] = None,
    ) -> Optional[str]:
        if not slug:
            return None

        asset_key = ASSET_KEYS.get(slug, "distro_linux")
        hosted_url = (
            f"{settings.icon_base_url.rstrip('/')}/{slug}.png"
            if settings.icon_base_url
            else ""
        )

        # In offline/unit-test mode without network probing, respect configured mode directly
        if not self.probe_network:
            if settings.icon_asset_mode == "external_url" and hosted_url:
                return hosted_url
            return asset_key

        # Tier 1: Uploaded Art Asset on the active Discord Application ID (if custom app has it)
        target_cid = active_client_id or settings.discord_client_id
        if settings.icon_asset_mode == "asset_key" and target_cid:
            uploaded = await asyncio.to_thread(
                self._fetch_app_asset_names, target_cid
            )
            if asset_key in uploaded:
                return asset_key

        # Tier 2: Custom hosted monochrome PNG (e.g., repo raw URL)
        if hosted_url:
            if await asyncio.to_thread(self._check_url_ok, hosted_url):
                return hosted_url

        # Tier 3: Guaranteed live public PNG fallback so icons NEVER disappear
        return PUBLIC_FALLBACK_ICON_URLS.get(slug) or PUBLIC_FALLBACK_ICON_URLS["linux"]


class PresenceManager:
    """Coordinates active Steam game state with Discord Rich Presence over Local IPC."""

    def __init__(
        self,
        ipc_client: DiscordIPCClient,
        identity: SystemIdentity,
        artwork_resolver: Optional[GameArtworkResolver] = None,
        icon_resolver: Optional[PlatformIconResolver] = None,
        catalog: Optional[DiscordAppCatalog] = None,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.ipc = ipc_client
        self.identity = identity
        self.artwork = artwork_resolver or GameArtworkResolver()
        self.icons = icon_resolver or PlatformIconResolver(
            probe_network=self.artwork.probe_urls, logger=logger
        )
        self.catalog = catalog
        self.logger = logger or logging.getLogger("ddi.presence")

        self._current_game: Optional[GameSession] = None
        self._last_payload: Optional[Dict[str, Any]] = None
        self._last_discord_assets: Optional[Dict[str, Any]] = None
        self._last_sync_ok: bool = False
        self._last_error: Optional[str] = None
        self._active_client_id: str = ipc_client.client_id or OFFICIAL_STEAM_APP_ID
        self._client_id_source: str = "catalog_steam_fallback"
        self._session_mode: str = "gaming"
        self._current_activity: Optional[str] = None
        self._sync_lock = asyncio.Lock()

    def set_session_mode(self, mode: str) -> None:
        if mode in ("gaming", "desktop", "unknown"):
            self._session_mode = mode

    def set_activity_text(self, activity_text: Optional[str]) -> None:
        cleaned = (activity_text or "").strip()
        self._current_activity = cleaned[:128] if cleaned else None

    @property
    def current_activity(self) -> Optional[str]:
        return self._current_activity

    @property
    def current_game(self) -> Optional[GameSession]:
        return self._current_game

    @property
    def last_sync_ok(self) -> bool:
        return self._last_sync_ok

    @property
    def last_payload(self) -> Optional[Dict[str, Any]]:
        return self._last_payload

    def build_activity_payload(
        self,
        game: GameSession,
        settings: PluginSettings,
        resolved_game_image: Optional[str],
        resolved_small_image: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Construct the exact Discord SET_ACTIVITY payload without repeating the
        application title or distro label.
        """
        app_name_matches_title = self._client_id_source in (
            "catalog_steam_sku",
            "catalog_title",
            "catalog_steam_sku_fallback",
            "catalog_title_fallback",
        )
        details, state = format_presence_texts(
            game_title=game.title,
            mode=settings.presence_mode,
            identity=self.identity,
            preposition=settings.presence_preposition,
            app_name_matches_title=app_name_matches_title,
            session_mode=self._session_mode,
            activity_text=self._current_activity,
        )

        activity: Dict[str, Any] = {
            "type": 0,
        }
        if details:
            activity["details"] = details
        # Promote details in member list only when using the generic fallback Client ID
        # (when matched by official catalog, Discord already displays the real app title)
        if not app_name_matches_title and details:
            activity["status_display_type"] = 2
        if state:
            activity["state"] = state

        if settings.show_elapsed_time and game.started_at > 0:
            activity["timestamps"] = {"start": game.started_at}

        assets: Dict[str, str] = {}
        if settings.show_game_icon:
            if resolved_game_image:
                assets["large_image"] = resolved_game_image
            else:
                assets["large_image"] = PUBLIC_FALLBACK_ICON_URLS["project-gamepad"]
            assets["large_text"] = sanitize_discord_text(game.title, max_len=128)

        if settings.show_platform_icon:
            badge_label, default_small_image, _ = resolve_platform_badge(
                mode=settings.presence_mode,
                identity=self.identity,
                icon_asset_mode=settings.icon_asset_mode,
                icon_base_url=settings.icon_base_url,
            )
            chosen_small = resolved_small_image or default_small_image
            if badge_label and chosen_small:
                assets["small_image"] = chosen_small
                assets["small_text"] = sanitize_discord_text(badge_label, max_len=128)

        if assets:
            activity["assets"] = assets

        return activity

    def _visible_game(self, settings: PluginSettings) -> Optional[GameSession]:
        """
        Return the active game only if it is allowed to be reported/displayed.
        Steam apps marked as Private or Hidden are suppressed when
        `settings.hide_private_apps` is enabled (default True).
        """
        if self._current_game is None:
            return None
        if settings.hide_private_apps and self._current_game.is_private:
            return None
        return self._current_game

    def preview(self, settings: PluginSettings) -> Dict[str, Any]:
        """Return a live UI preview of the active app or Home Menu when idle."""
        visible_game = self._visible_game(settings)
        is_home_menu = visible_game is None
        home_title = "Home Menu" if settings.presence_preposition == "on" else "Menú de inicio"
        active_app = visible_game or GameSession(
            app_id="",
            title=home_title,
            is_steam_game=False,
            started_at=0,
        )
        details, state = format_presence_texts(
            game_title=active_app.title,
            mode=settings.presence_mode,
            identity=self.identity,
            preposition=settings.presence_preposition,
        )
        badge_label, small_image, badge_slug = resolve_platform_badge(
            mode=settings.presence_mode,
            identity=self.identity,
            icon_asset_mode=settings.icon_asset_mode,
            icon_base_url=settings.icon_base_url,
        )
        prefix = "Ejecutando" if settings.presence_preposition == "en" else "Running"
        headline = home_title if is_home_menu else f"{prefix} {details}"
        return {
            "is_sample": is_home_menu,
            "is_home_menu": is_home_menu,
            "headline": headline,
            "details": details,
            "state": state,
            "game_title": active_app.title,
            "app_id": active_app.app_id,
            "platform_label": badge_label,
            "platform_icon_slug": badge_slug,
            "small_image": small_image,
        }

    async def set_game(
        self,
        app_id: str,
        title: str,
        is_steam_game: bool,
        settings: PluginSettings,
        explicit_icon_url: Optional[str] = None,
        source: str = "steam_ui",
        is_private: bool = False,
    ) -> bool:
        app_id_str = str(app_id).strip()
        clean_title = (title or "").strip()
        if not app_id_str or not clean_title:
            return await self.clear_game(settings)

        # Preserve start timestamp if the same game is still running
        if self._current_game and self._current_game.app_id == app_id_str:
            started_at = self._current_game.started_at
            existing_icon = self._current_game.icon_url
            existing_local_icon = self._current_game.local_icon_url
        else:
            started_at = int(time.time())
            existing_icon = None
            existing_local_icon = None

        # Separate local Steam CEF custom grid URLs (for QAM capsule) from public HTTPS URLs (for Discord)
        local_icon_url = existing_local_icon
        public_explicit_url: Optional[str] = None
        if explicit_icon_url:
            if is_safe_public_https_url(explicit_icon_url):
                public_explicit_url = explicit_icon_url
            elif explicit_icon_url.startswith(
                ("https://steamloopback.host/", "/customimages/", "/assets/")
            ):
                local_icon_url = explicit_icon_url

        icon_url = public_explicit_url or existing_icon
        # Avoid outbound artwork lookups while the app is suppressed as private/hidden
        if not icon_url and settings.show_game_icon and not (is_private and settings.hide_private_apps):
            # For Non-Steam apps, prefer Discord's official detectable icon hash first,
            # then fall back to Steam Store public search / optional SteamGridDB.
            if not is_steam_game and self.catalog is not None:
                matched_cid, matched_src = await self.catalog.resolve_for_game(
                    app_id_str, clean_title
                )
                if matched_src in ("catalog_steam_sku", "catalog_title"):
                    icon_url = self.catalog.resolve_icon_url(matched_cid)

            if not icon_url:
                icon_url = await self.artwork.resolve(
                    app_id=app_id_str,
                    title=clean_title,
                    is_steam_game=is_steam_game,
                    steamgriddb_api_key=settings.steamgriddb_api_key,
                )

            if not icon_url and self.catalog is not None:
                matched_cid, matched_src = await self.catalog.resolve_for_game(
                    app_id_str, clean_title
                )
                if matched_src in ("catalog_steam_sku", "catalog_title"):
                    icon_url = self.catalog.resolve_icon_url(matched_cid)

        self._current_game = GameSession(
            app_id=app_id_str,
            title=clean_title,
            is_steam_game=is_steam_game,
            started_at=started_at,
            icon_url=icon_url,
            local_icon_url=local_icon_url,
            source=source,
            is_private=bool(is_private),
        )
        return await self.sync(settings)

    async def _resolve_target_client_id(
        self, settings: PluginSettings, game: Optional[GameSession], force_primary: bool = False
    ) -> Tuple[str, str]:
        """
        Primary mode (zero config): resolve game to Discord's official detectable
        Application ID (by Steam AppID, title, or official Steam fallback).
        Secondary mode (optional): use user's custom Client ID when enabled.
        """
        if (
            not force_primary
            and settings.use_custom_client_id
            and settings.discord_client_id
            and settings.discord_client_id.isdigit()
        ):
            return (settings.discord_client_id, "custom_client_id")

        if self.catalog is not None:
            if game is not None:
                return await self.catalog.resolve_for_game(game.app_id, game.title)
            return (self.catalog.idle_client_id, "catalog_steam_fallback")

        # Unit-test mode without catalog: preserve explicit client_id or official Steam ID
        cid = settings.discord_client_id or self.ipc.client_id or OFFICIAL_STEAM_APP_ID
        return (cid, "default")

    async def ensure_connected(self, settings: PluginSettings) -> bool:
        """Proactively establish Discord IPC handshake even before a game launches."""
        async with self._sync_lock:
            if not settings.presence_enabled:
                return False
            visible_game = self._visible_game(settings)
            target_cid, source = await self._resolve_target_client_id(
                settings, visible_game
            )
            if self.ipc.update_config(target_cid, settings.custom_ipc_socket_path):
                await self.ipc.close()
            self._active_client_id = target_cid
            self._client_id_source = source
            if self.ipc.connected:
                return True
            ok = await self.ipc.connect()
            if not ok and source == "custom_client_id":
                # Secondary custom Client ID failed (deleted/invalid/rejected) ->
                # automatically fall back to Primary Official Discord Catalog!
                fb_cid, fb_source = await self._resolve_target_client_id(
                    settings, self._current_game, force_primary=True
                )
                self.ipc.update_config(fb_cid, settings.custom_ipc_socket_path)
                ok = await self.ipc.connect()
                if ok:
                    self._active_client_id = fb_cid
                    self._client_id_source = f"{fb_source}_fallback"
                    self._last_error = (
                        "Tu Client ID personalizado fue rechazado por Discord; "
                        "usando catálogo oficial de Discord automáticamente."
                    )
                    return True
            if not ok:
                self._last_error = self.ipc.last_error
            else:
                self._last_error = None
            return ok

    async def _send_with_schema_fallback(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Send SET_ACTIVITY; if a Discord build rejects newer fields like
        `status_display_type`, gracefully retry without it so Rich Presence still works.
        """
        try:
            return await self.ipc.set_activity(payload)
        except DiscordIPCError as exc:
            msg = str(exc).lower()
            if "status_display_type" in payload and (
                "status_display_type" in msg
                or "invalid" in msg
                or "child" in msg
                or "schema" in msg
            ):
                fallback = dict(payload)
                fallback.pop("status_display_type", None)
                if not self.ipc.connected:
                    await self.ipc.connect()
                self.logger.warning(
                    "Discord rejected status_display_type; retrying compatible payload."
                )
                return await self.ipc.set_activity(fallback)
            raise

    async def clear_game(self, settings: Optional[PluginSettings] = None) -> bool:
        self._current_game = None
        self._last_payload = None
        async with self._sync_lock:
            if not self.ipc.connected:
                self._last_sync_ok = True
                return True
            try:
                await self.ipc.set_activity(None)
                self._last_sync_ok = True
                self._last_error = None
                return True
            except DiscordIPCError as exc:
                self._last_sync_ok = False
                self._last_error = str(exc)
                return False

    async def refresh_current_game_artwork(self, settings: PluginSettings) -> None:
        """Re-resolve game artwork if it was previously cached while offline."""
        cur = self._current_game
        if cur is None or not settings.show_game_icon:
            return
        if self.artwork.is_unverified(cur.app_id, cur.title, cur.is_steam_game):
            self.artwork.clear_unverified()
            new_url = await self.artwork.resolve(
                app_id=cur.app_id,
                title=cur.title,
                is_steam_game=cur.is_steam_game,
                steamgriddb_api_key=settings.steamgriddb_api_key,
            )
            if new_url:
                cur.icon_url = new_url

    async def sync(self, settings: PluginSettings) -> bool:
        """Push current game presence (or clear it if disabled) to Discord IPC."""
        async with self._sync_lock:
            if not settings.presence_enabled:
                self._last_payload = None
                if self.ipc.connected:
                    try:
                        await self.ipc.set_activity(None)
                    except DiscordIPCError:
                        pass
                self._last_sync_ok = True
                self._last_error = None
                return True

            visible_game = self._visible_game(settings)
            if visible_game is None:
                if settings.report_home_menu:
                    home_title = (
                        "Home Menu" if settings.presence_preposition == "on" else "Menú de inicio"
                    )
                    home_session = GameSession(
                        app_id="",
                        title=home_title,
                        is_steam_game=False,
                        started_at=0,
                        icon_url=PUBLIC_FALLBACK_ICON_URLS["project-gamepad"],
                        source="home_menu",
                    )
                    target_cid, cid_source = await self._resolve_target_client_id(
                        settings, None
                    )
                    if self.ipc.update_config(target_cid, settings.custom_ipc_socket_path):
                        await self.ipc.close()
                    self._active_client_id = target_cid
                    self._client_id_source = cid_source
                    if not self.ipc.connected and not await self.ipc.connect():
                        self._last_sync_ok = False
                        self._last_error = self.ipc.last_error
                        return False
                    _, _, badge_slug = resolve_platform_badge(
                        mode=settings.presence_mode,
                        identity=self.identity,
                        icon_asset_mode=settings.icon_asset_mode,
                        icon_base_url=settings.icon_base_url,
                    )
                    resolved_small = (
                        await self.icons.resolve_small_image(
                            badge_slug, settings, active_client_id=self._active_client_id
                        )
                        if settings.show_platform_icon and badge_slug
                        else None
                    )
                    payload = self.build_activity_payload(
                        home_session,
                        settings,
                        PUBLIC_FALLBACK_ICON_URLS["project-gamepad"],
                        resolved_small_image=resolved_small,
                    )
                    self._last_payload = payload
                    try:
                        resp = await self._send_with_schema_fallback(payload)
                        self._last_discord_assets = (
                            resp.get("data", {}).get("assets")
                            if isinstance(resp, dict) and isinstance(resp.get("data"), dict)
                            else None
                        )
                        self._last_sync_ok = True
                        self._last_error = None
                        return True
                    except DiscordIPCError as exc:
                        self._last_sync_ok = False
                        self._last_error = str(exc)
                        return False

                if self.ipc.connected:
                    try:
                        await self.ipc.set_activity(None)
                    except DiscordIPCError:
                        pass
                self._last_payload = None
                self._last_sync_ok = True
                self._last_error = None
                return True

            target_cid, cid_source = await self._resolve_target_client_id(
                settings, visible_game
            )
            if self.ipc.update_config(target_cid, settings.custom_ipc_socket_path):
                # Clear activity on previous game's App ID before switching IPC handshake
                if self.ipc.connected:
                    try:
                        await self.ipc.set_activity(None)
                    except DiscordIPCError:
                        pass
                await self.ipc.close()

            self._active_client_id = target_cid
            self._client_id_source = cid_source
            fallback_warning: Optional[str] = None

            if not self.ipc.connected:
                connected = await self.ipc.connect()
                if not connected and cid_source == "custom_client_id":
                    # Automatic fallback from deleted/invalid custom Client ID to official catalog
                    fb_cid, fb_source = await self._resolve_target_client_id(
                        settings, visible_game, force_primary=True
                    )
                    self.ipc.update_config(fb_cid, settings.custom_ipc_socket_path)
                    connected = await self.ipc.connect()
                    if connected:
                        self._active_client_id = fb_cid
                        self._client_id_source = f"{fb_source}_fallback"
                        fallback_warning = (
                            "Tu Client ID personalizado fue rechazado por Discord; "
                            "usando catálogo oficial de Discord automáticamente."
                        )
                if not connected:
                    self._last_sync_ok = False
                    self._last_error = self.ipc.last_error
                    return False

            _, _, badge_slug = resolve_platform_badge(
                mode=settings.presence_mode,
                identity=self.identity,
                icon_asset_mode=settings.icon_asset_mode,
                icon_base_url=settings.icon_base_url,
            )
            resolved_small = (
                await self.icons.resolve_small_image(
                    badge_slug, settings, active_client_id=self._active_client_id
                )
                if settings.show_platform_icon and badge_slug
                else None
            )

            payload = self.build_activity_payload(
                visible_game,
                settings,
                visible_game.icon_url,
                resolved_small_image=resolved_small,
            )
            self._last_payload = payload
            try:
                resp = await self._send_with_schema_fallback(payload)
                resp_assets = (
                    resp.get("data", {}).get("assets")
                    if isinstance(resp, dict) and isinstance(resp.get("data"), dict)
                    else None
                )
                self._last_discord_assets = resp_assets
                self.logger.info(
                    "SET_ACTIVITY ok (cid=%s, src=%s, sent_small=%s, discord_assets=%s)",
                    self._active_client_id,
                    self._client_id_source,
                    payload.get("assets", {}).get("small_image"),
                    resp_assets,
                )
                self._last_sync_ok = True
                self._last_error = fallback_warning
                return True
            except DiscordIPCError as exc:
                self._last_sync_ok = False
                self._last_error = str(exc)
                # One immediate retry in case Discord restarted its IPC pipe
                if await self.ipc.connect():
                    try:
                        resp = await self._send_with_schema_fallback(payload)
                        resp_assets = (
                            resp.get("data", {}).get("assets")
                            if isinstance(resp, dict) and isinstance(resp.get("data"), dict)
                            else None
                        )
                        self._last_discord_assets = resp_assets
                        self.logger.info(
                            "SET_ACTIVITY retry ok (cid=%s, sent_small=%s, discord_assets=%s)",
                            self._active_client_id,
                            payload.get("assets", {}).get("small_image"),
                            resp_assets,
                        )
                        self._last_sync_ok = True
                        self._last_error = fallback_warning
                        return True
                    except DiscordIPCError as retry_exc:
                        self._last_error = str(retry_exc)
                return False

    def get_status(self, settings: PluginSettings) -> Dict[str, Any]:
        user_info = self.ipc.user_info if isinstance(self.ipc.user_info, dict) else None
        username = user_info.get("username") if user_info else None
        display_name = (user_info.get("global_name") or username) if user_info else None
        discord_logged_in = bool(self.ipc.connected and (username or display_name))
        visible_game = self._visible_game(settings)
        return {
            "enabled": settings.presence_enabled,
            "needs_client_id": False,
            "using_custom_client_id": bool(
                settings.use_custom_client_id and settings.discord_client_id
            ),
            "active_client_id": self._active_client_id,
            "client_id_source": self._client_id_source,
            "ipc_connected": self.ipc.connected,
            "ipc_socket": self.ipc.socket_path,
            "discord_logged_in": discord_logged_in,
            "discord_user": username,
            "discord_display_name": display_name,
            "discord_avatar_url": build_discord_avatar_url(user_info) if discord_logged_in else None,
            "current_game": visible_game.to_dict() if visible_game else None,
            "current_activity": self._current_activity,
            "last_discord_assets": self._last_discord_assets,
            "last_sync_ok": self._last_sync_ok,
            "last_error": self._last_error or self.ipc.last_error,
            "preview": self.preview(settings),
        }
