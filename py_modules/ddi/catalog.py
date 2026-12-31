"""
Zero-config Discord official Detectable Applications catalog resolver.

Uses Discord's public, unauthenticated `/api/v10/applications/detectable`
catalog (cached compactly on disk for 7 days) so Steam, Non-Steam, and emulated
games resolve to Discord's own official Application IDs and official cover art
(`cover_image_hash` / `icon_hash`) with ZERO setup required by the user.

For apps not present in Discord's catalog (and for Home Menu), falls back to
the project's public Discord Application (`Decky Integration`, ID
`1588317358739558512`) instead of third-party indie apps.
"""

from __future__ import annotations

import asyncio
import gzip
import io
import json
import logging
import os
import re
import tempfile
import time
import urllib.request
from typing import Any, Dict, List, Optional, Set, Tuple

from .tls import build_verified_ssl_context


DETECTABLE_API_URL = "https://discord.com/api/v10/applications/detectable"
# Official public project Discord Application ("Decky Integration") used ONLY
# when a running app is absent from Discord's 25,000+ detectable catalog or
# when reporting Home Menu. Public Application ID only — no secrets/tokens.
DEFAULT_FALLBACK_APP_ID = "1588317358739558512"
# Backwards-compatible alias kept for existing imports/tests.
OFFICIAL_STEAM_APP_ID = DEFAULT_FALLBACK_APP_ID

CACHE_TTL_SECONDS = 7 * 24 * 3600  # 7 days
FAILURE_RETRY_COOLDOWN_SECONDS = 300  # 5 min offline backoff
MAX_COMPRESSED_BYTES = 16 * 1024 * 1024  # 16 MiB download ceiling
MAX_DECOMPRESSED_BYTES = 32 * 1024 * 1024  # 32 MiB anti-gzip-bomb ceiling
CACHE_SCHEMA_VERSION = 3

_RE_BRACKETS = re.compile(r"\s*[\(\[\{][^\)\]\}]*[\)\]\}]\s*")
_ROMAN_TO_ARABIC = {
    "ii": "2",
    "iii": "3",
    "iv": "4",
    "v": "5",
    "vi": "6",
    "vii": "7",
    "viii": "8",
    "ix": "9",
    "x": "10",
}


def normalize_game_title(title: str) -> str:
    """Normalize game titles for lookup (strips ®, ™, ©, punctuation, extra spaces)."""
    text = (title or "").strip().lower()
    for ch in ("®", "™", "©"):
        text = text.replace(ch, "")
    text = text.replace("’", "'").replace("‘", "'")
    text = re.sub(r"[^a-z0-9\s]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _strip_brackets_and_tags(raw_title: str) -> str:
    """Remove parenthetical/bracketed tags like `(Wii U)`, `[Cemu]`, `(USA)`."""
    return _RE_BRACKETS.sub(" ", raw_title or "").strip()


def _strip_demo_suffix(norm_title: str) -> str:
    """Strip common launcher prefixes and emulator/edition/demo suffixes."""
    cleaned = norm_title
    for prefix in (
        "heroic ",
        "lutris ",
        "bottles ",
        "epic ",
        "gog ",
        "cemu ",
        "yuzu ",
        "ryujinx ",
        "dolphin ",
        "retroarch ",
    ):
        if cleaned.startswith(prefix) and len(cleaned) > len(prefix) + 2:
            cleaned = cleaned[len(prefix) :].strip()

    suffixes = (
        " game of the year edition",
        " game of the year",
        " definitive edition",
        " enhanced edition",
        " complete edition",
        " ultimate edition",
        " directors cut",
        " director s cut",
        " steam edition",
        " remastered",
        " anniversary edition",
        " deluxe edition",
        " special edition",
        " gold edition",
        " goty",
        " hd",
        " demo",
        " trial",
        " prologue",
        " playtest",
        " beta",
        " launcher",
        " epic games",
        " epic",
        " gog",
        " heroic",
        " lutris",
        " non steam",
        " battle net",
        " ubisoft connect",
        " ea app",
        " wii u",
        " wiiu",
        " switch",
        " nintendo switch",
        " cemu",
        " yuzu",
        " ryujinx",
        " dolphin",
        " pcsx2",
        " rpcs3",
        " retroarch",
        " usa",
        " eur",
        " jpn",
    )
    changed = True
    while changed:
        changed = False
        for suffix in suffixes:
            if cleaned.endswith(suffix) and len(cleaned) > len(suffix) + 1:
                cleaned = cleaned[: -len(suffix)].strip()
                changed = True
    return cleaned


def _roman_numeral_variant(norm_title: str) -> str:
    tokens = norm_title.split()
    converted = [_ROMAN_TO_ARABIC.get(tok, tok) for tok in tokens]
    return " ".join(converted)


class DiscordAppCatalog:
    """
    Resolves Steam AppIDs and game titles to Discord's official detectable
    Application IDs and cover art without requiring any user-created Client ID.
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
        self._exact_name_map: Dict[str, str] = {}
        self._name_map: Dict[str, str] = {}
        self._icon_map: Dict[str, str] = {}
        self._steam_fallback_id: str = DEFAULT_FALLBACK_APP_ID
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
            self._exact_name_map = dict(data.get("exact_names") or {})
            self._name_map = dict(data.get("names") or {})
            self._icon_map = dict(data.get("icons") or {})
            self._steam_fallback_id = DEFAULT_FALLBACK_APP_ID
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
                "exact_names": self._exact_name_map,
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
        ambiguous_steam: Set[str] = set()
        exact_names: Dict[str, str] = {}
        names: Dict[str, str] = {}
        ambiguous_names: Set[str] = set()
        icons: Dict[str, str] = {}

        def _claim(
            target: Dict[str, str], contested: Set[str], key: str, aid: str
        ) -> None:
            if not key:
                return
            if key in target:
                if target[key] != aid:
                    contested.add(key)
                return
            target[key] = aid

        for entry in raw_apps:
            if not isinstance(entry, dict):
                continue
            app_id = str(entry.get("id") or "").strip()
            if not app_id.isdigit():
                continue

            # Discord's detectable API exposes `cover_image_hash` (preferred full
            # game cover) and `icon_hash` (square app icon), plus legacy `icon`.
            for hash_key in ("cover_image_hash", "icon_hash", "icon"):
                candidate = str(entry.get(hash_key) or "").strip()
                if candidate and re.fullmatch(r"[A-Za-z0-9_-]{8,64}", candidate):
                    icons[app_id] = candidate
                    break

            name = (entry.get("name") or "").strip()
            if name and name not in exact_names:
                exact_names[name] = app_id

            norm = normalize_game_title(name)
            _claim(names, ambiguous_names, norm, app_id)

            for alias in entry.get("aliases") or []:
                anorm = normalize_game_title(str(alias))
                _claim(names, ambiguous_names, anorm, app_id)

            # third_party_skus can occasionally be a bare dict instead of a list
            raw_skus: Any = entry.get("third_party_skus")
            sku_list: List[Any] = (
                [raw_skus]
                if isinstance(raw_skus, dict)
                else (raw_skus if isinstance(raw_skus, list) else [])
            )
            for sku in sku_list:
                if not isinstance(sku, dict):
                    continue
                if str(sku.get("distributor") or "").lower() == "steam":
                    sid = str(sku.get("id") or "").strip()
                    if sid.isdigit():
                        _claim(steam_ids, ambiguous_steam, sid, app_id)

        # Drop ambiguous collisions so we never misreport a wrong game
        for key in ambiguous_steam:
            steam_ids.pop(key, None)
        for key in ambiguous_names:
            names.pop(key, None)

        self._steam_id_map = steam_ids
        self._exact_name_map = exact_names
        self._name_map = names
        self._icon_map = icons
        self._steam_fallback_id = DEFAULT_FALLBACK_APP_ID
        self._loaded_at = time.time()

    def _fetch_sync(self) -> bool:
        req = urllib.request.Request(
            DETECTABLE_API_URL,
            headers={
                "User-Agent": "DeckyDiscordIntegration/1.3.2",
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
                    with gzip.GzipFile(fileobj=io.BytesIO(raw_bytes)) as gz:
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
                "Synced Discord official catalog (%d Steam SKUs, %d titles, %d covers)",
                len(self._steam_id_map),
                len(self._name_map),
                len(self._icon_map),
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
        """Project public Discord App ID used for idle IPC health checks & fallback."""
        self._load_disk_cache()
        return self._steam_fallback_id

    def resolve_icon_url(self, discord_app_id: str) -> Optional[str]:
        """
        Return the official public Discord CDN cover/icon URL for a catalog-matched
        application (works for Steam, Non-Steam, and emulated titles with zero API keys).
        """
        self._load_disk_cache()
        icon_hash = self._icon_map.get(str(discord_app_id or "").strip())
        if not icon_hash:
            return None
        return f"https://cdn.discordapp.com/app-icons/{discord_app_id}/{icon_hash}.png?size=512"

    def _candidate_normalized_keys(self, title: str) -> List[str]:
        """Generate ordered high-precision lookup variants for a game title."""
        variants: List[str] = []
        seen: Set[str] = set()

        def _add(val: str) -> None:
            if val and val not in seen:
                seen.add(val)
                variants.append(val)

        raw = (title or "").strip()
        norm_full = normalize_game_title(raw)
        _add(norm_full)

        # Strip bracketed/parenthetical tags: `(Wii U)`, `[Cemu]`, `(USA)`, etc.
        no_brackets = _strip_brackets_and_tags(raw)
        norm_nb = normalize_game_title(no_brackets)
        _add(norm_nb)

        # Strip launcher prefixes and emulator/edition/demo suffixes
        for base in (norm_nb, norm_full):
            stripped = _strip_demo_suffix(base)
            _add(stripped)
            _add(_roman_numeral_variant(stripped))
            if stripped.startswith("the ") and len(stripped) > 6:
                _add(stripped[4:].strip())
            elif stripped and not stripped.startswith("the "):
                _add(f"the {stripped}")
                if stripped.startswith("zelda "):
                    _add(f"the legend of {stripped}")

        return variants

    async def resolve_for_game(
        self, steam_app_id: str, title: str
    ) -> Tuple[str, str]:
        """
        Return (discord_application_id, match_source) where match_source is
        'catalog_steam_sku' | 'catalog_title' | 'catalog_steam_fallback'.
        """
        await self.ensure_loaded()

        # 1. Most reliable: exact Steam AppID SKU match
        sid = str(steam_app_id or "").strip()
        if sid and sid in self._steam_id_map:
            return (self._steam_id_map[sid], "catalog_steam_sku")

        # 2. Exact display name match
        raw_title = (title or "").strip()
        if raw_title and raw_title in self._exact_name_map:
            return (self._exact_name_map[raw_title], "catalog_title")

        # 3. Normalized + bracket/emulator/edition-stripped variants
        for candidate in self._candidate_normalized_keys(raw_title):
            if candidate in self._name_map:
                return (self._name_map[candidate], "catalog_title")

        return (self._steam_fallback_id, "catalog_steam_fallback")
