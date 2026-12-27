"""Full Plugin lifecycle integration tests (main.py)."""

from __future__ import annotations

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
    async def test_full_plugin_flow_and_voice_tba_contract(self) -> None:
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

                # Report running game
                res = await plugin.report_running_game(
                    app_id="2142790",
                    title="Fields of Mistria",
                    is_steam_game=True,
                )
                self.assertTrue(res["ok"])
                self.assertEqual(
                    server.received_activities[-1]["details"],
                    "Fields of Mistria en Steam Machine",
                )

                # Test silent notification emission
                t_res = await plugin.send_test_notification()
                self.assertTrue(t_res["ok"])
                notif_events = [args[0] for ev, args in emitted if ev == "ddi_notification"]
                self.assertEqual(len(notif_events), 1)
                self.assertTrue(notif_events[0]["silent"])
                self.assertFalse(notif_events[0]["interactive"])

                # Test v1.1.0 Voice TBA stubs
                v_state = await plugin.get_voice_state()
                self.assertFalse(v_state["available"])
                self.assertEqual(v_state["target_version"], "1.1.0")

                for action in ("join", "leave", "mute", "deafen", "krisp"):
                    v_res = await plugin.voice_action(action, {"enabled": True})
                    self.assertFalse(v_res["ok"])
                    self.assertTrue(v_res["tba"])
                    self.assertEqual(v_res["target_version"], "1.1.0")

                # Full status snapshot
                status = await plugin.get_status()
                self.assertEqual(status["version"], "1.1.0")
                self.assertTrue(status["presence"]["ipc_connected"])
                self.assertEqual(status["presence"]["current_game"]["title"], "Fields of Mistria")
            finally:
                await plugin._unload()
                await server.stop()
                plugin_main.decky.DECKY_PLUGIN_SETTINGS_DIR = orig_dir
                plugin_main.decky.DECKY_PLUGIN_RUNTIME_DIR = orig_rt
                plugin_main.decky.emit = orig_emit


if __name__ == "__main__":
    unittest.main()
