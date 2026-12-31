"""Full Plugin lifecycle integration tests (main.py)."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from typing import Any, List, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "py_modules"))

import main as plugin_main
from tests.test_ipc_and_presence import MockDiscordIPCServer


class TestPluginLifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_full_plugin_flow_and_master_switch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sock_path = os.path.join(tmp, "discord-ipc-0")
            server = MockDiscordIPCServer(sock_path)
            await server.start()

            emitted: List[Tuple[str, Any]] = []
            orig_dir = plugin_main.decky.DECKY_PLUGIN_SETTINGS_DIR
            orig_rt = plugin_main.decky.DECKY_PLUGIN_RUNTIME_DIR
            orig_emit = plugin_main.decky.emit

            async def _fake_emit(event: str, *args: Any) -> None:
                emitted.append((event, args))

            plugin_main.decky.DECKY_PLUGIN_SETTINGS_DIR = tmp
            plugin_main.decky.DECKY_PLUGIN_RUNTIME_DIR = tmp
            plugin_main.decky.emit = _fake_emit

            plugin = plugin_main.Plugin()
            plugin._app_change_debounce_sec = 0.0
            try:
                plugin._ensure_initialized()
                assert plugin._catalog is not None
                plugin._catalog.allow_network = False
                await plugin._main()
                # Primary zero-config mode: NO custom client_id needed!
                await plugin.update_settings(
                    {
                        "use_custom_client_id": False,
                        "discord_client_id": "",
                        "custom_ipc_socket_path": sock_path,
                        "presence_mode": "steam_machine",
                        "notifications_enabled": True,
                    }
                )

                # Proactive reconnect works even before a game starts
                rec = await plugin.reconnect_ipc()
                self.assertTrue(rec["ok"])

                # Report running app
                res = await plugin.report_running_game(
                    app_id="2142790",
                    title="Sample App",
                    is_steam_game=True,
                )
                self.assertTrue(res["ok"])
                self.assertEqual(
                    server.received_activities[-1]["details"],
                    "Ejecutando Sample App",
                )
                self.assertEqual(
                    server.received_activities[-1]["state"],
                    "en Steam Machine",
                )

                # Test silent notification emission
                t_res = await plugin.send_test_notification()
                self.assertTrue(t_res["ok"])
                notif_events = [args[0] for ev, args in emitted if ev == "ddi_notification"]
                self.assertEqual(len(notif_events), 1)
                self.assertTrue(notif_events[0]["silent"])
                self.assertFalse(notif_events[0]["interactive"])

                # Full status snapshot (obsolete voice module removed; accounts tracked)
                status = await plugin.get_status()
                self.assertEqual(status["version"], "1.3.3")
                self.assertNotIn("voice", status)
                self.assertTrue(status["presence"]["ipc_connected"])
                self.assertTrue(status["accounts"]["discord_logged_in"])
                self.assertEqual(status["presence"]["current_game"]["title"], "Sample App")

                # Steam account logout detection
                await plugin.report_steam_account(False)
                status_no_steam = await plugin.get_status()
                self.assertFalse(status_no_steam["accounts"]["steam_logged_in"])

                # Master switch disables integration cleanly and clears presence
                await plugin.update_settings({"integration_enabled": False})
                if plugin._reconcile_task is not None:
                    await plugin._reconcile_task
                status_off = await plugin.get_status()
                self.assertFalse(status_off["settings"]["integration_enabled"])
                self.assertIsNone(status_off["presence"]["current_game"])
            finally:
                await plugin._unload()
                await server.stop()
                plugin_main.decky.DECKY_PLUGIN_SETTINGS_DIR = orig_dir
                plugin_main.decky.DECKY_PLUGIN_RUNTIME_DIR = orig_rt
                plugin_main.decky.emit = orig_emit

    async def test_rapid_app_open_close_coalesced_by_cooldown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sock_path = os.path.join(tmp, "discord-ipc-0")
            settings_dir = os.path.join(tmp, "settings")
            runtime_dir = os.path.join(tmp, "runtime")
            server = MockDiscordIPCServer(sock_path)
            await server.start()

            orig_dir = plugin_main.decky.DECKY_PLUGIN_SETTINGS_DIR
            orig_rt = plugin_main.decky.DECKY_PLUGIN_RUNTIME_DIR
            plugin_main.decky.DECKY_PLUGIN_SETTINGS_DIR = settings_dir
            plugin_main.decky.DECKY_PLUGIN_RUNTIME_DIR = runtime_dir
            plugin = plugin_main.Plugin()
            plugin._app_change_debounce_sec = 0.12

            try:
                await plugin._main()
                assert plugin._presence is not None
                plugin._presence.artwork.probe_urls = False
                plugin._presence.icons.probe_network = False
                plugin._presence.catalog = None
                await plugin.update_settings(
                    {
                        "auto_start_discord": False,
                        "notifications_enabled": False,
                        "discord_client_id": "1234567890",
                        "custom_ipc_socket_path": sock_path,
                    }
                )
                if plugin._reconcile_task is not None:
                    await plugin._reconcile_task
                server.received_activities.clear()

                # Spam rapid open -> close -> open -> switch inside the cooldown window
                r1 = await plugin.report_running_game("100", "Game A", True)
                self.assertTrue(r1.get("pending"))
                await plugin.report_running_game("", "", True)
                await plugin.report_running_game("200", "Game B", True)
                await plugin.report_running_game("300", "Final Game", True)

                # Nothing should have been pushed to Discord yet while window is open
                self.assertEqual(len(server.received_activities), 0)

                # Wait for the fixed cooldown window to flush -> ONLY "Final Game" is sent once
                await asyncio.sleep(0.22)
                self.assertEqual(len(server.received_activities), 1)
                act = server.received_activities[0]
                assert act is not None
                self.assertEqual(act["details"], "Ejecutando Final Game")
            finally:
                await plugin._unload()
                await server.stop()
                plugin_main.decky.DECKY_PLUGIN_SETTINGS_DIR = orig_dir
                plugin_main.decky.DECKY_PLUGIN_RUNTIME_DIR = orig_rt


if __name__ == "__main__":
    unittest.main()
