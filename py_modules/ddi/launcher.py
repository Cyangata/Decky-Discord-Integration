"""
Flatpak Discord discovery, invisible headless background launcher,
Phoenix runtime detection, and PipeWire/PulseAudio notification sound suppressor.

Compatible with SteamOS (Discover / gamescope) and Bazzite (Bazaar / Discover / gamescope / Xvfb).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, asdict
import logging
import os
import re
import shutil
import signal
import socket
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from .ipc import discover_ipc_sockets
from .session import detect_headless_discord_wrapper_pids
from .settings import PluginSettings


FLATPAK_DISCORD_CANDIDATES = (
    "com.discordapp.Discord",
    "com.discordapp.DiscordPTB",
    "com.discordapp.DiscordCanary",
)


@dataclass
class FlatpakInstallation:
    app_id: str
    installation: str  # "user" | "system" | "unknown"

    def to_dict(self) -> Dict[str, str]:
        return asdict(self)


def _find_free_x_display(start: int = 75, end: int = 120) -> int:
    """Pick an unused X11 display number for Xvfb / Xwayland."""
    for disp in range(start, end):
        lock_file = f"/tmp/.X{disp}-lock"
        sock_file = f"/tmp/.X11-unix/X{disp}"
        if not os.path.exists(lock_file) and not os.path.exists(sock_file):
            return disp
    return 99


def clean_host_subprocess_env(base_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """
    Strip Decky Loader PyInstaller's LD_LIBRARY_PATH so host binaries (`flatpak`,
    `gamescope`, `pactl`, `wpctl`) load system shared libraries instead of
    crashing on PyInstaller's bundled libs across SteamOS, Bazzite, and CachyOS.
    """
    env = dict(base_env if base_env is not None else os.environ)
    orig_ld = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if orig_ld:
        env["LD_LIBRARY_PATH"] = orig_ld
    else:
        env.pop("LD_LIBRARY_PATH", None)
    path_val = env.get("PATH", "")
    for required_dir in ("/usr/local/bin", "/usr/bin", "/bin"):
        if required_dir not in path_val.split(":"):
            path_val = f"{path_val}:{required_dir}" if path_val else required_dir
    env["PATH"] = path_val
    return env


def sanitize_child_env(base_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """
    Remove Gaming Mode host display variables and PyInstaller LD_LIBRARY_PATH so
    Discord runs cleanly and can NEVER attach a visible window to Steam's session.
    """
    env = clean_host_subprocess_env(base_env)
    for key in (
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "GAMESCOPE_WAYLAND_DISPLAY",
        "XAUTHORITY",
        "STEAM_GAMEPADUI",
        "SDL_VIDEODRIVER",
        "LD_PRELOAD",
        "FLATPAK_ID",
    ):
        env.pop(key, None)

    uid = os.getuid()
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
    env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{uid}/bus")
    # Tag our headless wrapper/child processes so Desktop Mode handoff identifies
    # them with 100% precision and zero false positives on unrelated Xwayland servers.
    env["DDI_HEADLESS_DISCORD"] = "1"
    return env


def detect_discord_processes(proc_root: str = "/proc") -> Tuple[List[int], float, str]:
    """
    Scan /proc for Discord processes without external dependencies.
    Returns (pids, total_rss_mb, runtime_flavor: 'electron' | 'phoenix' | 'unknown').
    """
    pids: List[int] = []
    rss_kb = 0
    saw_electron = False
    saw_phoenix = False

    if not os.path.isdir(proc_root):
        return ([], 0.0, "unknown")

    for entry in os.listdir(proc_root):
        if not entry.isdigit():
            continue
        pid = int(entry)
        cmdline_path = os.path.join(proc_root, entry, "cmdline")
        try:
            with open(cmdline_path, "rb") as fh:
                raw = fh.read()
        except OSError:
            continue
        if not raw:
            continue

        cmdline = raw.replace(b"\x00", b" ").decode("utf-8", errors="ignore").lower()
        # Exclude our own Decky backend or unrelated grep/python scripts
        if "decky" in cmdline or "python" in cmdline:
            continue
        is_discord = (
            "/app/discord/" in cmdline
            or "com.discordapp.discord" in cmdline
            or "/discord/discord" in cmdline
            or "discordcanary" in cmdline
            or "discordptb" in cmdline
            or "discord-phoenix" in cmdline
            or "discord_phoenix" in cmdline
        )
        if not is_discord:
            continue

        pids.append(pid)
        if "phoenix" in cmdline or "gpui" in cmdline:
            saw_phoenix = True
        elif "electron" in cmdline or "--type=" in cmdline or "chromium" in cmdline:
            saw_electron = True

        status_path = os.path.join(proc_root, entry, "status")
        try:
            with open(status_path, "r", encoding="utf-8", errors="ignore") as sfh:
                for line in sfh:
                    if line.startswith("VmRSS:"):
                        parts = line.split()
                        if len(parts) >= 2 and parts[1].isdigit():
                            rss_kb += int(parts[1])
                        break
        except OSError:
            pass

    flavor = "phoenix" if saw_phoenix else ("electron" if saw_electron else "unknown")
    return (pids, round(rss_kb / 1024.0, 1), flavor)


class AudioSoundSuppressor:
    """
    Silences Discord's own desktop notification sounds via PipeWire (wpctl) or
    PulseAudio (pactl) while no voice session is active.
    """

    def __init__(
        self,
        which_fn: Callable[[str], Optional[str]] = shutil.which,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self._which = which_fn
        self.logger = logger or logging.getLogger("ddi.audio")
        self._muted_stream_ids: List[str] = []
        self._last_mute_check_ts: float = 0.0
        self._last_mute_pids: Tuple[int, ...] = ()

    async def apply_mute_if_needed(
        self,
        discord_pids: List[int],
        muted: bool,
        voice_active: bool = False,
        min_interval_sec: float = 15.0,
    ) -> bool:
        """Throttle pactl/wpctl calls to save battery on handhelds."""
        if not discord_pids:
            self._last_mute_pids = ()
            return False
        pid_sig = tuple(sorted(discord_pids))
        now = time.monotonic()
        if (
            pid_sig == self._last_mute_pids
            and (now - self._last_mute_check_ts) < min_interval_sec
        ):
            return False
        self._last_mute_check_ts = now
        self._last_mute_pids = pid_sig
        return await self.apply_mute(muted=muted, voice_active=voice_active)

    def available_tool(self) -> Optional[str]:
        if self._which("pactl"):
            return "pactl"
        if self._which("wpctl"):
            return "wpctl"
        return None

    async def _run(self, *args: str) -> Tuple[int, str]:
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                env=clean_host_subprocess_env(),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=3.0)
            return (proc.returncode or 0, out.decode("utf-8", errors="ignore"))
        except Exception:
            return (1, "")

    @staticmethod
    def parse_pactl_discord_inputs(output: str) -> List[str]:
        """Extract PulseAudio/PipeWire sink-input indices belonging to Discord."""
        indices: List[str] = []
        current_id: Optional[str] = None
        matched = False
        for line in output.splitlines():
            m = re.match(r"^Sink Input #(\d+)", line.strip())
            if m:
                if current_id is not None and matched:
                    indices.append(current_id)
                current_id = m.group(1)
                matched = False
                continue
            low = line.lower()
            if (
                "application.name" in low
                or "application.process.binary" in low
                or "media.name" in low
            ) and ("discord" in low or "chromium" in low and "discord" in low):
                matched = True
        if current_id is not None and matched:
            indices.append(current_id)
        return indices

    async def apply_mute(self, muted: bool, voice_active: bool = False) -> bool:
        """Mute Discord playback streams when voice is NOT active."""
        if voice_active and muted:
            # Never silence Discord while the user is in a voice channel (v1.1.0 ready)
            return False

        tool = self.available_tool()
        if tool == "pactl":
            rc, out = await self._run("pactl", "list", "sink-inputs")
            if rc != 0:
                return False
            stream_ids = self.parse_pactl_discord_inputs(out)
            flag = "1" if muted else "0"
            changed = False
            for sid in stream_ids:
                rc2, _ = await self._run("pactl", "set-sink-input-mute", sid, flag)
                if rc2 == 0:
                    changed = True
            if muted:
                self._muted_stream_ids = stream_ids
            else:
                self._muted_stream_ids = []
            return changed

        if tool == "wpctl":
            # Parse wpctl status for Discord playback stream IDs under Streams
            rc, out = await self._run("wpctl", "status")
            if rc != 0:
                return False
            in_streams = False
            stream_ids = []
            for line in out.splitlines():
                if "Streams:" in line:
                    in_streams = True
                    continue
                if in_streams and line.strip() == "":
                    in_streams = False
                    continue
                if in_streams and "discord" in line.lower():
                    m = re.search(r"\b(\d+)\.", line)
                    if m:
                        stream_ids.append(m.group(1))
            flag = "1" if muted else "0"
            changed = False
            for sid in stream_ids:
                rc2, _ = await self._run("wpctl", "set-mute", sid, flag)
                if rc2 == 0:
                    changed = True
            return changed

        return False


class DiscordBackgroundLauncher:
    """
    Manages invisible Flatpak Discord execution inside an isolated virtual display
    so no Discord window ever renders in Steam Gaming Mode.
    """

    def __init__(
        self,
        which_fn: Callable[[str], Optional[str]] = shutil.which,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self._which = which_fn
        self.logger = logger or logging.getLogger("ddi.launcher")
        self.audio = AudioSoundSuppressor(which_fn=which_fn, logger=self.logger)

        self._discord_proc: Optional[asyncio.subprocess.Process] = None
        self._display_proc: Optional[asyncio.subprocess.Process] = None
        self._active_app_id: Optional[str] = None
        self._active_backend: Optional[str] = None
        self._managed_by_plugin: bool = False
        self._started_at: Optional[int] = None
        self._last_error: Optional[str] = None
        self._flatpaks_cache: Optional[List[FlatpakInstallation]] = None
        self._flatpaks_cache_ts: float = 0.0
        self._flathub_cache: Optional[bool] = None
        self._flathub_cache_ts: float = 0.0
        self._lock = asyncio.Lock()

    @staticmethod
    def _discover_flatpaks_filesystem(user_home: Optional[str] = None) -> List[FlatpakInstallation]:
        """
        Zero-subprocess Flatpak installation fallback checking standard OSTree
        deployment directories for user and system scopes (works even when
        Decky's PyInstaller environment interferes with host `flatpak`).
        """
        home = user_home or os.path.expanduser("~")
        roots = (
            ("user", os.path.join(home, ".local", "share", "flatpak", "app")),
            ("system", "/var/lib/flatpak/app"),
        )
        found: List[FlatpakInstallation] = []
        seen = set()
        for scope, base in roots:
            if not os.path.isdir(base):
                continue
            for app_id in FLATPAK_DISCORD_CANDIDATES:
                if app_id in seen:
                    continue
                app_dir = os.path.join(base, app_id, "current", "active")
                if os.path.exists(app_dir) or os.path.isdir(os.path.join(base, app_id)):
                    seen.add(app_id)
                    found.append(FlatpakInstallation(app_id=app_id, installation=scope))
        return found

    @staticmethod
    def _check_flathub_filesystem(user_home: Optional[str] = None) -> bool:
        """Check Flatpak repo config files directly for a configured `flathub` remote."""
        home = user_home or os.path.expanduser("~")
        configs = (
            os.path.join(home, ".local", "share", "flatpak", "repo", "config"),
            "/var/lib/flatpak/repo/config",
        )
        for cfg in configs:
            if not os.path.isfile(cfg):
                continue
            try:
                with open(cfg, "r", encoding="utf-8", errors="ignore") as fh:
                    if '[remote "flathub"]' in fh.read().lower():
                        return True
            except OSError:
                continue
        return False

    async def check_flathub_configured(
        self, force_refresh: bool = False, ttl_sec: float = 60.0
    ) -> bool:
        """Return True if Flathub is configured in user or system Flatpak remotes."""
        now = time.monotonic()
        if (
            not force_refresh
            and self._flathub_cache is not None
            and (now - self._flathub_cache_ts) < ttl_sec
        ):
            return self._flathub_cache

        if self._check_flathub_filesystem():
            self._flathub_cache = True
            self._flathub_cache_ts = now
            return True

        found = False
        if self._which("flatpak"):
            env = clean_host_subprocess_env()
            env["LC_ALL"] = "C"
            env["LANG"] = "C"
            try:
                proc = await asyncio.create_subprocess_exec(
                    "flatpak",
                    "remotes",
                    "--columns=name",
                    env=env,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                out, _ = await asyncio.wait_for(proc.communicate(), timeout=3.0)
                if proc.returncode == 0:
                    remotes = {
                        line.strip().lower()
                        for line in out.decode("utf-8", errors="ignore").splitlines()
                        if line.strip()
                    }
                    found = "flathub" in remotes
            except Exception as exc:
                self.logger.debug("flatpak remotes check failed: %s", exc)

        self._flathub_cache = found
        self._flathub_cache_ts = now
        return found

    async def discover_flatpaks(
        self, force_refresh: bool = False, ttl_sec: float = 60.0
    ) -> List[FlatpakInstallation]:
        """Discover installed Discord Flatpaks across user & system (cached 60s)."""
        now = time.monotonic()
        if (
            not force_refresh
            and self._flatpaks_cache is not None
            and (now - self._flatpaks_cache_ts) < ttl_sec
        ):
            return list(self._flatpaks_cache)

        found: List[FlatpakInstallation] = []
        seen = set()

        if self._which("flatpak"):
            env = clean_host_subprocess_env()
            env["LC_ALL"] = "C"
            env["LANG"] = "C"
            for scope in ("user", "system"):
                try:
                    proc = await asyncio.create_subprocess_exec(
                        "flatpak",
                        "list",
                        f"--{scope}",
                        "--app",
                        "--columns=application",
                        env=env,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    out, _ = await asyncio.wait_for(proc.communicate(), timeout=3.5)
                    if proc.returncode != 0:
                        continue
                    for raw_line in out.decode("utf-8", errors="ignore").splitlines():
                        app_id = raw_line.strip()
                        if app_id in FLATPAK_DISCORD_CANDIDATES and app_id not in seen:
                            seen.add(app_id)
                            found.append(
                                FlatpakInstallation(app_id=app_id, installation=scope)
                            )
                except Exception as exc:
                    self.logger.debug("flatpak list --%s failed: %s", scope, exc)

        # Bulletproof filesystem fallback (protects against any flatpak CLI/env failure)
        for fs_inst in self._discover_flatpaks_filesystem():
            if fs_inst.app_id not in seen:
                seen.add(fs_inst.app_id)
                found.append(fs_inst)

        self._flatpaks_cache = found
        self._flatpaks_cache_ts = now
        return list(found)

    def available_headless_backends(self) -> List[str]:
        """Return headless display backends available on this OS in priority order."""
        backends: List[str] = []
        if self._which("gamescope"):
            backends.append("gamescope")
        if self._which("Xvfb"):
            backends.append("xvfb")
        if self._which("Xwayland"):
            backends.append("xwayland")
        return backends

    def ordered_backends(self, preference: str = "auto") -> List[str]:
        available = self.available_headless_backends()
        if not available:
            return []
        if preference != "auto" and preference in available:
            return [preference]
        return available

    def select_backend(self, preference: str = "auto") -> Optional[str]:
        ordered = self.ordered_backends(preference)
        return ordered[0] if ordered else None

    def build_launch_plan(
        self,
        app_id: str,
        installation: str,
        backend: str,
        phoenix_mode: str = "auto",
        display_num: int = 91,
        allow_audio: bool = False,
    ) -> Tuple[Optional[List[str]], List[str], Dict[str, str]]:
        """
        Build (virtual_display_cmd, flatpak_cmd, extra_env) cleanly for testing and execution.

        Key design for Discord Phoenix readiness & zero Gaming Mode audio:
        - `gamescope --backend headless` provides an isolated Wayland + XWayland session
          with ZERO output on the physical screen. Both Electron (X11) and Phoenix (GPUI/Wayland)
          stay strictly trapped inside the headless compositor.
        - `Xvfb` / `Xwayland` isolate X11 cleanly on a dedicated display number.
        - When `allow_audio=False` (default in Gaming Mode v1.0.0), Flatpak's PulseAudio
          and PipeWire sockets are stripped from the container namespace and ALSA/SDL/Chromium
          audio outputs are disabled so Discord physically cannot emit ringtones or sounds
          in Gaming Mode (Desktop Mode remains completely unaffected).
        """
        scope_flag = f"--{installation}" if installation in ("user", "system") else "--user"
        # Passing --start-minimized helps Electron stay hidden/unfocused (which ensures
        # Discord emits desktop notifications for every DM & server mention!).
        # Passing --mute-audio instructs Chromium's AudioService to drop all audio output.
        # Even if Phoenix ignores these flags, the headless compositor + Flatpak sandbox
        # prevent any visible window or audio output.
        if phoenix_mode == "phoenix":
            discord_args: List[str] = []
        else:
            discord_args = ["--start-minimized"]
            if not allow_audio:
                discord_args.append("--mute-audio")

        # Critical for Gaming Mode notifications:
        # 1) Flatpak's com.discordapp.Discord manifest omits org.freedesktop.Notifications
        #    by default, blocking direct D-Bus notifications in Gamescope.
        # 2) Flatpak Electron uses libnotify.so.4, which detects /.flatpak-info and
        #    forces XDG Portal notifications (ignored in Gaming Mode where plasmanotify
        #    is absent!) UNLESS NOTIFY_IGNORE_PORTAL=1 is set.
        notif_flags = [
            "--talk-name=org.freedesktop.Notifications",
            "--talk-name=org.kde.StatusNotifierWatcher",
            "--env=NOTIFY_IGNORE_PORTAL=1",
            "--env=GTK_USE_PORTAL=0",
        ]

        # 4-layer Gaming Mode audio lockdown (Desktop Mode Discord is untouched):
        # Strips PulseAudio + PipeWire sockets from the Flatpak mount namespace and
        # blocks ALSA/SDL fallback so ringtones and notification sounds can NEVER play.
        audio_lockdown_flags: List[str] = (
            []
            if allow_audio
            else [
                "--nosocket=pulseaudio",
                "--nofilesystem=xdg-run/pipewire-0",
                "--env=PULSE_SERVER=none",
                "--env=PIPEWIRE_REMOTE=ddi-disabled",
                "--env=SDL_AUDIODRIVER=dummy",
                "--env=ALSA_CONFIG_PATH=/dev/null",
            ]
        )

        if backend == "gamescope":
            # In Phoenix/auto mode inside headless gamescope, allow both X11 and Wayland
            # (gamescope headless replaces WAYLAND_DISPLAY & DISPLAY inside its child process!).
            socket_flags = (
                ["--socket=wayland", "--socket=x11"]
                if phoenix_mode == "phoenix"
                else ["--nosocket=wayland", "--socket=x11"]
            )
            flatpak_cmd = [
                "gamescope",
                "--backend",
                "headless",
                "-W",
                "640",
                "-H",
                "480",
                "--",
                "flatpak",
                "run",
                scope_flag,
                *socket_flags,
                *audio_lockdown_flags,
                *notif_flags,
                app_id,
                *discord_args,
            ]
            return (None, flatpak_cmd, {})

        if backend == "xvfb":
            disp = f":{display_num}"
            display_cmd = [
                "Xvfb",
                disp,
                "-screen",
                "0",
                "640x480x24",
                "-nolisten",
                "tcp",
            ]
            flatpak_cmd = [
                "flatpak",
                "run",
                scope_flag,
                "--nosocket=wayland",
                "--socket=x11",
                *audio_lockdown_flags,
                *notif_flags,
                f"--env=DISPLAY={disp}",
                app_id,
                *discord_args,
            ]
            return (display_cmd, flatpak_cmd, {"DISPLAY": disp})

        if backend == "xwayland":
            disp = f":{display_num}"
            display_cmd = ["Xwayland", disp, "-noreset", "-nolisten", "tcp"]
            flatpak_cmd = [
                "flatpak",
                "run",
                scope_flag,
                "--nosocket=wayland",
                "--socket=x11",
                *audio_lockdown_flags,
                *notif_flags,
                f"--env=DISPLAY={disp}",
                app_id,
                *discord_args,
            ]
            return (display_cmd, flatpak_cmd, {"DISPLAY": disp})

        raise ValueError(f"Unsupported headless backend: {backend}")

    async def start(self, settings: PluginSettings) -> Dict[str, Any]:
        async with self._lock:
            if not settings.background_enabled:
                return {
                    "ok": False,
                    "error": "El módulo de Discord en segundo plano está desactivado.",
                }

            # Check if Discord is already running (managed or external)
            pids, _, _ = detect_discord_processes()
            ipc_sockets = discover_ipc_sockets(settings.custom_ipc_socket_path)
            if pids or ipc_sockets:
                self._last_error = None
                return {
                    "ok": True,
                    "already_running": True,
                    "managed_by_plugin": self._managed_by_plugin,
                    "message": "Discord ya está ejecutándose en segundo plano.",
                }

            installations = await self.discover_flatpaks(force_refresh=True)
            if not installations:
                self._last_error = (
                    "No se encontró Discord (Flatpak). Instálalo desde Discover (SteamOS) "
                    "o Bazaar (Bazzite)."
                )
                return {"ok": False, "error": self._last_error}

            chosen: Optional[FlatpakInstallation] = None
            if settings.flatpak_app_id != "auto":
                for inst in installations:
                    if inst.app_id == settings.flatpak_app_id:
                        chosen = inst
                        break
            if chosen is None:
                chosen = installations[0]

            backends_to_try = self.ordered_backends(settings.headless_backend)
            if not backends_to_try:
                self._last_error = (
                    "No se encontró un compositor headless compatible (gamescope, Xvfb o Xwayland)."
                )
                return {"ok": False, "error": self._last_error}

            errors: List[str] = []
            for backend in backends_to_try:
                display_num = _find_free_x_display()
                display_cmd, launch_cmd, extra_env = self.build_launch_plan(
                    app_id=chosen.app_id,
                    installation=chosen.installation,
                    backend=backend,
                    phoenix_mode=settings.phoenix_compatibility_mode,
                    display_num=display_num,
                )

                child_env = sanitize_child_env()
                child_env.update(extra_env)

                try:
                    if display_cmd:
                        self._display_proc = await asyncio.create_subprocess_exec(
                            *display_cmd,
                            env=child_env,
                            stdout=asyncio.subprocess.DEVNULL,
                            stderr=asyncio.subprocess.DEVNULL,
                            start_new_session=True,
                        )
                        sock_path = f"/tmp/.X11-unix/X{display_num}"
                        for _ in range(25):
                            if os.path.exists(sock_path):
                                break
                            if self._display_proc.returncode is not None:
                                raise RuntimeError(
                                    f"{backend} terminó con código {self._display_proc.returncode}"
                                )
                            await asyncio.sleep(0.1)

                    self._discord_proc = await asyncio.create_subprocess_exec(
                        *launch_cmd,
                        env=child_env,
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                        start_new_session=True,
                    )

                    # Brief crash-guard: detect immediate failure (e.g. headless backend denied)
                    # so auto mode can cascade seamlessly to the next headless backend.
                    await asyncio.sleep(0.35)
                    if (
                        self._discord_proc.returncode is not None
                        and self._discord_proc.returncode != 0
                    ):
                        rc = self._discord_proc.returncode
                        raise RuntimeError(f"{backend} salió inmediatamente (código {rc})")

                    self._active_app_id = chosen.app_id
                    self._active_backend = backend
                    self._managed_by_plugin = True
                    self._started_at = int(time.time())
                    self._last_error = None
                    self.logger.info(
                        "Launched invisible Flatpak Discord (%s) via %s (pid=%s)",
                        chosen.app_id,
                        backend,
                        self._discord_proc.pid,
                    )
                    return {
                        "ok": True,
                        "already_running": False,
                        "app_id": chosen.app_id,
                        "backend": backend,
                        "pid": self._discord_proc.pid,
                    }
                except Exception as exc:
                    errors.append(f"{backend}: {exc}")
                    self.logger.warning("Headless backend %s failed: %s", backend, exc)
                    await self._cleanup_procs()

            self._last_error = (
                "No se pudo iniciar Discord en modo invisible (" + "; ".join(errors) + ")"
            )
            self.logger.error(self._last_error)
            return {"ok": False, "error": self._last_error}

    async def _cleanup_procs(self) -> None:
        for proc in (self._discord_proc, self._display_proc):
            if proc is None:
                continue
            if proc.returncode is None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except OSError:
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                try:
                    await asyncio.wait_for(proc.wait(), timeout=3.0)
                except asyncio.TimeoutError:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        try:
                            proc.kill()
                        except OSError:
                            pass
        self._discord_proc = None
        self._display_proc = None

    def has_headless_instance(self) -> bool:
        """Return True if our plugin-managed or orphan headless Discord wrapper is alive."""
        if self._managed_by_plugin:
            return True
        return len(detect_headless_discord_wrapper_pids()) > 0

    async def stop_headless_only(self, settings: Optional[PluginSettings] = None) -> Dict[str, Any]:
        """
        Stop ONLY our invisible headless Discord instance (for Desktop Mode handoff).
        NEVER terminates a normal visible Discord opened by the user in Desktop Mode!
        """
        wrapper_pids = detect_headless_discord_wrapper_pids()
        if not self._managed_by_plugin and not wrapper_pids:
            return {"ok": True, "stopped": False, "reason": "no_headless_instance"}

        # Stop Flatpak Discord + our wrapper cleanly, and unmute PipeWire audio
        res = await self.stop(settings)
        for pid in detect_headless_discord_wrapper_pids():
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        await self.audio.apply_mute(muted=False, voice_active=False)
        self.logger.info("Handed off Discord to Desktop Mode (stopped headless instance)")
        return res

    async def stop(self, settings: Optional[PluginSettings] = None) -> Dict[str, Any]:
        """Gracefully stop background Discord and reclaim RAM/CPU."""
        async with self._lock:
            target_apps: List[str] = []
            if self._active_app_id:
                target_apps.append(self._active_app_id)
            elif settings and settings.flatpak_app_id != "auto":
                target_apps.append(settings.flatpak_app_id)
            else:
                target_apps.extend(FLATPAK_DISCORD_CANDIDATES)

            if self._which("flatpak"):
                clean_env = clean_host_subprocess_env()
                for app_id in target_apps:
                    try:
                        proc = await asyncio.create_subprocess_exec(
                            "flatpak",
                            "kill",
                            app_id,
                            env=clean_env,
                            stdout=asyncio.subprocess.DEVNULL,
                            stderr=asyncio.subprocess.DEVNULL,
                        )
                        await asyncio.wait_for(proc.communicate(), timeout=4.0)
                    except Exception:
                        pass

            await self._cleanup_procs()
            self._managed_by_plugin = False
            self._active_backend = None
            self._started_at = None
            self._last_error = None
            self.logger.info("Stopped background Discord instance")
            return {"ok": True, "stopped": True}

    async def get_status(self, settings: PluginSettings) -> Dict[str, Any]:
        installations = await self.discover_flatpaks()
        flatpak_available = bool(self._which("flatpak"))
        flathub_configured = await self.check_flathub_configured()
        pids, ram_mb, runtime_flavor = detect_discord_processes()
        ipc_sockets = discover_ipc_sockets(settings.custom_ipc_socket_path)
        running = bool(pids) or bool(ipc_sockets)

        # If managed process exited on its own, clean up its display helper
        if (
            self._managed_by_plugin
            and self._discord_proc is not None
            and self._discord_proc.returncode is not None
            and not running
        ):
            await self._cleanup_procs()
            self._managed_by_plugin = False

        return {
            "enabled": settings.background_enabled,
            "running": running,
            "managed_by_plugin": self._managed_by_plugin and running,
            "active_app_id": self._active_app_id
            or (installations[0].app_id if installations else None),
            "active_backend": self._active_backend,
            "available_backends": self.available_headless_backends(),
            "installed_flatpaks": [inst.to_dict() for inst in installations],
            "flatpak_installed": len(installations) > 0,
            "flatpak_available": flatpak_available,
            "flathub_configured": flathub_configured,
            "process_count": len(pids),
            "ram_mb": ram_mb,
            "runtime_flavor": runtime_flavor,  # electron | phoenix | unknown
            "ipc_sockets_found": ipc_sockets,
            "started_at": self._started_at if running else None,
            "audio_tool": self.audio.available_tool(),
            "last_error": self._last_error,
        }
