"""End-to-end asyncio tests for Discord Local IPC & Rich Presence Manager."""

from __future__ import annotations

import asyncio
import json
import os
import struct
import sys
import tempfile
import unittest
from typing import Any, Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "py_modules"))

from ddi.identity import SystemIdentity
from ddi.ipc import DiscordIPCClient, OP_CLOSE, OP_FRAME, OP_HANDSHAKE, OP_PING, OP_PONG, discover_ipc_sockets
from ddi.presence import GameArtworkResolver, PresenceManager
from ddi.settings import PluginSettings


class MockDiscordIPCServer:
    """In-process Unix domain socket server mimicking Discord's Local IPC protocol."""

    def __init__(
        self,
        socket_path: str,
        send_ping_before_reply: bool = False,
        reject_client_id: bool = False,
        reject_status_display_type: bool = False,
    ) -> None:
        self.socket_path = socket_path
        self.send_ping_before_reply = send_ping_before_reply
        self.reject_client_id = reject_client_id
        self.reject_status_display_type = reject_status_display_type
        self.server: Optional[asyncio.AbstractServer] = None
        self.received_activities: List[Optional[Dict[str, Any]]] = []
        self.handshakes: List[Dict[str, Any]] = []
        self._writers: List[asyncio.StreamWriter] = []

    async def start(self) -> None:
        os.makedirs(os.path.dirname(self.socket_path), exist_ok=True)
        if os.path.exists(self.socket_path):
            os.unlink(self.socket_path)
        self.server = await asyncio.start_unix_server(self._handle_client, path=self.socket_path)

    async def stop(self) -> None:
        for w in list(self._writers):
            try:
                w.close()
                w.transport.abort()
            except Exception:
                pass
        self._writers.clear()
        if self.server:
            self.server.close()
            try:
                await asyncio.wait_for(self.server.wait_closed(), timeout=2.0)
            except asyncio.TimeoutError:
                pass
        if os.path.exists(self.socket_path):
            try:
                os.unlink(self.socket_path)
            except OSError:
                pass

    @staticmethod
    def _pack(op: int, payload: Dict[str, Any]) -> bytes:
        raw = json.dumps(payload).encode("utf-8")
        return struct.pack("<II", op, len(raw)) + raw

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self._writers.append(writer)
        try:
            while True:
                hdr = await reader.readexactly(8)
                op, length = struct.unpack("<II", hdr)
                body = await reader.readexactly(length)
                data = json.loads(body.decode("utf-8")) if body else {}

                if op == OP_HANDSHAKE:
                    self.handshakes.append(data)
                    if self.reject_client_id:
                        writer.write(
                            self._pack(
                                OP_CLOSE, {"code": 4000, "message": "Invalid Client ID"}
                            )
                        )
                        await writer.drain()
                        break
                    writer.write(
                        self._pack(
                            OP_FRAME,
                            {
                                "cmd": "DISPATCH",
                                "evt": "READY",
                                "data": {"user": {"id": "42", "username": "deck_gamer"}},
                            },
                        )
                    )
                    await writer.drain()
                elif op == OP_PING:
                    writer.write(self._pack(OP_PONG, data))
                    await writer.drain()
                elif op == OP_CLOSE:
                    break
                elif op == OP_FRAME:
                    cmd = data.get("cmd")
                    nonce = data.get("nonce")
                    if cmd == "SET_ACTIVITY":
                        if self.send_ping_before_reply:
                            writer.write(self._pack(OP_PING, {"nonce": "srv-ping"}))
                            await writer.drain()
                            # Read client PONG
                            phdr = await reader.readexactly(8)
                            pop, plen = struct.unpack("<II", phdr)
                            await reader.readexactly(plen)
                            assert pop == OP_PONG
                        activity = data.get("args", {}).get("activity")
                        if (
                            self.reject_status_display_type
                            and isinstance(activity, dict)
                            and "status_display_type" in activity
                        ):
                            writer.write(
                                self._pack(
                                    OP_FRAME,
                                    {
                                        "cmd": "SET_ACTIVITY",
                                        "evt": "ERROR",
                                        "nonce": nonce,
                                        "data": {"message": 'child "activity" fails: status_display_type is not allowed'},
                                    },
                                )
                            )
                            await writer.drain()
                            continue
                        self.received_activities.append(activity)
                        writer.write(
                            self._pack(
                                OP_FRAME,
                                {"cmd": "SET_ACTIVITY", "nonce": nonce, "data": activity or {}},
                            )
                        )
                        await writer.drain()
        except asyncio.IncompleteReadError:
            pass
        finally:
            if not writer.is_closing():
                writer.close()


class TestIPCAndPresence(unittest.IsolatedAsyncioTestCase):
    async def test_socket_discovery_priority_flatpak_vs_phoenix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            flatpak_sock = os.path.join(tmp, "app", "com.discordapp.Discord", "discord-ipc-0")
            native_sock = os.path.join(tmp, "discord-ipc-0")
            s1 = MockDiscordIPCServer(flatpak_sock)
            s2 = MockDiscordIPCServer(native_sock)
            await s1.start()
            await s2.start()
            try:
                found = discover_ipc_sockets(xdg_runtime_dir=tmp, tmp_dir="")
                self.assertEqual(found, [flatpak_sock, native_sock])

                override = discover_ipc_sockets(
                    custom_path=native_sock, xdg_runtime_dir=tmp, tmp_dir=""
                )
                self.assertEqual(override[0], native_sock)
            finally:
                await s1.stop()
                await s2.stop()

    async def test_presence_lifecycle_and_status_display_type(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sock_path = os.path.join(tmp, "app", "com.discordapp.Discord", "discord-ipc-0")
            server = MockDiscordIPCServer(sock_path, send_ping_before_reply=True)
            await server.start()
            try:
                identity = SystemIdentity(
                    distro_id="bazzite",
                    distro_name="Bazzite",
                    distro_icon_slug="bazzite",
                    hardware_hint="steam_deck",
                    product_name="Galileo",
                    is_steamos=False,
                    is_bazzite=True,
                )
                ipc = DiscordIPCClient(client_id="1234567890", custom_socket_path=sock_path)
                resolver = GameArtworkResolver(probe_urls=False)
                presence = PresenceManager(ipc, identity, artwork_resolver=resolver)
                settings = PluginSettings(
                    discord_client_id="1234567890",
                    custom_ipc_socket_path=sock_path,
                    presence_mode="distro",
                    presence_preposition="en",
                    icon_asset_mode="asset_key",
                )

                # 1. Start Sample App on Bazzite
                ok = await presence.set_game("2142790", "Sample App", True, settings)
                self.assertTrue(ok)
                self.assertTrue(ipc.connected)
                self.assertEqual(ipc.user_info.get("username"), "deck_gamer")

                act = server.received_activities[-1]
                assert act is not None
                self.assertEqual(act["type"], 0)
                self.assertEqual(act["status_display_type"], 2)  # DETAILS promoted for generic fallback ID
                self.assertEqual(act["details"], "Ejecutando Sample App")
                self.assertEqual(act["state"], "en Bazzite")
                self.assertEqual(act["assets"]["small_image"], "distro_bazzite")
                self.assertEqual(act["assets"]["small_text"], "Bazzite")
                self.assertIn("2142790", act["assets"]["large_image"])
                first_start_ts = act["timestamps"]["start"]

                # 2. Switch mode mid-game to HTPC -> preserves start timestamp & updates badge
                settings.presence_mode = "htpc"
                ok2 = await presence.sync(settings)
                self.assertTrue(ok2)
                act2 = server.received_activities[-1]
                assert act2 is not None
                self.assertEqual(act2["details"], "Ejecutando Sample App")
                self.assertEqual(act2["state"], "en HTPC")
                self.assertEqual(act2["assets"]["small_image"], "device_htpc")
                self.assertEqual(act2["timestamps"]["start"], first_start_ts)

                # 3. Switch mode to app_only -> only app title, no small badge
                settings.presence_mode = "app_only"
                ok3 = await presence.sync(settings)
                self.assertTrue(ok3)
                act3 = server.received_activities[-1]
                assert act3 is not None
                self.assertEqual(act3["details"], "Sample App")
                self.assertNotIn("state", act3)
                self.assertNotIn("small_image", act3["assets"])

                # 4. Ping check
                self.assertTrue(await ipc.ping())

                # 5. Exit game -> clears activity
                ok_clear = await presence.clear_game(settings)
                self.assertTrue(ok_clear)
                self.assertIsNone(server.received_activities[-1])

                await ipc.close()
            finally:
                await server.stop()

    async def test_automatic_reconnect_after_discord_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sock_path = os.path.join(tmp, "discord-ipc-0")
            server = MockDiscordIPCServer(sock_path)
            await server.start()
            try:
                identity = SystemIdentity(
                    distro_id="steamos",
                    distro_name="SteamOS",
                    distro_icon_slug="steamos",
                    hardware_hint="steam_deck",
                    product_name="Jupiter",
                    is_steamos=True,
                    is_bazzite=False,
                )
                ipc = DiscordIPCClient(client_id="1234567890", custom_socket_path=sock_path)
                presence = PresenceManager(
                    ipc, identity, artwork_resolver=GameArtworkResolver(probe_urls=False)
                )
                settings = PluginSettings(
                    discord_client_id="1234567890",
                    custom_ipc_socket_path=sock_path,
                    presence_mode="steam_deck",
                )

                self.assertTrue(await presence.set_game("1145360", "Hades", True, settings))
                # Simulate Discord restarting its IPC server
                await server.stop()
                server2 = MockDiscordIPCServer(sock_path)
                await server2.start()
                try:
                    self.assertTrue(await presence.sync(settings))
                    self.assertEqual(
                        server2.received_activities[-1]["details"],
                        "Ejecutando Hades",
                    )
                    self.assertEqual(
                        server2.received_activities[-1]["state"],
                        "en Steam Deck",
                    )
                    await ipc.close()
                finally:
                    await server2.stop()
            finally:
                await server.stop()

    async def test_invalid_client_id_4000_and_schema_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sock_path = os.path.join(tmp, "discord-ipc-0")
            # 1. Invalid Client ID produces clear Spanish error
            bad_server = MockDiscordIPCServer(sock_path, reject_client_id=True)
            await bad_server.start()
            try:
                ipc = DiscordIPCClient(client_id="999999999999999999", custom_socket_path=sock_path)
                self.assertFalse(await ipc.connect())
                self.assertIn("4000", ipc.last_error or "")
            finally:
                await bad_server.stop()

            # 2. Strict schema rejecting status_display_type falls back seamlessly
            strict_server = MockDiscordIPCServer(sock_path, reject_status_display_type=True)
            await strict_server.start()
            try:
                identity = SystemIdentity(
                    distro_id="bazzite",
                    distro_name="Bazzite",
                    distro_icon_slug="bazzite",
                    hardware_hint="steam_deck",
                    product_name="Galileo",
                    is_steamos=False,
                    is_bazzite=True,
                )
                ipc2 = DiscordIPCClient(client_id="1234567890", custom_socket_path=sock_path)
                presence = PresenceManager(
                    ipc2, identity, artwork_resolver=GameArtworkResolver(probe_urls=False)
                )
                settings = PluginSettings(
                    discord_client_id="1234567890",
                    custom_ipc_socket_path=sock_path,
                    presence_mode="distro",
                )
                self.assertTrue(await presence.set_game("2142790", "Sample App", True, settings))
                self.assertEqual(len(strict_server.received_activities), 1)
                act = strict_server.received_activities[0]
                assert act is not None
                self.assertNotIn("status_display_type", act)
                self.assertEqual(act["details"], "Ejecutando Sample App")
                self.assertEqual(act["state"], "en Bazzite")
                await ipc2.close()
            finally:
                await strict_server.stop()

    async def test_platform_icon_3_tier_resolver(self) -> None:
        from unittest.mock import patch
        from ddi.presence import PUBLIC_FALLBACK_ICON_URLS, PlatformIconResolver

        resolver = PlatformIconResolver(probe_network=True)
        settings = PluginSettings(
            discord_client_id="1586535849888055419",
            icon_asset_mode="asset_key",
            icon_base_url="https://example.invalid/icons",
        )

        # Tier 1: asset exists on Discord Developer Portal -> returns asset key
        with patch.object(resolver, "_fetch_app_asset_names", return_value={"distro_bazzite"}):
            self.assertEqual(
                await resolver.resolve_small_image("bazzite", settings),
                "distro_bazzite",
            )

        # Tier 2: asset missing on Portal, hosted URL returns 200 -> returns hosted PNG URL
        resolver.clear_cache()
        with patch.object(resolver, "_fetch_app_asset_names", return_value=set()), \
             patch.object(resolver, "_check_url_ok", return_value=True):
            self.assertEqual(
                await resolver.resolve_small_image("steam-machine", settings),
                "https://example.invalid/icons/steam-machine.png",
            )

        # Tier 3: neither Portal asset nor hosted URL exists -> guaranteed public fallback PNG
        resolver.clear_cache()
        with patch.object(resolver, "_fetch_app_asset_names", return_value=set()), \
             patch.object(resolver, "_check_url_ok", return_value=False):
            self.assertEqual(
                await resolver.resolve_small_image("htpc", settings),
                PUBLIC_FALLBACK_ICON_URLS["htpc"],
            )

    async def test_non_steam_artwork_resolves_via_store_search_without_api_key(self) -> None:
        from unittest.mock import patch

        resolver = GameArtworkResolver(probe_urls=True)
        expected = "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/1145360/library_600x900.jpg"
        with patch.object(resolver, "_query_steam_store_search", return_value=expected) as mock_search:
            url = await resolver.resolve(
                app_id="3200000001",
                title="Hades (Heroic)",
                is_steam_game=False,
                steamgriddb_api_key="",
            )
            self.assertEqual(url, expected)
            mock_search.assert_called_once_with("Hades (Heroic)")

    def test_build_discord_avatar_url(self) -> None:
        from ddi.presence import build_discord_avatar_url

        self.assertEqual(
            build_discord_avatar_url({"id": "123456789012345678", "avatar": "a_deadbeef1234"}),
            "https://cdn.discordapp.com/avatars/123456789012345678/a_deadbeef1234.png?size=128",
        )
        default_url = build_discord_avatar_url({"id": "123456789012345678", "avatar": None, "discriminator": "0"})
        self.assertIsNotNone(default_url)
        assert default_url is not None
        self.assertTrue(default_url.startswith("https://cdn.discordapp.com/embed/avatars/"))
        self.assertIsNone(build_discord_avatar_url(None))

    def test_parse_steam_hidden_apps_parsers(self) -> None:
        from ddi.steam_detector import (
            parse_hidden_apps_from_cloud_storage,
            parse_hidden_apps_from_sharedconfig,
        )

        cloud_json = json.dumps([
            [
                "user-collections.hidden",
                {
                    "key": "user-collections.hidden",
                    "value": json.dumps({
                        "id": "hidden",
                        "added": [111111, 222222, 333333],
                        "removed": [222222],
                    }),
                },
            ]
        ])
        self.assertEqual(
            parse_hidden_apps_from_cloud_storage(cloud_json),
            {"111111", "333333"},
        )

        vdf = '''
        "apps"
        {
            "444444"
            {
                "Hidden" "1"
            }
            "555555"
            {
                "Hidden" "0"
            }
        }
        '''
        self.assertEqual(parse_hidden_apps_from_sharedconfig(vdf), {"444444"})

    async def test_private_or_hidden_app_suppressed_by_default_and_toggled_live(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sock_path = os.path.join(tmp, "discord-ipc-0")
            server = MockDiscordIPCServer(sock_path)
            await server.start()
            try:
                identity = SystemIdentity(
                    distro_id="bazzite",
                    distro_name="Bazzite",
                    distro_icon_slug="bazzite",
                    hardware_hint="steam_machine",
                    product_name="Steam Machine",
                    is_steamos=False,
                    is_bazzite=True,
                )
                ipc = DiscordIPCClient(client_id="1234567890", custom_socket_path=sock_path)
                presence = PresenceManager(
                    ipc, identity, artwork_resolver=GameArtworkResolver(probe_urls=False)
                )
                settings = PluginSettings(
                    discord_client_id="1234567890",
                    custom_ipc_socket_path=sock_path,
                    presence_mode="distro",
                )
                # Default MUST be True
                self.assertTrue(settings.hide_private_apps)

                # Launch a normal game first so Discord has an active presence
                self.assertTrue(
                    await presence.set_game("1145360", "Hades", True, settings, is_private=False)
                )
                self.assertEqual(server.received_activities[-1]["details"], "Ejecutando Hades")

                # Switch to a private/hidden app -> MUST clear Discord activity and hide from status/preview
                self.assertTrue(
                    await presence.set_game("999001", "Private App", True, settings, is_private=True)
                )
                self.assertIsNone(server.received_activities[-1])
                status = presence.get_status(settings)
                self.assertIsNone(status["current_game"])
                self.assertTrue(status["preview"]["is_home_menu"])

                # User explicitly turns hide_private_apps OFF -> immediately reports the running app
                settings.hide_private_apps = False
                self.assertTrue(await presence.sync(settings))
                self.assertIsNotNone(server.received_activities[-1])
                self.assertEqual(
                    server.received_activities[-1]["details"], "Ejecutando Private App"
                )
                await ipc.close()
            finally:
                await server.stop()


if __name__ == "__main__":
    unittest.main()
