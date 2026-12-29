"""Tests for security hardening, bug fixes, and handheld performance optimizations."""

from __future__ import annotations

import asyncio
import os
import stat
import struct
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "py_modules"))

import main as plugin_main
from ddi.catalog import DiscordAppCatalog
from ddi.launcher import AudioSoundSuppressor, sanitize_child_env
from ddi.notifications import DBUS_LITTLE_ENDIAN, MAX_DBUS_BODY_BYTES, read_dbus_message
from ddi.session import detect_headless_discord_wrapper_pids
from ddi.settings import (
    SettingsManager,
    is_safe_ipc_socket_path,
    is_safe_public_https_url,
)


class TestSecurityAndHardening(unittest.IsolatedAsyncioTestCase):
    def test_ssrf_and_plaintext_url_blocking(self) -> None:
        self.assertTrue(is_safe_public_https_url("https://shared.fastly.steamstatic.com/a.jpg"))
        self.assertFalse(is_safe_public_https_url("http://example.com/icon.png"))
        self.assertFalse(is_safe_public_https_url("https://localhost/icon.png"))
        self.assertFalse(is_safe_public_https_url("https://127.0.0.1:8080/secret"))
        self.assertFalse(is_safe_public_https_url("https://169.254.169.254/latest/meta-data"))
        self.assertFalse(is_safe_public_https_url("https://192.168.1.10/admin"))
        self.assertFalse(is_safe_public_https_url("https://10.0.0.5/internal"))
        self.assertFalse(is_safe_public_https_url("https://[::1]/local"))
        self.assertFalse(is_safe_public_https_url("https://myprinter.local/a.png"))

    def test_ipc_socket_path_allowlist(self) -> None:
        self.assertTrue(is_safe_ipc_socket_path(""))
        self.assertTrue(is_safe_ipc_socket_path("/run/user/1000/app/com.discordapp.Discord/discord-ipc-0"))
        self.assertTrue(is_safe_ipc_socket_path("/tmp/discord-ipc-1"))
        self.assertFalse(is_safe_ipc_socket_path("/var/run/docker.sock"))
        self.assertFalse(is_safe_ipc_socket_path("/run/systemd/private"))
        self.assertFalse(is_safe_ipc_socket_path("/run/user/1000/bus"))

    def test_settings_file_permissions_0600_and_sanitization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sdir = os.path.join(tmp, "ddi_settings")
            mgr = SettingsManager(sdir)
            mgr.load()
            updated = mgr.update(
                {
                    "icon_base_url": "https://127.0.0.1/evil",
                    "custom_ipc_socket_path": "/var/run/docker.sock",
                    "steamgriddb_api_key": "secret-sgdb-key",
                }
            )
            self.assertNotIn("127.0.0.1", updated.icon_base_url)
            self.assertEqual(updated.custom_ipc_socket_path, "")

            file_mode = stat.S_IMODE(os.stat(mgr.settings_path).st_mode)
            self.assertEqual(file_mode, 0o600)

    def test_headless_wrapper_detection_has_zero_xwayland_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as proc:
            # Unrelated system Xwayland :70 (must NOT be matched!)
            p1 = os.path.join(proc, "101")
            os.makedirs(p1)
            with open(os.path.join(p1, "cmdline"), "wb") as fh:
                fh.write(b"/usr/bin/Xwayland\x00:70\x00-noreset\x00")
            with open(os.path.join(p1, "environ"), "wb") as fh:
                fh.write(b"HOME=/home/deck\x00")

            # Our own tagged Xvfb wrapper (MUST be matched!)
            p2 = os.path.join(proc, "102")
            os.makedirs(p2)
            with open(os.path.join(p2, "cmdline"), "wb") as fh:
                fh.write(b"/usr/bin/Xvfb\x00:88\x00-screen\x000\x00640x480x24\x00")
            with open(os.path.join(p2, "environ"), "wb") as fh:
                fh.write(b"DDI_HEADLESS_DISCORD=1\x00HOME=/home/deck\x00")

            self.assertEqual(detect_headless_discord_wrapper_pids(proc), [102])
            self.assertEqual(sanitize_child_env({})["DDI_HEADLESS_DISCORD"], "1")

    async def test_catalog_offline_cooldown_avoids_repeated_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cat = DiscordAppCatalog(cache_dir=tmp, allow_network=True)
            calls = 0

            def _failing_fetch() -> bool:
                nonlocal calls
                calls += 1
                cat._last_failed_at = __import__("time").monotonic()
                return False

            with patch.object(cat, "_fetch_sync", side_effect=_failing_fetch):
                await cat.ensure_loaded()
                await cat.ensure_loaded()
                await cat.ensure_loaded()
            self.assertEqual(calls, 1)

    async def test_dbus_reader_rejects_oversized_body(self) -> None:
        reader = asyncio.StreamReader()
        # Craft a 16-byte header claiming body_len > MAX_DBUS_BODY_BYTES
        fixed = bytes([DBUS_LITTLE_ENDIAN, 1, 0, 1]) + struct.pack(
            "<III", MAX_DBUS_BODY_BYTES + 1024, 1, 0
        )
        reader.feed_data(fixed)
        reader.feed_eof()
        with self.assertRaises(ValueError):
            await read_dbus_message(reader)

    async def test_audio_mute_throttling(self) -> None:
        sup = AudioSoundSuppressor(which_fn=lambda _: "/usr/bin/pactl")
        sup.apply_mute = AsyncMock(return_value=True)

        # No Discord PIDs -> does nothing
        self.assertFalse(await sup.apply_mute_if_needed([], muted=True))
        sup.apply_mute.assert_not_awaited()

        # First call runs, immediate second call with same PIDs is throttled
        self.assertTrue(await sup.apply_mute_if_needed([10, 20], muted=True, min_interval_sec=60.0))
        self.assertFalse(await sup.apply_mute_if_needed([20, 10], muted=True, min_interval_sec=60.0))
        self.assertEqual(sup.apply_mute.await_count, 1)

        # PID change triggers immediate re-apply
        self.assertTrue(await sup.apply_mute_if_needed([10, 20, 30], muted=True, min_interval_sec=60.0))
        self.assertEqual(sup.apply_mute.await_count, 2)

    async def test_status_redacts_api_key_and_reset_reconciles_modules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            orig_dir = plugin_main.decky.DECKY_PLUGIN_SETTINGS_DIR
            orig_rt = plugin_main.decky.DECKY_PLUGIN_RUNTIME_DIR
            plugin_main.decky.DECKY_PLUGIN_SETTINGS_DIR = tmp
            plugin_main.decky.DECKY_PLUGIN_RUNTIME_DIR = tmp
            plugin = plugin_main.Plugin()
            try:
                plugin._ensure_initialized()
                assert plugin._catalog is not None
                plugin._catalog.allow_network = False

                await plugin.update_settings(
                    {
                        "steamgriddb_api_key": "super-secret-api-key",
                        "report_home_menu": True,
                    }
                )
                status = await plugin.get_status()
                self.assertEqual(status["settings"]["steamgriddb_api_key"], "")
                self.assertTrue(status["has_steamgriddb_api_key"])

                full = await plugin.get_settings()
                self.assertEqual(full["steamgriddb_api_key"], "super-secret-api-key")

                # Reset must reconcile settings back to defaults
                reset = await plugin.reset_settings()
                self.assertFalse(reset["report_home_menu"])
                self.assertTrue(reset["integration_enabled"])
                self.assertEqual(reset["steamgriddb_api_key"], "")
            finally:
                await plugin._unload()
                plugin_main.decky.DECKY_PLUGIN_SETTINGS_DIR = orig_dir
                plugin_main.decky.DECKY_PLUGIN_RUNTIME_DIR = orig_rt


if __name__ == "__main__":
    unittest.main()
