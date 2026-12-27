"""Tests for invisible Flatpak Discord launcher, proc inspection, and audio suppression."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "py_modules"))

from ddi.launcher import (
    AudioSoundSuppressor,
    DiscordBackgroundLauncher,
    detect_discord_processes,
    sanitize_child_env,
)


class TestLauncherAndAudio(unittest.TestCase):
    def test_sanitize_child_env_strips_gaming_mode_displays(self) -> None:
        env = sanitize_child_env(
            {
                "DISPLAY": ":0",
                "WAYLAND_DISPLAY": "gamescope-0",
                "GAMESCOPE_WAYLAND_DISPLAY": "gamescope-0",
                "STEAM_GAMEPADUI": "1",
                "HOME": "/home/deck",
            }
        )
        self.assertNotIn("DISPLAY", env)
        self.assertNotIn("WAYLAND_DISPLAY", env)
        self.assertNotIn("GAMESCOPE_WAYLAND_DISPLAY", env)
        self.assertNotIn("STEAM_GAMEPADUI", env)
        self.assertEqual(env["HOME"], "/home/deck")
        self.assertIn("XDG_RUNTIME_DIR", env)
        self.assertIn("DBUS_SESSION_BUS_ADDRESS", env)

    def test_launch_plan_gamescope_electron_vs_phoenix(self) -> None:
        launcher = DiscordBackgroundLauncher(which_fn=lambda name: f"/usr/bin/{name}")
        disp_cmd, cmd_electron, env = launcher.build_launch_plan(
            app_id="com.discordapp.Discord",
            installation="user",
            backend="gamescope",
            phoenix_mode="electron",
        )
        self.assertIsNone(disp_cmd)
        self.assertEqual(env, {})
        self.assertEqual(cmd_electron[:3], ["gamescope", "--backend", "headless"])
        self.assertIn("--nosocket=wayland", cmd_electron)
        self.assertIn("--nosocket=pulseaudio", cmd_electron)
        self.assertIn("--nofilesystem=xdg-run/pipewire-0", cmd_electron)
        self.assertIn("--env=PULSE_SERVER=none", cmd_electron)
        self.assertIn("--env=PIPEWIRE_REMOTE=ddi-disabled", cmd_electron)
        self.assertIn("--env=SDL_AUDIODRIVER=dummy", cmd_electron)
        self.assertIn("--env=ALSA_CONFIG_PATH=/dev/null", cmd_electron)
        self.assertIn("--talk-name=org.freedesktop.Notifications", cmd_electron)
        self.assertIn("--talk-name=org.kde.StatusNotifierWatcher", cmd_electron)
        self.assertIn("--env=NOTIFY_IGNORE_PORTAL=1", cmd_electron)
        self.assertIn("--env=GTK_USE_PORTAL=0", cmd_electron)
        self.assertIn("--start-minimized", cmd_electron)
        self.assertIn("--mute-audio", cmd_electron)

        _, cmd_phoenix, _ = launcher.build_launch_plan(
            app_id="com.discordapp.Discord",
            installation="system",
            backend="gamescope",
            phoenix_mode="phoenix",
        )
        self.assertIn("--system", cmd_phoenix)
        self.assertIn("--socket=wayland", cmd_phoenix)
        self.assertIn("--nosocket=pulseaudio", cmd_phoenix)
        self.assertIn("--nofilesystem=xdg-run/pipewire-0", cmd_phoenix)
        self.assertNotIn("--start-minimized", cmd_phoenix)
        self.assertNotIn("--mute-audio", cmd_phoenix)

    def test_launch_plan_xvfb_fallback(self) -> None:
        launcher = DiscordBackgroundLauncher(
            which_fn=lambda name: "/usr/bin/Xvfb" if name == "Xvfb" else None
        )
        self.assertEqual(launcher.select_backend("auto"), "xvfb")
        disp_cmd, launch_cmd, extra_env = launcher.build_launch_plan(
            app_id="com.discordapp.Discord",
            installation="user",
            backend="xvfb",
            display_num=88,
        )
        self.assertEqual(disp_cmd[:2], ["Xvfb", ":88"])
        self.assertIn("--env=DISPLAY=:88", launch_cmd)
        self.assertEqual(extra_env["DISPLAY"], ":88")

    def test_detect_discord_processes_electron_and_phoenix(self) -> None:
        with tempfile.TemporaryDirectory() as proc_root:
            # Fake Electron Discord process
            p1 = os.path.join(proc_root, "101")
            os.makedirs(p1)
            with open(os.path.join(p1, "cmdline"), "wb") as fh:
                fh.write(b"/app/discord/Discord\x00--type=renderer\x00")
            with open(os.path.join(p1, "status"), "w", encoding="utf-8") as fh:
                fh.write("Name:\tDiscord\nVmRSS:\t204800 kB\n")

            pids, ram_mb, flavor = detect_discord_processes(proc_root)
            self.assertEqual(pids, [101])
            self.assertAlmostEqual(ram_mb, 200.0)
            self.assertEqual(flavor, "electron")

            # Add Phoenix process -> flavor upgrades to phoenix
            p2 = os.path.join(proc_root, "202")
            os.makedirs(p2)
            with open(os.path.join(p2, "cmdline"), "wb") as fh:
                fh.write(b"/app/discord/discord-phoenix\x00--gpui\x00")
            with open(os.path.join(p2, "status"), "w", encoding="utf-8") as fh:
                fh.write("Name:\tdiscord-phoenix\nVmRSS:\t51200 kB\n")

            pids2, ram2, flavor2 = detect_discord_processes(proc_root)
            self.assertEqual(sorted(pids2), [101, 202])
            self.assertAlmostEqual(ram2, 250.0)
            self.assertEqual(flavor2, "phoenix")

    def test_pactl_parser_matches_only_discord_streams(self) -> None:
        sample = """
Sink Input #41
\tDriver: PipeWire
\tProperties:
\t\tapplication.name = "Fields of Mistria"
\t\tmedia.name = "Game Audio"

Sink Input #57
\tDriver: PipeWire
\tProperties:
\t\tapplication.name = "Discord"
\t\tmedia.name = "AudioStream"

Sink Input #63
\tDriver: PipeWire
\tProperties:
\t\tapplication.name = "Chromium"
\t\tapplication.process.binary = "Discord"
"""
        ids = AudioSoundSuppressor.parse_pactl_discord_inputs(sample)
        self.assertEqual(ids, ["57", "63"])


class TestAudioVoiceGuard(unittest.IsolatedAsyncioTestCase):
    async def test_never_mutes_when_voice_session_is_active(self) -> None:
        suppressor = AudioSoundSuppressor(which_fn=lambda name: f"/usr/bin/{name}")
        result = await suppressor.apply_mute(muted=True, voice_active=True)
        self.assertFalse(result)

    async def test_auto_cascades_headless_backend_when_first_fails(self) -> None:
        from unittest.mock import AsyncMock, patch
        from ddi.launcher import FlatpakInstallation
        from ddi.settings import PluginSettings

        launcher = DiscordBackgroundLauncher(
            which_fn=lambda name: f"/usr/bin/{name}" if name in ("gamescope", "Xvfb", "flatpak") else None
        )
        launcher.discover_flatpaks = AsyncMock(
            return_value=[FlatpakInstallation("com.discordapp.Discord", "user")]
        )

        class _FakeProc:
            def __init__(self, pid: int, rc):
                self.pid = pid
                self.returncode = rc

            async def wait(self):
                return self.returncode

            def terminate(self):
                self.returncode = 0

            def kill(self):
                self.returncode = -9

        calls = []

        async def _fake_exec(*cmd, **_kwargs):
            calls.append(cmd[0])
            if cmd[0] == "gamescope":
                return _FakeProc(99991, 1)  # simulates immediate gamescope headless failure
            if cmd[0] == "Xvfb":
                return _FakeProc(99992, None)
            return _FakeProc(99993, None)  # flatpak run under Xvfb stays alive

        with patch("ddi.launcher.detect_discord_processes", return_value=([], 0.0, "unknown")), \
             patch("ddi.launcher.discover_ipc_sockets", return_value=[]), \
             patch("asyncio.create_subprocess_exec", side_effect=_fake_exec), \
             patch("os.path.exists", return_value=True):
            res = await launcher.start(PluginSettings(background_enabled=True, headless_backend="auto"))
            self.assertTrue(res["ok"])
            self.assertEqual(res["backend"], "xvfb")
            self.assertEqual(calls, ["gamescope", "Xvfb", "flatpak"])
            await launcher._cleanup_procs()


if __name__ == "__main__":
    unittest.main()
