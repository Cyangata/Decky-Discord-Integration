"""
Reliable Gaming Mode vs Desktop Mode session detector for SteamOS and Bazzite.

Zero external dependencies: inspects `/proc` processes and `/run/systemd/sessions`
directly so the plugin immediately hands off Discord management to the user when
entering Desktop Mode (while keeping Rich Presence active).
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
import os
from typing import Dict, Optional, Tuple


DESKTOP_COMPOSITOR_EXES: Dict[str, str] = {
    "plasmashell": "KDE Plasma",
    "kwin_wayland": "KDE Plasma",
    "kwin_x11": "KDE Plasma",
    "gnome-shell": "GNOME",
    "cosmic-comp": "COSMIC",
    "xfdesktop": "XFCE",
    "xfwm4": "XFCE",
    "cinnamon": "Cinnamon",
    "hyprland": "Hyprland",
    "sway": "Sway",
    "labwc": "Labwc",
    "mate-session": "MATE",
}

GAMING_SESSION_MARKERS = (
    "gamescope-session",
    "gamescope-session-plus",
)


@dataclass(frozen=True)
class SessionInfo:
    mode: str  # "gaming" | "desktop" | "unknown"
    desktop_env: str
    reason: str

    @property
    def is_desktop(self) -> bool:
        return self.mode == "desktop"

    @property
    def is_gaming(self) -> bool:
        return self.mode == "gaming"

    def to_dict(self) -> Dict[str, object]:
        data = asdict(self)
        data["is_desktop"] = self.is_desktop
        data["is_gaming"] = self.is_gaming
        return data


def _parse_systemd_sessions(sessions_dir: str) -> Optional[SessionInfo]:
    """Read /run/systemd/sessions/* files directly without spawning loginctl."""
    if not os.path.isdir(sessions_dir):
        return None

    best_desktop: Optional[SessionInfo] = None
    best_gaming: Optional[SessionInfo] = None

    for name in os.listdir(sessions_dir):
        if "." in name or not name.isdigit():
            continue
        path = os.path.join(sessions_dir, name)
        if not os.path.isfile(path):
            continue
        kv: Dict[str, str] = {}
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    line = line.strip()
                    if "=" in line and not line.startswith("#"):
                        k, v = line.split("=", 1)
                        kv[k.strip()] = v.strip()
        except OSError:
            continue

        state = kv.get("STATE", "").lower()
        sess_type = kv.get("TYPE", "").lower()
        desktop = kv.get("DESKTOP", "").strip()
        if state != "active" or sess_type not in ("wayland", "x11"):
            continue

        d_low = desktop.lower()
        if "gamescope" in d_low or "steamos" in d_low or d_low == "steam":
            best_gaming = SessionInfo(
                mode="gaming",
                desktop_env="Gamescope",
                reason=f"systemd-session:{desktop}",
            )
        elif desktop:
            best_desktop = SessionInfo(
                mode="desktop",
                desktop_env=desktop,
                reason=f"systemd-session:{desktop}",
            )

    return best_desktop or best_gaming


def detect_session_mode(
    proc_root: str = "/proc",
    systemd_sessions_dir: str = "/run/systemd/sessions",
) -> SessionInfo:
    """
    Accurately determine whether the system is currently in Steam Gaming Mode
    (Gamescope session) or Desktop Mode (KDE Plasma / GNOME / etc.).

    Carefully ignores our own `gamescope --backend headless` Discord wrapper so
    it is NEVER misidentified as Steam Gaming Mode!
    """
    found_desktop: Optional[Tuple[str, str]] = None
    found_gaming_session: Optional[str] = None
    found_steam_gamepadui = False

    if os.path.isdir(proc_root):
        for entry in os.listdir(proc_root):
            if not entry.isdigit():
                continue
            cmdline_path = os.path.join(proc_root, entry, "cmdline")
            try:
                with open(cmdline_path, "rb") as fh:
                    raw = fh.read()
            except OSError:
                continue
            if not raw:
                continue

            argv = [
                part.decode("utf-8", errors="ignore")
                for part in raw.split(b"\x00")
                if part
            ]
            if not argv:
                continue

            exe_base = os.path.basename(argv[0]).lower()
            full_cmd = " ".join(argv).lower()

            # 1. Detect real Desktop Environment shells/compositors
            if exe_base in DESKTOP_COMPOSITOR_EXES:
                found_desktop = (DESKTOP_COMPOSITOR_EXES[exe_base], exe_base)

            # 2. Detect SteamOS / Bazzite Gaming Mode session wrappers
            if any(marker in full_cmd for marker in GAMING_SESSION_MARKERS):
                found_gaming_session = "gamescope-session"

            # 3. Detect foreground Steam Gamescope compositor (explicitly excluding
            #    our own `gamescope --backend headless` Discord wrapper!)
            if (
                exe_base == "gamescope"
                and "--backend headless" not in full_cmd
                and "--backend=headless" not in full_cmd
                and (" -e" in full_cmd or "--steam" in full_cmd or "--generate-drm-mode" in full_cmd)
            ):
                found_gaming_session = "gamescope-steam"

            # 4. Detect Steam launched directly with -gamepadui
            if exe_base == "steam" and "-gamepadui" in full_cmd:
                found_steam_gamepadui = True

    # A running gamescope-session without a desktop compositor is definitively Gaming Mode
    if found_gaming_session and not found_desktop:
        return SessionInfo(
            mode="gaming",
            desktop_env="Gamescope",
            reason=f"proc:{found_gaming_session}",
        )

    # A running Plasma / GNOME / desktop shell is definitively Desktop Mode
    # (even if the user opened Steam Big Picture inside Desktop Mode)
    if found_desktop:
        return SessionInfo(
            mode="desktop",
            desktop_env=found_desktop[0],
            reason=f"proc:{found_desktop[1]}",
        )

    if found_steam_gamepadui:
        return SessionInfo(
            mode="gaming",
            desktop_env="Gamescope",
            reason="proc:steam-gamepadui",
        )

    # Secondary confirmation via systemd-logind session files
    sd_info = _parse_systemd_sessions(systemd_sessions_dir)
    if sd_info:
        return sd_info

    return SessionInfo(mode="unknown", desktop_env="Linux", reason="undetected")


HEADLESS_ENV_MARKER = b"DDI_HEADLESS_DISCORD=1"


def detect_headless_discord_wrapper_pids(proc_root: str = "/proc") -> list[int]:
    """
    Detect ONLY headless Discord wrapper processes launched by this plugin
    (even across Decky Loader restarts), WITHOUT matching unrelated Xwayland/Xvfb
    processes or normal visible Desktop Mode Discord windows.
    """
    wrapper_pids: list[int] = []
    if not os.path.isdir(proc_root):
        return wrapper_pids

    for entry in os.listdir(proc_root):
        if not entry.isdigit():
            continue
        proc_dir = os.path.join(proc_root, entry)

        # Primary exact match: our own process marker in /proc/<pid>/environ
        matched_env = False
        try:
            with open(os.path.join(proc_dir, "environ"), "rb") as efh:
                if HEADLESS_ENV_MARKER in efh.read():
                    matched_env = True
        except OSError:
            pass

        try:
            with open(os.path.join(proc_dir, "cmdline"), "rb") as fh:
                raw = fh.read()
        except OSError:
            continue
        if not raw:
            continue
        cmd = raw.replace(b"\x00", b" ").decode("utf-8", errors="ignore").lower()

        # If tagged with our marker, match only the wrapper executables (gamescope/Xvfb/Xwayland)
        if matched_env and any(
            tok in cmd for tok in ("gamescope", "xvfb", "xwayland")
        ):
            wrapper_pids.append(int(entry))
            continue

        # Backwards-compatible fallback for gamescope headless Discord wrappers
        is_headless_gamescope_discord = (
            ("gamescope" in cmd or "gamescopereaper" in cmd)
            and ("--backend headless" in cmd or "--backend=headless" in cmd)
            and "com.discordapp.discord" in cmd
        )
        if is_headless_gamescope_discord:
            wrapper_pids.append(int(entry))

    return wrapper_pids
