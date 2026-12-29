"""Tests for handheld PC scenarios: fast boot, internet loss, suspend/resume, and long uptime."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "py_modules"))

import main as plugin_main
from ddi.catalog import DiscordAppCatalog
from ddi.identity import SystemIdentity
from ddi.ipc import DiscordIPCClient
from ddi.presence import GameArtworkResolver, PlatformIconResolver, PresenceManager
from ddi.settings import PluginSettings
from tests.test_ipc_and_presence import MockDiscordIPCServer


class TestHandheldResilience(unittest.IsolatedAsyncioTestCase):
    def test_detect_suspend_gap(self) -> None:
        # Normal 3-second tick -> not suspend
        self.assertEqual(plugin_main.detect_suspend_gap(1000.0, 1003.0, 50.0, 53.0), 0.0)
        # Small 2-second NTP clock adjustment -> ignored
        self.assertEqual(plugin_main.detect_suspend_gap(1000.0, 1005.0, 50.0, 53.0), 0.0)
        # 2-hour suspend (wall advances 7203s, monotonic only advances 3s) -> detected!
        gap = plugin_main.detect_suspend_gap(1000.0, 8203.0, 50.0, 53.0)
        self.assertAlmostEqual(gap, 7200.0)

    async def test_offline_artwork_upgrades_automatically_when_internet_returns(self) -> None:
        resolver = GameArtworkResolver(probe_urls=True)
        # 1. Boot offline: HEAD & Store API fail -> falls back to header.jpg & marks unverified
        with patch.object(resolver, "_head_ok", return_value=False), \
             patch.object(resolver, "_query_steam_store_api", return_value=None):
            url1 = await resolver.resolve("3564860", "Stellar Blade™ Demo", True)
            self.assertIn("header.jpg", url1 or "")
            self.assertTrue(resolver.is_unverified("3564860", "Stellar Blade™ Demo", True))

        # 2. Internet comes back -> refresh_current_game_artwork upgrades to real hashed URL!
        ident = SystemIdentity("steamos", "SteamOS", "steamos", "steam_deck", "Galileo", True, False)
        ipc = DiscordIPCClient("1441992353979170936")
        pm = PresenceManager(ipc, ident, artwork_resolver=resolver, icon_resolver=PlatformIconResolver(False))
        settings = PluginSettings(presence_mode="steam_deck")

        pm._current_game = None
        with patch("ddi.ipc.discover_ipc_sockets", return_value=[]):
            await pm.set_game("3564860", "Stellar Blade™ Demo", True, settings)

        hashed_url = "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/3564860/abc123/header.jpg"
        with patch.object(resolver, "_head_ok", return_value=False), \
             patch.object(resolver, "_query_steam_store_api", return_value=hashed_url):
            await pm.refresh_current_game_artwork(settings)

        assert pm.current_game is not None
        self.assertEqual(pm.current_game.icon_url, hashed_url)
        self.assertFalse(resolver.is_unverified("3564860", "Stellar Blade™ Demo", True))

    async def test_fast_boot_game_launch_syncs_with_original_timestamp_when_discord_appears(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sock = os.path.join(tmp, "discord-ipc-0")
            ident = SystemIdentity("bazzite", "Bazzite", "bazzite", "htpc", "", False, True)
            ipc = DiscordIPCClient("1441992353979170936", custom_socket_path=sock)
            pm = PresenceManager(
                ipc,
                ident,
                artwork_resolver=GameArtworkResolver(probe_urls=False),
                icon_resolver=PlatformIconResolver(probe_network=False),
            )
            settings = PluginSettings(custom_ipc_socket_path=sock, presence_mode="distro")

            # Game launched immediately at boot BEFORE Discord IPC exists
            with patch(
                "ddi.ipc.discover_ipc_sockets",
                side_effect=lambda *_a, **_kw: [sock] if os.path.exists(sock) else [],
            ):
                ok_before = await pm.set_game("2142790", "Sample App", True, settings)
                self.assertFalse(ok_before)
                assert pm.current_game is not None
                original_start = pm.current_game.started_at

                # 15 seconds later, Discord finishes booting and opens discord-ipc-0
                server = MockDiscordIPCServer(sock)
                await server.start()
                try:
                    ok_after = await pm.sync(settings)
                    self.assertTrue(ok_after)
                    act = server.received_activities[-1]
                    assert act is not None
                    self.assertEqual(act["details"], "Ejecutando Sample App")
                    self.assertEqual(act["state"], "en Bazzite")
                    self.assertEqual(act["timestamps"]["start"], original_start)
                finally:
                    await ipc.close()
                    await server.stop()

    async def test_catalog_cooldown_resets_on_wake(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cat = DiscordAppCatalog(cache_dir=tmp, allow_network=True)
            cat._last_failed_at = time.monotonic()
            cat.reset_failure_cooldown()
            self.assertEqual(cat._last_failed_at, 0.0)


if __name__ == "__main__":
    unittest.main()
