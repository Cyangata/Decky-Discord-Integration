"""
Backend native Steam game detector (zero external dependencies).

Provides a bulletproof fallback alongside the Decky frontend SteamUI tracker by
inspecting `/proc/<pid>/environ` for `SteamAppId` and resolving game titles from
Steam's `libraryfolders.vdf` + `appmanifest_<appid>.acf` across internal storage
and microSD cards on both SteamOS and Bazzite.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
import re
import time
from typing import Dict, List, Optional, Set, Tuple

MAX_TITLE_CACHE_ENTRIES = 256
LIBRARY_CACHE_TTL_SEC = 60.0
HIDDEN_APPS_CACHE_TTL_SEC = 15.0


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
    "redengineerrorreporter",
    "crashreporter",
)

# Linux /proc/<pid>/stat states that represent non-running processes:
# T = stopped (SIGSTOP / PauseGames), t = tracing stop, Z = zombie, X/x = dead
INACTIVE_PROC_STATES = frozenset({"T", "t", "Z", "X", "x"})

# Parent process names that indicate a Steam `reaper` was orphaned after Steam exited
ORPHAN_PARENT_COMMS = frozenset({"systemd", "init"})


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


def parse_hidden_apps_from_cloud_storage(content: str) -> Set[str]:
    """
    Extract hidden Steam AppIDs from Steam's local
    `userdata/<uid>/config/cloudstorage/cloud-storage-namespace-1.json`
    under key `user-collections.hidden` (`added` minus `removed`).
    """
    hidden: Set[str] = set()
    try:
        data = json.loads(content)
    except (ValueError, TypeError):
        return hidden
    if not isinstance(data, list):
        return hidden
    for entry in data:
        if not isinstance(entry, list) or len(entry) < 2:
            continue
        if entry[0] != "user-collections.hidden":
            continue
        meta = entry[1]
        if not isinstance(meta, dict):
            continue
        raw_val = meta.get("value")
        if not isinstance(raw_val, str) or not raw_val:
            continue
        try:
            col = json.loads(raw_val)
        except (ValueError, TypeError):
            continue
        if not isinstance(col, dict):
            continue
        added = col.get("added") or []
        removed = {str(x) for x in (col.get("removed") or []) if str(x).isdigit()}
        if isinstance(added, list):
            for aid in added:
                s = str(aid).strip()
                if s.isdigit() and s not in removed:
                    hidden.add(s)
    return hidden


def parse_hidden_apps_from_sharedconfig(content: str) -> Set[str]:
    """
    Extract hidden Steam AppIDs from legacy `sharedconfig.vdf` entries where
    an app block contains `"Hidden" "1"`.
    """
    hidden: Set[str] = set()
    # Match `"<appid>" { ... "Hidden" "1" ... }` blocks safely without nested backtracking
    for match in re.finditer(r'"(\d+)"\s*\{([^{}]*)\}', content, flags=re.DOTALL):
        aid = match.group(1)
        body = match.group(2)
        if re.search(r'"Hidden"\s+"1"', body, flags=re.IGNORECASE):
            hidden.add(aid)
    return hidden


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
        self._hidden_cache: Set[str] = set()
        self._hidden_cache_ts: float = 0.0

    def _steam_userdata_dirs(self) -> List[str]:
        roots = (
            os.path.join(self.user_home, ".local", "share", "Steam", "userdata"),
            os.path.join(self.user_home, ".steam", "steam", "userdata"),
            os.path.join(
                self.user_home,
                ".var",
                "app",
                "com.valvesoftware.Steam",
                ".local",
                "share",
                "Steam",
                "userdata",
            ),
        )
        dirs: List[str] = []
        seen: Set[str] = set()
        for root in roots:
            if not os.path.isdir(root):
                continue
            real_root = os.path.realpath(root)
            if real_root in seen:
                continue
            seen.add(real_root)
            try:
                for entry in os.listdir(root):
                    if entry.isdigit():
                        uid_dir = os.path.join(root, entry)
                        if os.path.isdir(uid_dir):
                            dirs.append(uid_dir)
            except OSError:
                continue
        return dirs

    def load_hidden_app_ids(self, force_refresh: bool = False) -> Set[str]:
        """
        Read locally cached hidden Steam AppIDs from `cloud-storage-namespace-1.json`
        and legacy `sharedconfig.vdf` across all local Steam userdata profiles.
        """
        now = time.monotonic()
        if (
            not force_refresh
            and self._hidden_cache_ts > 0.0
            and (now - self._hidden_cache_ts) < HIDDEN_APPS_CACHE_TTL_SEC
        ):
            return set(self._hidden_cache)

        found: Set[str] = set()
        for uid_dir in self._steam_userdata_dirs():
            cloud_path = os.path.join(
                uid_dir, "config", "cloudstorage", "cloud-storage-namespace-1.json"
            )
            if os.path.isfile(cloud_path):
                try:
                    with open(cloud_path, "r", encoding="utf-8", errors="replace") as fh:
                        found.update(parse_hidden_apps_from_cloud_storage(fh.read()))
                except OSError:
                    pass

            shared_path = os.path.join(uid_dir, "7", "remote", "sharedconfig.vdf")
            if os.path.isfile(shared_path):
                try:
                    with open(shared_path, "r", encoding="utf-8", errors="replace") as fh:
                        found.update(parse_hidden_apps_from_sharedconfig(fh.read()))
                except OSError:
                    pass

        self._hidden_cache = found
        self._hidden_cache_ts = now
        return set(found)

    def is_app_hidden(self, app_id: str) -> bool:
        """Return True if `app_id` is marked hidden in local Steam userdata."""
        aid = str(app_id or "").strip()
        if not aid:
            return False
        return aid in self.load_hidden_app_ids()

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

    def _read_proc_stat(self, pid: str) -> Tuple[str, str]:
        """
        Parse `(state, ppid)` from `/proc/<pid>/stat` safely even when the
        process name contains spaces or parentheses. Returns `("R", "")` if
        `/proc/<pid>/stat` is absent (e.g., minimal unit-test mock dirs).
        """
        stat_path = os.path.join(self.proc_root, pid, "stat")
        try:
            with open(stat_path, "r", encoding="utf-8", errors="ignore") as fh:
                raw = fh.read().strip()
        except OSError:
            return ("R", "")
        rparen = raw.rfind(")")
        if rparen == -1:
            return ("R", "")
        fields = raw[rparen + 1 :].split()
        if len(fields) < 2:
            return ("R", "")
        return (fields[0], fields[1])

    def _read_proc_comm(self, pid: str) -> str:
        if not pid or not pid.isdigit():
            return ""
        for fname in ("comm", "cmdline"):
            path = os.path.join(self.proc_root, pid, fname)
            try:
                with open(path, "rb") as fh:
                    raw = fh.read().split(b"\x00", 1)[0]
                name = os.path.basename(raw.decode("utf-8", errors="ignore").strip()).lower()
                if name:
                    return name
            except OSError:
                continue
        return ""

    def _is_orphaned_reaper(self, ppid: str) -> bool:
        """
        Return True when a Steam `reaper` wrapper was reparented to PID 1 or
        `systemd --user` after its parent Steam session exited (e.g. Gaming Mode
        -> Desktop Mode handoff with a hung/paused Proton process).
        """
        if not ppid:
            return False
        if ppid == "1":
            return True
        parent_comm = self._read_proc_comm(ppid)
        return parent_comm in ORPHAN_PARENT_COMMS

    def detect_running_game(self) -> Optional[DetectedSteamGame]:
        """
        Single-pass scan of /proc for active Steam games, strictly filtering out:
          - stopped/frozen (`T`/`t`), zombie (`Z`), or dead (`X`) processes
          - orphaned `reaper SteamLaunch` wrappers reparented to `systemd --user` / PID 1
            and every descendant process rooted under an orphaned reaper
        """
        if not os.path.isdir(self.proc_root):
            return None

        # Pre-scan stat table for ppid ancestry & inactive process filtering
        ppid_map: Dict[str, str] = {}
        state_map: Dict[str, str] = {}
        entries = [e for e in os.listdir(self.proc_root) if e.isdigit()]
        for pid in entries:
            st, ppid = self._read_proc_stat(pid)
            state_map[pid] = st
            if ppid:
                ppid_map[pid] = ppid

        orphaned_reaper_pids: Set[str] = set()
        cmdlines: Dict[str, str] = {}
        for pid in entries:
            try:
                with open(os.path.join(self.proc_root, pid, "cmdline"), "rb") as cfh:
                    raw_cmd = cfh.read()
            except OSError:
                continue
            if not raw_cmd:
                continue
            cmdline = raw_cmd.replace(b"\x00", b" ").decode("utf-8", errors="ignore")
            cmdlines[pid] = cmdline
            if "SteamLaunch" in cmdline and "AppId=" in cmdline:
                if self._is_orphaned_reaper(ppid_map.get(pid, "")):
                    orphaned_reaper_pids.add(pid)

        def _has_orphaned_ancestor(pid: str) -> bool:
            if not orphaned_reaper_pids:
                return False
            cur = pid
            for _ in range(16):
                if cur in orphaned_reaper_pids:
                    return True
                parent = ppid_map.get(cur, "")
                if not parent or parent == cur or parent == "0":
                    return False
                cur = parent
            return False

        counts: Dict[str, int] = {}
        for pid, cmdline in cmdlines.items():
            # Ignore stopped/frozen/zombie processes and orphaned reaper subtrees
            if state_map.get(pid, "R") in INACTIVE_PROC_STATES:
                continue
            if _has_orphaned_ancestor(pid):
                continue

            cmdline_low = cmdline.lower()

            # Signal 1: Steam's live host `reaper SteamLaunch AppId=<id>` wrapper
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
                with open(os.path.join(self.proc_root, pid, "environ"), "rb") as efh:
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
