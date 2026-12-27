"""Tests for Gaming Mode vs Desktop Mode detection and clean Discord handoff."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "py_modules"))

import main as plugin_main
from ddi.session import (
    SessionInfo,
    detect_headless_discord_wrapper_pids,
    detect_session_mode,
)


def _write_proc(proc_root: str, pid: int, argv: list[str]) -> None:
    pdir = os.path.join(proc_root, str(pid))
    os.makedirs(pdir, exist_ok=True)
    with open(os.path.join(pdir, "cmdline"), "wb") as fh:
        fh.write(b"\x00".join(a.encode("utf-8") for a in argv) + b"\x00")


class TestSessionDetection(unittest.TestCase):
    def test_detects_gaming_mode_and_ignores_our_headless_gamescope(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = os.path.join(tmp, "proc")
            sd = os.path.join(tmp, "sessions")
            os.makedirs(proc)
            os.makedirs(sd)

            # Only our own headless Discord wrapper + KDE Plasma -> MUST detect Desktop Mode!
            _write_proc(proc, 100, ["/usr/bin/plasmashell", "--no-respawn"])
            _write_proc(proc, 101, ["/usr/bin/kwin_wayland", "--xwayland"])
            _write_proc(
                proc,
                102,
                [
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
                    "com.discordapp.Discord",
                ],
            )
            info = detect_session_mode(proc_root=proc, systemd_sessions_dir=sd)
            self.assertEqual(info.mode, "desktop")
            self.assertEqual(info.desktop_env, "KDE Plasma")
            self.assertEqual(detect_headless_discord_wrapper_pids(proc), [102])

    def test_detects_steamos_bazzite_gaming_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = os.path.join(tmp, "proc")
            sd = os.path.join(tmp, "sessions")
            os.makedirs(proc)
            os.makedirs(sd)

            _write_proc(proc, 200, ["/usr/bin/gamescope-session-plus", "steam"])
            _write_proc(proc, 201, ["/usr/bin/gamescope", "-e", "--", "steam", "-gamepadui"])
            info = detect_session_mode(proc_root=proc, systemd_sessions_dir=sd)
            self.assertEqual(info.mode, "gaming")
            self.assertEqual(info.desktop_env, "Gamescope")
            self.assertEqual(detect_headless_discord_wrapper_pids(proc), [])

    def test_detects_gnome_desktop_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = os.path.join(tmp, "proc")
            sd = os.path.join(tmp, "sessions")
            os.makedirs(proc)
            os.makedirs(sd)

            _write_proc(proc, 300, ["/usr/bin/gnome-shell"])
            _write_proc(proc, 301, ["/usr/bin/steam", "-gamepadui"])  # Big Picture inside Desktop
            info = detect_session_mode(proc_root=proc, systemd_sessions_dir=sd)
            self.assertEqual(info.mode, "desktop")
            self.assertEqual(info.desktop_env, "GNOME")

    def test_systemd_session_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = os.path.join(tmp, "proc")
            sd = os.path.join(tmp, "sessions")
            os.makedirs(proc)
            os.makedirs(sd)
            with open(os.path.join(sd, "6"), "w", encoding="utf-8") as fh:
                fh.write("STATE=active\nTYPE=wayland\nDESKTOP=KDE\n")
            info = detect_session_mode(proc_root=proc, systemd_sessions_dir=sd)
            self.assertEqual(info.mode, "desktop")
            self.assertEqual(info.desktop_env, "KDE")


class TestDesktopModeHandoff(unittest.IsolatedAsyncioTestCase):
    async def test_transition_to_desktop_closes_only_headless_and_keeps_presence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            orig_dir = plugin_main.decky.DECKY_PLUGIN_SETTINGS_DIR
            plugin_main.decky.DECKY_PLUGIN_SETTINGS_DIR = tmp
            plugin = plugin_main.Plugin()

            current_session = SessionInfo(mode="gaming", desktop_env="Gamescope", reason="test")
            plugin._detect_session = lambda: current_session  # type: ignore

            try:
                plugin._ensure_initialized()
                assert plugin._launcher is not None
                assert plugin._settings_mgr is not None

                # Simulate plugin running headless Discord in Gaming Mode
                plugin._launcher._managed_by_plugin = True
                plugin._launcher.stop_headless_only = AsyncMock(
                    return_value={"ok": True, "stopped": True}
                )
                plugin._launcher.start = AsyncMock(return_value={"ok": True})

                # Switch to Desktop Mode
                current_session = SessionInfo(mode="desktop", desktop_env="KDE Plasma", reason="test")
                changed = await plugin._handle_session_transition(
                    current_session, plugin._settings_mgr.current
                )
                self.assertTrue(changed)
                plugin._launcher.stop_headless_only.assert_awaited_once()

                # In Desktop Mode, manual start_discord is blocked cleanly
                start_res = await plugin.start_discord()
                self.assertFalse(start_res["ok"])
                self.assertTrue(start_res.get("desktop_mode"))
                plugin._launcher.start.assert_not_awaited()

                # Rich Presence settings remain enabled and functional in Desktop Mode
                status = await plugin.get_status()
                self.assertTrue(status["session"]["is_desktop"])
                self.assertTrue(status["presence"]["enabled"])
            finally:
                await plugin._unload()
                plugin_main.decky.DECKY_PLUGIN_SETTINGS_DIR = orig_dir


if __name__ == "__main__":
    unittest.main()
