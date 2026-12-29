"""
Backend native Steam game detector (zero external dependencies).

Provides a bulletproof fallback alongside the Decky frontend SteamUI tracker by
inspecting `/proc/<pid>/environ` for `SteamAppId` and resolving game titles from
Steam's `libraryfolders.vdf` + `appmanifest_<appid>.acf` across internal storage
and microSD cards on both SteamOS and Bazzite.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
import re
import time
from typing import Dict, List, Optional, Set, Tuple

MAX_TITLE_CACHE_ENTRIES = 256
LIBRARY_CACHE_TTL_SEC = 60.0


# Steam runtime/compatibility tool AppIDs that should never be reported as a game
IGNORED_STEAM_TOOL_APPIDS: Set[str] = {
    "0",
    "7",          # Steam Client
    "228980",     # Steamworks Common Redistributables
    "1070560",    # Steam Linux Runtime 1.0 (scout)
    "1391110",    # Steam Linux Runtime 2.0 (soldier)
    "1628350",    # Steam Linux Runtime 3.0 (sniper)
    "1826330",    # Steam Linux Runtime (sniper/variant)
    "4183110",    # Steam Linux Runtime 4.0
    "961940",     # Proton 3.16
    "1054830",    # Proton 4.2
    "1113280",    # Proton 4.11
    "1245040",    # Proton 5.0
    "1420170",    # Proton 5.13
    "1580130",    # Proton 6.3
    "1887720",    # Proton 7.0
    "2348590",    # Proton 8.0
    "2805730",    # Proton 9.0
    "3658110",    # Proton 10.0
    "4628710",    # Proton 11.0
    "1493710",    # Proton Experimental
    "2180100",    # Proton Hotfix
    "2230260",    # Proton Next
    "3086180",    # Proton Voice Files
}

# Companion utility apps (e.g. frame gen / overlays) deprioritized behind real games
LOW_PRIORITY_UTILITY_APPIDS: Set[str] = {
    "993090",     # Lossless Scaling
}

IGNORED_NAME_PREFIXES = (
    "proton ",
    "steam linux runtime",
    "steamworks common redistributables",
)

IGNORED_CMDLINE_TOKENS = (
    "steamwebhelper",
    "steam-runtime-launcher",
    "fossilize_replay",
    "gamescope-session",
    "plugin_loader",
    "wineserver",
)


@dataclass(frozen=True)
class DetectedSteamGame:
    app_id: str
    title: str
    is_steam_game: bool = True


def parse_library_folders_vdf(content: str) -> List[str]:
    """Extract all Steam library root paths from libraryfolders.vdf."""
    paths: List[str] = []
    seen: Set[str] = set()
    for match in re.finditer(r'"path"\s+"([^"]+)"', content):
        raw_path = match.group(1).replace("\\\\", "\\").strip()
        if raw_path and raw_path not in seen:
            seen.add(raw_path)
            paths.append(raw_path)
    return paths


def parse_appmanifest_name(content: str) -> Optional[str]:
    """Extract the game display name from an appmanifest_<appid>.acf file."""
    match = re.search(r'"name"\s+"([^"]+)"', content)
    if not match:
        return None
    name = match.group(1).strip()
    return name or None


class SteamProcessDetector:
    """Detects active Steam games directly from Linux /proc and local Steam manifests."""

    def __init__(
        self,
        user_home: Optional[str] = None,
        proc_root: str = "/proc",
    ) -> None:
        self.user_home = user_home or os.path.expanduser("~")
        self.proc_root = proc_root
        self._title_cache: Dict[str, str] = {}
        self._libs_cache: Optional[List[str]] = None
        self._libs_cache_ts: float = 0.0

    def detect_steam_logged_in(self) -> Optional[bool]:
        """
        Inspect Steam's local non-sensitive `config/loginusers.vdf` metadata to
        check whether a Steam account has an active most-recent session.
        Returns True/False when VDF exists, or None if Steam config is absent.
        """
        candidates = (
            os.path.join(self.user_home, ".local", "share", "Steam", "config", "loginusers.vdf"),
            os.path.join(self.user_home, ".steam", "steam", "config", "loginusers.vdf"),
            os.path.join(
                self.user_home,
                ".var",
                "app",
                "com.valvesoftware.Steam",
                ".local",
                "share",
                "Steam",
                "config",
                "loginusers.vdf",
            ),
        )
        for path in candidates:
            if not os.path.isfile(path):
                continue
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    content = fh.read()
                if re.search(r'"MostRecent"\s+"1"', content, flags=re.IGNORECASE):
                    return True
                return False
            except OSError:
                continue
        return None

    def _steam_library_dirs(self) -> List[str]:
        now = time.monotonic()
        if (
            self._libs_cache is not None
            and (now - self._libs_cache_ts) < LIBRARY_CACHE_TTL_SEC
        ):
            return list(self._libs_cache)

        candidates = [
            os.path.join(self.user_home, ".local", "share", "Steam"),
            os.path.join(self.user_home, ".steam", "steam"),
            os.path.join(self.user_home, ".steam", "root"),
            os.path.join(self.user_home, ".var", "app", "com.valvesoftware.Steam", ".local", "share", "Steam"),
        ]
        libraries: List[str] = []
        seen: Set[str] = set()

        def _add_lib(root: str) -> None:
            steamapps = os.path.join(root, "steamapps")
            if os.path.isdir(steamapps) and steamapps not in seen:
                seen.add(steamapps)
                libraries.append(steamapps)

        for root in candidates:
            _add_lib(root)
            vdf_path = os.path.join(root, "steamapps", "libraryfolders.vdf")
            if os.path.isfile(vdf_path):
                try:
                    with open(vdf_path, "r", encoding="utf-8", errors="replace") as fh:
                        for lib_root in parse_library_folders_vdf(fh.read()):
                            _add_lib(lib_root)
                except OSError:
                    pass
        self._libs_cache = libraries
        self._libs_cache_ts = now
        return list(libraries)

    def resolve_title_from_manifests(self, app_id: str) -> Optional[str]:
        if app_id in self._title_cache:
            return self._title_cache[app_id]

        manifest_name = f"appmanifest_{app_id}.acf"
        for steamapps in self._steam_library_dirs():
            path = os.path.join(steamapps, manifest_name)
            if os.path.isfile(path):
                try:
                    with open(path, "r", encoding="utf-8", errors="replace") as fh:
                        name = parse_appmanifest_name(fh.read())
                    if name:
                        if len(self._title_cache) >= MAX_TITLE_CACHE_ENTRIES:
                            self._title_cache.pop(next(iter(self._title_cache)))
                        self._title_cache[app_id] = name
                        return name
                except OSError:
                    continue
        return None

    def detect_running_game(self) -> Optional[DetectedSteamGame]:
        """Single-pass scan of /proc for SteamAppId environ and SteamLaunch reaper."""
        if not os.path.isdir(self.proc_root):
            return None

        counts: Dict[str, int] = {}
        for entry in os.listdir(self.proc_root):
            if not entry.isdigit():
                continue
            proc_dir = os.path.join(self.proc_root, entry)

            # Read cmdline once per PID (used for both reaper detection & noise filtering)
            try:
                with open(os.path.join(proc_dir, "cmdline"), "rb") as cfh:
                    raw_cmd = cfh.read()
            except OSError:
                continue
            if not raw_cmd:
                continue
            cmdline = raw_cmd.replace(b"\x00", b" ").decode("utf-8", errors="ignore")
            cmdline_low = cmdline.lower()

            # Signal 1: Steam's host `reaper SteamLaunch AppId=<id>` wrapper
            m_reaper = re.search(r"SteamLaunch\s+AppId=(\d+)", cmdline)
            if m_reaper:
                aid = m_reaper.group(1)
                if aid and aid not in IGNORED_STEAM_TOOL_APPIDS:
                    counts[aid] = counts.get(aid, 0) + 5
                continue

            if any(tok in cmdline_low for tok in IGNORED_CMDLINE_TOKENS):
                continue

            # Signal 2: Process environ carrying SteamAppId / SteamGameId
            try:
                with open(os.path.join(proc_dir, "environ"), "rb") as efh:
                    raw_env = efh.read()
            except OSError:
                continue
            if b"SteamAppId=" not in raw_env and b"SteamGameId=" not in raw_env:
                continue

            app_id = ""
            for item in raw_env.split(b"\x00"):
                if item.startswith(b"SteamAppId="):
                    val = item[11:].decode("utf-8", errors="ignore").strip()
                    if val.isdigit() and val != "0":
                        app_id = val
                        break
                elif not app_id and item.startswith(b"SteamGameId="):
                    val = item[12:].decode("utf-8", errors="ignore").strip()
                    if val.isdigit() and val != "0":
                        app_id = val

            if app_id and app_id not in IGNORED_STEAM_TOOL_APPIDS:
                counts[app_id] = counts.get(app_id, 0) + 1

        if not counts:
            return None

        # Prefer real games over companion utilities (like Lossless Scaling)
        ranked = sorted(
            counts.items(),
            key=lambda kv: (kv[0] in LOW_PRIORITY_UTILITY_APPIDS, -kv[1]),
        )
        for app_id, _ in ranked:
            title = self.resolve_title_from_manifests(app_id)
            if not title:
                continue
            if title.lower().startswith(IGNORED_NAME_PREFIXES):
                continue
            is_steam = app_id.isdigit() and 0 < int(app_id) < 2_000_000_000
            return DetectedSteamGame(app_id=app_id, title=title, is_steam_game=is_steam)

        return None
