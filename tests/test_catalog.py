"""Tests for zero-config Discord official detectable catalog & custom ID fallback."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "py_modules"))

from ddi.catalog import DiscordAppCatalog, OFFICIAL_STEAM_APP_ID, normalize_game_title
from ddi.identity import SystemIdentity
from ddi.ipc import DiscordIPCClient
from ddi.presence import GameArtworkResolver, PlatformIconResolver, PresenceManager
from ddi.settings import PluginSettings
from tests.test_ipc_and_presence import MockDiscordIPCServer


class TestDiscordCatalog(unittest.IsolatedAsyncioTestCase):
    async def test_catalog_index_disk_cache_and_matching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cat = DiscordAppCatalog(cache_dir=tmp, allow_network=False)
            cat._index_raw_entries(
                [
                    {
                        "id": "1270214804296040459",
                        "name": "Sample App",
                        "aliases": [],
                        "third_party_skus": [{"distributor": "steam", "id": "2142790"}],
                    },
                    {
                        "id": "1382615456007061514",
                        "name": "Stellar Blade",
                        "icon_hash": "a1b2c3d4e5f67890abcdef",
                        "aliases": [],
                        "third_party_skus": [],
                    },
                    {
                        "id": "1442727160535056384",
                        "name": "The Legend of Zelda: Breath of the Wild",
                        "cover_image_hash": "2bd25c94fade3919b0a4a2b8ca856274",
                        "icon_hash": None,
                        "aliases": [],
                        "third_party_skus": [],
                    },
                    {
                        "id": "777777777777777777",
                        "name": "Single SKU Dict Game",
                        "third_party_skus": {"distributor": "steam", "id": "555555"},
                    },
                    {
                        "id": "1441992353979170936",
                        "name": "Steam",
                        "aliases": [],
                        "third_party_skus": [],
                    },
                ]
            )
            cat._save_disk_cache()

            # Reload fresh instance from disk cache (offline clean SteamOS boot!)
            cat2 = DiscordAppCatalog(cache_dir=tmp, allow_network=False)
            cid1, src1 = await cat2.resolve_for_game("2142790", "Sample App")
            self.assertEqual((cid1, src1), ("1270214804296040459", "catalog_steam_sku"))

            cid2, src2 = await cat2.resolve_for_game("3564860", "Stellar Blade™ Demo")
            self.assertEqual((cid2, src2), ("1382615456007061514", "catalog_title"))
            self.assertEqual(
                cat2.resolve_icon_url(cid2),
                "https://cdn.discordapp.com/app-icons/1382615456007061514/a1b2c3d4e5f67890abcdef.png?size=512",
            )

            # Emulated / Steam ROM Manager bracketed title resolves to real Zelda ID + cover_image_hash
            cid_z, src_z = await cat2.resolve_for_game(
                "3200000001", "The Legend of Zelda: Breath of the Wild (Wii U) [Cemu]"
            )
            self.assertEqual((cid_z, src_z), ("1442727160535056384", "catalog_title"))
            self.assertEqual(
                cat2.resolve_icon_url(cid_z),
                "https://cdn.discordapp.com/app-icons/1442727160535056384/2bd25c94fade3919b0a4a2b8ca856274.png?size=512",
            )

            # Bare dict third_party_skus works cleanly
            cid_sku, src_sku = await cat2.resolve_for_game("555555", "Anything")
            self.assertEqual((cid_sku, src_sku), ("777777777777777777", "catalog_steam_sku"))

            # Unlisted game falls back to project public ID (Decky Integration), NEVER indie "Steam"
            cid3, src3 = await cat2.resolve_for_game("99999999", "My Custom Indie Game")
            self.assertEqual((cid3, src3), ("1588317358739558512", "catalog_steam_fallback"))
            self.assertEqual(OFFICIAL_STEAM_APP_ID, "1588317358739558512")

    async def test_deleted_custom_client_id_4000_falls_back_to_official_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sock = os.path.join(tmp, "discord-ipc-0")
            # Reject ONLY the deleted custom ID, accept official catalog ID!
            server = MockDiscordIPCServer(sock)
            orig_handle = server._handle_client

            async def _selective_handle(reader, writer):
                import json, struct
                from ddi.ipc import OP_CLOSE, OP_FRAME, OP_HANDSHAKE

                server._writers.append(writer)
                try:
                    while True:
                        hdr = await reader.readexactly(8)
                        op, length = struct.unpack("<II", hdr)
                        body = await reader.readexactly(length)
                        data = json.loads(body.decode("utf-8")) if body else {}
                        if op == OP_HANDSHAKE:
                            server.handshakes.append(data)
                            if data.get("client_id") == "999888777666555":
                                writer.write(
                                    server._pack(
                                        OP_CLOSE, {"code": 4000, "message": "Invalid Client ID"}
                                    )
                                )
                                await writer.drain()
                                break
                            writer.write(
                                server._pack(
                                    OP_FRAME,
                                    {
                                        "cmd": "DISPATCH",
                                        "evt": "READY",
                                        "data": {"user": {"id": "1", "username": "steamos_user"}},
                                    },
                                )
                            )
                            await writer.drain()
                        elif op == OP_FRAME and data.get("cmd") == "SET_ACTIVITY":
                            act = data.get("args", {}).get("activity")
                            server.received_activities.append(act)
                            writer.write(
                                server._pack(
                                    OP_FRAME,
                                    {"cmd": "SET_ACTIVITY", "nonce": data.get("nonce"), "data": act or {}},
                                )
                            )
                            await writer.drain()
                        elif op == OP_CLOSE:
                            break
                except Exception:
                    pass
                finally:
                    if not writer.is_closing():
                        writer.close()

            server._handle_client = _selective_handle  # type: ignore
            await server.start()
            try:
                cat = DiscordAppCatalog(cache_dir=tmp, allow_network=False)
                cat._index_raw_entries(
                    [
                        {
                            "id": "1402418342127472751",
                            "name": "Hades",
                            "third_party_skus": [{"distributor": "steam", "id": "1145360"}],
                        }
                    ]
                )
                cat._save_disk_cache()

                ident = SystemIdentity(
                    distro_id="steamos",
                    distro_name="SteamOS",
                    distro_icon_slug="steamos",
                    hardware_hint="steam_deck",
                    product_name="Jupiter",
                    is_steamos=True,
                    is_bazzite=False,
                )
                ipc = DiscordIPCClient(client_id="999888777666555", custom_socket_path=sock)
                pm = PresenceManager(
                    ipc,
                    ident,
                    artwork_resolver=GameArtworkResolver(probe_urls=False),
                    icon_resolver=PlatformIconResolver(probe_network=False),
                    catalog=cat,
                )
                settings = PluginSettings(
                    use_custom_client_id=True,
                    discord_client_id="999888777666555",  # deleted custom app!
                    custom_ipc_socket_path=sock,
                    presence_mode="distro",
                )

                with patch(
                    "ddi.ipc.discover_ipc_sockets",
                    side_effect=lambda *_a, **_kw: [sock] if os.path.exists(sock) else [],
                ):
                    ok = await pm.set_game("1145360", "Hades", True, settings)
                self.assertTrue(ok)
                # First tried deleted custom ID, then seamlessly fell back to official Hades ID!
                self.assertEqual(
                    [h["client_id"] for h in server.handshakes],
                    ["999888777666555", "1402418342127472751"],
                )
                # Matched catalog app: minimalist card (real game title + "en SteamOS", no extra clutter)
                self.assertNotIn("details", server.received_activities[-1])
                self.assertEqual(server.received_activities[-1]["state"], "en SteamOS")
            finally:
                try:
                    await ipc.close()
                except Exception:
                    pass
                await server.stop()


if __name__ == "__main__":
    unittest.main()
